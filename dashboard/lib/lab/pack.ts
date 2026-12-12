/**
 * Nexus Simulation Lab — pure rules for one Proving Ground run pack.
 *
 * Port of the proving-ground skill's assets/lab-console.html (the benchmark). The laws
 * (references/console.md) live here so every view applies them the same way:
 *
 *   1. Nothing starts green. A word from the pack becomes a colour only through TONE, an
 *      allow-list; an unknown word is neutral, never a pass.
 *   2. Absent is unknown. Ages use lib/wall/absent.ts; a missing stamp is "unknown" and old.
 *   3. Simulated never looks measured. Callers tag every simulated figure; nothing here
 *      returns a green tone for a simulated number.
 *
 * No network, no DB, no execution.
 */

export const PACK_SCHEMA = "proving-ground.pack/1";
/** Past this the pack's own snapshot is old (console.md law 2). */
export const PACK_STALE_MS = 30 * 60_000;

export interface LabOption { label?: string; to?: string; on_fail?: string; consequence?: string }
export interface LabState { title?: string; end?: string; options?: Record<string, LabOption> }
export interface LabCell {
  status?: string; rank?: string; share?: number; at_risk?: number; passes?: number; fails?: number;
  last?: string; env?: string; note?: string; refs?: string[];
}
export interface LabRunStep {
  key?: string; cell?: string; title?: string; outcome?: string; result?: string; note?: string;
  ms?: number; url?: string; frame?: string; console_errors?: string[];
  bad_responses?: { status?: number | string; url?: string }[]; persona?: string;
}
export interface LabRun { id?: string; kind?: string; commit?: string; env?: string; steps?: LabRunStep[] }
export interface SimStep { state: string; option: string; ok?: boolean; status?: string }
export interface LabExemplar {
  id: number | string; persona?: string; traits?: string[];
  scenarios?: Record<string, { steps?: SimStep[] }>;
}
export interface LabGate { id?: string; says?: string; text?: string; result?: string; detail?: string }
export interface QueueRow {
  cell: string; label?: string; rank?: string; status?: string; at_risk?: number;
  stops_optimistic?: number; stops_pessimistic?: number;
}
export interface LabPack {
  schema: string;
  generated_at?: string;
  title?: string;
  label?: string;
  commit?: string;
  world_file?: string;
  rerun?: Record<string, string>;
  personas?: Record<string, { name?: string; label?: string; start?: string }>;
  states: Record<string, LabState>;
  cells: Record<string, LabCell>;
  counts?: Record<string, number>;
  bar?: { met?: boolean; passed?: number; total?: number; gates?: LabGate[] };
  runs?: LabRun[];
  sim?: {
    seed?: number | string; journeys?: number; exemplars?: LabExemplar[];
    states?: Record<string, { share?: number }>;
    band?: { low?: number; high?: number; ceiling?: number; width?: number };
    vouched?: { share?: number }; policy_sources?: { prior?: number };
  };
  queues?: { proof?: QueueRow[]; defects?: QueueRow[] };
}

/* ---------------- validation: refuse a malformed pack, and say why ---------------- */

export const LIMITS = { bytes: 25 * 1024 * 1024, runs: 50, steps: 2_000, cells: 5_000, exemplars: 500 } as const;

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => !!v && typeof v === "object" && !Array.isArray(v);
const isArrOfObj = (v: unknown): v is Obj[] => Array.isArray(v) && v.every(isObj);
/** The one owner of "not given": the lab writes null for a value it does not have, so null
 *  and absent mean the same at every level (UNI-3915: nested sections tested only undefined). */
const given = (v: unknown): boolean => v != null;

/**
 * The declared type of every field a view reads (review round 1, 12/12/2026: a pack with a
 * label that was not text passed the old check and crashed the page). One table, read by
 * one checker, so a new field the views read is added here once. s text, n finite number,
 * b true/false, sn text or number, sa list of text; a trailing ! means required. The lab
 * writes null for a value it does not have, so null is read as not given, the same as absent.
 */
