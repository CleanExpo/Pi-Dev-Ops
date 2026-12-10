// A6: `skill_shelf.mjs usage` prints UNKNOWN, never 0, wherever the telemetry log is not
// proven complete. Every case uses a fixture HOME.
// Run: node --test skills/skill-selector/scripts/test_usage_reader.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SHELF = path.join(HERE, "skill_shelf.mjs");
// SKILL_USAGE_READER_UNDER_TEST lets the same cases run against an older reader to see them fail.
const READER = process.env.SKILL_USAGE_READER_UNDER_TEST || path.join(HERE, "skill_usage_reader.mjs");
const H = 3600 * 1000;

function mkHome() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "usage-home-"));
}

function writeLog(home, records) {
  const dir = path.join(home, ".local/state/skill-usage");
  fs.mkdirSync(dir, { recursive: true });
  const byMonth = {};
  for (const r of records) (byMonth[r.ts.slice(0, 7)] ??= []).push(JSON.stringify(r));
  for (const [m, ls] of Object.entries(byMonth)) fs.appendFileSync(path.join(dir, `${m}.jsonl`), ls.join("\n") + "\n");
}

const iso = (ms) => new Date(ms).toISOString();
const rec = (ev, ms, extra = {}) => ({ ts: iso(ms), event: ev, machine: "fixturehost", session_id: "sess-a", ...extra });

// One transcript line per Skill call and one per result, in Claude Code's compact form.
function writeTranscript(home, name, calls, { proj = "p1", mtime } = {}) {
  const dir = path.join(home, ".claude/projects", proj);
  fs.mkdirSync(dir, { recursive: true });
  const lines = [];
  for (const c of calls) {
    lines.push(JSON.stringify({ type: "assistant", sessionId: c.session ?? "sess-a", timestamp: iso(c.ms), message: { content: [{ type: "tool_use", name: "Skill", id: c.id, input: { skill: c.skill ?? "fixture-skill" } }] } }));
    const content = c.outcome === "rejected" ? "<tool_use_error>Unknown skill: x</tool_use_error>" : c.outcome === "error" ? "Skill load failed" : "Launching skill: x";
    lines.push(JSON.stringify({ type: "user", sessionId: c.session ?? "sess-a", timestamp: iso(c.ms + 10), message: { content: [{ type: "tool_result", tool_use_id: c.id, is_error: c.outcome !== "ok" ? true : undefined, content }] } }));
  }
  const p = path.join(dir, `${name}.jsonl`);
  fs.writeFileSync(p, lines.join("\n") + "\n");
  if (mtime) fs.utimesSync(p, mtime / 1000, mtime / 1000);
  return p;
}

// Run the reader at `reader` the way the shelf verb does.
function runReader(home, reader = READER) {
  const code = `const { report } = await import(${JSON.stringify("file://" + reader)});
    const r = await report({ logDir: process.env.HOME + "/.local/state/skill-usage", transcriptRoot: process.env.HOME + "/.claude/projects" });
    console.log(r.text); process.exit(r.unknown ? 1 : 0);`;
  const r = spawnSync(process.execPath, ["--input-type=module", "-e", code], { env: { HOME: home, PATH: process.env.PATH }, encoding: "utf8", timeout: 30000 });
  return { status: r.status, out: r.stdout + r.stderr };
}

function runShelf(home) {
  const r = spawnSync(process.execPath, [SHELF, "usage"], { env: { HOME: home, PATH: process.env.PATH }, encoding: "utf8", timeout: 30000 });
  return { status: r.status, out: r.stdout + r.stderr };
}

const NOW = Date.now();

function assertUnknownNotZero(r, why) {
  assert.equal(r.status, 1, `${why}: exit 1\n${r.out}`);
  assert.match(r.out, /UNKNOWN/, why);
  assert.doesNotMatch(r.out, /^(invoked|failed): 0$/m, `${why}: never prints 0`);
}

