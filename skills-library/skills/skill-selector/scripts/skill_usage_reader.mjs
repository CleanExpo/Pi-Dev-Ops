// Reader for the Skill-usage telemetry log (UNI-3579 Phase 1, PR-A). Called by
// `skill_shelf.mjs usage`.
//
// A dead hook and zero use look the same in a count, so this reader never prints a
// number where it cannot prove the log is complete. The rule has one shape: every input
// the reader could not fully read or trust becomes a GAP, and any gap turns the counts
// into UNKNOWN. Nothing is skipped silently. Gaps include:
//   - no log, a symlinked log directory, an unreadable or unparseable log line, a record
//     with an invalid timestamp, the write-failed sentinel
//   - no `session` event in the last 26 h; no `installed` event
//   - no transcript directory, a recent transcript that could not be read, or a line in
//     a transcript that mentions the Skill tool that could not be parsed
//   - Skill calls in recent transcripts newer than the newest telemetry event
//   - invoked events in the last 26 h while no recent transcript shows any Skill call
//     (the transcript format may have changed, so the cross-check cannot be trusted)
//   - a transcript Skill tool_use_id after the newest `installed` event that is not in the
//     log (`missing N of M`); for failures, an execution-time error with no `failed` event
// Skill calls rejected at validation (`<tool_use_error>`) fire no hook; they are printed
// as `rejected before run: N` and are not counted as missing. Skills typed as slash
// commands do not go through the Skill tool and are not seen at all (stated limit).
//
// Exit (set by the shelf verb): 0 every line proven, 1 at least one UNKNOWN, 2 read error.
import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";

const FRESH_MS = 26 * 3600 * 1000;
const KEEP_MONTHS = 12;
const READ_CONCURRENCY = 64;
// Pre-filter on the tool name's JSON string only, so any valid JSON spacing around the
// colon still reaches the parser. Files that never contain it hold no Skill call.
const SKILL_NEEDLE = Buffer.from('"Skill"');

function monthsAgo(name, now) {
  const m = /^(\d{4})-(\d{2})\.jsonl$/.exec(name);
  if (!m) return null;
  return (now.getUTCFullYear() - Number(m[1])) * 12 + (now.getUTCMonth() + 1 - Number(m[2]));
}

// Largest finite value, or null. A loop, not Math.max(...xs): a spread over a large log
// overflows the call stack.
function maxOf(xs) {
  let m = null;
  for (const x of xs) if (Number.isFinite(x) && (m === null || x > m)) m = x;
  return m;
}

// Returns { records, gaps } or null when there is no log directory. Retention deletes
// only regular files directly inside a real (not symlinked) log directory.
export function readLog(dir, now = new Date()) {
  let st;
  try {
    st = fs.lstatSync(dir);
  } catch (e) {
    if (e.code === "ENOENT") return null;
    throw e;
  }
  if (st.isSymbolicLink() || !st.isDirectory()) return { records: [], gaps: ["the log directory is a symlink or not a directory; refusing to read it"] };
  const records = [];
  const gaps = [];
  let badLines = 0;
  let badTs = 0;
  for (const name of fs.readdirSync(dir).sort()) {
    const age = monthsAgo(name, now);
    if (age === null) continue;
    const p = path.join(dir, name);
    const fst = fs.lstatSync(p);
    if (!fst.isFile()) {
      gaps.push(`${name} is not a regular file; not read`);
      continue;
    }
    if (age > KEEP_MONTHS) {
      try {
        fs.unlinkSync(p);
      } catch (e) {
        if (e.code !== "ENOENT") throw e;
      }
      continue;
    }
    for (const line of fs.readFileSync(p, "utf8").split("\n")) {
      if (!line) continue;
      let r;
      try {
        r = JSON.parse(line);
      } catch {
        badLines++;
        continue;
      }
      if (!r || typeof r !== "object" || !Number.isFinite(Date.parse(r.ts))) {
        badTs++;
        continue;
      }
      records.push(r);
    }
  }
  if (badLines) gaps.push(`${badLines} log line(s) could not be parsed`);
  if (badTs) gaps.push(`${badTs} log record(s) have no valid timestamp`);
  return { records, gaps };
}

