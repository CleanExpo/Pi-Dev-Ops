/**
 * Server-side source for the Nexus Simulation Lab, with a short cache (same shape as
 * lib/wall/source.ts).
 *
 * Where run packs come from, decided 12/12/2026: nowhere yet. The Live Wall's store is
 * the mesh Supabase behind GET {RAILWAY_URL}/api/mesh/fleet (mesh_fleet, mesh_agents,
 * mesh_ships, mesh_work_claims), and none of those tables holds a pack. Publishing one
 * needs a table, a write endpoint and a publisher, which is a migration and its own
 * review. Until then this says so plainly and returns no pack: never sample rows.
 *
 * A cached payload keeps the `generated_at` it was built with, so the browser's
 * freshness check still sees its true age.
 */
import type { LabPack } from "./pack";

export type LabSourceStatus = "ok" | "no_source" | "broken";

export interface LabSnapshot {
  /** When the server looked. Not when the lab ran: that is pack.generated_at. */
  generated_at: string;
  source: { status: LabSourceStatus; reason: string };
  pack: LabPack | null;
}

export const NO_SOURCE_REASON =
  "NO LIVE SOURCE YET — lab run packs are not published to a store Mission Control reads. Open a run-pack.json from this computer to look at one.";

const CACHE_MS = 4_000;
let cached: { at: number; body: LabSnapshot } | null = null;

function build(now: number): LabSnapshot {
  return { generated_at: new Date(now).toISOString(), source: { status: "no_source", reason: NO_SOURCE_REASON }, pack: null };
}

/** Test hook: drop the module cache so each case builds fresh. */
export function _resetLabCache(): void {
  cached = null;
}

export async function getLabSnapshot(now: number = Date.now()): Promise<LabSnapshot> {
  if (!cached || now - cached.at > CACHE_MS) cached = { at: now, body: build(now) };
  return cached.body;
}
