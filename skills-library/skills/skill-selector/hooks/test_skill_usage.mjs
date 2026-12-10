// A1: Skill-usage telemetry hook unit tests (UNI-3579 PR-A).
// Run: node --test skills/skill-selector/hooks/test_skill_usage.mjs
//
// Every test runs the real hook as a child process with a fixture HOME, fed a payload
// built from the committed fixture SHAPE (fixtures/*.json) with synthetic values.
// The "seen red" cases run the same assertions against mutant copies of the hook made
// in a temp dir, so a guard that cannot fail would show up here as a failing test.
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { HOOK, fixtureHome, fromFixture, runHook, mutant } from "./usage_test_helpers.mjs";

const SUCCESS = () => fromFixture("post_tool_use_skill.json", { tool_input: { skill: "fixture-skill" } });
const FAILURE = () => fromFixture("post_tool_use_failure.json", { tool_name: "Skill", tool_input: { skill: "fixture-skill" }, is_interrupt: false });
const ALLOWED_EVENTS = new Set(["session", "invoked", "failed", "install_probe", "installed"]);

function checkSuccess(hook) {
  const r = runHook(fixtureHome(), SUCCESS(), hook);
  assert.equal(r.status, 0);
  assert.equal(r.records.length, 1);
  assert.equal(r.records[0].event, "invoked");
  assert.equal(r.records[0].tool_use_id, "toolu_fixture_1");
  assert.equal(r.records[0].skill, "fixture-skill");
}

function checkFailure(hook) {
  const r = runHook(fixtureHome(), FAILURE(), hook);
  assert.equal(r.status, 0);
  assert.equal(r.records.length, 1, "exactly one line for a failed Skill call");
  assert.equal(r.records[0].event, "failed");
  assert.ok(["interrupted", "error"].includes(r.records[0].reason));
  assert.equal(r.records[0].tool_use_id, "toolu_fixture_1");
}

function checkEventSet(hook) {
  const h = fixtureHome();
  const inputs = [SUCCESS(), FAILURE(), { hook_event_name: "SessionStart", session_id: "s1", cwd: "/x/proj" }, "not json", "", { hook_event_name: "UserPromptSubmit", prompt: "hi" }];
  const seen = new Set();
  for (const i of inputs) for (const rec of runHook(h, i, hook).records) seen.add(rec.event);
  for (const e of seen) assert.ok(ALLOWED_EVENTS.has(e), `unexpected event ${e}`);
}

test("captured success shape gives exactly one invoked line with its tool_use_id", () => checkSuccess(HOOK));
test("captured failure shape gives exactly one failed line with a reason enum", () => checkFailure(HOOK));

test("interrupt maps to reason interrupted", () => {
  const r = runHook(fixtureHome(), { ...FAILURE(), is_interrupt: true });
  assert.equal(r.records[0].reason, "interrupted");
});

test("uninstalled skill name is logged as unrecognised with its length", () => {
  const r = runHook(fixtureHome(), fromFixture("post_tool_use_skill.json", { tool_input: { skill: "not-installed-here" } }));
  assert.equal(r.records[0].skill, "unrecognised");
  assert.equal(r.records[0].length, "not-installed-here".length);
});

test("enabled plugin skill is logged as itself; a disabled one is not", () => {
  const h = fixtureHome();
  assert.equal(runHook(h, fromFixture("post_tool_use_skill.json", { tool_input: { skill: "fixplug:plugskill" } })).records[0].skill, "fixplug:plugskill");
  fs.writeFileSync(path.join(h, ".claude/settings.json"), JSON.stringify({ enabledPlugins: { "fixplug@mkt": false } }));
  const r = runHook(h, fromFixture("post_tool_use_skill.json", { tool_input: { skill: "fixplug:plugskill" } }));
  assert.equal(r.records.at(-1).skill, "unrecognised");
});

test("SessionStart gives a session event carrying the hook sha", () => {
  const r = runHook(fixtureHome(), { hook_event_name: "SessionStart", session_id: "s1", cwd: "/x/proj" });
  assert.equal(r.records[0].event, "session");
  assert.match(r.records[0].hook, /^[0-9a-f]{12}$/);
});

test("emits only session, invoked, failed, install_probe and installed", () => checkEventSet(HOOK));

test("exits 0 and writes nothing to stdout on empty stdin, invalid JSON and an unwritable directory", () => {
  for (const i of ["", "{not json"]) {
    const r = runHook(fixtureHome(), i);
    assert.equal(r.status, 0);
    assert.equal(r.stdout, "");
  }
  const h = fixtureHome();
  fs.mkdirSync(path.join(h, ".local/state"), { recursive: true });
  fs.writeFileSync(path.join(h, ".local/state/skill-usage"), "a file, not a dir");
  const r = runHook(h, SUCCESS());
  assert.equal(r.status, 0);
  assert.equal(r.stdout, "");
  assert.match(r.stderr, /^skill-usage: write_failed\n$/);
});

test("log directory is 0700 and the month file 0600", () => {
  const h = fixtureHome();
  runHook(h, SUCCESS());
  const dir = path.join(h, ".local/state/skill-usage");
  assert.equal(fs.statSync(dir).mode & 0o777, 0o700);
  for (const f of fs.readdirSync(dir).filter((x) => x.endsWith(".jsonl"))) assert.equal(fs.statSync(path.join(dir, f)).mode & 0o777, 0o600);
});

test("RED: failure branch deleted -> failure check fails", () => {
  const m = mutant((s) => s.replace(/if \(ev === "PostToolUseFailure"\)[^\n]*\n/, ""));
  assert.throws(() => checkFailure(m));
});

test("RED: a build that emits slash or routed fails the event-set check", () => {
  for (const ev of ["slash", "routed"]) {
    const m = mutant((s) => s.replace('return { ...rec, event: "invoked" }', `return { ...rec, event: "${ev}" }`));
    assert.throws(() => checkEventSet(m));
  }
});

test("stdin that never closes trips the 1.5 s deadline: one failed/timeout line, exit 0", async () => {
  const { spawn } = await import("node:child_process");
  const home = fixtureHome();
  const t = Date.now();
  const code = await new Promise((resolve) => {
    const p = spawn(process.execPath, [HOOK], { env: { HOME: home, PATH: process.env.PATH }, stdio: ["pipe", "ignore", "ignore"] });
    p.stdin.write('{"hook_event_name":"PostToolUse"');
    p.on("exit", resolve);
  });
  assert.equal(code, 0);
  assert.ok(Date.now() - t < 4000, "exits soon after the deadline");
  const dir = path.join(home, ".local/state/skill-usage");
  const recs = fs.readdirSync(dir).filter((f) => f.endsWith(".jsonl")).flatMap((f) => fs.readFileSync(path.join(dir, f), "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l)));
  assert.equal(recs.length, 1);
  assert.equal(recs[0].event, "failed");
  assert.equal(recs[0].reason, "timeout");
  assert.ok(!("skill" in recs[0]), "a hook error carries no skill");
});
