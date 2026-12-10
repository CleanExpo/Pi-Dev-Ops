/**
 * The live honesty check ("2-no-hidden-refusals") is only as good as its
 * recorder. The proxy answers a failed read with HTTP 200 plus
 * X-Upstream-Status, so a recorder that only looks at the status misses it.
 */
import type { Page } from "@playwright/test";
import { describe, expect, it } from "vitest";
import { collectFailures } from "../e2e-live/live-session";

const ORIGIN = "https://dash.example";

interface Reply {
  path: string;
  status: number;
  // Playwright's Response.headers() reports lower-case names.
  headers?: Record<string, string>;
  origin?: string;
}

function record(...replies: Reply[]) {
  let emit: (res: unknown) => void = () => {
    throw new Error("collectFailures never subscribed to responses");
  };
  const page = {
    on: (event: string, handler: (res: unknown) => void) => {
      if (event === "response") emit = handler;
    },
  } as unknown as Page;
  const failures = collectFailures(page, ORIGIN);
  for (const reply of replies) {
    emit({
      url: () => `${reply.origin ?? ORIGIN}${reply.path}`,
      status: () => reply.status,
      headers: () => reply.headers ?? {},
    });
  }
  return failures;
}

describe("collectFailures", () => {
  it("records a 200 that is a proxy placeholder, naming the upstream status", () => {
    const failures = record({ path: "/api/pi-ceo/api/sessions", status: 200, headers: { "x-upstream-status": "502" } });
    expect(failures).toEqual([{ url: `${ORIGIN}/api/pi-ceo/api/sessions`, status: 200, upstreamStatus: "502" }]);
  });

  it("ignores a real 200", () => {
    expect(record({ path: "/api/pi-ceo/api/sessions", status: 200, headers: { "content-type": "application/json" } })).toEqual([]);
  });

  // /api/kill-switch and /api/curator-proposals stamp the header on healthy
  // reads too, carrying the backend's 200.
  it("ignores a marked 200 whose upstream status is a success", () => {
    expect(record({ path: "/api/kill-switch", status: 200, headers: { "x-upstream-status": "200" } })).toEqual([]);
  });

  it("still records 4xx and 5xx responses as before", () => {
    expect(record({ path: "/a", status: 400 }, { path: "/b", status: 502 })).toEqual([
      { url: `${ORIGIN}/a`, status: 400 },
      { url: `${ORIGIN}/b`, status: 502 },
    ]);
  });

  it("still ignores other origins, marked or not", () => {
    const elsewhere = "https://other.example";
    expect(
      record(
        { path: "/a", status: 500, origin: elsewhere },
        { path: "/b", status: 200, origin: elsewhere, headers: { "x-upstream-status": "502" } },
      ),
    ).toEqual([]);
  });
});
