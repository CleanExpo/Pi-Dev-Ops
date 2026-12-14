// IdeaPipelinePanel — UNI-2633 one-screen Board packet on the daily window.
"use client";

import { useEffect, useState } from "react";
import { useSource } from "@/lib/boards/sources";
import {
  IDEA_VERDICTS,
  canAuthorizeGo,
  disposeFeedback,
  filingLabel,
  projectChoices,
  unfiledIdeas,
  type IdeaPacket,
  type IdeaPipelinePayload,
  type IdeaVerdict,
  type ProjectChoice,
  type UnfiledIdea,
} from "@/lib/control/idea-pipeline";
import styles from "./idea-pipeline-panel.module.css";

const API = "/api/idea-pipeline";

type FiledReply = { linear_ticket?: { identifier?: string } | null; project?: { id?: string } | null };

function ProjectSelect({ label, value, choices, disabled, onChange }: {
  label: string; value: string; choices: ProjectChoice[]; disabled: boolean; onChange: (id: string) => void;
}) {
  return (
    <select
      aria-label={label}
      value={value}
      disabled={disabled}
      className="rounded border border-slate-500 bg-transparent px-2 py-1.5 text-sm text-slate-100"
      onChange={(event) => onChange(event.target.value)}
    >
      <option value="">Choose a project</option>
      {choices.map((row) => <option key={row.id} value={row.id}>{row.id}</option>)}
    </select>
  );
}

function UnfiledRow({ row, choices, busy, onFile }: {
  row: UnfiledIdea; choices: ProjectChoice[]; busy: boolean; onFile: (id: string, project: string | null) => void;
}) {
  const [pick, setPick] = useState("");
  return (
    <li className="grid gap-1 border-t border-slate-700 pt-2">
      <p className="text-sm text-slate-100">{row.text}</p>
      <p className="text-xs text-text-muted">
        {row.project ? `Project: ${row.project.id}` : "No project chosen"} · {filingLabel(row.filing)}
      </p>
      {row.legacy_blocked ? (
        <p className="text-xs text-amber-300">An earlier filing may already be in Linear. Check Linear by hand; nothing new is filed.</p>
      ) : row.project ? (
        <button type="button" disabled={busy} className="w-fit rounded border border-slate-500 px-3 py-1 text-sm text-slate-100 disabled:opacity-40" onClick={() => onFile(row.idea_id, null)}>
          Retry filing
        </button>
      ) : (
        <div className="flex flex-wrap gap-2">
          <ProjectSelect label={`Project for ${row.text}`} value={pick} choices={choices} disabled={busy} onChange={setPick} />
          <button type="button" disabled={busy || !pick} className="rounded border border-slate-500 px-3 py-1 text-sm text-slate-100 disabled:opacity-40" onClick={() => onFile(row.idea_id, pick)}>
            Choose project and file
          </button>
        </div>
      )}
    </li>
  );
}

async function postJson<T>(path: string, body: object): Promise<T> {
  const res = await fetch(`/api/pi-ceo${path}`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const json = (await res.json().catch(() => ({}))) as T & { detail?: string };
  if (!res.ok) {
    throw new Error(typeof json.detail === "string" ? json.detail : `HTTP ${res.status}`);
  }
  return json;
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-[10px] uppercase tracking-wide text-text-muted">{label}</div>
      <p className="mt-0.5 text-sm text-slate-100">{value}</p>
    </div>
  );
}

