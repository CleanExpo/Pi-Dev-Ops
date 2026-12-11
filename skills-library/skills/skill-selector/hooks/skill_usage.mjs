#!/usr/bin/env node
// Skill-tool usage telemetry hook (UNI-3579 Phase 1, PR-A).
//
// Registered for PostToolUse and PostToolUseFailure on `Skill`, and for SessionStart.
// Reads the hook payload on stdin and appends ONE allow-listed JSON line to
// ~/.local/state/skill-usage/YYYY-MM.jsonl. It never writes stdout, never blocks the
// session, and always exits 0.
//
// Allow-list (spec §19a Invariants): only the session id, the tool_use_id, the cwd
// basename and an installed skill name matching NAME_RE leave stdin. Any other skill
// name is written as `unrecognised` with its length. Error text, arguments, tool
// responses and full paths are never read into the output.
//
// What it cannot see (captured 26/11/2026): Skill calls rejected at validation
// (unknown name, disable-model-invocation) fire no hook at all, and skills typed as
// slash commands do not go through the Skill tool. `usage` reports the first group as
// "rejected before run"; the second is a stated limit.

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";
import { fileURLToPath } from "node:url";

export const NAME_RE = /^[a-z0-9][a-z0-9:_-]{0,79}$/;
export const EVENTS = Object.freeze(["session", "invoked", "failed", "install_probe", "installed"]);
export const REASONS = Object.freeze(["bad_stdin", "write_failed", "timeout", "unknown", "interrupted", "error"]);
const DEADLINE_MS = 1500;
const MAX_STDIN = 1 << 20;

const home = () => process.env.HOME || os.homedir();
export const stateDir = () => path.join(home(), ".local/state/skill-usage");

const idOk = (v) => typeof v === "string" && /^[A-Za-z0-9_-]{1,128}$/.test(v);

function hookSha() {
  try {
    return crypto.createHash("sha256").update(fs.readFileSync(fileURLToPath(import.meta.url))).digest("hex").slice(0, 12);
  } catch {
    return "unknown";
  }
}

// One existence check per name; never enumerates the skill set.
export function installed(name) {
  try {
    const h = home();
    if (!name.includes(":")) return fs.existsSync(path.join(h, ".claude/skills", name, "SKILL.md"));
    const [plugin, skill] = name.split(":");
    if (!plugin || !skill || name.split(":").length !== 2) return false;
    const settings = JSON.parse(fs.readFileSync(path.join(h, ".claude/settings.json"), "utf8"));
    const enabled = Object.entries(settings.enabledPlugins || {}).find(([k, v]) => v === true && k.split("@")[0] === plugin);
    if (!enabled) return false;
    const rec = JSON.parse(fs.readFileSync(path.join(h, ".claude/plugins/installed_plugins.json"), "utf8"));
    const entries = (rec.plugins || {})[enabled[0]] || [];
    return entries.some((e) => typeof e.installPath === "string" && fs.existsSync(path.join(e.installPath, "skills", skill, "SKILL.md")));
  } catch {
    return false;
  }
}

export function skillField(raw) {
  if (typeof raw !== "string") return { skill: "unrecognised", length: 0 };
  const name = raw.startsWith("/") ? raw.slice(1) : raw;
  if (NAME_RE.test(name) && installed(name)) return { skill: name };
  return { skill: "unrecognised", length: [...raw].length };
}

function base(payload, now) {
  const out = { ts: now.toISOString(), machine: os.hostname().split(".")[0] };
  if (payload && idOk(payload.session_id)) out.session_id = payload.session_id;
  if (payload && typeof payload.cwd === "string") {
    const b = path.basename(payload.cwd);
    if (/^[A-Za-z0-9._ -]{1,100}$/.test(b)) out.project = b;
  }
  return out;
}

// Pure: payload -> one record, or null when the payload is not ours.
export function toRecord(payload, now = new Date()) {
  if (!payload || typeof payload !== "object") return { ...base(null, now), event: "failed", reason: "bad_stdin" };
  const ev = payload.hook_event_name;
  if (ev === "SessionStart") return { ...base(payload, now), event: "session", hook: hookSha() };
  // Written only by install_skill_usage.py: a dry probe before the settings entry, and
  // the record of the install itself. Both carry the hook's build identity.
  if (ev === "InstallProbe") return { ...base(payload, now), event: "install_probe", hook: hookSha() };
  if (ev === "Installed") return { ...base(payload, now), event: "installed", hook: hookSha() };
  if (payload.tool_name !== "Skill") return null;
  const rec = { ...base(payload, now) };
  if (idOk(payload.tool_use_id)) rec.tool_use_id = payload.tool_use_id;
  Object.assign(rec, skillField(payload.tool_input && payload.tool_input.skill));
  if (ev === "PostToolUse") return { ...rec, event: "invoked" };
  if (ev === "PostToolUseFailure") return { ...rec, event: "failed", reason: payload.is_interrupt === true ? "interrupted" : "error" };
  return null;
}

// One buffer, one writeSync, append-mode fd. A short write is an error, never completed.
export function appendRecord(rec, now = new Date()) {
  const dir = stateDir();
  const month = rec.ts.slice(0, 7);
  const line = Buffer.from(JSON.stringify(rec) + "\n", "utf8");
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  const fd = fs.openSync(path.join(dir, `${month}.jsonl`), fs.constants.O_WRONLY | fs.constants.O_APPEND | fs.constants.O_CREAT, 0o600);
  try {
    const n = fs.writeSync(fd, line);
    if (n !== line.length) throw new Error("short");
  } finally {
    fs.closeSync(fd);
  }
}

function sentinel(reason) {
  try {
    fs.mkdirSync(stateDir(), { recursive: true, mode: 0o700 });
    fs.writeFileSync(path.join(stateDir(), ".write-failed"), reason + "\n", { mode: 0o600 });
  } catch {}
  try {
    process.stderr.write(`skill-usage: ${reason}\n`);
  } catch {}
}

function record(rec) {
  try {
    appendRecord(rec);
  } catch {
    sentinel("write_failed");
  }
}

async function main() {
  const timer = setTimeout(() => {
    record({ ...base(null, new Date()), event: "failed", reason: "timeout" });
    process.exit(0);
  }, DEADLINE_MS);
  let raw = "";
  try {
    const chunks = [];
    let size = 0;
    for await (const c of process.stdin) {
      size += c.length;
      if (size > MAX_STDIN) break;
      chunks.push(c);
    }
    raw = Buffer.concat(chunks).toString("utf8");
  } catch {}
  let payload = null;
  try {
    payload = JSON.parse(raw);
  } catch {}
  try {
    const rec = toRecord(payload);
    if (rec) record(rec);
  } catch {
    record({ ...base(null, new Date()), event: "failed", reason: "unknown" });
  }
  clearTimeout(timer);
  process.exit(0);
}

if (process.argv[1] && fileURLToPath(import.meta.url) === fs.realpathSync(process.argv[1])) main();
