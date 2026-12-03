// components/control/HealthGrid.tsx — Panel 3: Pi-SEO portfolio health tiles + sparklines (RA-1092)
// RA-1100: drill-down modal with finding detail + "Fix with Claude" build trigger.
"use client";

import { useCallback, useEffect, useState } from "react";
import Sparkline from "./Sparkline";
import { FixSessionLive } from "./FixSessionLive";

export { FixSessionLive };
import { fetchProxyJSON } from "@/lib/pi-ceo-fetch";
import { useSource } from "@/lib/boards/sources";
import { averageObservedScore, observedScanScore, scanFailure, unscoredLabel } from "@/lib/control/scan-score";

interface ProjectHealth {
  project_id: string;
  repo: string;
  /** null = no usable scan (RA-8864); read it through observedScanScore only. */
  overall_health: number | null;
  scores: Record<string, number>;
  findings_count: Record<string, number>;
  deployments: Record<string, string>;
  scan_errors?: Record<string, string>;
}

/** "91", or why there is no score: the scan crashed or never ran. */
function scoreText(project: ProjectHealth, score: number | null): string {
  return score !== null ? `${score}` : unscoredLabel(project);
}

/** The crashed scans behind an empty findings list, from the tile or the drill-down read. */
function emptyFailure(project: ProjectHealth, data: FindingsResponse): string | null {
  const failed = data.scans.filter((s) => s.error).map((s) => `${s.scan_type}: ${s.error}`);
  return failed.length ? failed.join("; ") : scanFailure(project);
}

/** RA-8864: an empty list is "clean" only when a scan actually measured the project. */
function emptyFindingsText(project: ProjectHealth, data: FindingsResponse, score: number | null): string {
  if (data.error) return data.error;
  const failure = emptyFailure(project, data);
  if (failure) return `Scan failed, so there are no findings to show: ${failure}`;
  return score === null ? "No scan has run for this project yet." : "No findings: this project is clean.";
}

interface Finding {
  scan_type: string;
  severity: "critical" | "high" | "medium" | "low" | "info";
  title: string;
  description: string;
  file_path: string;
  line_number: number | null;
  auto_fixable: boolean;
}

interface FindingsResponse {
  project_id: string;
  scans: Array<{ scan_type: string; finished_at?: string; finding_count?: number; error?: string }>;
  findings: Finding[];
  total_findings: number;
  truncated: boolean;
  error?: string;
}

// Use theme-aware CSS vars so contrast stays WCAG-AA on both platinum
// (light) and zinc (dark). Globals define darker values on light theme
// (--success:#16a34a, --warning:#ca8a04, --error:#dc2626) and brighter
// ones on dark (--success:#22c55e, --warning:#eab308, --error:#ef4444).
function healthColour(score: number | null | undefined): string {
  if (score === undefined || score === null) return "var(--text-dim)";
  if (score >= 80) return "var(--success)";
  if (score >= 60) return "var(--warning)";
  return "var(--error)";
}

const SEVERITY_COLOUR: Record<Finding["severity"], string> = {
  critical: "var(--error)",
  high:     "var(--accent)",   // amber — distinct from error + theme-aware
  medium:   "var(--warning)",
  low:      "var(--text-muted)",
  info:     "var(--text-dim)",
};

// Empty state with terminal aesthetic
function EmptyState({ message }: { message: string }) {
  return (
    <div className="flex flex-col items-start gap-1 py-4 px-1 font-mono">
      <span className="text-[11px]" style={{ color: "var(--text-dim)" }}>
        <span style={{ color: "var(--accent)" }}>$ </span>
        pi-ceo health --portfolio
      </span>
      <span className="text-[11px]" style={{ color: "var(--text-muted)" }}>
        {message}
      </span>
      <span
        className="text-[10px] inline-block w-1.5 h-3 align-middle"
        style={{ background: "var(--text-dim)", animation: "pi-cursor-blink 1.1s step-end infinite" }}
        aria-hidden="true"
      />
    </div>
  );
}

