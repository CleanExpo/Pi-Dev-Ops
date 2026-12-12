/**
 * The lab snapshot is read by the server page (no API route: the boards rule G2 forbids new
 * ones). While no store publishes run packs, the source must say so plainly and return no
 * pack (never sample rows), and the page must stay behind the dashboard session. The session
 * case carries a positive control: a minted session is let through, so the anonymous refusal
 * is a decision and not a broken probe.
 */
import { existsSync, readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { createHmac, randomBytes } from "node:crypto";
import { NextRequest } from "next/server";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { proxy } from "../proxy";
import { _resetLabCache, getLabSnapshot, NO_SOURCE_REASON } from "@/lib/lab/source";

// Generated per run, never a literal (see kill-switch-auth.test.ts).
const PASSWORD = randomBytes(24).toString("hex");
let savedPassword: string | undefined;

beforeAll(() => {
  savedPassword = process.env.DASHBOARD_PASSWORD;
  process.env.DASHBOARD_PASSWORD = PASSWORD;
});
afterAll(() => {
  if (savedPassword === undefined) delete process.env.DASHBOARD_PASSWORD;
  else process.env.DASHBOARD_PASSWORD = savedPassword;
});
beforeEach(() => _resetLabCache());

function sessionCookie(): string {
  const issuedAt = String(Math.floor(Date.now() / 1000));
  const sig = createHmac("sha256", PASSWORD).update(issuedAt).digest("hex");
  return `pi_session=${issuedAt}.${sig}`;
}

async function through(path: string, headers: Record<string, string> = {}) {
  const res = await proxy(new NextRequest(new URL(path, "https://pi.invalid"), { headers }));
  return { status: res.status, next: res.headers.get("x-middleware-next") === "1" };
}

describe("lab snapshot source", () => {
  it("says there is no live source and returns no pack", async () => {
    const body = await getLabSnapshot();
    expect(body.source.status).toBe("no_source");
    expect(body.source.reason).toBe(NO_SOURCE_REASON);
    expect(body.source.reason).toContain("NO LIVE SOURCE YET");
    expect(body.pack).toBeNull();
    expect(Number.isFinite(Date.parse(body.generated_at))).toBe(true);
  });

  it("keeps the generated_at it was built with while cached, then rebuilds", async () => {
    const t0 = Date.parse("2026-12-12T10:00:00Z");
    const a = await getLabSnapshot(t0);
    expect((await getLabSnapshot(t0 + 3_000)).generated_at).toBe(a.generated_at);
    expect((await getLabSnapshot(t0 + 5_000)).generated_at).not.toBe(a.generated_at);
  });

  it("the page is not served without a session", async () => {
    const r = await through("/command-centre/lab");
    expect(r.next).toBe(false);
    expect([307, 308, 401]).toContain(r.status);
  });

  it("the page is not served with a forged session", async () => {
    const issuedAt = String(Math.floor(Date.now() / 1000));
    expect((await through("/command-centre/lab", { cookie: `pi_session=${issuedAt}.deadbeef` })).next).toBe(false);
  });

  it("CONTROL: the page is let through with a valid session", async () => {
    expect((await through("/command-centre/lab", { cookie: sessionCookie() })).next).toBe(true);
  });

  it("the page reads the source on the server and the lab has no API route or fetch", () => {
    const dash = path.join(__dirname, "..");
    const page = readFileSync(path.join(dash, "app/(main)/command-centre/lab/page.tsx"), "utf8");
    expect(page).toContain("getLabSnapshot()");
    expect(page).not.toMatch(/^["']use client["']/m);
    expect(existsSync(path.join(dash, "app/api/command-centre/lab"))).toBe(false);
    const lab = readdirSync(path.join(dash, "components/lab")).filter((f) => f.endsWith(".tsx"));
    expect(lab.length).toBeGreaterThan(3); // positive control: the walk found the views
    for (const f of lab) expect(readFileSync(path.join(dash, "components/lab", f), "utf8"), f).not.toMatch(/\bfetch\s*\(/);
  });
});
