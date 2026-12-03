/**
 * RA-8864 discovery round: a failed scan is named as failed on every screen, and
 * nothing implies measured evidence once the score is withdrawn.
 *
 * Found by the discovery sweep on 7f894acb: the board views called a crashed scan
 * "no scan yet", the projects page showed "not scanned" in the column whose scan
 * crashed, the Health grid drill-down said the project was clean, and a tile kept
 * its old trend line after its score was withdrawn.
 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const fetchProxyJSON = vi.fn<(path: string, init?: unknown) => Promise<unknown>>();
vi.mock("@/lib/pi-ceo-fetch", () => ({
  fetchProxyJSON: (path: string, init?: unknown) => fetchProxyJSON(path, init),
}));

import ProjectsPage from "@/app/(main)/projects/page";
import { PortfolioHeat, PortfolioLeaderboard } from "@/components/boards/views/metrics";
import HealthGrid from "@/components/control/HealthGrid";
import { resetSources } from "@/lib/boards/sources";
import { scoredProjects } from "@/lib/boards/views/shapes";

const base = { repo: "CleanExpo/X", findings_count: {}, deployments: {} };
const CRASHED = { ...base, project_id: "ato", overall_health: null, scores: {}, scan_errors: { security: "git clone failed" } };
const measured = (score: number) => ({ ...base, project_id: "ra", overall_health: score, scores: { security: score } });

afterEach(() => { cleanup(); resetSources(); fetchProxyJSON.mockReset(); vi.useRealTimers(); });

describe("board views", () => {
  it("carry the failure through scoredProjects", () => {
    expect(scoredProjects([CRASHED])?.[0]).toMatchObject({ score: null, failure: "security: git clone failed" });
  });

  it("label a crashed scan as failed, not as never scanned", async () => {
    fetchProxyJSON.mockResolvedValue([CRASHED]);
    render(<><PortfolioHeat /><PortfolioLeaderboard /></>);
    expect((await screen.findAllByText("scan failed")).length).toBe(2);
    expect(screen.queryByText("no scan yet")).toBeNull();
    expect(screen.queryByText("no scan")).toBeNull();
  });
});

describe("projects page", () => {
  it("marks the column whose scan crashed as failed", async () => {
    fetchProxyJSON.mockResolvedValue([CRASHED]);
    render(<ProjectsPage />);
    // Overall cell plus the Security column; the other three columns were never scanned.
    expect((await screen.findAllByText("scan failed")).length).toBe(2);
    expect(screen.getAllByText("not scanned").length).toBe(3);
  });
});

describe("Health grid", () => {
  it("never calls a project with a failed scan clean", async () => {
    fetchProxyJSON.mockImplementation(async (path: string) => (path.includes("/findings")
      ? { project_id: "ato", scans: [{ scan_type: "security", error: "git clone failed" }], findings: [], total_findings: 0, truncated: false }
      : [CRASHED]));
    render(<HealthGrid />);
    fireEvent.click(await screen.findByRole("button", { name: "ato scan failed" }));
    expect(await screen.findByText(/Scan failed, so there are no findings to show/)).toBeTruthy();
    expect(screen.queryByText(/this project is clean/)).toBeNull();
  });

  it("drops the trend line once the score is withdrawn", async () => {
    vi.useFakeTimers();
    const polls = [[measured(90)], [measured(80)], [{ ...base, project_id: "ra", overall_health: null, scores: {} }]];
    fetchProxyJSON.mockImplementation(async () => polls.length > 1 ? polls.shift() : polls[0]);
    render(<HealthGrid />);
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    await act(async () => { await vi.advanceTimersByTimeAsync(30_001); });
    expect(screen.queryByLabelText("no trend data yet")).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(30_001); });
    expect(screen.getByRole("button", { name: "ra not scanned" })).toBeTruthy();
    expect(screen.getByLabelText("no trend data yet")).toBeTruthy();
  });
});