function caseMissingLog(reader) {
  assertUnknownNotZero(runReader(mkHome(), reader), "missing log");
}

function caseStaleSession(reader) {
  const home = mkHome();
  writeLog(home, [rec("installed", NOW - 100 * H, { session_id: "installed-x", hook: "abc" }), rec("session", NOW - 30 * H)]);
  const r = runReader(home, reader);
  assertUnknownNotZero(r, "no session in 26 h");
  assert.match(r.out, /no session event in the last 26 h/);
}

function caseTranscriptsAhead(reader) {
  const home = mkHome();
  writeLog(home, [rec("installed", NOW - 10 * H, { session_id: "installed-x", hook: "abc" }), rec("session", NOW - 2 * H), rec("invoked", NOW - 2 * H, { tool_use_id: "t1", skill: "fixture-skill" })]);
  writeTranscript(home, "s", [{ id: "t1", ms: NOW - 2 * H, outcome: "ok" }, { id: "t2", ms: NOW - 1 * H, outcome: "ok" }]);
  const r = runReader(home, reader);
  assertUnknownNotZero(r, "transcripts ahead of log");
  assert.match(r.out, /newer than the newest telemetry event/);
}

function caseMissingIds(reader) {
  const home = mkHome();
  const t0 = NOW - 10 * H;
  writeLog(home, [
    rec("installed", t0, { session_id: "installed-x", hook: "abc" }),
    rec("session", NOW - 5 * H),
    rec("invoked", NOW - 4 * H, { tool_use_id: "a1", skill: "fixture-skill" }),
    rec("invoked", NOW - 3 * H, { tool_use_id: "a2", skill: "fixture-skill" }),
    rec("session", NOW - 1 * H),
  ]);
  writeTranscript(home, "s", [
    { id: "pre", ms: t0 - 1 * H, outcome: "ok" }, // before install: not counted as missing
    { id: "a1", ms: NOW - 4 * H, outcome: "ok" },
    { id: "a2", ms: NOW - 3 * H, outcome: "ok" },
    { id: "e1", ms: NOW - 2 * H, outcome: "error" }, // execution-time error, no failed event
    { id: "r1", ms: NOW - 2 * H, outcome: "rejected" }, // rejected before run
  ]);
  const r = runReader(home, reader);
  assertUnknownNotZero(r, "missing ids");
  assert.match(r.out, /missing 1 of 3 transcript Skill calls/);
  assert.match(r.out, /^rejected before run: 1$/m);
  assert.match(r.out, /^failed: UNKNOWN$/m);
}

function caseClean(reader) {
  const home = mkHome();
  const t0 = NOW - 10 * H;
  writeLog(home, [
    rec("installed", t0, { session_id: "installed-x", hook: "abc123def456" }),
    rec("install_probe", t0, { session_id: "probe-sess", hook: "abc123def456" }),
    rec("invoked", t0 + H, { session_id: "probe-sess", tool_use_id: "p1", skill: "fixture-skill" }),
    rec("session", NOW - 3 * H),
    rec("invoked", NOW - 2 * H, { tool_use_id: "a1", skill: "fixture-skill" }),
    rec("invoked", NOW - 2 * H, { tool_use_id: "a1", skill: "fixture-skill" }), // duplicate line
    rec("invoked", NOW - 2 * H, { session_id: "sess-b", tool_use_id: "a1", skill: "fixture-skill" }), // same id, other session
    rec("failed", NOW - 1 * H, { tool_use_id: "f1", skill: "other-skill", reason: "error" }),
  ]);
  writeTranscript(home, "s", [
    { id: "a1", ms: NOW - 2 * H, outcome: "ok" },
    { id: "f1", ms: NOW - 1 * H, outcome: "error" },
    { id: "p1", ms: t0 + H, outcome: "ok", session: "probe-sess" },
  ]);
  writeTranscript(home, "s2", [{ id: "a1", ms: NOW - 2 * H, outcome: "ok", session: "sess-b" }]);
  const r = runReader(home, reader);
  assert.equal(r.status, 0, r.out);
  assert.match(r.out, /^invoked: 2$/m, "distinct (session, id) pairs; probe session excluded");
  assert.match(r.out, /^ {2}fixture-skill 2$/m);
  assert.match(r.out, /^failed: 1$/m);
  assert.match(r.out, /^rejected before run: 0$/m);
  assert.match(r.out, /^hook sha: abc123def456$/m);
  assert.doesNotMatch(r.out, /UNKNOWN/);
}

