/**
 * Chat and the weekly analysis both need a Claude login that the deployed
 * dashboard cannot have under the subscription-only policy. They must say so
 * instead of accepting work that can only fail.
 */
import { readFileSync } from "node:fs";
import { randomBytes } from "node:crypto";
import { resolve } from "node:path";
import { cleanup, render, screen } from "@testing-library/react";
import { NextRequest } from "next/server";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import ChatPage from "../app/(main)/chat/page";
import { GET } from "../app/api/cron/analyze/route";

// Repos ARE configured, so the old route would try to start an analysis.
vi.mock("@/lib/supabase/settings", () => ({
  getSettings: async () => ({ cronRepos: ["owner/repo"] }),
}));

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {};
});

afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("Chat page", () => {
  it("disables the message box and SEND, and says why", () => {
    render(<ChatPage />);
    expect((screen.getByRole("textbox") as HTMLTextAreaElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "SEND" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByRole("status").textContent).toMatch(/chat is switched off.*subscription/i);
  });
});

describe("weekly analysis cron", () => {
  it("answers 'disabled by the subscription-only policy' and starts nothing", async () => {
    const secret = randomBytes(16).toString("hex");
    vi.stubEnv("CRON_SECRET", secret);
    const fetchMock = vi.fn(async () => new Response("{}"));
    vi.stubGlobal("fetch", fetchMock);

    const res = await GET(
      new NextRequest("https://pi.invalid/api/cron/analyze", { headers: { authorization: `Bearer ${secret}` } }),
    );

    expect(res.status).toBe(200);
    expect(await res.json()).toMatchObject({
      disabled: true,
      skipped: true,
      reason: expect.stringMatching(/disabled by the subscription-only policy/i),
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("is no longer scheduled", () => {
    const config = JSON.parse(readFileSync(resolve(__dirname, "../vercel.json"), "utf8")) as {
      crons?: Array<{ path: string }>;
    };
    expect((config.crons ?? []).map((c) => c.path)).not.toContain("/api/cron/analyze");
  });
});
