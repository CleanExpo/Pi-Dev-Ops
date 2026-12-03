// components/control/FixSessionLive.tsx — RA-1108 live session streamer, moved out of
// HealthGrid.tsx (RA-8864) so that file stops growing. Behaviour unchanged.
"use client";

import { useEffect, useRef, useState } from "react";
import { useSource } from "@/lib/boards/sources";

// ─── RA-1108 Live session streamer ────────────────────────────────────────
// Opens an SSE connection to /api/pi-ceo/api/sessions/{sid}/logs and prints
// each event as it arrives. Status chip at top shows building / done / error.
// This is what makes "Fix with Claude" feel like it's actually doing something.
interface SessionEvent {
  i?: number;
  type?: string;
  text?: string;
  reason?: string;
}

// RA-1181 — Poll-backed completion detection. SSE drops often on Vercel
// proxy (10 s AbortSignal) but the session keeps running server-side.
// Rather than flipping to "error" on drop, poll /api/sessions for the
// session's actual status and update accordingly.
interface PollSession {
  id: string;
  status: string;
  last_phase?: string;
  evaluator_score?: number | null;
  files_modified?: number;
}

export function FixSessionLive({
  sessionId,
  findingTitle,
  onClose,
  onFixNext,
}: {
  sessionId: string;
  findingTitle: string;
  onClose: () => void;
  onFixNext?: () => void;
}) {
  const [events, setEvents] = useState<SessionEvent[]>([]);
  const [status, setStatus] = useState<
    "connecting" | "running" | "done" | "error" | "reconnecting"
  >("connecting");
  const [err, setErr] = useState<string | null>(null);
  const [pollState, setPollState] = useState<PollSession | null>(null);
  const logRef = useRef<HTMLDivElement>(null);

  // SSE stream — best-effort, always-live
  useEffect(() => {
    const es = new EventSource(`/api/pi-ceo/api/sessions/${sessionId}/logs`);
    setStatus("running");

    es.onmessage = (e) => {
      try {
        const ev: SessionEvent = JSON.parse(e.data);
        // A terminal log stream also closes for blocked and failed sessions.
        // Only the session status poll below can establish its outcome.
        if (ev.type === "closed" || ev.type === "done") {
          setStatus((prev) => (prev === "done" || prev === "error" ? prev : "reconnecting"));
          es.close();
        }
        setEvents((prev) => [...prev, ev]);
      } catch {
        // Ignore JSON parse errors on keepalives
      }
    };

    es.onerror = () => {
      // RA-1181 — DO NOT flip to "error" on SSE drop. The session almost
      // always keeps running server-side (Vercel proxy has a 10 s timeout
      // but Railway is happy). Mark as "reconnecting" and let the poller
      // below surface the real status.
      setStatus((prev) => (prev === "done" || prev === "error" ? prev : "reconnecting"));
      es.close();
    };

    return () => es.close();
  }, [sessionId]);

  // RA-1181 — /api/sessions poller. Source of truth when SSE drops.
  // RA-7898 (spec N2, delta D2): reads the shared `sessions` feed (15 s)
  // instead of its own 4 s poll; the EventSource above stays the live surface.
  const sessions = useSource<PollSession[]>("sessions");
  useEffect(() => {
    const data = sessions.value;
    if (sessions.seq === 0 || !Array.isArray(data)) return;
    const mine = data.find((s) => s.id === sessionId);
    if (mine) {
      setPollState(mine);
      if (mine.status === "complete" || mine.status === "done") setStatus("done");
      else if (["failed", "killed", "blocked", "stalled", "interrupted", "error"].includes(mine.status)) {
        setStatus("error");
        setErr(`Session ended: ${mine.status}`);
      }
    }
  }, [sessions.seq, sessions.value, sessionId]);

  // Auto-scroll to bottom on new events
  useEffect(() => {
    if (logRef.current) {
      logRef.current.scrollTop = logRef.current.scrollHeight;
    }
  }, [events]);

  const statusColour: Record<typeof status, string> = {
    connecting:   "var(--text-dim)",
    running:      "var(--accent)",
    reconnecting: "var(--warning)",
    done:         "var(--success)",
    error:        "var(--error)",
  };
  const statusLabel: Record<typeof status, string> = {
    connecting:   "connecting…",
    running:      "● running",
    reconnecting: "◌ checking session status",
    done:         "✓ Reported complete",
    error:        "⚠ session ended with error",
  };

  return (
    <div
      className="shrink-0 flex flex-col"
      style={{
        borderTop: `2px solid var(--accent)`,
        background: "var(--panel)",
        maxHeight: "35vh",
      }}
    >
      {/* Header */}
      <div
        className="flex items-center justify-between px-4 py-2 shrink-0"
        style={{ borderBottom: "1px solid var(--border)", background: "var(--panel-hover)" }}
      >
        <div className="flex items-center gap-2 min-w-0">
          <span
            className="text-[10px] font-mono font-semibold"
            style={{ color: statusColour[status] }}
          >
            {statusLabel[status]}
          </span>
          <span className="text-[10px] font-mono truncate" style={{ color: "var(--text-dim)" }}>
            · sid <span style={{ color: "var(--text)" }}>{sessionId.slice(0, 12)}</span>
          </span>
          <span className="hidden sm:inline text-[10px] truncate" style={{ color: "var(--text-muted)" }}>
            · {findingTitle.slice(0, 60)}
          </span>
        </div>
        <button
          onClick={onClose}
          className="text-[10px] font-mono px-2 py-0.5 rounded hover:opacity-70"
          style={{ color: "var(--text-muted)", background: "var(--border)" }}
        >
          close
        </button>
      </div>

      {/* RA-1181 — Success banner on completion. Shown ABOVE the log so
          the user gets an immediate clear signal + action path. */}
      {status === "done" && (
        <div
          className="flex items-center justify-between px-4 py-3 shrink-0 gap-3"
          style={{
            background: "rgba(21, 128, 61, 0.08)",
            borderBottom: "1px solid var(--success)",
          }}
        >
          <div className="flex items-center gap-3 min-w-0">
            <span style={{ fontSize: 20, lineHeight: 1 }} aria-hidden="true">✅</span>
            <div className="min-w-0">
              <div
                className="text-[12px] font-semibold font-mono"
                style={{ color: "var(--success)" }}
              >
                Reported complete
              </div>
              <div
                className="text-[10px] font-mono truncate"
                style={{ color: "var(--text-muted)" }}
              >
                {pollState?.evaluator_score != null && (
                  <>score {pollState.evaluator_score.toFixed(1)}/10 · </>
                )}
                {pollState?.files_modified != null && pollState.files_modified > 0 && (
                  <>{pollState.files_modified} file{pollState.files_modified > 1 ? "s" : ""} modified · </>
                )}
                branch <span style={{ color: "var(--text)" }}>pidev/auto-{sessionId.slice(0, 8)}</span>
              </div>
            </div>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {onFixNext && (
              <button
                onClick={onFixNext}
                className="text-[11px] font-mono font-semibold px-3 py-1.5 rounded transition-opacity hover:opacity-90"
                style={{ background: "var(--accent)", color: "var(--on-accent)" }}
              >
                Fix next ↗
              </button>
            )}
            <button
              onClick={onClose}
              className="text-[11px] font-mono px-3 py-1.5 rounded"
              style={{
                background: "var(--panel-hover)",
                color: "var(--text-muted)",
                border: "1px solid var(--border)",
              }}
            >
              Done
            </button>
          </div>
        </div>
      )}

      {/* Live log */}
      <div
        ref={logRef}
        className="flex-1 overflow-y-auto p-3 font-mono text-[10px] leading-tight"
        style={{ background: "var(--background)", minHeight: 120 }}
      >
        {events.length === 0 && (
          <span style={{ color: "var(--text-dim)" }}>
            Waiting for session output…
          </span>
        )}
        {events.map((ev, i) => (
          <div key={i} style={{ color: eventColour(ev.type) }}>
            <span style={{ color: "var(--text-dim)" }}>[{ev.type ?? "?"}]</span>{" "}
            {(ev.text ?? "").toString()}
          </div>
        ))}
        {status === "reconnecting" && (
          <div style={{ color: "var(--warning)" }} className="mt-2">
            ◌ SSE stream closed — polling for session status.
          </div>
        )}
        {err && status === "error" && (
          <div style={{ color: "var(--error)" }} className="mt-2">
            ⚠ {err}
          </div>
        )}
      </div>
    </div>
  );
}

function eventColour(type: string | undefined): string {
  switch (type) {
    case "error":   return "var(--error)";
    case "success": return "var(--success)";
    case "phase":   return "var(--accent)";
    case "tool":    return "var(--text-muted)";
    case "system":  return "var(--text-dim)";
    default:        return "var(--text)";
  }
}
