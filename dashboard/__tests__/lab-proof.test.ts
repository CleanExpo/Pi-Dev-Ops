/**
 * Nexus Simulation Lab — guards for each defect class the independent review found
 * (Codex, 12/12/2026). One owner decides green (tone.ts proof functions) and one decides
 * the VERIFIED tag (runTag, cellTag, countsTag); these tests fail if a view picks either itself.
 */
import { readdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";

import { barPos } from "@/lib/lab/format";
import { checkPack, fileOutcome, PACK_SCHEMA, type LabPack } from "@/lib/lab/pack";
import { buildItems, stepGlyph, stepsOf, stepTone, subline } from "@/lib/lab/steps";
import { cellMeaning, cellTag, countsTag, provenTotalTone, runTag, tone } from "@/lib/lab/tone";

const COMMIT = "a".repeat(40);

function pack(over: Partial<LabPack> = {}): LabPack {
  return {
    schema: PACK_SCHEMA,
    commit: COMMIT,
    states: { home: { title: "Home", options: { buy: { label: "Buy" } } } },
    cells: { "home/buy": { status: "proven", passes: 2 } },
    ...over,
  };
}

/* ---- Review round 1 (Codex discovery, 12/12/2026): one test per defect class ---- */

describe("class unlinked/unmapped proof colour: green has one owner", () => {
  it("no pack word on its own is green", () => {
    for (const w of ["pass", "proven", "PASS", "goal", "ok", "MET"]) expect(tone(w), w).not.toBe("ok");
  });
  it("a pass on the target commit for a cell not on the map is not green", () => {
    const p = pack({ cells: {}, runs: [{ kind: "walkthrough", commit: COMMIT, steps: [{ cell: "ghost", result: "pass" }] }] });
    const [st] = stepsOf(p, buildItems(p)[0], "pessimistic");
    expect(stepTone(p, st)).not.toBe("ok");
  });
  it("the proven total is green only when the linked proven cells account for it", () => {
    expect(provenTotalTone(pack({ cells: {}, counts: { proven: 1 } }))).toBe("none");
    expect(provenTotalTone(pack({ counts: { proven: 1 } }))).toBe("ok");
  });
  it("components never hand a colour 'ok' themselves", () => {
    const dir = resolve(__dirname, "../components/lab");
    for (const f of readdirSync(dir).filter((n) => n.endsWith(".tsx"))) {
      const src = readFileSync(join(dir, f), "utf8").replace(/=== "ok"/g, "");
      expect(src.includes('"ok"'), `${f} chooses green itself`).toBe(false);
    }
  });
});

describe("class proof text: words follow the same linkage", () => {
  it("an unlinked proven step does not read 'Proven'", () => {
    const p = pack({ cells: { "home/buy": { status: "proven" } }, sim: { exemplars: [{ id: 1, scenarios: {
      ideal: { steps: [{ state: "home", option: "buy", ok: true, status: "proven" }] },
      pessimistic: { steps: [{ state: "home", option: "buy", ok: true, status: "proven" }] },
    } }] } });
    const it0 = buildItems(p)[0];
    expect(subline(stepsOf(p, it0, "pessimistic")[0], it0, p).startsWith("Proven")).toBe(false);
    expect(cellMeaning(p, p.cells["home/buy"])).toContain("no pass");
  });
});

describe("class malformed pack accepted: every field the views read is type-checked", () => {
  it.each([
    ["label not text", { label: { bad: true } }],
    ["title not text", { title: 7 }],
    ["state title not text", { states: { home: { title: ["x"] } } }],
    ["cell refs not a list of text", { cells: { a: { refs: "x" } } }],
    ["cell passes not a number", { cells: { a: { passes: "2" } } }],
    ["run step title not text", { runs: [{ steps: [{ title: { x: 1 } }] }] }],
    ["traits not a list of text", { sim: { exemplars: [{ id: 1, traits: { x: 1 }, scenarios: {} }] } }],
    ["simulated step with no state", { sim: { exemplars: [{ id: 1, scenarios: { ideal: { steps: [{ option: "a" }] } } }] } }],
    ["queue row with no cell", { queues: { proof: [{ label: "x" }] } }],
    ["gate result not text", { bar: { gates: [{ result: 1 }] } }],
    ["band bound not a number", { sim: { band: { low: "0.1" } } }],
  ])("refuses a pack whose %s", (_n, over) => {
    expect(checkPack({ ...pack(), ...(over as object) }).ok).toBe(false);
  });
  it("reads null as not given, as the lab writes it, but still refuses a missing required field", () => {
    expect(checkPack({ ...pack(), drift: null, states: { home: { title: "Home", end: null } } }).ok).toBe(true);
    expect(checkPack({ ...pack(), queues: { proof: [{ cell: null }] } }).ok).toBe(false);
  });
});

describe("class absent as zero: a missing bound draws nothing", () => {
  it("positions only real numbers", () => {
    expect(barPos(undefined)).toBeNull();
    expect(barPos(0)).toBe("0.0%");
    expect(barPos(1.5)).toBe("100.0%");
  });
});

describe("class invalid file keeps old pack: a refused file clears the view", () => {
  it("a refused file leaves no pack open", () => {
    expect(fileOutcome(checkPack({ schema: "x" })).pack).toBeNull();
    expect(fileOutcome(checkPack(pack())).pack).not.toBeNull();
  });
});

/* ---- Review round 2 (Codex verdict, 12/12/2026): the VERIFIED tag has one owner ---- */

describe("class proof claim without linked evidence: VERIFIED comes only from the tag functions", () => {
  it("a run with no id, commit or measured step is only recorded", () => {
    const p = pack();
    expect(runTag(p, { steps: [{}] })).toBe("rec");
    expect(runTag(p, { id: "r1", commit: COMMIT, steps: [{ result: "odd" }] })).toBe("rec");
    expect(runTag(p, { id: "r1", commit: "other", steps: [{ result: "pass" }] })).toBe("rec");
    expect(runTag(p, { id: "r1", commit: COMMIT, steps: [{ result: "fail" }] })).toBe("ver");
  });
  it("cell counts and pack counts are verified only with linked proof", () => {
    expect(cellTag(pack({ cells: { a: { status: "proven" } } }), { status: "proven" })).toBe("rec");
    expect(countsTag(pack({ cells: {}, counts: { proven: 1 } }))).toBe("rec");
  });
  it("components never choose the VERIFIED tag themselves", () => {
    const dir = resolve(__dirname, "../components/lab");
    for (const f of readdirSync(dir).filter((n) => n.endsWith(".tsx") && n !== "bits.tsx")) {
      const src = readFileSync(join(dir, f), "utf8");
      expect(/"ver"|\(verified\)/i.test(src), `${f} labels something verified itself`).toBe(false);
    }
  });
});

describe("class proof claim without linked evidence: the tick follows green", () => {
  const marks = { fail: "x" };
  it("no tick for a pass on another commit, a pass off the map, or an unlinked proven step", () => {
    const other = pack({ runs: [{ id: "r", commit: "b".repeat(40), steps: [{ cell: "home/buy", result: "pass" }] }] });
    const ghost = pack({ runs: [{ id: "r", commit: COMMIT, steps: [{ cell: "ghost", result: "pass" }] }] });
    for (const p of [other, ghost]) {
      const [st] = stepsOf(p, buildItems(p)[0], "pessimistic");
      expect(stepGlyph(p, st, marks, false)).not.toBe("✓");
    }
  });
  it("a linked pass on the pack's commit gets the tick", () => {
    const p = pack({ runs: [{ id: "r", commit: COMMIT, steps: [{ cell: "home/buy", result: "pass" }] }] });
    const [st] = stepsOf(p, buildItems(p)[0], "pessimistic");
    expect(stepGlyph(p, st, marks, false)).toBe("✓");
  });
  it("a stale pack shows no tick, even on a linked pass (round 3)", () => {
    const p = pack({ runs: [{ id: "r", commit: COMMIT, steps: [{ cell: "home/buy", result: "pass" }] }] });
    const [st] = stepsOf(p, buildItems(p)[0], "pessimistic");
    expect(stepGlyph(p, st, marks, true)).not.toBe("✓");
  });
});
