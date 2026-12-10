// A3: concurrent appends. 20 processes x 50 events must give exactly 1000 parseable
// lines with 1000 unique tool_use_ids. The red control is a build that writes each
// line in two writes (body, then newline), which lets lines from different processes
// interleave.
// Run: node --test skills/skill-selector/hooks/test_skill_usage_concurrency.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { spawn } from "node:child_process";
import { HOOK, fixtureHome, mutant } from "./usage_test_helpers.mjs";

const PROCS = 20;
const EACH = 50;

function worker(hook, home, w) {
  const code = `
    const { appendRecord } = await import(${JSON.stringify("file://" + hook)});
    const ts = new Date().toISOString();
    for (let i = 0; i < ${EACH}; i++) {
      appendRecord({ ts, event: "invoked", machine: "m", session_id: "s${w}", tool_use_id: "toolu_w${w}_" + i, skill: "fixture-skill", pad: "x".repeat(2000) });
    }`;
  return new Promise((resolve, reject) => {
    const p = spawn(process.execPath, ["--input-type=module", "-e", code], { env: { HOME: home, PATH: process.env.PATH }, stdio: ["ignore", "ignore", "pipe"] });
    let err = "";
    p.stderr.on("data", (d) => (err += d));
    p.on("exit", (c) => (c === 0 ? resolve() : reject(new Error(err))));
  });
}

async function run(hook) {
  const home = fixtureHome();
  await Promise.all(Array.from({ length: PROCS }, (_, w) => worker(hook, home, w)));
  const dir = path.join(home, ".local/state/skill-usage");
  const text = fs.readdirSync(dir).filter((f) => f.endsWith(".jsonl")).map((f) => fs.readFileSync(path.join(dir, f), "utf8")).join("");
  const lines = text.split("\n").filter(Boolean);
  const ids = new Set();
  for (const l of lines) ids.add(JSON.parse(l).tool_use_id);
  return { lines: lines.length, ids: ids.size };
}

async function check(hook) {
  const r = await run(hook);
  assert.equal(r.lines, PROCS * EACH);
  assert.equal(r.ids, PROCS * EACH);
}

test("20 processes x 50 events give 1000 parseable lines with 1000 unique ids", async () => check(HOOK));

test("RED: a two-write build loses or corrupts lines", async () => {
  const m = mutant((s) =>
    s.replace(
      "const n = fs.writeSync(fd, line);",
      "const body = line.subarray(0, line.length - 1); fs.writeSync(fd, body); Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 1); fs.writeSync(fd, Buffer.from(\"\\n\")); const n = line.length;",
    ),
  );
  await assert.rejects(() => check(m));
});
