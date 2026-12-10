// app/api/pi-ceo/[...path]/route.ts
// Proxy route: forwards requests to the Pi CEO FastAPI server.
// Handles auth transparently — clients never see Pi CEO credentials.
// SSE paths (/api/sessions/*/logs and /api/sessions/*/stream) are streamed without timeout.

import { requestHasValidSession } from "@/lib/auth-secret";
import { allowed } from "@/lib/pi-ceo-proxy-allowlist";
import {
  PROXY_LOGIN_MS,
  proxyAbortPayload,
  proxyTimeoutMs,
} from "@/lib/pi-ceo-proxy-timeout";

export const maxDuration = 120;

const PI_CEO_URL = (process.env.PI_CEO_URL ?? "http://127.0.0.1:7777").replace(/\/$/, "");
const PI_CEO_PASSWORD = process.env.PI_CEO_PASSWORD ?? "";

const SSE_PATH_RE = /^\/api\/sessions\/[^/]+\/(?:logs(?:\/stream)?|stream)(?:\?|$)/;

// Module-level cookie cache — login once, reuse until 401
let _cookie: string | null = null;

function quietFallback(path: string, error: string, upstreamStatus = 502): Response {
  const now = new Date().toISOString();
  const headers = {
    "Content-Type": "application/json",
    "X-Upstream-Status": String(upstreamStatus),
  };

  // Health is the one read whose whole answer is "is it up?", so a failure keeps a
  // failing status. No swarm fields: nothing observed them.
  if (path === "/health" || path === "/api/health") {
    return Response.json({ status: "unreachable", error }, { status: upstreamStatus, headers });
  }

  if (path === "/api/sessions") {
    return Response.json([], { status: 200, headers });
  }

  if (path === "/api/projects/health") {
    return Response.json([], { status: 200, headers });
  }

  if (path === "/api/mission-control/live") {
    return Response.json(
      {
        ts: now,
        // `hourly` is the backend's key. The fallback used to emit `hourly_24h`,
        // and the panel followed the fallback rather than the backend.
        throughput: { hourly: Array.from({ length: 24 }, () => 0) },
        active_sessions: [],
        recent_completions: [],
        queue: {
          urgent: 0,
          high: 0,
          next_issue_id: null,
          next_issue_title: error,
        },
        pulse: {
          last_at: null,
          comments_today: 0,
          pulse_issue_id: null,
        },
        observability: {
          source: "proxy_fallback",
          ok: false,
          fully_observed: false,
          red_components: ["pi_ceo_backend"],
          degraded_components: [],
          actions: [
            {
              component: "pi_ceo_backend",
              status: "red",
              ok: false,
              observed: false,
              owner: "Senior PM",
              severity: "high",
              next_action: "Restore Pi-CEO backend reachability before trusting Mission Control telemetry.",
              evidence_required: ["proxy route returns backend mission-control payload"],
              detail: error,
            },
          ],
        },
        // RA-7539: backend unreachable ≠ Nexus One shipped. Keep the synthetic
        // contract visible and fail-closed so a down proxy never looks ready.
        nexus_one: {
          lineage: "SYNTHETIC",
          excluded_from_real_acceptance: true,
          registered: false,
          ready: false,
          shipped: false,
          worker_enrolled: false,
          max_subscription_only: true,
          windows_policy: "review_only",
        },
        error,
      },
      { status: 200, headers },
    );
  }

  if (path.startsWith("/api/routines")) {
    return Response.json({ runs: [], total: 0, error }, { status: 200, headers });
  }

  return Response.json({ error }, { status: 200, headers });
}