test("missing log prints UNKNOWN, never 0 (via the shelf verb)", () => assertUnknownNotZero(runShelf(mkHome()), "shelf usage, no log"));
test("missing log prints UNKNOWN", () => caseMissingLog());
test("no session event in 26 h prints UNKNOWN", () => caseStaleSession());
test("transcript Skill calls newer than the log print UNKNOWN", () => caseTranscriptsAhead());
test("missing ids print missing N of M; rejected and pre-install calls are not missing", () => caseMissingIds());
test("clean log counts distinct (session_id, tool_use_id) and excludes probe sessions", () => caseClean());

test("months older than 12 are deleted; ENOENT on delete is not an error", () => {
  const home = mkHome();
  const dir = path.join(home, ".local/state/skill-usage");
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, "2000-01.jsonl"), "{}\n");
  runShelf(home);
  assert.ok(!fs.existsSync(path.join(dir, "2000-01.jsonl")));
});

test("completes in under 5 s on 10,000 transcript files", () => {
  const home = mkHome();
  writeLog(home, [rec("installed", NOW - 10 * H, { session_id: "installed-x", hook: "abc" }), rec("session", NOW - 1 * H)]);
  const filler = JSON.stringify({ type: "user", sessionId: "x", timestamp: iso(NOW), message: { content: [{ type: "text", text: "y".repeat(400) }] } }) + "\n";
  for (let p = 0; p < 100; p++) {
    const dir = path.join(home, ".claude/projects", `proj${p}`);
    fs.mkdirSync(dir, { recursive: true });
    for (let i = 0; i < 100; i++) fs.writeFileSync(path.join(dir, `t${i}.jsonl`), filler.repeat(20));
  }
  writeTranscript(home, "skill-calls", [{ id: "zz", ms: NOW - 2 * H, outcome: "ok" }], { proj: "proj0" });
  const t = Date.now();
  const r = runShelf(home);
  const took = Date.now() - t;
  assert.ok(took < 5000, `took ${took} ms`);
  assert.match(r.out, /missing 1 of 1/, "positive control: the one Skill call among 10,000 files was found");
});

test("RED: a reader that prints 0 when unproven fails every UNKNOWN case", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "usage-mutant-"));
  const src = fs.readFileSync(READER, "utf8");
  let m = src.replace('say("invoked: UNKNOWN");\n    say("failed: UNKNOWN");\n    return { text: lines.join("\\n"), unknown: true };', 'say("invoked: 0");\n    say("failed: 0");\n    return { text: lines.join("\\n"), unknown: false };');
  m = m.replace("const unk = (s) => {\n    unknown = true;\n    lines.push(`UNKNOWN: ${s}`);\n  };", "const unk = (s) => {};");
  assert.notEqual(m, src, "mutation applied");
  const p = path.join(dir, "skill_usage_reader.mjs");
  fs.writeFileSync(p, m);
  for (const c of [caseMissingLog, caseStaleSession, caseTranscriptsAhead, caseMissingIds]) assert.throws(() => c(p), c.name);
});

