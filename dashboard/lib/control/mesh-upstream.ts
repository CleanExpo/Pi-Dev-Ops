/**
 * Server-only access to the Railway mesh snapshot (GET /api/mesh/fleet).
 *
 * The endpoint is secret-bearing (X-Pi-CEO-Secret), so only dashboard server routes
 * call this; the browser never holds the secret. A failed read returns `{ ok: false }`
 * with the cause — callers must render that as unavailable, never as an empty fleet.
 */

export function meshSecret(): string {
  // TAO_FLEET_READ_SECRET is read-only and accepted by the fleet snapshot alone (RA-7846);
  // the other two are the write-capable shared secret and stay as fallbacks.
  return (
    process.env.TAO_FLEET_READ_SECRET ||
    process.env.TAO_INTERNAL_WEBHOOK_SECRET ||
    process.env.TAO_WEBHOOK_SECRET ||
    ""
  ).trim();
}

export function ceoBase(): string {
  return (process.env.RAILWAY_URL ?? process.env.PI_CEO_URL ?? "").replace(/\/$/, "").trim();
}

export type MeshRead = { ok: true; body: unknown } | { ok: false; reason: string };

// Every reason keeps the words "upstream unreachable": the live suite's outage check
// (e2e-live/page-state.ts OUTAGE_TEXT) looks for them, so a cause can be added but an
// outage can never be reworded out of its sight.
function failed(cause: string): MeshRead {
  return { ok: false, reason: `upstream unreachable (${cause})` };
}

function httpCause(status: number): string {
  if (status === 401 || status === 403) return `HTTP ${status}: the server refused the fleet read key`;
  return `HTTP ${status}`;
}

export async function readMeshFleet(base: string, secret: string): Promise<MeshRead> {
  let res: Response;
  try {
    res = await fetch(`${base}/api/mesh/fleet`, {
      headers: { "X-Pi-CEO-Secret": secret },
      signal: AbortSignal.timeout(8_000),
      cache: "no-store",
    });
  } catch (err) {
    return failed((err as { name?: unknown } | null)?.name === "TimeoutError" ? "no answer in 8 s" : "no connection");
  }
  if (!res.ok) return failed(httpCause(res.status));
  try {
    return { ok: true, body: await res.json() };
  } catch {
    return failed("the answer was not JSON");
  }
}
