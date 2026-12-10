/**
 * A backend failure must not leave /api/pi-ceo/[...path] looking healthy.
 *
 * - /health and /api/health used to answer 200 with `swarm_enabled: false`, a value
 *   nothing had observed.
 * - A refused log stream was relabelled `text/event-stream`.
 * - The list placeholders stay 200 on purpose: the pages tell them apart from real
 *   data by `X-Upstream-Status`, so the marker is pinned here with its reader.
 */
import { describe, it, expect, beforeAll, beforeEach, afterEach, vi } from "vitest";
import { createHmac, randomBytes } from "node:crypto";
import { fetchProxy } from "@/lib/pi-ceo-fetch";

// Generated per run, never literals (the secrets scanner cannot tell a fixture from a key).
const PASSWORD = randomBytes(24).toString("hex");

beforeAll(() => {
  process.env.DASHBOARD_PASSWORD = PASSWORD;
});

beforeEach(() => {
  vi.resetModules();
  process.env.PI_CEO_URL = "https://upstream.test";
  process.env.PI_CEO_PASSWORD = randomBytes(12).toString("hex");
});

afterEach(() => vi.unstubAllGlobals());

type Upstream = () => Promise<Response>;

function stubUpstream(reply: Upstream, loginStatus = 200) {
  vi.stubGlobal("fetch", async (input: unknown) => {
    if (String(input).endsWith("/api/login")) {
      return new Response("{}", { status: loginStatus, headers: { "set-cookie": "tao_session=t; Path=/" } });
    }
    return reply();
  });
}

const failsWith = (status: number): Upstream => async () => new Response('{"detail":"boom"}', { status });
const networkDown: Upstream = async () => { throw new TypeError("fetch failed"); };
const timesOut: Upstream = async () => { throw new DOMException("slow", "TimeoutError"); };

async function get(path: string): Promise<Response> {
  const mod = await import("../app/api/pi-ceo/[...path]/route");
  const issuedAt = String(Math.floor(Date.now() / 1000));
  const sig = createHmac("sha256", PASSWORD).update(issuedAt).digest("hex");
  const request = new Request(`https://pi.invalid/api/pi-ceo${path}`, {
    headers: { cookie: `pi_session=${issuedAt}.${sig}` },
  });
  return mod.GET(request, { params: Promise.resolve({ path: path.slice(1).split("/") }) });
}

/** Hand the proxy's own response to the browser-side reader. */
async function readThroughHelper(res: Response, path: string) {
  vi.stubGlobal("fetch", async () => res);
  return fetchProxy(path);
}

describe.each(["/health", "/api/health"])("%s failures are visible", (path) => {
  it.each([
    ["upstream 500", failsWith(500), 200, 500],
    ["upstream 404", failsWith(404), 200, 404],
    ["network down", networkDown, 200, 502],
    ["timeout", timesOut, 200, 504],
    ["login refused", failsWith(500), 401, 502],
  ] as const)("%s", async (_name, reply, loginStatus, expected) => {
    stubUpstream(reply, loginStatus);
    const res = await get(path);

    expect(res.status).toBe(expected);
    expect(res.headers.get("X-Upstream-Status")).toBe(String(expected));
    const body = await res.clone().json();
    expect(body.status).toBe("unreachable");
    expect(typeof body.error).toBe("string");
    expect(body).not.toHaveProperty("swarm_enabled");
    expect(body).not.toHaveProperty("swarm_shadow");
    expect(await readThroughHelper(res, path)).toEqual({ ok: false, reason: "unreachable", upstreamStatus: expected });
  });

  it("CONTROL: a healthy upstream passes through unmarked", async () => {
    stubUpstream(async () => Response.json({ status: "ok", swarm_enabled: true }));
    const res = await get(path);

    expect(res.status).toBe(200);
    expect(res.headers.get("X-Upstream-Status")).toBeNull();
    expect(await readThroughHelper(res, path)).toEqual({ ok: true, data: { status: "ok", swarm_enabled: true } });
  });
});

describe.each(["/api/sessions", "/api/projects/health"])("%s keeps the placeholder contract", (path) => {
  it("answers a marked empty list that the helper reads as unreachable", async () => {
    stubUpstream(failsWith(500));
    const res = await get(path);

    expect(res.status).toBe(200);
    expect(res.headers.get("X-Upstream-Status")).toBe("500");
    expect(await res.clone().json()).toEqual([]);
    expect(await readThroughHelper(res, path)).toEqual({ ok: false, reason: "unreachable", upstreamStatus: 500 });
  });
});

describe.each(["/api/sessions/abc123/logs", "/api/sessions/abc123/stream"])("stream %s", (path) => {
  it.each([401, 404, 500])("upstream %i is a JSON error, not an event stream", async (status) => {
    stubUpstream(failsWith(status));
    const res = await get(path);

    expect(res.status).toBe(status);
    expect(res.headers.get("content-type")).toContain("application/json");
    expect(res.headers.get("X-Upstream-Status")).toBe(String(status));
    expect(typeof (await res.json()).error).toBe("string");
  });

  it("network down is a 502 JSON error", async () => {
    stubUpstream(networkDown);
    const res = await get(path);

    expect(res.status).toBe(502);
    expect(res.headers.get("content-type")).toContain("application/json");
  });

  it("CONTROL: a healthy upstream still streams", async () => {
    stubUpstream(async () => new Response("data: {}\n\n", { status: 200 }));
    const res = await get(path);

    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toBe("text/event-stream");
    expect(await res.text()).toBe("data: {}\n\n");
  });
});