test("an unreadable log directory exits 2 with only an error code, never a count", () => {
  const home = mkHome();
  writeLog(home, [rec("session", NOW - H)]);
  const dir = path.join(home, ".local/state/skill-usage");
  fs.chmodSync(dir, 0);
  try {
    if (fs.statSync(dir) && (() => { try { fs.readdirSync(dir); return true; } catch { return false; } })()) return; // root ignores modes
    const r = runShelf(home);
    assert.equal(r.status, 2, r.out);
    assert.match(r.out, /cannot read the telemetry log or transcripts \(EACCES\)/);
    assert.doesNotMatch(r.out, /invoked: \d/);
  } finally {
    fs.chmodSync(dir, 0o700);
  }
});

// ---- Discovery-round classes (26/11/2026). Each case starts from a proven-clean home
// (positive control: exit 0 with counts), adds exactly one defect, and expects UNKNOWN.

function cleanHome() {
  const home = mkHome();
  const t0 = NOW - 10 * H;
  writeLog(home, [
    rec("installed", t0, { session_id: "installed-x", hook: "abc" }),
    rec("session", NOW - 3 * H),
    rec("invoked", NOW - 2 * H, { tool_use_id: "a1", skill: "fixture-skill" }),
  ]);
  writeTranscript(home, "s", [{ id: "a1", ms: NOW - 2 * H, outcome: "ok" }]);
  return home;
}
const logDirOf = (home) => path.join(home, ".local/state/skill-usage");
const monthFile = (home) => path.join(logDirOf(home), `${iso(NOW - 2 * H).slice(0, 7)}.jsonl`);

test("positive control: the clean home proves its counts", () => {
  const r = runReader(cleanHome());
  assert.equal(r.status, 0, r.out);
  assert.match(r.out, /^invoked: 1$/m);
});

test("retention-path-escape: a symlinked log dir is refused and nothing outside it is deleted", () => {
  const home = cleanHome();
  const outside = fs.mkdtempSync(path.join(os.tmpdir(), "usage-outside-"));
  fs.writeFileSync(path.join(outside, "2000-01.jsonl"), "{}\n");
  fs.renameSync(logDirOf(home), path.join(home, "real-log"));
  fs.symlinkSync(outside, logDirOf(home));
  const r = runReader(home);
  assert.ok(fs.existsSync(path.join(outside, "2000-01.jsonl")), "file outside the log dir survives");
  assertUnknownNotZero(r, "symlinked log dir");
});

test("retention-path-escape: a symlinked old month is not followed or deleted through", () => {
  const home = cleanHome();
  const outside = fs.mkdtempSync(path.join(os.tmpdir(), "usage-outside-"));
  const target = path.join(outside, "keep.jsonl");
  fs.writeFileSync(target, "{}\n");
  fs.symlinkSync(target, path.join(logDirOf(home), "2000-02.jsonl"));
  runReader(home);
  assert.ok(fs.existsSync(target), "symlink target survives");
});

test("unproven-count: a malformed log line turns the counts into UNKNOWN", () => {
  const home = cleanHome();
  fs.appendFileSync(monthFile(home), "{not json\n");
  assertUnknownNotZero(runReader(home), "malformed line");
});

test("unproven-count: a record with an invalid timestamp turns the counts into UNKNOWN", () => {
  const home = cleanHome();
  fs.appendFileSync(monthFile(home), JSON.stringify({ ts: "not-a-date", event: "invoked", session_id: "sess-a", tool_use_id: "zz", skill: "fixture-skill" }) + "\n");
  assertUnknownNotZero(runReader(home), "invalid ts");
});

test("unproven-count: no transcript folder means the log cannot be cross-checked", () => {
  const home = cleanHome();
  fs.rmSync(path.join(home, ".claude"), { recursive: true, force: true });
  assertUnknownNotZero(runReader(home), "no transcripts");
});

