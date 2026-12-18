/**
 * The fleet read must name why it failed. A refused key, a server error and a timeout
 * all showed "upstream unreachable", so 60 nightly live runs could not say which it was.
 * Every reason must still match the live suite's outage check.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { GET } from "@/app/api/mesh-fleet/route";
import { OUTAGE_TEXT } from "@/e2e-live/page-state";
import { _resetWallCache, getWallSnapshot } from "@/lib/wall/source";

function upstream(answer: () => Response | Promise<Response>): void {
  vi.stubEnv("TAO_FLEET_READ_SECRET", "test-read-key");
  vi.stubEnv("RAILWAY_URL", "http://upstream.test");
  vi.stubGlobal("fetch", vi.fn(async () => answer()));
  _resetWallCache();
}

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  _resetWallCache();
});

const CASES: ReadonlyArray<[string, () => Response, string]> = [
  ["a refused key", () => new Response("{}", { status: 401 }), "HTTP 401: the server refused the fleet read key"],
  ["a server error", () => new Response("{}", { status: 502 }), "HTTP 502"],
  ["a timeout", () => { throw new DOMException("timed out", "TimeoutError"); }, "no answer in 8 s"],
  ["no connection", () => { throw new TypeError("fetch failed"); }, "no connection"],
  ["a body that is not JSON", () => new Response("<html>", { status: 200 }), "the answer was not JSON"],
];

describe("fleet read failure reasons", () => {
  it.each(CASES)("%s is a 503 naming the cause, and still reads as an outage", async (_name, answer, cause) => {
    upstream(answer);
    const res = await GET();
    const body = await res.json();
    expect(res.status).toBe(503);
    expect(body.status).toBe("unavailable");
    expect(body.reason).toBe(`upstream unreachable (${cause})`);
    expect(body.reason).toMatch(OUTAGE_TEXT);
    expect(JSON.stringify(body)).not.toContain("test-read-key");
  });

  it.each(CASES)("%s: the wall says SOURCE BROKEN and names the cause", async (_name, answer, cause) => {
    upstream(answer);
    const snapshot = await getWallSnapshot();
    expect(snapshot.fleet.reason).toContain("SOURCE BROKEN");
    expect(snapshot.fleet.reason).toContain(cause);
  });
});