// Recent transcript files under root, at any depth (subagent transcripts live in
// subfolders). Returns { files, gaps }.
function listTranscripts(root, cutoff) {
  const files = [];
  const gaps = [];
  const walk = (dir) => {
    let entries;
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch (e) {
      gaps.push(`a transcript folder could not be listed (${e.code ?? "error"})`);
      return;
    }
    for (const e of entries) {
      const p = path.join(dir, e.name);
      if (e.isDirectory()) walk(p);
      else if (e.name.endsWith(".jsonl")) {
        let st;
        try {
          st = fs.statSync(p);
        } catch (err) {
          gaps.push(`a transcript could not be read (${err.code ?? "error"})`);
          continue;
        }
        if (st.mtimeMs >= cutoff) files.push(p);
      }
    }
  };
  walk(root);
  return { files, gaps };
}

// Skill calls in transcripts modified in the last 26 h. Files are read 64 at a time and
// skipped after one byte search when they never mention the Skill tool, so 10,000 files
// stay under the 5 s budget (open+read is the cost on this estate, not parsing).
// Returns { calls, gaps }; a missing transcript root is a gap, not an empty answer.
export async function readTranscripts(root, now = new Date()) {
  const calls = [];
  if (!fs.existsSync(root)) return { calls, gaps: ["no transcript folder to cross-check the log against"] };
  const { files, gaps } = listTranscripts(root, now.getTime() - FRESH_MS);
  let unreadable = 0;
  let unparsed = 0;
  let next = 0;
  const worker = async () => {
    while (next < files.length) {
      const p = files[next++];
      let buf;
      try {
        buf = await fsp.readFile(p);
      } catch {
        unreadable++;
        continue;
      }
      if (buf.indexOf(SKILL_NEEDLE) < 0) continue;
      const t = parseTranscript(buf.toString("utf8"));
      unparsed += t.bad;
      for (const c of t.calls) calls.push(c);
    }
  };
  await Promise.all(Array.from({ length: READ_CONCURRENCY }, worker));
  if (unreadable) gaps.push(`${unreadable} recent transcript(s) could not be read`);
  if (unparsed) gaps.push(`${unparsed} line(s) in recent transcripts could not be parsed`);
  return { calls, gaps };
}

// Every non-empty line of a transcript that mentions the Skill tool is parsed; a line
// that does not parse is counted (`bad`) and becomes a gap. No line is skipped silently.
function parseTranscript(text) {
  const byId = new Map();
  let bad = 0;
  for (const line of text.split("\n")) {
    if (!line.trim()) continue;
    let d;
    try {
      d = JSON.parse(line);
    } catch {
      bad++;
      continue;
    }
    const content = d?.message?.content;
    if (!Array.isArray(content)) continue;
    for (const c of content) {
      if (c?.type === "tool_use" && c.name === "Skill" && typeof c.id === "string") {
        byId.set(c.id, { session_id: d.sessionId, tool_use_id: c.id, ts: Date.parse(d.timestamp), outcome: "pending" });
      } else if (c?.type === "tool_result" && byId.has(c.tool_use_id)) {
        const body = typeof c.content === "string" ? c.content : JSON.stringify(c.content ?? "");
        byId.get(c.tool_use_id).outcome = c.is_error ? (body.includes("<tool_use_error>") ? "rejected" : "error") : "ok";
      }
    }
  }
  return { calls: [...byId.values()], bad };
}

const age = (ms, now) => (ms === null ? "never" : `${((now - ms) / 3600000).toFixed(1)} h ago`);

