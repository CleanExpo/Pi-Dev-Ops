/**
 * RA-8864: a project with no usable scan has no score on any screen.
 *
 * The projects page showed 100/100 with a green dot for projects whose four
 * columns read "not scanned", and averaged that 100 into "avg 100/100".
 * HealthGrid did the same. The backend now sends overall_health: null for
 * these rows; older deploys sent 100 with scores {}. Both must read as unscanned.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const fetchProxyJSON = vi.fn<(path: string, init?: unknown) => Promise<unknown>>();
vi.mock("@/lib/pi-ceo-fetch", () => ({
  fetchProxyJSON: (path: string, init?: unknown) => fetchProxyJSON(path, init),
}));

import ProjectsPage from "@/app/(main)/projects/page";
import HealthGrid from "@/components/control/HealthGrid";
import { averageObservedScore, observedScanScore } from "@/lib/control/scan-score";
import { isProjectList } from "@/lib/boards/sources/validate-proxy";
import { scoredProjects } from "@/lib/boards/views/shapes";

const base = { repo: "CleanExpo/X", findings_count: {}, deployments: {} };
const NEW_UNSCANNED = { ...base, project_id: "carsi", overall_health: null, scores: {} };
const OLD_UNSCANNED = { ...base, project_id: "synthex", overall_health: 100, scores: {} };
const CRASHED = { ...base, project_id: "ato", overall_health: 100, scores: {}, scan_errors: { security: "git clone failed" } };
const MEASURED = { ...base, project_id: "restoreassist", overall_health: 40, scores: { security: 40 } };
const ROWS = [NEW_UNSCANNED, OLD_UNSCANNED, CRASHED, MEASURED];

afterEach(() => { cleanup(); fetchProxyJSON.mockReset(); });

describe("observedScanScore (one rule for every screen)", () => {
  it.each([[NEW_UNSCANNED, null], [OLD_UNSCANNED, null], [CRASHED, null], [MEASURED, 40]])("%o -> %s", (row, want) => {
    expect(observedScanScore(row)).toBe(want);
  });
  it("averages only measured projects, and has no average when none is measured", () => {
    expect(averageObservedScore(ROWS)).toBe(40);
    expect(averageObservedScore([NEW_UNSCANNED, OLD_UNSCANNED])).toBeNull();
  });
  it("the board feed accepts a null score and the board ranks it unscored", () => {
    expect(isProjectList(ROWS)).toBe(true);
    expect(isProjectList([{ ...MEASURED, overall_health: "40" }])).toBe(false);
    expect(scoredProjects(ROWS)?.map((p) => p.score)).toEqual([40, null, null, null]);
  });
});

describe("Projects page", () => {
  it("shows no 100/100 for unscanned projects and averages only the measured one", async () => {
    fetchProxyJSON.mockResolvedValue(ROWS);
    render(<ProjectsPage />);
    expect(await screen.findByText("avg 40/100")).toBeTruthy();
    expect(screen.getByText("40/100")).toBeTruthy();
    expect(screen.queryByText("100/100")).toBeNull();
    expect(screen.queryByText("null/100")).toBeNull();
  });
});

describe("HealthGrid", () => {
  it("labels unscanned projects as not scanned instead of a score", async () => {
    fetchProxyJSON.mockResolvedValue(ROWS);
    render(<HealthGrid />);
    expect(await screen.findByRole("button", { name: "restoreassist health 40 out of 100" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "carsi not scanned" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "synthex not scanned" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "ato scan failed" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /health 100 out of 100/ })).toBeNull();
  });
});