async function getAuthCookie(): Promise<string | null> {
  if (_cookie) return _cookie;
  try {
    const res = await fetch(`${PI_CEO_URL}/api/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: PI_CEO_PASSWORD }),
      signal: AbortSignal.timeout(PROXY_LOGIN_MS),
    });
    if (!res.ok) return null;
    const setCookie = res.headers.get("set-cookie");
    if (!setCookie) return null;
    _cookie = setCookie.split(";")[0]; // "tao_session=<token>"
    return _cookie;
  } catch {
    return null;
  }
}

async function proxyRequest(method: string, path: string, body?: string): Promise<Response> {
  let cookie = await getAuthCookie();
  if (!cookie) {
    if (method === "GET") {
      return quietFallback(path, "Pi CEO server unreachable or wrong password");
    }
    return Response.json({ error: "Pi CEO server unreachable or wrong password" }, { status: 502 });
  }

  const headers: Record<string, string> = {
    Cookie: cookie,
    "Content-Type": "application/json",
  };

  const upstream = `${PI_CEO_URL}${path}`;
  const timeoutMs = proxyTimeoutMs(path);

  // Default 25 s covers Railway cold-start (RA-1699). Goal analyze is an LLM
  // call and needs the longer window — 25 s returned 502 "unreachable" on Vercel
  // while the model was still running.
  const doFetch = () =>
    fetch(upstream, { method, headers, body, signal: AbortSignal.timeout(timeoutMs) });

  let timedOut: ReturnType<typeof proxyAbortPayload> | null = null;
  let res = await doFetch().catch((err: unknown) => {
    timedOut = proxyAbortPayload(err, path);
    return null;
  });
  if (!res) {
    const fail = timedOut ?? proxyAbortPayload(new Error("unreachable"), path);
    if (method === "GET") {
      return quietFallback(path, fail.error, fail.status);
    }
    return Response.json(
      { error: fail.error, hint: fail.hint },
      { status: fail.status },
    );
  }

  // On 401 — session cookie expired, re-login once
  if (res.status === 401) {
    _cookie = null;
    cookie = await getAuthCookie();
    if (!cookie) {
      if (method === "GET") {
        return quietFallback(path, "Pi CEO re-auth failed");
      }
      return Response.json({ error: "Pi CEO re-auth failed" }, { status: 502 });
    }
    headers.Cookie = cookie;
    res = (await doFetch().catch(() => null)) ?? res;
  }

  const data = await res.text();
  if (method === "GET" && res.status >= 400) {
    const fallback = quietFallback(path, data || `HTTP ${res.status}`, res.status);
    fallback.headers.set("X-Upstream-Status", String(res.status));
    return fallback;
  }

  return new Response(data, {
    status: res.status,
    headers: { "Content-Type": "application/json" },
  });
}

async function proxySse(path: string, clientSignal: AbortSignal): Promise<Response> {
  const cookie = await getAuthCookie();
  if (!cookie) {
    return Response.json({ error: "Pi CEO server unreachable or wrong password" }, { status: 502 });
  }

  const upstream = `${PI_CEO_URL}${path}`;
  const res = await fetch(upstream, {
    headers: { Cookie: cookie },
    signal: clientSignal,
  }).catch(() => null);

  // A refusal is not a log stream: answer it as a JSON error under its own status.
  if (res && !res.ok) {
    await res.body?.cancel();
    return Response.json(
      { error: `Pi CEO log stream failed: HTTP ${res.status}` },
      { status: res.status, headers: { "X-Upstream-Status": String(res.status) } },
    );
  }

  if (!res || !res.body) {
    return Response.json({ error: "Pi CEO server unreachable" }, { status: 502 });
  }

  // Pass the upstream ReadableStream directly to the client
  return new Response(res.body, {
    status: res.status,
    headers: {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache",
      "X-Accel-Buffering": "no",
    },
  });
}

function refuse(pathStr: string): Response {
  return new Response(
    JSON.stringify({
      error: "Upstream path not allowed",
      path: pathStr.split("?")[0],
      hint: "This proxy forwards an explicit allowlist. Add the route to ALLOWED_UPSTREAM if it is legitimate.",
    }),
    { status: 403, headers: { "content-type": "application/json" } }
  );
}

// This route logs into Pi CEO with the server's own password, so it checks the caller's session
// itself rather than trusting that proxy.ts ran. A decoded "?" or "#" inside a segment is
// refused: it would move part of the path into the upstream query string past the allowlist.
async function gate(request: Request, path: string[]): Promise<Response | null> {
  if (!(await requestHasValidSession(request))) {
    return Response.json({ error: "Unauthorized" }, { status: 401 });
  }
  if (path.some((seg) => /[?#]/.test(seg))) return refuse("/" + path.join("/"));
  return null;
}

export async function GET(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  const denied = await gate(request, path);
  if (denied) return denied;
  const url = new URL(request.url);
  const pathStr = "/" + path.join("/") + url.search;

  if (!allowed(pathStr)) return refuse(pathStr);

  if (SSE_PATH_RE.test(pathStr)) {
    return proxySse(pathStr, request.signal);
  }
  return proxyRequest("GET", pathStr);
}

export async function POST(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  const denied = await gate(request, path);
  if (denied) return denied;
  const url = new URL(request.url);
  const pathStr = "/" + path.join("/") + url.search;

  if (!allowed(pathStr)) return refuse(pathStr);

  const body = await request.text();
  return proxyRequest("POST", pathStr, body);
}