export default function IdeaPipelinePanel() {
  const [payload, setPayload] = useState<IdeaPipelinePayload | null>(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [pick, setPick] = useState({ ideaId: "", project: "" }); // RA-9121: action errors survive polls; a pick belongs to one idea

  // RA-7898: the idea pipeline is read by the shared poller (60 s); after a
  // write, `refresh()` asks it for one immediate re-read.
  const source = useSource<IdeaPipelinePayload>("idea-pipeline");
  const refresh = source.refresh;
  useEffect(() => {
    if (source.seq === 0) return;
    if (!source.value) {
      // Drop the last packet: its count and decision buttons are no longer current.
      setPayload(null);
      setError("Mission Control could not read the idea pipeline.");
      return;
    }
    setPayload(source.value);
    setError(null);
  }, [source.seq, source.value]);

  const packet: IdeaPacket | null = payload?.snapshot.packet ?? null;
  const legacyPacket = Boolean(packet && !packet.north_star_fit.source_revision);
  const choices = projectChoices(payload?.snapshot);
  const unfiled = unfiledIdeas(payload?.snapshot);
  const goProject = packet && pick.ideaId === packet.idea_id ? pick.project : "";
  const shownError = actionError ?? error;

  async function dropIdea() {
    const text = draft.trim();
    if (text.length < 8) {
      setError("One to three sentences. A bit more detail is needed.");
      return;
    }
    setBusy(true);
    setError(null); setActionError(null);
    try {
      await postJson(`${API}/intake`, { text, source: "phill" });
      setDraft("");
      setNotice("Idea captured. Board packet is ready.");
      await refresh();
    } catch (exc) {
      setError(String(exc));
    } finally {
      setBusy(false);
    }
  }

  async function dispose(verdict: IdeaVerdict) {
    if (!packet) return;
    setBusy(true);
    setError(null); setActionError(null);
    try {
      await postJson(`${API}/dispose`, { idea_id: packet.idea_id, verdict });
      setNotice(disposeFeedback(verdict));
      await refresh();
    } catch (exc) {
      setError(String(exc));
    } finally {
      setBusy(false);
    }
  }

  // RA-9121: GO binds the chosen project, then files the one job there. A retry
  // sends only /execute: the server reuses the reserved Linear id, never a second job.
  async function goAndFile(ideaId: string, projectId: string | null) {
    setBusy(true);
    setActionError(null);
    setNotice(null);
    try {
      if (projectId) await postJson(`${API}/go`, { idea_id: ideaId, project: projectId });
      const filed = await postJson<FiledReply>(`${API}/execute`, { idea_id: ideaId });
      const ticket = filed.linear_ticket?.identifier;
      if (ticket) {
        const where = filed.project?.id ?? projectId ?? "an earlier project (check Linear)";
        setNotice(`Job ${ticket} filed in ${where}. A runner takes it when one is free.`);
      } else {
        setActionError("GO recorded, but Linear returned no job id. Retry filing.");
      }
    } catch (exc) {
      setActionError(String(exc));
    } finally {
      await refresh();
      setBusy(false);
    }
  }

  return (
    <section
      id="idea-pipeline"
      className={styles.panel}
      aria-label="Idea intake and Board packet"
    >
      <header className={styles.header}>
        <div>
          <h2>Tell Mission Control your idea</h2>
          <p>One inbox for all projects. You choose the project at GO; the card above does not choose it. Nothing starts without your GO.</p>
        </div>
        <span className={styles.count}>
          {payload ? `${payload.snapshot.awaiting} waiting for a decision` : "Board status unknown"}
        </span>
      </header>

      <div className={styles.composer}>
        <label className={styles.srOnly} htmlFor="idea-intake">New idea</label>
        <textarea
          id="idea-intake"
          rows={2}
          value={draft}
          disabled={busy}
          maxLength={2000}
          placeholder="One to three sentences. No formatting needed."
          onChange={(event) => setDraft(event.target.value)}
        />
        <button type="button" disabled={busy} onClick={() => void dropIdea()}>
          {busy ? "Working…" : "Drop idea ↗"}
        </button>
      </div>

      <div className="mt-3 min-h-[1.25rem] text-sm" aria-live="polite">
        {shownError ? <p className="text-rose-300">{shownError}</p> : null}
        {notice && !shownError ? <p className="text-emerald-300">{notice}</p> : null}
      </div>

      {unfiled.length ? (
        <section aria-label="Approved ideas waiting for a job" className="mt-3 grid gap-2">
          <h3 className="text-xs uppercase tracking-wide text-text-muted">Approved, waiting for a job record</h3>
          <ul className="grid gap-2">
            {unfiled.map((row) => (
              <UnfiledRow key={row.idea_id} row={row} choices={choices} busy={busy}
                onFile={(id, project) => void goAndFile(id, project)} />
            ))}
          </ul>
        </section>
      ) : null}

      {packet ? (
        <details className={styles.packet} open={Boolean(notice)}>
          <summary>Board packet · {packet.status} · {legacyPacket ? "review required" : packet.recommended_verdict}</summary>
          <div className="mt-3 grid gap-3">
          <Field label="Idea" value={packet.text} />
          <Field
            label="North Star fit"
            value={legacyPacket ? "Legacy packet under an earlier North Star. Re-examine before deciding; its old recommendation is not current evidence." : `${packet.north_star_fit.label} · ${packet.north_star_fit.rationale}`}
          />
          <Field
            label="Effort vs impact"
            value={legacyPacket ? "Unknown until re-examined." : `${packet.effort_vs_impact.effort} effort / ${packet.effort_vs_impact.impact} impact. ${packet.effort_vs_impact.rationale}`}
          />
          <Field
            label="Directive"
            value={`${packet.directive.label}. ${packet.directive.rationale}`}
          />
          <Field
            label="Would displace"
            value={packet.displacement.would_displace}
          />
          <Field
            label="Board lean"
            value={legacyPacket ? "Review required under the current North Star." : `${packet.recommended_verdict} · Judge ${packet.judge.decision}. ${packet.judge.note ?? ""}`}
          />
          {packet.plan_packet_md ? (
            <div>
              <div className="text-[10px] uppercase tracking-wide text-text-muted">
                {`gs-autoplan review${packet.linear_id ? ` · ${packet.linear_id}` : ""}`}
              </div>
              <pre className="mt-0.5 max-h-96 overflow-auto whitespace-pre-wrap text-xs text-slate-100">
                {packet.plan_packet_md}
              </pre>
            </div>
          ) : null}
          <p className="text-xs text-text-muted">{packet.spm.out_of_scope}</p>
          <div className="flex flex-wrap gap-2">
            {IDEA_VERDICTS.map((word) => (
              <button
                key={word}
                type="button"
                disabled={busy || packet.status === "disposed"}
                className="rounded border border-slate-500 px-3 py-1.5 text-sm text-slate-100 disabled:opacity-40"
                onClick={() => void dispose(word)}
              >
                {word}
              </button>
            ))}
            {packet.go_at ? null : (
              <ProjectSelect label="Project for this job" value={goProject} choices={choices}
                disabled={busy} onChange={(project) => setPick({ ideaId: packet.idea_id, project })} />
            )}
            <button
              type="button"
              disabled={busy || !canAuthorizeGo(packet) || !goProject}
              className="rounded bg-amber-300 px-3 py-1.5 text-sm font-semibold text-slate-900 disabled:opacity-40"
              onClick={() => void goAndFile(packet.idea_id, goProject)}
            >
              GO
            </button>
          </div>
          {packet.go_at ? <p className="text-sm text-emerald-300">GO is on the record for {packet.project?.id ?? "no project yet"}.</p> : null}
          </div>
        </details>
      ) : null}
    </section>
  );
}
