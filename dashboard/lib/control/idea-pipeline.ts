export const IDEA_VERDICTS = ["PROMOTE", "BACKLOG", "PARK", "KILL"] as const;

export type IdeaVerdict = (typeof IDEA_VERDICTS)[number];

export interface IdeaPacket {
  idea_id: string;
  text: string;
  source: string;
  status: string;
  verdict: string | null;
  recommended_verdict: string;
  go_at: string | null;
  executed: boolean;
  execution_requested?: boolean;
  north_star_fit: { label: string; score: number | null; rationale: string; source_revision?: string };
  effort_vs_impact: { effort: string; impact: string; rationale: string };
  directive: { label: string; rationale: string };
  displacement: { would_displace: string; rationale: string };
  judge: { score: number | null; decision: string; note?: string };
  spm: { problem: string; desired_outcome: string; out_of_scope: string };
  /** Set when a mesh node reviewed this idea from an idea:plan Linear ticket. */
  linear_id?: string;
  /** The node's gs-autoplan Board packet, markdown shown as plain text. */
  plan_packet_md?: string | null;
  /** RA-9121: the project bound at GO. The job is filed there and nowhere else. */
  project?: ProjectChoice | null;
}

/** RA-9121: a registry project GO may bind (both Linear ids, not hands-off). */
export interface ProjectChoice {
  id: string;
  repo: string;
}

/** RA-9121: where filing stands. "unconfirmed" means Linear may hold the job already. */
export interface Filing {
  state: "not_started" | "filed" | "unconfirmed" | "refused" | string;
  reason: string;
  at: string | null;
}

/** RA-9121: a GO'd idea with no job yet, read from the packet store. */
export interface UnfiledIdea {
  idea_id: string;
  text: string;
  go_at: string | null;
  project: ProjectChoice | null;
  filing: Filing;
  filing_started: boolean;
  /** Approved under the code before RA-9121: never filed automatically, hand check only. */
  legacy_blocked: boolean;
  /** A ticket the old code recorded, named for the hand check; never vouched for. */
  legacy_ticket?: string | null;
}

export function filingLabel(filing: Filing): string {
  if (filing.state === "unconfirmed") return `Filing unconfirmed: ${filing.reason}`;
  if (filing.state === "refused") return `No job filed: ${filing.reason}`;
  if (filing.state === "filed") return "Job filed";
  return "Waiting to be filed";
}

/** Defensive read of the RA-9121 fields: an older backend sends neither. */
export function projectChoices(snapshot: IdeaSnapshot | null | undefined): ProjectChoice[] {
  const rows = snapshot?.projects;
  return Array.isArray(rows)
    ? rows.filter((row) => row && typeof row.id === "string" && typeof row.repo === "string")
    : [];
}

export function unfiledIdeas(snapshot: IdeaSnapshot | null | undefined): UnfiledIdea[] {
  const rows = snapshot?.unfiled;
  return Array.isArray(rows)
    ? rows.filter((row) => row && typeof row.idea_id === "string" && row.filing && typeof row.filing.state === "string")
    : [];
}

export interface IdeaSnapshot {
  intake: string;
  north_star: string;
  awaiting: number;
  packet: IdeaPacket | null;
  verdicts: string[];
  go_required: boolean;
  executed: boolean;
  projects?: ProjectChoice[];
  unfiled?: UnfiledIdea[];
}

export interface IdeaPipelinePayload {
  snapshot: IdeaSnapshot;
  packets?: IdeaPacket[];
}

export function canAuthorizeGo(packet: IdeaPacket | null): boolean {
  return Boolean(packet && packet.verdict === "PROMOTE" && !packet.go_at);
}

export function disposeFeedback(verdict: string): string {
  if (verdict === "PROMOTE") {
    return "Parked as PROMOTE. Nothing has started. Press GO if this should be allowed to run later.";
  }
  return `Recorded as ${verdict}. Nothing has started.`;
}
