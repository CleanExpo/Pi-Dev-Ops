"use client";
// app/(main)/projects/page.tsx — Pi-SEO project health dashboard (RA-538)
// Shows health scores for all 10 registered projects from /api/projects/health

import { useEffect, useState, useCallback } from "react";
import { fetchProxyJSON } from "@/lib/pi-ceo-fetch";
import { brisbaneTime } from "@/lib/brisbane-time";
import { averageObservedScore, observedScanScore, scanFailure, unscoredLabel } from "@/lib/control/scan-score";

interface ProjectHealth {
  project_id: string;
  repo: string;
  /** null = no usable scan (RA-8864); never shown as a score. */
  overall_health: number | null;
  scores: Record<string, number>;
  findings_count: Record<string, number>;
  deployments: Record<string, string>;
  scan_errors?: Record<string, string>;
}

interface ScanFeedback {
  ok: boolean;
  text: string;
}

const SCAN_TYPES = ["security", "code_quality", "dependencies", "deployment_health"] as const;
const SCAN_LABELS: Record<string, string> = {
  security: "Security",
  code_quality: "Code Quality",
  dependencies: "Dependencies",
  deployment_health: "Deployment",
};

function healthColor(score: number | undefined): string {
  if (score === undefined) return "#888480";
  if (score >= 80) return "#4ADE80";
  if (score >= 60) return "#FFD166";
  return "#F87171";
}

function healthIndicator(score: number | undefined): string {
  if (score === undefined) return "—";
  if (score >= 80) return "●";
  if (score >= 60) return "●";
  return "●";
}

function ScoreBar({ score, failure }: { score: number | undefined; failure?: string }) {
  // RA-8864: a crashed scan of this type is not the same as one never attempted.
  if (failure) return <span title={failure} style={{ color: "#F87171", fontFamily: "monospace" }}>scan failed</span>;
  if (score === undefined) return <span style={{ color: "var(--text-muted)", fontFamily: "monospace" }}>not scanned</span>;
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
      <div style={{ width: 60, height: 4, background: "var(--border)", borderRadius: 2, overflow: "hidden" }}>
        <div style={{ width: `${score}%`, height: "100%", background: healthColor(score), transition: "width 0.3s" }} />
      </div>
      <span style={{ color: healthColor(score), fontFamily: "monospace", fontSize: 11 }}>{score}</span>
    </div>
  );
}