type Kind = "s" | "n" | "b" | "sn" | "sa" | "s!" | "sn!";
type Spec = Record<string, Kind>;
const TOP: Spec = { generated_at: "s", title: "s", label: "s", commit: "s", world_file: "s" };
const STATE: Spec = { title: "s", end: "s" };
const OPTION: Spec = { label: "s", to: "s", on_fail: "s", consequence: "s" };
const CELL: Spec = { status: "s", rank: "s", share: "n", at_risk: "n", passes: "n", fails: "n", last: "s", env: "s", note: "s", refs: "sa" };
const PERSONA: Spec = { name: "s", label: "s", start: "s" };
const RUN: Spec = { id: "s", kind: "s", commit: "s", env: "s" };
const STEP: Spec = { key: "s", cell: "s", title: "s", outcome: "s", result: "s", note: "s", ms: "n", url: "s", frame: "s", console_errors: "sa", persona: "s" };
const BAD_RESPONSE: Spec = { status: "sn", url: "s" };
const EXEMPLAR: Spec = { id: "sn!", persona: "s", traits: "sa" };
const SIM_STEP: Spec = { state: "s!", option: "s!", ok: "b", status: "s" };
const SIM: Spec = { seed: "sn", journeys: "n" };
const BAND: Spec = { low: "n", high: "n", ceiling: "n", width: "n" };
const GATE: Spec = { id: "s", says: "s", text: "s", result: "s", detail: "s" };
const QUEUE: Spec = { cell: "s!", label: "s", rank: "s", status: "s", at_risk: "n", stops_optimistic: "n", stops_pessimistic: "n" };
const BAR: Spec = { met: "b", passed: "n", total: "n" };

const fits: Record<string, (v: unknown) => boolean> = {
  s: (v) => typeof v === "string",
  n: (v) => typeof v === "number" && Number.isFinite(v),
  b: (v) => typeof v === "boolean",
  sn: (v) => typeof v === "string" || (typeof v === "number" && Number.isFinite(v)),
  sa: (v) => Array.isArray(v) && v.every((x) => typeof x === "string"),
};
const WORD: Record<string, string> = { s: "text", n: "a number", b: "true or false", sn: "text or a number", sa: "a list of text" };

/** The first field of `o` that breaks `spec`, named for the person reading the refusal. */
function fieldProblem(o: Obj, spec: Spec, where: string): string | null {
  for (const [key, k] of Object.entries(spec)) {
    const required = k.endsWith("!");
    const kind = required ? k.slice(0, -1) : k;
    if (!given(o[key])) { if (required) return `${where} has no ${key}`; continue; }
    if (!fits[kind](o[key])) return `${where} has a ${key} that is not ${WORD[kind]}`;
  }
  return null;
}
/** Every entry of a map must be an object that fits `spec`. */
function mapProblem(m: unknown, spec: Spec, what: string): string | null {
  if (!isObj(m)) return `its ${what}s are not a map`;
  for (const [id, v] of Object.entries(m)) {
    if (!isObj(v)) return `${what} ${id} is not an object`;
    const p = fieldProblem(v, spec, `${what} ${id}`);
    if (p) return p;
  }
  return null;
}
function listProblem(l: unknown, spec: Spec, what: string): string | null {
  if (!isArrOfObj(l)) return `its ${what}s are not a list of objects`;
  for (const [i, v] of l.entries()) { const p = fieldProblem(v, spec, `${what} ${i + 1}`); if (p) return p; }
  return null;
}

export type PackCheck = { ok: true; pack: LabPack } | { ok: false; problem: string };

/**
 * Deep shape check of everything the views read. The first problem is named; nothing is
 * repaired or defaulted, so a malformed pack can never render as a quiet, partial success.
 */