export async function report({ logDir, transcriptRoot, now = new Date() }) {
  const lines = [];
  let unknown = false;
  const say = (s) => lines.push(s);
  const unk = (s) => {
    unknown = true;
    lines.push(`UNKNOWN: ${s}`);
  };

  const log = readLog(logDir, now);
  if (log === null || (log.records.length === 0 && log.gaps.length === 0)) {
    unk("no telemetry log (hook not installed, or it has never written)");
    say("invoked: UNKNOWN");
    say("failed: UNKNOWN");
    return { text: lines.join("\n"), unknown: true };
  }
  for (const g of log.gaps) unk(g);
  const all = log.records;
  const probeSessions = new Set(all.filter((r) => r.event === "install_probe").map((r) => r.session_id));
  const isProbe = (sid) => probeSessions.has(sid) || /^(install-probe|installed)-/.test(sid ?? "");
  const recs = all;
  const t = (r) => Date.parse(r.ts);
  const newest = maxOf(recs.map(t));
  const installedAt = maxOf(recs.filter((r) => r.event === "installed").map(t));
  let hook = "unknown";
  for (const r of recs) if (r.hook) hook = r.hook;
  say(`hook sha: ${hook}`);

  const machines = [...new Set(recs.map((r) => r.machine).filter(Boolean))].sort();
  for (const m of machines) {
    const last = (ev) => maxOf(recs.filter((r) => r.machine === m && r.event === ev).map(t));
    say(`machine ${m}: last session ${age(last("session"), now)}, last invoked ${age(last("invoked"), now)}`);
  }
  const sentinel = path.join(logDir, ".write-failed");
  if (fs.existsSync(sentinel)) unk(`the hook recorded a failed write (sentinel set ${age(fs.statSync(sentinel).mtimeMs, now)}); lines may be lost`);

  const lastSession = maxOf(recs.filter((r) => r.event === "session" && !isProbe(r.session_id)).map(t));
  if (lastSession === null || now - lastSession > FRESH_MS) unk("no session event in the last 26 h");
  if (installedAt === null) unk("no installed event; telemetry was never installed here");

  const tr = await readTranscripts(transcriptRoot, now);
  for (const g of tr.gaps) unk(g);
  const calls = tr.calls.filter((c) => !isProbe(c.session_id));
  const newerThanLog = calls.filter((c) => c.outcome !== "rejected" && (newest === null || c.ts > newest));
  if (newerThanLog.length) unk(`${newerThanLog.length} transcript Skill call(s) are newer than the newest telemetry event`);
  const recentInvoked = recs.filter((r) => r.event === "invoked" && !isProbe(r.session_id) && now - t(r) <= FRESH_MS).length;
  const recentCalls = calls.filter((c) => now - c.ts <= FRESH_MS).length;
  if (recentInvoked && !recentCalls) unk(`${recentInvoked} invoked event(s) in the last 26 h but no Skill call in recent transcripts; the transcript format may have changed`);

  const key = (x) => `${x.session_id} ${x.tool_use_id}`;
  const seen = new Set(recs.filter((r) => r.event === "invoked" || r.event === "failed").map(key));
  const failedSeen = new Set(recs.filter((r) => r.event === "failed" && r.skill).map(key));
  const afterInstall = installedAt === null ? calls : calls.filter((c) => !(c.ts <= installedAt));
  const rejected = afterInstall.filter((c) => c.outcome === "rejected");
  const runnable = afterInstall.filter((c) => c.outcome !== "rejected");
  const missing = runnable.filter((c) => !seen.has(key(c)));
  say(`rejected before run: ${rejected.length}`);
  if (missing.length) unk(`missing ${missing.length} of ${runnable.length} transcript Skill calls`);
  const failMissing = runnable.filter((c) => c.outcome === "error" && !failedSeen.has(key(c)));

  const counted = new Map();
  for (const r of recs) {
    if ((r.event !== "invoked" && r.event !== "failed") || !r.skill || isProbe(r.session_id)) continue;
    counted.set(key(r), r);
  }
  const by = (ev) => {
    const m = new Map();
    for (const r of counted.values()) if (r.event === ev) m.set(r.skill, (m.get(r.skill) ?? 0) + 1);
    return [...m.entries()].sort((a, b) => b[1] - a[1]);
  };
  const block = (ev, extraUnknown) => {
    if (unknown || extraUnknown) {
      say(`${ev}: UNKNOWN`);
      return;
    }
    const rows = by(ev);
    say(`${ev}: ${rows.reduce((s, [, n]) => s + n, 0)}`);
    for (const [k, n] of rows) say(`  ${k} ${n}`);
  };
  block("invoked", false);
  if (failMissing.length) unk(`${failMissing.length} failed Skill call(s) have no failed event`);
  block("failed", failMissing.length > 0);
  const hookErrors = recs.filter((r) => r.event === "failed" && !r.skill).length;
  if (hookErrors) say(`hook errors (not skill failures): ${hookErrors}`);
  say("limit: skills typed as slash commands are not seen by this telemetry");
  return { text: lines.join("\n"), unknown };
}