export default function ProjectsPage() {
  const [projects, setProjects] = useState<ProjectHealth[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [scanning, setScanning] = useState(false);
  const [scanResult, setScanResult] = useState<ScanFeedback | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);

  const fetchHealth = useCallback(async () => {
    try {
      // The proxy answers 200 with `[]` when the backend is down, which used to
      // render as "no projects" — indistinguishable from a real empty result.
      // See lib/pi-ceo-fetch.ts.
      const data = await fetchProxyJSON<ProjectHealth[]>("/api/projects/health");
      if (!data) throw new Error("Pi-CEO backend unreachable");
      setProjects(data);
      setLastUpdated(new Date());
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load project health");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchHealth();
    const interval = setInterval(fetchHealth, 60_000);
    return () => clearInterval(interval);
  }, [fetchHealth]);

  async function triggerScan(projectId?: string) {
    setScanning(true);
    setScanResult(null);
    try {
      const res = await fetch("/api/pi-ceo/api/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ project_id: projectId, dry_run: false }),
      });
      if (!res.ok) {
        const detail = await res.text().catch(() => "");
        setScanResult({ ok: false, text: `Scan refused: HTTP ${res.status}${detail ? ` ${detail.slice(0, 120)}` : ""}` });
        return;
      }
      setScanResult({ ok: true, text: "Scan started. Scores refresh as each project finishes." });
      setTimeout(fetchHealth, 5000);
    } catch (e) {
      setScanResult({ ok: false, text: `Scan request failed: ${e instanceof Error ? e.message : String(e)}` });
    } finally {
      setScanning(false);
    }
  }

  // RA-8864: only measured projects count; an unscanned one is not a 100.
  const avgHealth = averageObservedScore(projects);

  return (
    <div
      className="flex flex-col"
      style={{ height: "calc(100vh - 40px)", overflow: "auto", background: "var(--background)" }}
    >
      {/* ── Header ── */}
      <div
        className="flex items-center justify-between px-4 py-3 shrink-0"
        style={{ borderBottom: "1px solid var(--border)", background: "var(--panel)" }}
      >
        <div className="flex items-center gap-3">
          <span className="font-mono text-[11px] font-bold" style={{ color: "var(--accent)", letterSpacing: "0.1em" }}>
            PI-SEO
          </span>
          <span className="font-mono text-[11px]" style={{ color: "var(--text-muted)" }}>same family as Control → Health</span>
          {avgHealth !== null && (
            <span
              className="font-mono text-[11px] px-2 py-0.5"
              style={{ background: "var(--panel-hover)", color: healthColor(avgHealth), border: `1px solid ${healthColor(avgHealth)}33` }}
            >
              avg {avgHealth}/100
            </span>
          )}
        </div>
        <div className="flex items-center gap-3">
          {lastUpdated && (
            <span className="font-mono text-[10px]" style={{ color: "var(--text-dim)" }}>
              updated {brisbaneTime(lastUpdated, true)}
            </span>
          )}
          <button
            onClick={() => triggerScan()}
            disabled={scanning}
            className="font-mono text-[10px] px-3 py-1 disabled:opacity-40"
            style={{ background: "var(--panel-hover)", color: "var(--accent)", border: "1px solid var(--accent)44" }}
          >
            {scanning ? "SCANNING…" : "SCAN ALL"}
          </button>
          {scanResult && (
            <span
              role={scanResult.ok ? "status" : "alert"}
              className="font-mono text-[10px]"
              style={{ color: scanResult.ok ? "#4ADE80" : "#F87171" }}
            >
              {scanResult.text}
            </span>
          )}
          <button
            onClick={fetchHealth}
            className="font-mono text-[10px] px-3 py-1"
            style={{ background: "var(--panel-hover)", color: "var(--text-muted)", border: "1px solid var(--border)" }}
          >
            REFRESH
          </button>
        </div>
      </div>

      {error && (
        <div className="px-4 py-2 font-mono text-[11px]" style={{ background: "var(--panel)", color: "#F87171", borderBottom: "1px solid #F8717133" }}>
          ✗ {error}
        </div>
      )}

      {/* ── Table ── */}
      <div className="flex-1 overflow-auto">
        {loading ? (
          <div className="flex items-center justify-center h-32 font-mono text-[11px]" style={{ color: "var(--text-dim)" }}>
            loading…
          </div>
        ) : (
          <table className="w-full font-mono text-[11px]" style={{ borderCollapse: "collapse" }}>
            <thead>
              <tr style={{ borderBottom: "1px solid var(--border)" }}>
                <th className="text-left px-4 py-2" style={{ color: "var(--text-dim)", fontWeight: 400 }}>PROJECT</th>
                <th className="text-left px-4 py-2" style={{ color: "var(--text-dim)", fontWeight: 400 }}>OVERALL</th>
                {SCAN_TYPES.map(st => (
                  <th key={st} className="text-left px-4 py-2" style={{ color: "var(--text-dim)", fontWeight: 400 }}>
                    {SCAN_LABELS[st].toUpperCase()}
                  </th>
                ))}
                <th className="text-left px-4 py-2" style={{ color: "var(--text-dim)", fontWeight: 400 }}>DEPLOYMENTS</th>
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody>
              {projects.map((proj, i) => {
                const score = observedScanScore(proj);
                const failure = scanFailure(proj);
                return (
                <tr
                  key={proj.project_id}
                  style={{
                    borderBottom: "1px solid var(--border-subtle)",
                    background: i % 2 === 0 ? "transparent" : "var(--panel)",
                  }}
                >
                  <td className="px-4 py-2.5">
                    <div style={{ color: "var(--text)" }}>{proj.project_id}</div>
                    <div style={{ color: "var(--text-dim)", fontSize: 10 }}>{proj.repo.split("/")[1]}</div>
                  </td>
                  <td className="px-4 py-2.5">
                    {score === null ? (
                      <span title={failure ?? undefined} style={{ color: failure ? "#F87171" : "var(--text-muted)" }}>
                        {unscoredLabel(proj)}
                      </span>
                    ) : (
                      <div className="flex items-center gap-2">
                        <span style={{ color: healthColor(score), fontSize: 10 }}>
                          {healthIndicator(score)}
                        </span>
                        <span style={{ color: healthColor(score), fontWeight: 600 }}>
                          {score}/100
                        </span>
                      </div>
                    )}
                  </td>
                  {SCAN_TYPES.map(st => (
                    <td key={st} className="px-4 py-2.5">
                      <ScoreBar score={proj.scores[st]} failure={proj.scan_errors?.[st]} />
                      {proj.findings_count[st] !== undefined && (
                        <div style={{ color: "var(--text-dim)", fontSize: 10, marginTop: 2 }}>
                          {proj.findings_count[st]} finding{proj.findings_count[st] !== 1 ? "s" : ""}
                        </div>
                      )}
                    </td>
                  ))}
                  <td className="px-4 py-2.5">
                    {Object.entries(proj.deployments).map(([name, url]) => (
                      <div key={name} style={{ color: "#4ADE80", fontSize: 10 }}>
                        {name}: <span style={{ color: "var(--text-dim)" }}>{url.replace("https://", "")}</span>
                      </div>
                    ))}
                    {Object.keys(proj.deployments).length === 0 && (
                      <span style={{ color: "var(--text-dim)" }}>—</span>
                    )}
                  </td>
                  <td className="px-4 py-2.5">
                    <button
                      onClick={() => triggerScan(proj.project_id)}
                      disabled={scanning}
                      className="font-mono text-[10px] px-2 py-0.5 disabled:opacity-30"
                      style={{ background: "transparent", color: "var(--accent)", border: "1px solid var(--accent)44" }}
                    >
                      scan
                    </button>
                  </td>
                </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
