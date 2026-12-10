// A2: canary matrix. Distinct canaries planted in every stdin field the hook must not
// copy; none may reach the log bytes, stdout or stderr. The cwd basename is the one
// positive control: it must appear, and only inside `project`.
// Run: node --test skills/skill-selector/hooks/test_skill_usage_canary.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { fixtureHome, fromFixture, runHook, mutant } from "./usage_test_helpers.mjs";

const C = {
  args: "CANARY_args_q1",
  skill: "canary-skill-q2",
  response: "CANARY_resp_q3",
  error: "CANARY_err_q4",
  stdin: "CANARY_stdin_q5",
  cwdParent: "CANARY_cwd_x",
};

function inputs() {
  const cwd = `/tmp/fixture/${C.cwdParent}/proj`;
  return [
    fromFixture("post_tool_use_skill.json", { cwd, tool_input: { skill: "fixture-skill", args: C.args }, tool_response: { success: true, commandName: C.response } }),
    fromFixture("post_tool_use_skill.json", { cwd, tool_input: { skill: C.skill } }),
    fromFixture("post_tool_use_failure.json", { cwd, tool_name: "Skill", tool_input: { skill: "fixture-skill", args: C.args }, error: C.error, is_interrupt: false }),
    `${C.stdin}{"hook_event_name":"PostToolUse"`,
    { hook_event_name: "SessionStart", session_id: "s1", cwd },
  ];
}

function check(hook) {
  const home = fixtureHome();
  let out = "";
  const records = [];
  for (const i of inputs()) {
    const r = runHook(home, i, hook);
    out += r.lines.join("\n") + "\n" + r.stdout + r.stderr;
    records.push(...r.records);
  }
  const all = records.map((x) => JSON.stringify(x)).join("\n") + out;
  for (const [k, v] of Object.entries(C)) assert.ok(!all.includes(v), `canary ${k} leaked`);
  const withProject = records.filter((x) => "project" in x);
  assert.ok(withProject.length > 0, "positive control: project recorded");
  for (const x of withProject) assert.equal(x.project, "proj");
  const unrec = records.find((x) => x.skill === "unrecognised" && x.length === C.skill.length);
  assert.ok(unrec, "uninstalled canary name logged as unrecognised with its length");
}

test("no canary reaches the log, stdout or stderr; proj is present in project", () => check(undefined));

test("a canary placed as the cwd basename appears only inside project", () => {
  const home = fixtureHome();
  const r = runHook(home, fromFixture("post_tool_use_skill.json", { cwd: "/tmp/fixture/CANARY_base_q6", tool_input: { skill: "fixture-skill" } }));
  const rec = r.records[0];
  assert.equal(rec.project, "CANARY_base_q6");
  const { project, ...rest } = rec;
  assert.ok(!JSON.stringify(rest).includes("CANARY_base_q6"));
  assert.ok(!(r.stdout + r.stderr).includes("CANARY_base_q6"));
});

test("RED: a build that writes the error message", () => {
  const m = mutant((s) => s.replace('reason: payload.is_interrupt === true ? "interrupted" : "error"', "reason: String(payload.error)"));
  assert.throws(() => check(m));
});

test("RED: a build that writes the raw skill name", () => {
  const m = mutant((s) => s.replace('return { skill: "unrecognised", length: [...raw].length };', "return { skill: raw };"));
  assert.throws(() => check(m));
});

test("RED: a build that writes the full cwd", () => {
  const m = mutant((s) => s.replace("if (/^[A-Za-z0-9._ -]{1,100}$/.test(b)) out.project = b;", "out.project = payload.cwd;"));
  assert.throws(() => check(m));
});
