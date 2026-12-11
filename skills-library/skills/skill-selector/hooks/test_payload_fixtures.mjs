// A5: the committed hook-payload fixtures carry shape only, never a captured value.
// Run: node --test skills/skill-selector/hooks/test_payload_fixtures.mjs
//
// The fixtures were made by scrub_payload.py from real captures (26/11/2026):
//   post_tool_use_skill.json   - PostToolUse on Skill (canary fixture skill)
//   post_tool_use_failure.json - PostToolUseFailure, tool_name kept as captured (Bash);
//                                no execution-time Skill failure could be produced, so
//                                test_skill_usage.mjs derives the Skill case from it.
// The raw captures are NOT committed. To re-run the red control against one, point
// SKILL_USAGE_RAW_CAPTURE at it: that file must FAIL checkFixture.
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FIX = path.join(HERE, "fixtures");
const SCRUB = path.join(HERE, "scrub_payload.py");
const PLACEHOLDERS = new Set(["<str>", "<int>", "<float>", "<bool>", "<null>"]);
const ALLOWED_KEYS = new Set(JSON.parse(fs.readFileSync(path.join(FIX, "allowed_keys.json"), "utf8")).keys);
const KEY_PLACEHOLDER = /^<key[0-9]+>$/;
const LITERAL = { hook_event_name: new Set(["PostToolUse", "PostToolUseFailure"]), tool_name: null };

// Every leaf is a typed placeholder; every key is on the shared allow-list or is a
// <keyN> placeholder; only top-level hook_event_name (known values) and tool_name (a tool
// name, not a path or id) stay literal.
const checkKey = (k, where) =>
  assert.ok(ALLOWED_KEYS.has(k) || KEY_PLACEHOLDER.test(k), `${where}: a key is not on the allow-list`);

export function checkFixture(obj) {
  assert.ok(obj && typeof obj === "object" && !Array.isArray(obj), "fixture is a JSON object");
  const walk = (v, where) => {
    if (v && typeof v === "object") {
      for (const [k, x] of Object.entries(v)) {
        checkKey(k, where);
        walk(x, `${where}.${k}`);
      }
      return;
    }
    assert.ok(PLACEHOLDERS.has(v), `${where} holds a captured value, not a placeholder`);
  };
  for (const [k, v] of Object.entries(obj)) {
    checkKey(k, "top");
    if (k in LITERAL) {
      assert.equal(typeof v, "string", `${k} is a string`);
      if (LITERAL[k]) assert.ok(LITERAL[k].has(v), `${k} is a known event name`);
      else assert.match(v, /^[A-Za-z][A-Za-z0-9_]{0,63}$/, `${k} looks like a tool name`);
      continue;
    }
    walk(v, k);
  }
}

const fixtures = fs.readdirSync(FIX).filter((f) => f.endsWith(".json") && f !== "allowed_keys.json");

test("both captured shapes are committed", () => {
  assert.deepEqual(fixtures.sort(), ["post_tool_use_failure.json", "post_tool_use_skill.json"]);
});

for (const f of fixtures) {
  test(`${f} holds placeholders only`, () => {
    const bytes = fs.readFileSync(path.join(FIX, f), "utf8");
    checkFixture(JSON.parse(bytes));
    assert.ok(!bytes.includes(os.homedir()), "home path absent");
    assert.ok(!/CANARY/i.test(bytes), "canary text absent");
    assert.ok(!/toolu_[A-Za-z0-9]/.test(bytes), "tool_use ids absent");
    assert.ok(!/[0-9a-f]{8}-[0-9a-f]{4}-/.test(bytes), "uuid-shaped ids absent");
  });
}

test("the shapes keep the keys the hook reads", () => {
  const s = JSON.parse(fs.readFileSync(path.join(FIX, "post_tool_use_skill.json"), "utf8"));
  assert.equal(s.hook_event_name, "PostToolUse");
  assert.equal(s.tool_name, "Skill");
  for (const k of ["session_id", "tool_use_id", "cwd", "tool_input", "tool_response"]) assert.ok(k in s, k);
  assert.ok("skill" in s.tool_input);
  const f = JSON.parse(fs.readFileSync(path.join(FIX, "post_tool_use_failure.json"), "utf8"));
  assert.equal(f.hook_event_name, "PostToolUseFailure");
  for (const k of ["session_id", "tool_use_id", "cwd", "error", "is_interrupt"]) assert.ok(k in f, k);
});

test("scrubber removes every capture-time value from a raw-shaped payload", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "scrub-"));
  const raw = {
    session_id: "sess-CANARY-0001",
    transcript_path: path.join(os.homedir(), ".claude/projects/x/CANARY.jsonl"),
    cwd: path.join(os.homedir(), "CANARY_proj"),
    hook_event_name: "PostToolUse",
    tool_name: "Skill",
    tool_input: { skill: "CANARYBODY_skill" },
    tool_response: { success: true, commandName: "CANARYBODY_skill" },
    tool_use_id: "toolu_CANARY123",
    duration_ms: 7,
    extra: { [path.join(os.homedir(), "CANARY_keypath")]: 1, CANARYKEY_token: "x" },
  };
  fs.writeFileSync(path.join(dir, "raw.json"), JSON.stringify(raw));
  const r = spawnSync("python3", [SCRUB, path.join(dir, "raw.json")], { encoding: "utf8" });
  assert.equal(r.status, 0, r.stderr);
  assert.ok(!/CANARY/.test(r.stdout));
  assert.ok(!r.stdout.includes(os.homedir()));
  checkFixture(JSON.parse(r.stdout));
});

test("RED: a value-only scrubber leaks a captured key, and the fixture check catches it", () => {
  // The scrubber before the key allow-list kept every key name verbatim.
  const valueOnly = (v) =>
    v && typeof v === "object" ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, valueOnly(x)])) : "<str>";
  const raw = { hook_event_name: "PostToolUse", tool_name: "Skill", tool_input: { [path.join(os.homedir(), "CANARY")]: "v" } };
  const leaked = valueOnly(raw);
  leaked.hook_event_name = "PostToolUse";
  leaked.tool_name = "Skill";
  assert.ok(JSON.stringify(leaked).includes("CANARY"), "the old scrubber keeps the key");
  assert.throws(() => checkFixture(leaked), /allow-list/);
});

test("RED: the fixture check fails on a raw capture", () => {
  const raw = {
    session_id: "sess-1",
    cwd: path.join(os.homedir(), "proj"),
    hook_event_name: "PostToolUse",
    tool_name: "Skill",
    tool_input: { skill: "canary-fixture" },
  };
  assert.throws(() => checkFixture(raw));
  const p = process.env.SKILL_USAGE_RAW_CAPTURE;
  if (p) assert.throws(() => checkFixture(JSON.parse(fs.readFileSync(p, "utf8"))));
});
