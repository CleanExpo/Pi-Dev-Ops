import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, cleanup, fireEvent, waitFor } from "@testing-library/react";
import IdeaPipelinePanel from "@/components/control/IdeaPipelinePanel";
import { canAuthorizeGo, disposeFeedback } from "@/lib/control/idea-pipeline";

function packet(overrides: Record<string, unknown> = {}) {
  return {
    idea_id: "idea-abc123def456",
    text: "Teach shop owners to film short self-paced lessons.",
    source: "phill",
    status: "awaiting_dispose",
    verdict: null,
    recommended_verdict: "PROMOTE",
    go_at: null,
    executed: false,
    north_star_fit: { label: "strong", score: 0.75, rationale: "Matched teach, owners." },
    effort_vs_impact: { effort: "medium", impact: "high", rationale: "Fit is high." },
    directive: { label: "Self-paced learning, not a live class", rationale: "Serves learning." },
    displacement: { would_displace: "This week's Board slot", rationale: "No rival." },
    judge: { score: 78, decision: "APPROVE_EXPERIMENT" },
    spm: {
      problem: "Teach shop owners",
      desired_outcome: "One-word dispose",
      out_of_scope: "Auto-starting the machine spec pipeline or any paid fallback.",
    },
    ...overrides,
  };
}

function snapshot(overrides: Record<string, unknown> = {}) {
  return {
    snapshot: {
      intake: "IDEAS.md",
      north_star: "Build a group of businesses, people and systems that earn trust when conditions are hardest.",
      awaiting: 1,
      packet: packet(),
      verdicts: ["BACKLOG", "KILL", "PARK", "PROMOTE"],
      go_required: true,
      executed: false,
      projects: [
        { id: "pi-dev-ops", repo: "CleanExpo/Pi-Dev-Ops" },
        { id: "unite-group", repo: "CleanExpo/unite-group" },
      ],
      unfiled: [],
      ...overrides,
    },
  };
}

function mockFetch(handler: (url: string, init?: RequestInit) => unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const payload = handler(url, init);
      if (payload instanceof Response) return payload;
      return new Response(JSON.stringify(payload), { status: 200 });
    }),
  );
}

const promoted = () => packet({ status: "disposed", verdict: "PROMOTE" });

