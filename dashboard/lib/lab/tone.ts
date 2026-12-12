/**
 * Nexus Simulation Lab — the only way a pack word becomes a colour, plus view and kiosk
 * addresses. Pure: no network, no DB, no execution.
 */
import type { LabCell, LabPack, LabRun } from "./pack";

/* ---------------- tone: the only way a pack word becomes a colour ---------------- */

export type Tone = "ok" | "bad" | "warn" | "halt" | "none";
const TONE: Record<string, Tone> = {
  fail: "bad", defect: "bad", FAIL: "bad", blocked: "bad",
  gap: "warn",
  halt: "halt",
};
/**
 * Allow-list for warning colours. It never returns "ok": no pack word is green on its own
 * (review round 1, 12/12/2026). Green comes only from the proof functions below:
 * cellTone, runPassTone, gateTone, barTone and provenTotalTone. Components never pick it.
 */
export function tone(word: unknown): Tone {
  return typeof word === "string" && Object.prototype.hasOwnProperty.call(TONE, word) ? TONE[word] : "none";
}

/** A stale pack greys every mark on every view, as the Live Wall's displayChip does. */
export function shown(t: Tone, stale: boolean): Tone {
  return stale ? "none" : t;
}

/**
 * A cell is green only when it is `proven`, at least one pass is counted for it, and the
 * pack names its target commit (the lab sets `proven` only from passes on that commit).
 * Any other `proven` renders neutral: "proven (no pass linked)".
 */
export function cellProven(pack: LabPack, cell: LabCell | undefined): boolean {
  return !!cell && cell.status === "proven" && typeof cell.passes === "number" && cell.passes >= 1 && !!pack.commit;
}

/** Colour for a cell's status word, with the proof linkage applied. */
export function cellTone(pack: LabPack, cell: LabCell | undefined): Tone {
  if (!cell) return "none";
  return cellProven(pack, cell) ? "ok" : tone(cell.status);
}

/** A recorded pass is green only on the pack's commit and only for a cell on the map. */
export function runPassTone(pack: LabPack, runCommit: string | undefined, cellId: string): Tone {
  return !!pack.commit && runCommit === pack.commit && Object.prototype.hasOwnProperty.call(pack.cells, cellId) ? "ok" : "none";
}

/*
 * The VERIFIED tag has the same single owner rule as green (review round 2, 12/12/2026: a
 * recorded run with no commit and no result was labelled verified). Components never pick
 * "ver" themselves; they ask one of these. Anything not linked to proof on the pack's commit
 * is "rec": written by the lab, shown as such, never presented as verified.
 */
export type EvidenceTag = "ver" | "rec";
const MEASURED = new Set(["pass", "fail", "gap"]);
/** A recorded run is verified only with a run id, the pack's commit, and a measured step. */
export function runTag(pack: LabPack, run: LabRun): EvidenceTag {
  const named = typeof run.id === "string" && run.id !== "";
  const onCommit = !!pack.commit && run.commit === pack.commit;
  const measured = (run.steps ?? []).some((st) => typeof st.result === "string" && MEASURED.has(st.result));
  return named && onCommit && measured ? "ver" : "rec";
}
/** A cell's pass and fail counts are verified only when the cell's proof is linked. */
export function cellTag(pack: LabPack, cell: LabCell | undefined): EvidenceTag {
  return cell && cellProven(pack, cell) ? "ver" : "rec";
}
/** The lab's counts are verified only when the linked proven cells account for them. */
export function countsTag(pack: LabPack): EvidenceTag {
  return provenTotalTone(pack) === "ok" ? "ver" : "rec";
}

/** A lab bar gate the lab itself measured as PASS. */
export function gateTone(result: unknown): Tone {
  return result === "PASS" ? "ok" : tone(result);
}
export function barTone(met: unknown): Tone {
  return met === true ? "ok" : met === false ? "bad" : "none";
}

/** The lab's proven total is green only when the linked proven cells on the map account for it. */
export function provenTotalTone(pack: LabPack): Tone {
  const n = pack.counts?.proven;
  if (typeof n !== "number" || n < 1) return "none";
  const linked = Object.values(pack.cells).filter((c) => cellProven(pack, c)).length;
  return linked === n ? "ok" : "none";
}

/** The status word as shown, so a neutral "proven" never reads like proof. */
export function cellWord(pack: LabPack, cell: LabCell | undefined): string {
  if (!cell) return "not on the map";
  if (cell.status === "proven" && !cellProven(pack, cell)) return "proven (no pass linked)";
  return typeof cell.status === "string" && cell.status ? cell.status : "not given";
}
/** Cell statuses that may draw a dashed (measured-nothing) mark rather than a plain one. */
export function isDashed(word: unknown): boolean {
  return word === "unmeasured" || word === "UNKNOWN";
}

export const CELL_ORDER = ["proven", "flaky", "stale", "unmeasured", "untested", "gap", "defect"] as const;
export const CELL_WORDS: Record<string, string> = {
  proven: "it is proven on this commit",
  flaky: "it passes and fails by turns",
  stale: "it passed before, but not on this commit",
  unmeasured: "it was tried but could not be measured",
  untested: "it has never been tried",
  gap: "it is known not to work yet",
  defect: "it is failing in the latest run",
  none: "there is nothing to prove here",
};
/** What a cell's status means, with the proof linkage applied to the words too. */
export function cellMeaning(pack: LabPack, cell: LabCell | undefined): string {
  if (!cell) return "it is not on the map";
  if (cell.status === "proven" && !cellProven(pack, cell)) return "it is marked proven, but no pass on this commit is linked to it";
  return cellWords(cell.status);
}
export function cellWords(status: unknown): string {
  return typeof status === "string" && CELL_WORDS[status] ? CELL_WORDS[status] : "its status is not one the lab defines";
}

/* ---------------- views and kiosk addresses ---------------- */

export const VIEWS = {
  "simulation-lab": "Simulation Lab",
  "engineering-recovery": "Engineering Recovery",
  "operations-centre": "Operations Centre",
} as const;
export type ViewId = keyof typeof VIEWS;
export const KIOSK_SCREENS = 6;

export function parseView(param: string | null): ViewId {
  return param && Object.prototype.hasOwnProperty.call(VIEWS, param) ? (param as ViewId) : "simulation-lab";
}

export type ScreenChoice = { kind: "all" } | { kind: "one"; index: number } | { kind: "bad"; raw: string };
/**
 * `?screen=n` for the six wall monitors. Absent means every tile. Anything that is not a
 * whole number from 1 to 6 is reported as bad: it never falls back to tile 1.
 */
export function parseScreen(param: string | null): ScreenChoice {
  if (param === null) return { kind: "all" };
  const raw = param.trim();
  if (!/^[1-9]\d*$/.test(raw)) return { kind: "bad", raw: param };
  const n = Number(raw);
  return n >= 1 && n <= KIOSK_SCREENS ? { kind: "one", index: n - 1 } : { kind: "bad", raw: param };
}
