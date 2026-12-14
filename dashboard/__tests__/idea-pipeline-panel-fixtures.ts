import { vi } from "vitest";

export function packet(overrides: Record<string, unknown> = {}) {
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

export function snapshot(overrides: Record<string, unknown> = {}) {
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

export function mockFetch(handler: (url: string, init?: RequestInit) => unknown) {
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

export const promoted = () => packet({ status: "disposed", verdict: "PROMOTE" });
