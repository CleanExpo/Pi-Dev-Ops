/**
 * Nexus Simulation Lab — the only way a pack word becomes a colour, plus view and kiosk
 * addresses. Pure: no network, no DB, no execution.
 */
import type { LabCell, LabPack } from "./pack";

/* ---------------- tone: the only way a pack word becomes a colour ---------------- */

export type Tone = "ok" | "bad" | "warn" | "halt" | "none";
const TONE: Record<string, Tone> = {
  pass: "ok", proven: "ok", PASS: "ok", goal: "ok",
  fail: "bad", defect: "bad", FAIL: "bad", blocked: "bad",
  gap: "warn",
  halt: "halt",
};
/** Allow-list: any word not listed, including one the lab adds later, is neutral. */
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
  const t = tone(cell.status);
  return t === "ok" && !cellProven(pack, cell) ? "none" : t;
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
