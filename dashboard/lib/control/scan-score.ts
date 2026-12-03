/**
 * The one rule for showing a project's scan score (RA-8864).
 *
 * A score is shown only when a scan actually measured something. A project with
 * no usable scan has no score: the backend sends `overall_health: null`, and
 * deploys before RA-8864 sent a default 100 with `scores: {}`. A crashed scan
 * (`scan_errors`) found nothing because it ran nothing. All three are unscanned,
 * never a clean 100. Every screen that shows the score calls this; none copies it.
 */

export interface ScanScoreRow {
  overall_health?: number | null;
  scores?: Record<string, unknown>;
  scan_errors?: Record<string, unknown>;
}

/** "security: git clone failed" when any scan behind the score crashed, else null. */
export function scanFailure(row: ScanScoreRow): string | null {
  const entries = Object.entries(row.scan_errors ?? {}).filter(([, error]) => typeof error === "string" && error);
  return entries.length ? entries.map(([type, error]) => `${type}: ${error}`).join("; ") : null;
}

const isScore = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);

/** The measured overall score, or null when no scan produced one. */
export function observedScanScore(row: ScanScoreRow): number | null {
  if (scanFailure(row)) return null;
  const measured = Object.values(row.scores ?? {}).some(isScore);
  return measured && isScore(row.overall_health) ? row.overall_health : null;
}

/** Why a row has no score: a crashed scan is not the same as one that never ran. */
export function unscoredLabel(row: ScanScoreRow): "scan failed" | "not scanned" {
  return scanFailure(row) ? "scan failed" : "not scanned";
}

/** Average of measured scores only; null when no project has been measured. */
export function averageObservedScore(rows: readonly ScanScoreRow[]): number | null {
  const scores = rows.map(observedScanScore).filter(isScore);
  return scores.length ? Math.round(scores.reduce((sum, s) => sum + s, 0) / scores.length) : null;
}
