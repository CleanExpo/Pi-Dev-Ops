/**
 * Nexus Simulation Lab — journeys: recorded runs and simulated customers, as rows the views
 * draw. Port of lab-console.html's steps(), subline(), expected() and brief(). Pure.
 */
import { num, pct, secs } from "./format";
import type { LabExemplar, LabOption, LabPack, LabRun, LabRunStep, LabState, SimStep } from "./pack";
import { cellProven, cellTone, runPassTone, shown, tone, type Tone } from "./tone";

/* ---------------- items: recorded runs and simulated customers ---------------- */

export type Item =
  | { kind: "run"; run: LabRun; who: string; steps: LabRunStep[] }
  | { kind: "journey"; j: LabExemplar };

export function buildItems(pack: LabPack): Item[] {
  const items: Item[] = [];
  for (const run of pack.runs ?? []) {
    const groups = new Map<string, LabRunStep[]>();
    for (const st of run.steps ?? []) {
      const w = st.persona ?? "";
      if (!groups.has(w)) groups.set(w, []);
      groups.get(w)!.push(st);
    }
    for (const [who, steps] of groups) items.push({ kind: "run", run, who, steps });
  }
  for (const j of pack.sim?.exemplars ?? []) items.push({ kind: "journey", j });
  return items;
}

export type Scenario = "ideal" | "optimistic" | "expected" | "pessimistic";
export const SCENARIOS: Scenario[] = ["ideal", "optimistic", "expected", "pessimistic"];

/** One row in the journey, whichever kind of item it came from. */
export interface StepView {
  title: string;
  action: string;
  /** Visual class: pass | fail | gap | unmeasured (runs); proven | assumed | halt | fail | gap | none (simulated). */
  cls: string;
  cell: string;
  /** The commit the recorded run says it ran on (recorded runs only). */
  runCommit?: string;
  ok: boolean;
  outcome?: string;
  note?: string;
  url?: string;
  frame?: string;
  ms?: number;
  errs: string[];
  bad: { status?: number | string; url?: string }[];
  state?: string;
  status?: string;
  halted?: boolean;
  beyond?: boolean;
  stopAt?: number;
}

const RUN_RESULT_CLASS: Record<string, string> = { pass: "pass", fail: "fail", gap: "gap" };

/** A run counts as proof only when it ran on the pack's target commit. */
export function onTarget(pack: LabPack, run: LabRun): boolean {
  return !!pack.commit && !!run.commit && run.commit === pack.commit;
}

export function stepsOf(pack: LabPack, it: Item | undefined, scenario: Scenario): StepView[] {
  if (!it) return [];
  if (it.kind === "run") {
    const target = onTarget(pack, it.run);
    return it.steps.map((st) => ({
      title: st.title ?? st.key ?? "untitled step",
      action: "",
      // Only an allow-listed result can be pass/fail/gap; anything else is "not measured".
      // A pass on another or an unnamed commit, or for a cell not on the map, is not proof.
      cls: st.result === "pass"
        ? (!target ? "elsewhere" : Object.prototype.hasOwnProperty.call(pack.cells, st.cell ?? "") ? "pass" : "unmapped")
        : RUN_RESULT_CLASS[st.result ?? ""] ?? "unmeasured",
      cell: st.cell ?? "",
      runCommit: it.run.commit,
      ok: st.result === "pass",
      outcome: st.outcome,
      note: st.note,
      url: st.url,
      frame: st.frame,
      ms: st.ms,
      errs: st.console_errors ?? [],
      bad: st.bad_responses ?? [],
    }));
  }
  // A simulated customer is shown as the whole lap they set out on; the scenario decides
  // where they are stopped (benchmark steps()).
  const ideal = it.j.scenarios?.ideal?.steps ?? [];
  const sc = it.j.scenarios?.[scenario]?.steps ?? [];
  let k = -1;
  let same = true;
  for (let i = 0; i < sc.length; i += 1) {
    if (!ideal[i] || ideal[i].state !== sc[i].state || ideal[i].option !== sc[i].option) { same = false; break; }
    if (!sc[i].ok) { k = i; break; }
  }
  const lap = same && (k < 0 ? sc.length === ideal.length : sc.length === k + 1);
  return (lap ? ideal : sc).map((st, n) => {
    const state = pack.states[st.state] ?? { title: st.state, options: {} };
    const op = state.options?.[st.option] ?? { label: st.option };
    const halted = lap ? n === k : !st.ok;
    const beyond = lap && k >= 0 && n > k;
    const cls = beyond ? "none"
      : halted ? (st.status === "gap" ? "gap" : st.status === "defect" ? "fail" : "halt")
      : st.status === "proven" ? "proven" : st.status === "none" ? "none" : "assumed";
    return {
      title: state.title ?? st.state, action: op.label ?? st.option, cls, cell: `${st.state}/${st.option}`,
      ok: !halted, errs: [], bad: [], state: st.state, status: st.status, halted, beyond, stopAt: k,
    };
  });
}

/**
 * The colour of one journey row. A recorded pass is green only on the target commit
 * (stepsOf already turns any other pass into "elsewhere"). A simulated row that says
 * "proven" borrows its colour from the cell, so the proof linkage applies there too.
 */
