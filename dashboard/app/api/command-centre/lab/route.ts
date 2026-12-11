// GET /api/command-centre/lab — Nexus Simulation Lab snapshot (the latest run pack).
//
// Session-gated: proxy.ts refuses every /api path without a dashboard session unless
// lib/api-auth-policy.ts lists it as public, and this one is not listed.
//
// Read-only. Today it always answers source "no_source" with pack null, because no store
// Mission Control reads holds run packs yet (see lib/lab/source.ts). The browser compares
// `generated_at` to its own clock, so a stuck cache cannot pass for a live answer.

import { getLabSnapshot } from "@/lib/lab/source";

export const dynamic = "force-dynamic";
export const runtime = "nodejs";

export async function GET(): Promise<Response> {
  return Response.json(await getLabSnapshot(), { status: 200, headers: { "Cache-Control": "no-store" } });
}