export default function HealthGrid() {
  const [projects, setProjects] = useState<ProjectHealth[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<ProjectHealth | null>(null);

  // Rolling health history buffer: project_id → last 10 scores. Kept in state
  // so render reads a value, not a ref (react-hooks/refs).
  const [history, setHistory] = useState<Map<string, number[]>>(() => new Map());

  // RA-7898: one shared projects/health poller (30 s) for every reader on screen.
  // `[]` from the proxy fallback would read as "no projects", so a null value
  // (fallback or failure) is an error, never an empty grid — lib/pi-ceo-fetch.ts.
  const source = useSource<ProjectHealth[]>("projects-health");
  useEffect(() => {
    if (source.seq === 0) return;
    const data = source.value;
    if (!data) {
      setProjects([]);
      setError(source.reason ?? "Pi-CEO backend unreachable");
      setLoading(false);
      return;
    }
    const arr = Array.isArray(data) ? data : [];

    // Append to rolling history (max 12 samples)
    setHistory((current) => {
      const updated = new Map(current);
      arr.forEach((p) => {
        const score = observedScanScore(p);
        if (score === null) return; // no scan, no sample: a gap is not a 100
        const prev = updated.get(p.project_id) ?? [];
        updated.set(p.project_id, [...prev, score].slice(-12));
      });
      return updated;
    });

    setProjects(arr);
    setError(null);
    setLoading(false);
  }, [source.seq, source.value, source.reason]);

  // RA-8864: only measured projects count toward the average.
  const avg = averageObservedScore(projects);

  return (
    <section
      className="flex flex-col h-full"
      style={{ background: "var(--panel)", border: "1px solid var(--border)", borderRadius: 8 }}
      aria-label="Portfolio health"
    >
      <style>{`
        @keyframes pi-cursor-blink {
          0%, 100% { opacity: 1; }
          50%       { opacity: 0; }
        }
      `}</style>

      <header
        className="flex items-center justify-between px-4 py-2.5"
        style={{ borderBottom: "1px solid var(--border)" }}
      >
        <h2 className="text-xs font-semibold uppercase tracking-widest" style={{ color: "var(--text-muted)" }}>
          Portfolio — same family as sidebar Portfolio
        </h2>
        {avg !== null && (
          <span
            className="text-[10px] font-mono px-2 py-0.5 rounded"
            style={{
              color: healthColour(avg),
              background: "var(--panel-hover)",
              border: `1px solid ${healthColour(avg)}33`,
            }}
          >
            avg {avg}/100
          </span>
        )}
      </header>

      <div className="flex-1 overflow-auto p-4">
        {loading && (
          <p className="text-xs" style={{ color: "var(--text-dim)" }}>
            Loading…
          </p>
        )}

        {error && !loading && (
          <p className="text-xs font-mono" style={{ color: "var(--error)" }}>
            <span aria-hidden="true">⚠ </span>{error}
          </p>
        )}

        {!loading && !error && projects.length === 0 && (
          <EmptyState message="No projects registered." />
        )}

        {!loading && !error && projects.length > 0 && (
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
            {projects.map((p) => {
              const score = observedScanScore(p);
              // No score now means no trend: an old line would imply current evidence.
              const samples = score === null ? [] : history.get(p.project_id) ?? [score];
              return (
                <button
                  data-mc-data="project-health"
                  key={p.project_id}
                  onClick={() => setSelected(p)}
                  className="text-left p-2.5 rounded transition-colors"
                  style={{
                    background: "var(--panel-hover)",
                    border: "1px solid var(--border)",
                  }}
                  onMouseEnter={(e) => {
                    (e.currentTarget as HTMLButtonElement).style.borderColor = `${healthColour(score)}66`;
                  }}
                  onMouseLeave={(e) => {
                    (e.currentTarget as HTMLButtonElement).style.borderColor = "var(--border)";
                  }}
                  aria-label={score === null
                    ? `${p.project_id} ${scoreText(p, score)}`
                    : `${p.project_id} health ${score} out of 100`}
                >
                  <div className="flex items-center gap-1.5 mb-1">
                    <span
                      className="w-1.5 h-1.5 rounded-full shrink-0"
                      style={{ background: healthColour(score) }}
                      aria-hidden="true"
                    />
                    <span className="text-[11px] font-medium truncate flex-1" style={{ color: "var(--text)" }}>
                      {p.project_id}
                    </span>
                  </div>
                  <div className="flex items-end justify-between">
                    <div className="font-mono text-sm leading-none" style={{ color: healthColour(score) }}>
                      {score === null ? (
                        <span className="text-[10px]">{scoreText(p, score)}</span>
                      ) : (
                        <>
                          {score}
                          <span className="text-[10px]" style={{ color: "var(--text-dim)" }}>
                            /100
                          </span>
                        </>
                      )}
                    </div>
                    <Sparkline
                      data={samples}
                      colour={healthColour(score)}
                    />
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* RA-1100 drill-down modal */}
      {selected && <ProjectDrillDown project={selected} onClose={() => setSelected(null)} />}
    </section>
  );
}

// ─── Drill-down modal — RA-1100 ───────────────────────────────────────────
function ProjectDrillDown({
  project,
  onClose,
}: {
  project: ProjectHealth;
  onClose: () => void;
}) {
  const [data, setData] = useState<FindingsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [fixing, setFixing] = useState<string | null>(null); // finding title being fixed
  const [fixResult, setFixResult] = useState<string | null>(null);
  // RA-1108: track the active session so we can stream its live output inline,
  // turning "fire-and-forget silence" into "watch it work live".
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [activeFindingTitle, setActiveFindingTitle] = useState<string | null>(null);
  const score = observedScanScore(project);

  useEffect(() => {
    let cancelled = false;
    fetchProxyJSON<FindingsResponse>(`/api/projects/${encodeURIComponent(project.project_id)}/findings?limit=25`)
      .then((d) => { if (!d) return Promise.reject("Pi-CEO backend unreachable"); return d; })
      .then((d: FindingsResponse) => { if (!cancelled) { setData(d); setError(null); } })
      .catch((e) => { if (!cancelled) setError(String(e)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [project.project_id]);

  async function fixWithClaude(finding: Finding) {
    setFixing(finding.title);
    setFixResult(null);
    try {
      const brief = [
        `Fix this ${finding.severity}-severity ${finding.scan_type} finding:`,
        ``,
        `**${finding.title}**`,
        finding.description,
        finding.file_path ? `\nFile: ${finding.file_path}${finding.line_number ? `:${finding.line_number}` : ""}` : "",
        ``,
        `Auto-fixable: ${finding.auto_fixable ? "yes" : "no — please diagnose carefully before fixing"}`,
      ].filter(Boolean).join("\n");
      const res = await fetch("/api/pi-ceo/api/build", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          repo_url: project.repo.startsWith("http") ? project.repo : `https://github.com/${project.repo}`,
          brief,
          intent: "fix",
        }),
      });
      const body = await res.text();
      if (res.ok) {
        const j = JSON.parse(body) as { id?: string; session_id?: string };
        const sid = j.id ?? j.session_id ?? "unknown";
        setFixResult(`✅ Build session ${sid.slice(0, 12)} started`);
        // RA-1108: open inline live-log streamer so the user SEES it running
        if (sid !== "unknown") {
          setActiveSessionId(sid);
          setActiveFindingTitle(finding.title);
        }
      } else {
        setFixResult(`❌ HTTP ${res.status} — ${body.slice(0, 200)}`);
      }
    } catch (e) {
      setFixResult(`❌ ${String(e)}`);
    } finally {
      setFixing(null);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      style={{ background: "rgba(0,0,0,0.7)" }}
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label={`${project.project_id} health details`}
    >
      <div
        className="w-full max-w-2xl max-h-[85vh] overflow-hidden rounded-lg flex flex-col"
        style={{ background: "var(--panel)", border: "1px solid var(--border)" }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <header
          className="flex items-start justify-between gap-3 p-5 shrink-0"
          style={{ borderBottom: "1px solid var(--border)" }}
        >
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2 mb-1">
              <span
                className="w-2 h-2 rounded-full shrink-0"
                style={{ background: healthColour(score) }}
                aria-hidden="true"
              />
              <h3 className="text-sm font-semibold truncate" style={{ color: "var(--text)" }}>
                {project.project_id}
              </h3>
              <span className="text-base font-mono ml-auto" style={{ color: healthColour(score) }}>
                {score === null ? (
                  <span className="text-[11px]">{scoreText(project, score)}</span>
                ) : (
                  <>{score}<span className="text-[10px]" style={{ color: "var(--text-dim)" }}>/100</span></>
                )}
              </span>
            </div>
            <p className="text-[11px] font-mono truncate" style={{ color: "var(--text-dim)" }}>
              {project.repo}
            </p>
            {/* Per-scan-type score row */}
            <div className="flex flex-wrap gap-x-3 gap-y-1 mt-2">
              {Object.entries(project.scores).map(([k, v]) => (
                <span key={k} className="text-[10px] font-mono">
                  <span style={{ color: "var(--text-dim)" }}>{k}: </span>
                  <span style={{ color: healthColour(v) }}>{v}</span>
                </span>
              ))}
            </div>
          </div>
          <button
            onClick={onClose}
            className="text-sm shrink-0 -mt-1 -mr-1 px-2 py-1 hover:opacity-70"
            style={{ color: "var(--text-muted)" }}
            aria-label="Close"
          >
            ✕
          </button>
        </header>

        {/* Findings body — scrollable */}
        <div className="flex-1 overflow-y-auto p-4">
          {loading && (
            <p className="text-xs" style={{ color: "var(--text-dim)" }}>Loading findings…</p>
          )}
          {error && (
            <p className="text-xs font-mono" style={{ color: "var(--error)" }}>
              <span aria-hidden="true">⚠ </span>{error}
            </p>
          )}
          {data && data.findings.length === 0 && !loading && (
            <p className="text-xs" style={{ color: emptyFailure(project, data) ? "var(--error)" : "var(--text-dim)" }}>
              {emptyFindingsText(project, data, score)}
            </p>
          )}
          {data && data.findings.length > 0 && (
            <>
              <div className="text-[10px] font-mono mb-2" style={{ color: "var(--text-dim)" }}>
                {data.total_findings} finding{data.total_findings === 1 ? "" : "s"}
                {data.truncated && ` (showing top ${data.findings.length})`}
                {" · "}sorted by severity
              </div>
              <ul className="space-y-2">
                {data.findings.map((f, i) => (
                  <li
                    key={`${f.scan_type}-${f.title}-${i}`}
                    className="rounded p-2.5"
                    style={{
                      background: "var(--panel-hover)",
                      border: `1px solid ${SEVERITY_COLOUR[f.severity]}33`,
                    }}
                  >
                    <div className="flex items-start gap-2 mb-1">
                      <span
                        className="text-[9px] font-mono uppercase px-1.5 py-0.5 rounded shrink-0"
                        style={{
                          color: SEVERITY_COLOUR[f.severity],
                          background: `${SEVERITY_COLOUR[f.severity]}1A`,
                        }}
                      >
                        {f.severity}
                      </span>
                      <span className="text-[10px] font-mono" style={{ color: "var(--text-muted)" }}>
                        {f.scan_type}
                      </span>
                      {f.auto_fixable && (
                        <span
                          className="text-[9px] font-mono ml-auto shrink-0"
                          style={{ color: "var(--success)" }}
                          title="Auto-fixable per scanner classification"
                        >
                          auto-fixable
                        </span>
                      )}
                    </div>
                    <div className="text-[12px] mb-1" style={{ color: "var(--text)" }}>
                      {f.title}
                    </div>
                    {f.description && (
                      <p className="text-[10px] mb-1.5" style={{ color: "var(--text-dim)" }}>
                        {f.description}
                      </p>
                    )}
                    {f.file_path && (
                      <p className="text-[10px] font-mono mb-1.5" style={{ color: "var(--text-muted)" }}>
                        {f.file_path}{f.line_number ? `:${f.line_number}` : ""}
                      </p>
                    )}
                    <button
                      onClick={() => void fixWithClaude(f)}
                      disabled={fixing !== null}
                      className="text-[10px] font-mono px-2 py-1 rounded disabled:opacity-50"
                      style={{
                        background: "var(--accent)",
                        color: "var(--on-accent)",
                      }}
                    >
                      {fixing === f.title ? "Spawning…" : "▶ Fix with Claude"}
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>

        {/* Footer status — error case only. Success shows the live streamer below. */}
        {fixResult && !activeSessionId && (
          <div
            className="px-4 py-2 text-[11px] font-mono shrink-0"
            style={{
              borderTop: "1px solid var(--border)",
              color: fixResult.startsWith("✅") ? "var(--success)" : "var(--error)",
            }}
          >
            {fixResult}
          </div>
        )}

        {/* RA-1108 live session streamer — shows output from /api/sessions/{sid}/logs */}
        {activeSessionId && (
          <FixSessionLive
            sessionId={activeSessionId}
            findingTitle={activeFindingTitle ?? ""}
            onClose={() => {
              setActiveSessionId(null);
              setActiveFindingTitle(null);
            }}
            onFixNext={(() => {
              // RA-1181 — pick the next unfixed finding (by position after the
              // one currently in the streamer) and kick off a new session.
              if (!data) return undefined;
              const idx = data.findings.findIndex((x) => x.title === activeFindingTitle);
              const next = idx >= 0 ? data.findings.slice(idx + 1).find(Boolean) : data.findings[0];
              if (!next) return undefined;
              return () => {
                setActiveSessionId(null);
                setActiveFindingTitle(null);
                // Defer one tick so the unmount completes, then spawn next
                setTimeout(() => { void fixWithClaude(next); }, 100);
              };
            })()}
          />
        )}
      </div>
    </div>
  );
}