export function checkPack(d: unknown): PackCheck {
  const bad = (problem: string): PackCheck => ({ ok: false, problem });
  if (!isObj(d)) return bad("it is not a JSON object");
  if (d.schema !== PACK_SCHEMA) return bad(`its schema is not ${PACK_SCHEMA}`);
  const first = (...ps: (() => string | null)[]) => { for (const p of ps) { const r = p(); if (r) return r; } return null; };
  const problem = first(
    () => fieldProblem(d, TOP, "the pack"),
    () => (isObj(d.states) ? mapProblem(d.states, STATE, "state") : "it has no states map"),
    () => {
      for (const [sid, st] of Object.entries(d.states as Obj)) {
        const o = (st as Obj).options;
        if (given(o)) { const p = mapProblem(o, OPTION, `option of ${sid}`); if (p) return p; }
      }
      return null;
    },
    () => (isObj(d.cells) ? null : "it has no cells map"),
    () => (Object.keys(d.cells as Obj).length > LIMITS.cells ? `it has more than ${LIMITS.cells} cells` : null),
    () => mapProblem(d.cells, CELL, "cell"),
    () => (!given(d.personas) ? null : mapProblem(d.personas, PERSONA, "persona")),
    () => (!given(d.rerun) ? null : isObj(d.rerun) && Object.values(d.rerun).every((v) => typeof v === "string") ? null : "its rerun commands are not a map of text"),
    () => {
      if (!given(d.counts)) return null;
      if (!isObj(d.counts)) return "its counts are not a map";
      for (const [k, v] of Object.entries(d.counts)) if (!fits.n(v)) return `count ${k} is not a number`;
      return null;
    },
    () => runsProblem(d.runs),
    () => simProblem(d.sim),
    () => {
      if (!given(d.queues)) return null;
      if (!isObj(d.queues)) return "its queues are not an object";
      for (const q of ["proof", "defects"] as const) {
        if (given(d.queues[q])) { const p = listProblem(d.queues[q], QUEUE, `${q} queue row`); if (p) return p; }
      }
      return null;
    },
    () => {
      if (!given(d.bar)) return null;
      if (!isObj(d.bar)) return "its lab bar is not an object";
      return fieldProblem(d.bar, BAR, "the lab bar") ?? (!given(d.bar.gates) ? null : listProblem(d.bar.gates, GATE, "lab bar gate"));
    },
  );
  return problem ? bad(problem) : { ok: true, pack: d as unknown as LabPack };
}

function runsProblem(runs: unknown): string | null {
  if (!given(runs)) return null;
  if (!isArrOfObj(runs)) return "its runs are not a list of objects";
  if (runs.length > LIMITS.runs) return `it has more than ${LIMITS.runs} runs`;
  for (const [i, r] of runs.entries()) {
    const p = fieldProblem(r, RUN, `run ${i + 1}`);
    if (p) return p;
    if (!isArrOfObj(r.steps)) return `run ${i + 1} has no list of steps`;
    if (r.steps.length > LIMITS.steps) return `run ${i + 1} has more than ${LIMITS.steps} steps`;
    for (const [j, st] of r.steps.entries()) {
      const q = fieldProblem(st, STEP, `run ${i + 1} step ${j + 1}`)
        ?? (!given(st.bad_responses) ? null : listProblem(st.bad_responses, BAD_RESPONSE, `run ${i + 1} step ${j + 1} bad response`));
      if (q) return q;
    }
  }
  return null;
}

function simProblem(sim: unknown): string | null {
  if (!given(sim)) return null;
  if (!isObj(sim)) return "its simulation is not an object";
  const p = fieldProblem(sim, SIM, "the simulation");
  if (p) return p;
  if (given(sim.band)) { if (!isObj(sim.band)) return "its simulation band is not an object"; const q = fieldProblem(sim.band, BAND, "the simulation band"); if (q) return q; }
  for (const [key, field] of [["vouched", "share"], ["policy_sources", "prior"]] as const) {
    const v = sim[key];
    if (given(v) && (!isObj(v) || (given(v[field]) && !fits.n(v[field])))) return `the simulation ${key} is not an object with a number ${field}`;
  }
  if (given(sim.states)) { const q = mapProblem(sim.states, { share: "n" }, "simulated state"); if (q) return q; }
  const ex = sim.exemplars;
  if (!given(ex)) return null;
  if (!isArrOfObj(ex)) return "its simulated customers are not a list of objects";
  if (ex.length > LIMITS.exemplars) return `it has more than ${LIMITS.exemplars} simulated customers`;
  for (const j of ex) {
    const q = fieldProblem(j, EXEMPLAR, `simulated customer ${String(j.id)}`);
    if (q) return q;
    if (!isObj(j.scenarios)) return `simulated customer ${String(j.id)} has no scenarios`;
    for (const [name, sc] of Object.entries(j.scenarios)) {
      if (!isObj(sc) || !isArrOfObj(sc.steps)) return `simulated customer ${String(j.id)} has a ${name} scenario with no list of steps`;
      const r = listProblem(sc.steps, SIM_STEP, `simulated customer ${String(j.id)} ${name} step`);
      if (r) return r;
    }
  }
  return null;
}

export function isPack(d: unknown): d is LabPack {
  return checkPack(d).ok;
}

/** What opening a file leaves on screen: a refused file clears any pack shown before it. */
export function fileOutcome(check: PackCheck): { pack: LabPack | null; problem: string | null } {
  return check.ok ? { pack: check.pack, problem: null } : { pack: null, problem: check.problem };
}
