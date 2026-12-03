/**
 * Projects page SCAN ALL must tell the truth about the scan request.
 *
 * It used to ignore the response, swallow every error ("ignore errors here")
 * and re-enable the button on a 2-second timer, so a refused or failed scan
 * looked exactly like a started one.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/pi-ceo-fetch", () => ({
  fetchProxyJSON: vi.fn(async () => []),
}));

import ProjectsPage from "@/app/(main)/projects/page";

describe("Projects SCAN ALL feedback", () => {
  beforeEach(() => vi.restoreAllMocks());
  afterEach(() => cleanup());

  it("shows the HTTP status when the scan request is refused", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ detail: "Not authenticated" }), { status: 401 }),
    );
    render(<ProjectsPage />);
    fireEvent.click(await screen.findByRole("button", { name: /scan all/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/401/);
  });

  it("shows a network failure instead of swallowing it", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("Failed to fetch"));
    render(<ProjectsPage />);
    fireEvent.click(await screen.findByRole("button", { name: /scan all/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/failed to fetch/i);
  });

  it("confirms a started scan", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ status: "started" }), { status: 200 }),
    );
    render(<ProjectsPage />);
    fireEvent.click(await screen.findByRole("button", { name: /scan all/i }));
    expect(await screen.findByRole("status")).toHaveTextContent(/scan started/i);
  });
});
