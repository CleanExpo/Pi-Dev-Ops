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

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const isArrOfObj = (v: unknown): v is Record<string, unknown>[] => Array.isArray(v) && v.every(isObj);

export type PackCheck = { ok: true; pack: LabPack } | { ok: false; problem: string };

/**
 * Deep shape check of everything the views read. The first problem is named; nothing is
 * repaired or defaulted, so a malformed pack can never render as a quiet, partial success.
 */
export function checkPack(d: unknown): PackCheck {
  const bad = (problem: string): PackCheck => ({ ok: false, problem });
  if (!isObj(d)) return bad("it is not a JSON object");
  if (d.schema !== PACK_SCHEMA) return bad(`its schema is not ${PACK_SCHEMA}`);
  if (!isObj(d.states)) return bad("it has no states map");
  for (const [sid, st] of Object.entries(d.states)) {
    if (!isObj(st)) return bad(`state ${sid} is not an object`);
    if (st.options !== undefined && !isObj(st.options)) return bad(`state ${sid} has options that are not a map`);
    for (const [oid, op] of Object.entries((st.options as Record<string, unknown>) ?? {})) {
      if (!isObj(op)) return bad(`option ${sid}/${oid} is not an object`);
    }
  }
  if (!isObj(d.cells)) return bad("it has no cells map");
  if (Object.keys(d.cells).length > LIMITS.cells) return bad(`it has more than ${LIMITS.cells} cells`);
  for (const [cid, c] of Object.entries(d.cells)) if (!isObj(c)) return bad(`cell ${cid} is not an object`);
  if (d.personas !== undefined && !isObj(d.personas)) return bad("its personas are not a map");
  if (d.counts !== undefined) {
    if (!isObj(d.counts)) return bad("its counts are not a map");
    for (const [k, v] of Object.entries(d.counts)) if (typeof v !== "number" || !Number.isFinite(v)) return bad(`count ${k} is not a number`);
  }
  if (d.runs !== undefined) {
    if (!isArrOfObj(d.runs)) return bad("its runs are not a list of objects");
    if (d.runs.length > LIMITS.runs) return bad(`it has more than ${LIMITS.runs} runs`);
    for (const [i, r] of d.runs.entries()) {
      if (!isArrOfObj(r.steps)) return bad(`run ${i + 1} has no list of steps`);
      if (r.steps.length > LIMITS.steps) return bad(`run ${i + 1} has more than ${LIMITS.steps} steps`);
    }
  }
  if (d.sim !== undefined) {
    if (!isObj(d.sim)) return bad("its simulation is not an object");
    const ex = d.sim.exemplars;
    if (ex !== undefined) {
      if (!isArrOfObj(ex)) return bad("its simulated customers are not a list of objects");
      if (ex.length > LIMITS.exemplars) return bad(`it has more than ${LIMITS.exemplars} simulated customers`);
      for (const j of ex) {
        if (!isObj(j.scenarios)) return bad(`simulated customer ${String(j.id)} has no scenarios`);
        for (const [name, sc] of Object.entries(j.scenarios)) {
          if (!isObj(sc) || !isArrOfObj(sc.steps)) return bad(`simulated customer ${String(j.id)} has a ${name} scenario with no list of steps`);
        }
      }
    }
  }
  if (d.queues !== undefined) {
    if (!isObj(d.queues)) return bad("its queues are not an object");
    for (const q of ["proof", "defects"] as const) {
      if (d.queues[q] !== undefined && !isArrOfObj(d.queues[q])) return bad(`its ${q} queue is not a list of objects`);
    }
  }
  if (d.bar !== undefined) {
    if (!isObj(d.bar)) return bad("its lab bar is not an object");
    if (d.bar.gates !== undefined && !isArrOfObj(d.bar.gates)) return bad("its lab bar gates are not a list of objects");
  }
  return { ok: true, pack: d as unknown as LabPack };
}

export function isPack(d: unknown): d is LabPack {
  return checkPack(d).ok;
}