/** The mark beside a step. The tick shows only when the step is shown green: a stale pack shows none. */
export function stepGlyph(pack: LabPack, x: StepView, marks: Record<string, string>, stale: boolean): string {
  if (shown(stepTone(pack, x), stale) === "ok") return "\u2713";
  return marks[x.cls] ?? "\u00b7";
}

export function stepTone(pack: LabPack, x: StepView): Tone {
  if (x.cls === "pass") return runPassTone(pack, x.runCommit, x.cell);
  if (x.cls === "proven") return cellTone(pack, pack.cells[x.cell]);
  return tone(x.cls);
}

export function who(pack: LabPack, id: string | undefined): string {
  const p = id ? pack.personas?.[id] : undefined;
  return p ? (p.name ?? id ?? "") : (id ?? "");
}

export function itemTitle(pack: LabPack, it: Item): string {
  if (it.kind === "run") {
    if (it.who) return `${who(pack, it.who)} journey`;
    return it.run.kind === "walkthrough" ? "Persona walkthrough" : "Browser tests";
  }
  return `${who(pack, it.j.persona)} · simulated customer ${num(Number(it.j.id))}`;
}

export function subline(x: StepView, it: Item, pack: LabPack): string {
  if (it.kind === "run") {
    const short = (x.note ?? "").slice(0, 60);
    if (x.cls === "pass") return "Completed" + (typeof x.ms === "number" ? ` · ${secs(x.ms)}` : "");
    if (x.cls === "elsewhere") return "Passed on another commit · not proof here";
    if (x.cls === "unmapped") return "Passed, but this step is not on the map · not proof";
    if (x.cls === "fail") return `Failed · ${short}`;
    if (x.cls === "gap") return `Known gap · ${short}`;
    return `Not measured · ${short}`;
  }
  if (x.beyond) return "Not reached";
  if (x.halted) return `Stopped · ${x.status ?? "status not given"}`;
  if (x.status === "proven") {
    return cellProven(pack, pack.cells[x.cell]) ? `Proven · ${x.action}` : `Marked proven, no pass linked · ${x.action}`;
  }
  if (x.status === "none") return x.action;
  return `Assumed to work · ${x.status ?? "status not given"}`;
}

export function opOf(pack: LabPack, cellId: string): { state: LabState; op: LabOption | null } {
  const [sid, oid] = String(cellId || "").split("/");
  const state = pack.states[sid];
  return { state: state ?? { title: sid, options: {} }, op: (state && oid && state.options?.[oid]) || null };
}

export function expected(pack: LabPack, cellId: string): string {
  const x = opOf(pack, cellId);
  if (!x.op) return "";
  if (x.op.consequence) return x.op.consequence;
  const to = x.op.to ? pack.states[x.op.to] : undefined;
  return to ? `${to.end === "goal" ? "Reaches the goal: " : "Carries on to: "}${to.title ?? x.op.to}.` : "";
}

export function evidenceStep(pack: LabPack, cellId: string): LabRunStep | null {
  let hit: LabRunStep | null = null;
  for (const run of pack.runs ?? []) for (const st of run.steps ?? []) if (st.cell === cellId && st.frame) hit = st;
  return hit;
}

/** The command the Run button copies. Empty when the pack names none: the button then hides. */
export function runCommand(pack: LabPack, it: Item | undefined, scenario: Scenario): string {
  if (!it) return "";
  if (it.kind === "journey") {
    if (pack.sim?.seed == null) return "";
    return `lab.py journey ${pack.world_file || "<world.json>"} --id ${it.j.id} --seed ${pack.sim.seed} --scenario ${scenario}`;
  }
  return (it.run.kind && pack.rerun?.[it.run.kind]) || "";
}

export function cellBrief(pack: LabPack, cellId: string): string {
  const c = pack.cells[cellId];
  if (!c) return "";
  const x = opOf(pack, cellId);
  const ref = c.refs && c.refs.length ? c.refs[c.refs.length - 1] : "none";
  return [
    `Product: ${pack.title ?? "unnamed"} (commit ${pack.commit || "none named"})`,
    `Cell: ${cellId} [${c.rank ?? "no rank"}] status ${c.status ?? "unknown"}`,
    `Screen: ${x.state.title ?? ""}`,
    `What the person does: ${x.op?.label ?? ""}`,
    `Expected: ${expected(pack, cellId)}`,
    `Evidence: ${ref}${c.note ? ` | ${c.note}` : ""}`,
    `SIMULATED exposure: ${pct(c.share)} of customers pass through; ${num(c.at_risk)} would-be finishers at risk (seed ${pack.sim?.seed ?? "n/a"})`,
    `Done when: this cell passes on the target commit${c.rank === "exposed" || c.rank === "legal" ? " three times" : ""}, with the run ingested into the lab.`,
  ].join("\n");
}

export function timeModel(st: StepView[]): { timed: boolean; starts: number[]; total: number } {
  const timed = st.length > 0 && st.every((x) => typeof x.ms === "number" && x.ms >= 0);
  const starts: number[] = [];
  let t = 0;
  st.forEach((x, i) => { starts.push(timed ? t : i); t += timed ? (x.ms as number) : 0; });
  return { timed, starts, total: timed ? Math.max(t, 1) : Math.max(st.length - 1, 1) };
}
