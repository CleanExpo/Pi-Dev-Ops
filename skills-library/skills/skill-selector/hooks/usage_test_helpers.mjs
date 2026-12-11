// Shared helpers for the skill-usage hook tests (not a test file).
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const HOOK = path.join(HERE, "skill_usage.mjs");
const FIX = path.join(HERE, "fixtures");

export function fixtureHome() {
  const h = fs.mkdtempSync(path.join(os.tmpdir(), "skill-usage-home-"));
  const mk = (rel, body) => {
    fs.mkdirSync(path.dirname(path.join(h, rel)), { recursive: true });
    fs.writeFileSync(path.join(h, rel), body);
  };
  mk(".claude/skills/fixture-skill/SKILL.md", "---\nname: fixture-skill\n---\n");
  const pdir = path.join(h, ".claude/plugins/cache/mkt/fixplug/1.0.0");
  mk(".claude/plugins/cache/mkt/fixplug/1.0.0/skills/plugskill/SKILL.md", "---\nname: plugskill\n---\n");
  mk(".claude/settings.json", JSON.stringify({ enabledPlugins: { "fixplug@mkt": true } }));
  mk(".claude/plugins/installed_plugins.json", JSON.stringify({ version: 2, plugins: { "fixplug@mkt": [{ scope: "user", installPath: pdir }] } }));
  return h;
}

// Fill a scrubbed fixture's typed placeholders with synthetic values.
export function fromFixture(name, overrides = {}) {
  const shape = JSON.parse(fs.readFileSync(path.join(FIX, name), "utf8"));
  const fill = (v, k) => {
    if (v && typeof v === "object" && !Array.isArray(v)) return Object.fromEntries(Object.entries(v).map(([kk, vv]) => [kk, fill(vv, kk)]));
    if (v === "<str>") return { session_id: "sess-fixture-1", tool_use_id: "toolu_fixture_1", cwd: "/tmp/fixture/proj" }[k] ?? `fixture-${k}`;
    if (v === "<int>") return 1;
    if (v === "<bool>") return false;
    if (v === "<null>") return null;
    return v;
  };
  const p = fill(shape);
  return deepMerge(p, overrides);
}

function deepMerge(a, b) {
  const out = { ...a };
  for (const [k, v] of Object.entries(b)) out[k] = v && typeof v === "object" && !Array.isArray(v) && a[k] && typeof a[k] === "object" ? deepMerge(a[k], v) : v;
  return out;
}

export function runHook(home, input, hook = HOOK) {
  const r = spawnSync(process.execPath, [hook], {
    input: typeof input === "string" ? input : JSON.stringify(input),
    env: { HOME: home, PATH: process.env.PATH },
    encoding: "utf8",
    timeout: 5000,
  });
  const dir = path.join(home, ".local/state/skill-usage");
  const lines = fs.existsSync(dir) && fs.statSync(dir).isDirectory()
    ? fs.readdirSync(dir).filter((f) => f.endsWith(".jsonl")).flatMap((f) => fs.readFileSync(path.join(dir, f), "utf8").split("\n").filter(Boolean))
    : [];
  return { status: r.status, stdout: r.stdout, stderr: r.stderr, lines, records: lines.map((l) => JSON.parse(l)) };
}

export function mutant(edit) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "skill-usage-mutant-"));
  const src = fs.readFileSync(HOOK, "utf8");
  const out = edit(src);
  assert.notEqual(out, src, "mutation did not change the hook; the red control would be vacuous");
  const p = path.join(dir, "skill_usage.mjs");
  fs.writeFileSync(p, out);
  return p;
}