describe("Idea pipeline Board packet", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    cleanup();
  });

  it("LOADED: renders a waiting packet and the four dispose words", async () => {
    mockFetch(() => snapshot());
    render(<IdeaPipelinePanel />);
    fireEvent.click(await screen.findByText(/Board packet · awaiting_dispose/));
    expect(await screen.findByText(/Teach shop owners/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "PROMOTE" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "BACKLOG" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "PARK" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "KILL" })).toBeTruthy();
    expect((screen.getByRole("button", { name: "GO" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("marks an earlier North Star packet as requiring re-examination", async () => {
    mockFetch(() => snapshot());
    render(<IdeaPipelinePanel />);
    fireEvent.click(await screen.findByText(/Board packet · awaiting_dispose/));
    expect(await screen.findByText(/Legacy packet under an earlier North Star/)).toBeTruthy();
    expect(screen.queryByText(/Judge 78 APPROVE_EXPERIMENT/)).toBeNull();
  });

  it("EMPTY: empty intake shows the direct idea composer", async () => {
    mockFetch(() => snapshot({ awaiting: 0, packet: null }));
    render(<IdeaPipelinePanel />);
    expect(await screen.findByText("0 waiting for a decision")).toBeTruthy();
    expect(screen.getByRole("textbox", { name: "New idea" })).toBeTruthy();
  });

  it("ERROR: a failed read says the pipeline could not be read, not that nothing is waiting", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ error: "down" }), { status: 502 })));
    render(<IdeaPipelinePanel />);
    expect(await screen.findByText("Mission Control could not read the idea pipeline.")).toBeTruthy();
    expect(screen.queryByText(/waiting for a decision/)).toBeNull();
  });

  it("PROMOTE then GO updates the screen and does not claim a start", async () => {
    let current = snapshot();
    mockFetch((url, init) => {
      if (url.includes("/dispose") && init?.method === "POST") {
        current = snapshot({
          packet: packet({ status: "disposed", verdict: "PROMOTE" }),
          awaiting: 0,
        });
        return { packet: current.snapshot.packet, executed: false };
      }
      if (url.includes("/go") && init?.method === "POST") {
        current = snapshot({
          packet: packet({
            status: "disposed",
            verdict: "PROMOTE",
            go_at: "2026-09-13T00:00:00Z",
          }),
          awaiting: 0,
        });
        return { packet: current.snapshot.packet, executed: false, go: true };
      }
      return current;
    });
    render(<IdeaPipelinePanel />);
    fireEvent.click(await screen.findByText(/Board packet · awaiting_dispose/));
    await screen.findByText(/Teach shop owners/);
    fireEvent.click(screen.getByRole("button", { name: "PROMOTE" }));
    expect(await screen.findByText(/Nothing has started/)).toBeTruthy();
    const go = screen.getByRole("button", { name: "GO" }) as HTMLButtonElement;
    fireEvent.change(await screen.findByRole("combobox", { name: /Project for this job/ }), { target: { value: "pi-dev-ops" } });
    await waitFor(() => expect(go.disabled).toBe(false));
    fireEvent.click(go);
    expect(await screen.findByText(/GO is on the record/)).toBeTruthy();
    expect(screen.queryByText(/build started/i)).toBeNull();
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

  it("RA-9121: an old GO with no project asks for one; a blocked one sends Phill to Linear", async () => {
    mockFetch(() => snapshot({
      packet: null, awaiting: 0,
      unfiled: [
        { idea_id: "idea-0000bbbb2222", text: "Old idea one", go_at: "2026-12-01T00:00:00Z", project: null,
          filing: { state: "not_started", reason: "", at: null }, filing_started: false, legacy_blocked: false },
        { idea_id: "idea-0000cccc3333", text: "Old idea two", go_at: "2026-12-01T00:00:00Z", project: null,
          filing: { state: "not_started", reason: "", at: null }, filing_started: false, legacy_blocked: true },
      ],
    }));
    render(<IdeaPipelinePanel />);
    expect(await screen.findByText(/Old idea one/)).toBeTruthy();
    expect(screen.getAllByRole("button", { name: /Choose project and file/ })).toHaveLength(1);
    expect(screen.getByText(/Check Linear by hand/)).toBeTruthy();
  });

  it("submits an idea through the existing intake and clears the composer", async () => {
    let current = snapshot({ awaiting: 0, packet: null });
    const requests: { url: string; init?: RequestInit }[] = [];
    mockFetch((url, init) => {
      if (url.endsWith("/intake") && init?.method === "POST") {
        requests.push({ url, init });
        current = snapshot();
        return { packet: current.snapshot.packet };
      }
      return current;
    });
    render(<IdeaPipelinePanel />);
    fireEvent.change(screen.getByRole("textbox", { name: "New idea" }), { target: { value: "Add a project evidence view" } });
    fireEvent.click(screen.getByRole("button", { name: /Drop idea/ }));
    await waitFor(() => expect(requests).toHaveLength(1));
    expect(requests[0].url).toBe("/api/pi-ceo/api/idea-pipeline/intake");
    expect(JSON.parse(String(requests[0].init?.body))).toEqual({ text: "Add a project evidence view", source: "phill" });
    expect(await screen.findByText("Idea captured. Board packet is ready.")).toBeTruthy();
    expect((screen.getByRole("textbox", { name: "New idea" }) as HTMLTextAreaElement).value).toBe("");
  });
});

describe("idea-pipeline helpers", () => {
  it("checks 1,000 varied Board packets before enabling GO", () => {
    const verdicts = ["PROMOTE", "BACKLOG", "PARK", "KILL", null];
    for (let index = 0; index < 1000; index++) {
      const verdict = verdicts[index % verdicts.length];
      const go_at = index % 2 ? null : `2026-09-29T00:${String(index % 60).padStart(2, "0")}:00Z`;
      const candidate = packet({ idea_id: `idea-${index}`, verdict, go_at });
      expect(canAuthorizeGo(candidate)).toBe(verdict === "PROMOTE" && !go_at);
    }
  });

  it("GO is only legal after PROMOTE", () => {
    expect(canAuthorizeGo(packet({ verdict: "PROMOTE" }))).toBe(true);
    expect(canAuthorizeGo(packet({ verdict: "KILL" }))).toBe(false);
    expect(canAuthorizeGo(packet({ verdict: "PROMOTE", go_at: "now" }))).toBe(false);
    expect(disposeFeedback("PROMOTE")).toMatch(/Nothing has started/);
    expect(disposeFeedback("KILL")).toMatch(/KILL/);
  });
});