test("unproven-count: an unreadable recent transcript turns the counts into UNKNOWN", () => {
  const home = cleanHome();
  const p = writeTranscript(home, "locked", [{ id: "hidden", ms: NOW - 2 * H, outcome: "ok" }]);
  fs.chmodSync(p, 0);
  try {
    try { fs.readFileSync(p); return; } catch {} // root ignores modes
    assertUnknownNotZero(runReader(home), "unreadable transcript");
  } finally {
    fs.chmodSync(p, 0o600);
  }
});

test("unproven-count: the write-failed sentinel turns the counts into UNKNOWN", () => {
  const home = cleanHome();
  fs.writeFileSync(path.join(logDirOf(home), ".write-failed"), "");
  assertUnknownNotZero(runReader(home), "sentinel");
});

test("unproven-count: a Skill call in a nested (subagent) transcript is cross-checked", () => {
  const home = cleanHome();
  writeTranscript(home, "agent-1", [{ id: "sub1", ms: NOW - 2 * H, outcome: "ok" }], { proj: "p1/sess-a/subagents" });
  const r = runReader(home);
  assertUnknownNotZero(r, "nested transcript");
  assert.match(r.out, /missing 1 of 2/);
});

test("unbounded-spread: a log of 300,000 records does not overflow the stack", () => {
  const home = cleanHome();
  const line = JSON.stringify(rec("session", NOW - 3 * H)) + "\n";
  fs.appendFileSync(monthFile(home), line.repeat(300000));
  const r = runReader(home);
  assert.equal(r.status, 0, r.out.slice(0, 400));
  assert.match(r.out, /^invoked: 1$/m);
});

test("unproven-count: an unparsed line in a recent transcript turns the counts into UNKNOWN", () => {
  // Review round 2: `{"name":"Skill",bad-json` was skipped and the counts were trusted.
  const home = cleanHome();
  const p = path.join(home, ".claude/projects/p1/s.jsonl");
  fs.appendFileSync(p, '{"name":"Skill",bad-json\n');
  assertUnknownNotZero(runReader(home), "unparsed transcript line");
});

// Pass rule ruled by Phill 26/11/2026: the reader's guarantee covers the transcript format
// Claude Code writes, plus a guard that turns a format change into UNKNOWN.
test("unproven-count: a transcript with spaced JSON (\"name\": \"Skill\") is still read", () => {
  // Review round 3: the byte pre-filter needed the exact compact bytes, so a dead hook plus
  // a spaced transcript printed invoked: 0.
  const home = mkHome();
  writeLog(home, [rec("installed", NOW - 10 * H, { session_id: "installed-x", hook: "abc" }), rec("session", NOW - 3 * H)]);
  const dir = path.join(home, ".claude/projects/p1");
  fs.mkdirSync(dir, { recursive: true });
  const call = { type: "assistant", sessionId: "sess-a", timestamp: iso(NOW - 2 * H), message: { content: [{ type: "tool_use", name: "Skill", id: "sp1", input: { skill: "fixture-skill" } }] } };
  const result = { type: "user", sessionId: "sess-a", timestamp: iso(NOW - 2 * H + 10), message: { content: [{ type: "tool_result", tool_use_id: "sp1", content: "Launching skill: x" }] } };
  fs.writeFileSync(path.join(dir, "spaced.jsonl"), [call, result].map((o) => JSON.stringify(o).replace(/":/g, '": ')).join("\n") + "\n");
  const r = runReader(home);
  assertUnknownNotZero(r, "spaced transcript");
  assert.match(r.out, /missing 1 of 1/);
});

test("unproven-count: invoked events with no Skill call visible in recent transcripts print UNKNOWN (format-change guard)", () => {
  const home = cleanHome();
  // Same call, but in a shape this reader does not know (a future format).
  const p = path.join(home, ".claude/projects/p1/s.jsonl");
  fs.writeFileSync(p, fs.readFileSync(p, "utf8").replaceAll('"tool_use"', '"tool_call"'));
  const r = runReader(home);
  assertUnknownNotZero(r, "format change");
  assert.match(r.out, /transcript format may have changed/);
});
