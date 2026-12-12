/**
 * Nexus Simulation Lab — the rules that decide what may show as green, what counts as
 * absent, and which packs and kiosk addresses are refused. Each case names the law from
 * proving-ground console.md it holds.
 */
import { readdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";

import { barPos, frameSrc, num, packAge, pct } from "@/lib/lab/format";
import { checkPack, fileOutcome, LIMITS, PACK_SCHEMA, type LabPack } from "@/lib/lab/pack";
import { buildItems, stepsOf, stepTone, subline } from "@/lib/lab/steps";
import { cellMeaning, cellTone, gateTone, cellWord, parseScreen, parseView, provenTotalTone, shown, tone } from "@/lib/lab/tone";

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

describe("tone allow-list (nothing starts green)", () => {
  it("maps only listed words to colours, and never to green", () => {
    expect(gateTone("PASS")).toBe("ok");
    expect(tone("FAIL")).toBe("bad");
    expect(tone("gap")).toBe("warn");
    expect(tone("halt")).toBe("halt");
  });
  it("leaves unknown, new and non-string words neutral", () => {
    for (const w of ["PASSED", "ok", "green", "", undefined, null, 1, "constructor", "__proto__"]) {
      expect(tone(w), String(w)).toBe("none");
    }
  });
  it("greys every tone when the pack is stale", () => {
    for (const t of ["ok", "bad", "warn", "halt", "none"] as const) expect(shown(t, true)).toBe("none");
    expect(shown("ok", false)).toBe("ok");
  });
});

describe("cell proof linkage", () => {
  it("a proven cell with a counted pass on a named commit is green", () => {
    const p = pack();
    expect(cellTone(p, p.cells["home/buy"])).toBe("ok");
    expect(cellWord(p, p.cells["home/buy"])).toBe("proven");
  });
  it("proven with no passes is neutral and says so", () => {
    const p = pack({ cells: { "home/buy": { status: "proven" } } });
    expect(cellTone(p, p.cells["home/buy"])).toBe("none");
    expect(cellWord(p, p.cells["home/buy"])).toBe("proven (no pass linked)");
  });
  it("proven with zero passes is neutral: zero is not one", () => {
    const p = pack({ cells: { "home/buy": { status: "proven", passes: 0 } } });
    expect(cellTone(p, p.cells["home/buy"])).toBe("none");
  });
  it("proven in a pack with no commit is neutral", () => {
    const p = pack({ commit: undefined });
    expect(cellTone(p, p.cells["home/buy"])).toBe("none");
  });
  it("a cell missing from the map is not on the map", () => {
    const p = pack();
    expect(cellTone(p, undefined)).toBe("none");
    expect(cellWord(p, undefined)).toBe("not on the map");
  });
  it("a missing status word is 'not given', never blank", () => {
    const p = pack({ cells: { x: {} } });
    expect(cellWord(p, p.cells.x)).toBe("not given");
  });
});

describe("recorded runs: a pass counts only on the target commit", () => {
  const run = (commit: string | undefined, result = "pass") => ({
    kind: "walkthrough", commit, steps: [{ key: "s1", cell: "home/buy", result, title: "Buy" }],
  });
  it("pass on the target commit is green", () => {
    const p = pack({ runs: [run(COMMIT)] });
    const [st] = stepsOf(p, buildItems(p)[0], "pessimistic");
    expect(st.cls).toBe("pass");
    expect(stepTone(p, st)).toBe("ok");
  });
  it("pass on another commit is neutral 'elsewhere'", () => {
    const p = pack({ runs: [run("b".repeat(40))] });
    const [st] = stepsOf(p, buildItems(p)[0], "pessimistic");
    expect(st.cls).toBe("elsewhere");
    expect(stepTone(p, st)).toBe("none");
  });
  it("pass on an unnamed commit is neutral", () => {
    const p = pack({ runs: [run(undefined)] });
    expect(stepTone(p, stepsOf(p, buildItems(p)[0], "pessimistic")[0])).toBe("none");
  });
  it("an unknown result is 'unmeasured', not a pass", () => {
    const p = pack({ runs: [run(COMMIT, "passed")] });
    const [st] = stepsOf(p, buildItems(p)[0], "pessimistic");
    expect(st.cls).toBe("unmeasured");
    expect(stepTone(p, st)).toBe("none");
  });
});

describe("simulated customers", () => {
  const sim = (status: string, ok = true) => ({
    exemplars: [{ id: 1, persona: "p", scenarios: {
      ideal: { steps: [{ state: "home", option: "buy", ok: true, status }] },
      pessimistic: { steps: [{ state: "home", option: "buy", ok, status }] },
    } }],
  });
  it("an assumed step is never green", () => {
    const p = pack({ sim: sim("assumed") });
    const [st] = stepsOf(p, buildItems(p)[0], "pessimistic");
    expect(st.cls).toBe("assumed");
    expect(stepTone(p, st)).toBe("none");
  });
  it("a 'proven' simulated step borrows the cell's linkage", () => {
    const linked = pack({ sim: sim("proven") });
    expect(stepTone(linked, stepsOf(linked, buildItems(linked)[0], "pessimistic")[0])).toBe("ok");
    const unlinked = pack({ sim: sim("proven"), cells: { "home/buy": { status: "proven" } } });
    expect(stepTone(unlinked, stepsOf(unlinked, buildItems(unlinked)[0], "pessimistic")[0])).toBe("none");
  });
  it("a stop on a defect is a failure", () => {
    const p = pack({ sim: sim("defect", false) });
    const [st] = stepsOf(p, buildItems(p)[0], "pessimistic");
    expect(st.halted).toBe(true);
    expect(stepTone(p, st)).toBe("bad");
  });
});

describe("absent is not zero", () => {
  it("prints 'not given' for missing numbers and keeps a real zero", () => {
    expect(num(undefined)).toBe("not given");
    expect(num(Number.NaN)).toBe("not given");
    expect(num(0)).toBe("0");
    expect(pct(undefined)).toBe("not given");
    expect(pct(0)).toBe("0.0%");
  });
});

describe("pack age", () => {
  const now = Date.parse("2026-12-12T10:00:00Z");
  it("is fresh just under 30 minutes and stale just over", () => {
    expect(packAge(new Date(now - 29 * 60_000).toISOString(), now).stale).toBe(false);
    expect(packAge(new Date(now - 31 * 60_000).toISOString(), now).stale).toBe(true);
  });
  it("treats a missing or garbled stamp as unknown and stale", () => {
    expect(packAge(undefined, now)).toEqual({ text: "at an unknown time", stale: true });
    expect(packAge("yesterday", now).stale).toBe(true);
  });
  it("distrusts a stamp from the future beyond 5 seconds of skew", () => {
    expect(packAge(new Date(now + 4_000).toISOString(), now).stale).toBe(false);
    expect(packAge(new Date(now + 60_000).toISOString(), now).stale).toBe(true);
  });
});

describe("screenshots", () => {
  it("accepts a real data: image", () => {
    const png = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==";
    expect(frameSrc(png)).toBe(png);
  });
  it("refuses paths, remote addresses and scriptable sources", () => {
    for (const f of ["shots/1.png", "/Users/x/1.png", "https://example.invalid/a.png", "data:image/svg+xml;base64,PHN2Zz4=", "javascript:alert(1)", "", undefined]) {
      expect(frameSrc(f), String(f)).toBeNull();
    }
  });
});

describe("pack validation", () => {
  it("accepts a minimal well-formed pack (positive control)", () => {
    expect(checkPack(pack()).ok).toBe(true);
  });
  it.each([
    ["not an object", []],
    ["wrong schema", { ...pack(), schema: "proving-ground.pack/2" }],
    ["no states", { ...pack(), states: undefined }],
    ["option not an object", { ...pack(), states: { a: { options: { b: 1 } } } }],
    ["cell not an object", { ...pack(), cells: { a: "proven" } }],
    ["count not a number", { ...pack(), counts: { proven: "8" } }],
    ["run without steps", { ...pack(), runs: [{ kind: "walkthrough" }] }],
    ["exemplar without scenarios", { ...pack(), sim: { exemplars: [{ id: 1 }] } }],
    ["queue not a list", { ...pack(), queues: { proof: {} } }],
    ["gates not a list", { ...pack(), bar: { gates: "PASS" } }],
  ])("refuses a pack with %s", (_name, d) => {
    const r = checkPack(d);
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.problem.length).toBeGreaterThan(0);
  });
  it("refuses packs over the limits", () => {
    const cells = Object.fromEntries(Array.from({ length: LIMITS.cells + 1 }, (_, i) => [`c${i}`, {}]));
    expect(checkPack({ ...pack(), cells }).ok).toBe(false);
    const runs = Array.from({ length: LIMITS.runs + 1 }, () => ({ steps: [] }));
    expect(checkPack({ ...pack(), runs }).ok).toBe(false);
    const steps = Array.from({ length: LIMITS.steps + 1 }, () => ({}));
    expect(checkPack({ ...pack(), runs: [{ steps }] }).ok).toBe(false);
  });
});

describe("addresses", () => {
  it("defaults an unknown view to the Simulation Lab", () => {
    expect(parseView(null)).toBe("simulation-lab");
    expect(parseView("toString")).toBe("simulation-lab");
    expect(parseView("operations-centre")).toBe("operations-centre");
  });
  it("shows every tile when ?screen is missing", () => {
    expect(parseScreen(null)).toEqual({ kind: "all" });
  });
  it("maps 1..6 to one tile", () => {
    expect(parseScreen("1")).toEqual({ kind: "one", index: 0 });
    expect(parseScreen("6")).toEqual({ kind: "one", index: 5 });
  });
  it("reports garbled or out-of-range screens and never falls back to tile 1", () => {
    for (const raw of ["0", "7", "01", "1.0", "-1", "abc", "", " ", "1e0", "2x"]) {
      expect(parseScreen(raw).kind, JSON.stringify(raw)).toBe("bad");
    }
  });
});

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
