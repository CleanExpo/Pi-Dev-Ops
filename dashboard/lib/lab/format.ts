/**
 * Nexus Simulation Lab — ages, screenshot sources and number formatting. Absent is never
 * zero: a missing figure prints "not given". Pure.
 */
import { parseTime } from "@/lib/wall/absent";

import { PACK_STALE_MS } from "./pack";

/* ---------------- time ---------------- */

/** How old the pack's own snapshot is. Absent or unparseable is "unknown" and old. */
export function packAge(generatedAt: unknown, now: number): { text: string; stale: boolean } {
  const t = parseTime(generatedAt);
  if (t === null) return { text: "at an unknown time", stale: true };
  const ms = now - t;
  if (ms < -5_000) return { text: "at a time in the future, so the stamp cannot be trusted", stale: true };
  const m = Math.max(0, Math.round(ms / 60_000));
  const text = m < 1 ? "just now" : m < 90 ? `${m} min ago` : m < 2880 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} days ago`;
  return { text, stale: ms > PACK_STALE_MS };
}

/* ---------------- screenshots ---------------- */

/**
 * A recorded screenshot can be shown only when it is self-contained (a data: image).
 * proxy.ts limits images to this site plus data: and blob: sources, and that policy is not
 * widened for a pack. A run-folder path or a remote address cannot load here; the caller
 * says so instead of showing a broken image.
 */
export function frameSrc(frame: unknown): string | null {
  if (typeof frame !== "string" || !frame) return null;
  return /^data:image\/(png|jpe?g|webp|gif);base64,[A-Za-z0-9+/=]+$/i.test(frame) ? frame : null;
}

/* ---------------- number formatting ---------------- */

/** A share as a CSS position from 0% to 100%, or null when the pack does not give it. */
export function barPos(x: unknown): string | null {
  return typeof x === "number" && Number.isFinite(x) ? `${Math.min(100, Math.max(0, 100 * x)).toFixed(1)}%` : null;
}

export function pct(x: unknown, d = 1): string {
  return typeof x === "number" && Number.isFinite(x) ? `${(100 * x).toFixed(d)}%` : "not given";
}
export function num(x: unknown): string {
  return typeof x === "number" && Number.isFinite(x) ? x.toLocaleString("en-AU") : "not given";
}
export function secs(ms: number): string {
  return `${(ms / 1000).toFixed(1)} s`;
}
export function clock(ms: number): string {
  const t = Math.max(0, ms) / 1000;
  const m = Math.floor(t / 60);
  const s = t - 60 * m;
  return `${m < 10 ? "0" : ""}${m}:${s < 10 ? "0" : ""}${s.toFixed(1)}`;
}
