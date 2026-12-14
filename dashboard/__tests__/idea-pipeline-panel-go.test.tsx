import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, cleanup, fireEvent, waitFor } from "@testing-library/react";
import IdeaPipelinePanel from "@/components/control/IdeaPipelinePanel";
import { mockFetch, packet, promoted, snapshot } from "./idea-pipeline-panel-fixtures";

// RA-9121: GO binds a project and files exactly one job; failures stay visible.
describe("Idea pipeline GO and filing", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    cleanup();
  });

  it("RA-9121: GO needs a chosen project, then files one job there and shows it", async () => {
    let current = snapshot({ packet: promoted(), awaiting: 0 });
    const posts: { path: string; body: unknown }[] = [];
    mockFetch((url, init) => {
      if (init?.method !== "POST") return current;
      const path = url.replace("/api/pi-ceo/api/idea-pipeline", "");
      posts.push({ path, body: JSON.parse(String(init.body)) });
      if (path === "/go") {
        current = snapshot({ packet: packet({ ...promoted(), go_at: "2026-12-14T00:00:00Z" }), awaiting: 0 });
        return { packet: current.snapshot.packet, go: true };
      }
      return { linear_ticket: { identifier: "RA-9001", url: "u" }, project: { id: "unite-group" } };
    });
    render(<IdeaPipelinePanel />);
    fireEvent.click(await screen.findByText(/Board packet/));
    const go = (await screen.findByRole("button", { name: "GO" })) as HTMLButtonElement;
    expect(go.disabled).toBe(true);
    fireEvent.change(screen.getByRole("combobox", { name: /Project for this job/ }), { target: { value: "unite-group" } });
    await waitFor(() => expect(go.disabled).toBe(false));
    fireEvent.click(go);
    expect(await screen.findByText(/RA-9001 filed in unite-group/)).toBeTruthy();
    expect(posts.map((row) => row.path)).toEqual(["/go", "/execute"]);
    expect(posts[0].body).toEqual({ idea_id: "idea-abc123def456", project: "unite-group" });
    expect(posts[1].body).toEqual({ idea_id: "idea-abc123def456" });
  });

  it("RA-9121: a failed filing shows the server's reason, never that a job exists", async () => {
    mockFetch((url, init) => {
      if (init?.method !== "POST") return snapshot({ packet: promoted(), awaiting: 0 });
      if (url.endsWith("/go")) return { packet: promoted(), go: true };
      return new Response(JSON.stringify({
        detail: "GO recorded for unite-group. Filing unconfirmed: Linear did not confirm the job.",
      }), { status: 409 });
    });
    render(<IdeaPipelinePanel />);
    fireEvent.click(await screen.findByText(/Board packet/));
    fireEvent.change(await screen.findByRole("combobox", { name: /Project for this job/ }), { target: { value: "unite-group" } });
    fireEvent.click(screen.getByRole("button", { name: "GO" }));
    expect(await screen.findByText(/Filing unconfirmed/)).toBeTruthy();
    expect(screen.queryByText(/filed in unite-group/)).toBeNull();
  });

  it("RA-9121 review: a project chosen for one idea never carries to the next idea", async () => {
    let current = snapshot({ packet: promoted(), awaiting: 0 });
    const goBodies: unknown[] = [];
    mockFetch((url, init) => {
      if (init?.method !== "POST") return current;
      if (url.endsWith("/go")) goBodies.push(JSON.parse(String(init.body)));
      current = snapshot({ packet: packet({ ...promoted(), idea_id: "idea-ffff00001111", text: "Second idea" }), awaiting: 0 });
      return { linear_ticket: { identifier: "RA-9001" }, project: { id: "unite-group" }, packet: promoted() };
    });
    render(<IdeaPipelinePanel />);
    fireEvent.click(await screen.findByText(/Board packet/));
    fireEvent.change(await screen.findByRole("combobox", { name: /Project for this job/ }), { target: { value: "unite-group" } });
    fireEvent.click(screen.getByRole("button", { name: "GO" }));
    expect(await screen.findByText(/Second idea/)).toBeTruthy();
    const select = screen.getByRole("combobox", { name: /Project for this job/ }) as HTMLSelectElement;
    expect(select.value).toBe("");
    expect((screen.getByRole("button", { name: "GO" }) as HTMLButtonElement).disabled).toBe(true);
    expect(goBodies).toHaveLength(1);
  });

  it("RA-9121 review: a filing failure stays on screen after the next refresh", async () => {
    let polls = 0;
    mockFetch((url, init) => {
      if (init?.method !== "POST") {
        polls += 1;
        return snapshot({ packet: promoted(), awaiting: 0 });
      }
      if (url.endsWith("/go")) return { packet: promoted(), go: true };
      return new Response("bad gateway", { status: 502 });
    });
    render(<IdeaPipelinePanel />);
    fireEvent.click(await screen.findByText(/Board packet/));
    fireEvent.change(await screen.findByRole("combobox", { name: /Project for this job/ }), { target: { value: "unite-group" } });
    const before = polls;
    fireEvent.click(screen.getByRole("button", { name: "GO" }));
    await waitFor(() => expect(polls).toBeGreaterThan(before));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.getByText(/HTTP 502/)).toBeTruthy();
  });

  it("RA-9121: an unfiled GO survives a reload and Retry calls execute once", async () => {
    const posts: string[] = [];
    mockFetch((url, init) => {
      if (init?.method === "POST") {
        posts.push(url);
        return { linear_ticket: { identifier: "RA-9002", url: "u" }, project: { id: "unite-group" } };
      }
      return snapshot({
        packet: null, awaiting: 0,
        unfiled: [{
          idea_id: "idea-0000aaaa1111", text: "Add a project selector", go_at: "2026-12-14T00:00:00Z",
          project: { id: "unite-group", repo: "CleanExpo/unite-group" },
          filing: { state: "unconfirmed", reason: "Linear did not confirm the job", at: null },
          filing_started: true, legacy_blocked: false,
        }],
      });
    });
    render(<IdeaPipelinePanel />);
    expect(await screen.findByText(/Add a project selector/)).toBeTruthy();
    expect(screen.getByText(/Filing unconfirmed/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Retry filing/ }));
    expect(await screen.findByText(/RA-9002 filed in unite-group/)).toBeTruthy();
    expect(posts).toEqual(["/api/pi-ceo/api/idea-pipeline/execute"]);
  });

  it("RA-9121 ruling: an old-code approval is never filed from the panel, only named for a hand check", async () => {
    mockFetch(() => snapshot({
      packet: null, awaiting: 0,
      unfiled: [
        { idea_id: "idea-0000bbbb2222", text: "Old idea one", go_at: "2026-12-01T00:00:00Z", project: null,
          filing: { state: "not_started", reason: "", at: null }, filing_started: false, legacy_blocked: true },
        { idea_id: "idea-0000cccc3333", text: "Old idea two", go_at: "2026-12-01T00:00:00Z", project: null,
          filing: { state: "not_started", reason: "", at: null }, filing_started: false, legacy_blocked: true,
          legacy_ticket: "RA-7000" },
        { idea_id: "idea-0000dddd4444", text: "Unmarked row", go_at: "2026-12-01T00:00:00Z", project: null,
          filing: { state: "not_started", reason: "", at: null }, filing_started: false, legacy_blocked: false },
      ],
    }));
    render(<IdeaPipelinePanel />);
    expect(await screen.findByText(/Old idea one/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Retry filing|Choose project and file/ })).toBeNull();
    expect(screen.getAllByText(/Check Linear by hand/)).toHaveLength(3);
    expect(screen.getByText(/the old code recorded RA-7000/)).toBeTruthy();
  });

});
