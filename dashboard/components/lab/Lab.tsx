// Nexus Simulation Lab — port of the proving-ground skill's lab-console.html.
//
// Read-only. It polls the session-gated /api/command-centre/lab (one request in flight),
// and can open a run pack from this computer. It writes nothing and starts nothing: the
// Run button copies the command. Kiosk: ?view=operations-centre&screen=<1-6>.
"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useMemo, useRef, useState, type DragEvent } from "react";

import { packAge } from "@/lib/lab/format";
import { checkPack, fileOutcome, LIMITS, type LabPack } from "@/lib/lab/pack";
import type { LabSnapshot } from "@/lib/lab/source";
import { buildItems, runCommand, type Scenario } from "@/lib/lab/steps";
import { parseScreen, parseView, VIEWS, type ViewId } from "@/lib/lab/tone";
import { cx } from "./bits";
import s from "./lab.module.css";
import { OpsView } from "./OpsView";
import { RecoveryView } from "./RecoveryView";
import { SimLabView } from "./SimLabView";

export const LAB_POLL_MS = 20_000;
/** The route's own stamp older than three polls means the server side stopped answering. */
export const SOURCE_STALE_MS = LAB_POLL_MS * 3;

function useLabSnapshot(): { snap: LabSnapshot | null; failed: boolean; now: number } {
  const [snap, setSnap] = useState<LabSnapshot | null>(null);
  const [failed, setFailed] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    let live = true;
    let busy = false;
    const ctl = new AbortController();
    const tick = async () => {
      if (busy) return; // one outstanding request per page
      busy = true;
      try {
        const res = await fetch("/api/command-centre/lab", { cache: "no-store", signal: ctl.signal });
        const body = (await res.json()) as LabSnapshot;
        if (live) {
          const okShape = res.ok && body && typeof body.generated_at === "string" && body.source && typeof body.source.status === "string";
          if (okShape) setSnap(body);
          setFailed(!okShape);
        }
      } catch {
        if (live) setFailed(true); // keep the last answer; its generated_at ages
      } finally {
        busy = false;
        if (live) setNow(Date.now());
      }
    };
    void tick();
    const t = setInterval(() => void tick(), LAB_POLL_MS);
    const c = setInterval(() => { if (live) setNow(Date.now()); }, 30_000);
    return () => { live = false; ctl.abort(); clearInterval(t); clearInterval(c); };
  }, []);
  return { snap, failed, now };
}

export function Lab() {
  const params = useSearchParams();
  const view: ViewId = parseView(params.get("view"));
  const screen = parseScreen(params.get("screen"));
  const { snap, failed, now } = useLabSnapshot();
  const [filePack, setFilePack] = useState<LabPack | null>(null);
  const [fileProblem, setFileProblem] = useState<string | null>(null);
  const [item, setItem] = useState(0);
  const [step, setStep] = useState(0);
  const [scenario, setScenario] = useState<Scenario>("pessimistic");
  const cellParam = params.get("cell");
  const [pick, setPick] = useState<string | null>(cellParam);
  const [note, setNote] = useState("");
  const [toast, setToast] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);

  // A pack opened from this computer is never replaced by a route answer.
  const storePack = snap?.source.status === "ok" && snap.pack ? snap.pack : null;
  const pack = filePack ?? storePack;
  const origin = filePack ? "file" : storePack ? "store" : null;
  const items = useMemo(() => (pack ? buildItems(pack) : []), [pack]);
  const age = pack ? packAge(pack.generated_at, now) : null;
  const stale = age ? age.stale : true;

  useEffect(() => { setItem(0); setStep(0); setNote(""); }, [pack]);
  useEffect(() => { if (cellParam) setPick(cellParam); }, [cellParam]);

  const readFile = (f: File | undefined) => {
    if (!f) return;
    if (f.size > LIMITS.bytes) { setFilePack(null); setFileProblem(`That file is ${Math.round(f.size / 1e6)} MB; a run pack over 25 MB is refused.`); return; }
    const rd = new FileReader();
    rd.onload = () => {
      let d: unknown = null;
      try { d = JSON.parse(String(rd.result)); } catch { d = null; }
      // A refused file clears whatever pack was open before it (fileOutcome).
      const out = fileOutcome(checkPack(d));
      setFilePack(out.pack);
      setFileProblem(out.problem === null ? null : `That file is not a Proving Ground run pack the lab can show: ${out.problem}. Choose the run-pack.json a lab cycle wrote.`);
    };
    rd.readAsText(f);
  };
  const onDrop = (e: DragEvent) => { e.preventDefault(); readFile(e.dataTransfer?.files?.[0]); };

  const flash = (msg: string) => { setToast(msg); setTimeout(() => setToast(""), 1800); };
  const copy = (text: string, done: string) => {
    const fall = () => setNote(text);
    if (navigator.clipboard?.writeText) navigator.clipboard.writeText(text).then(() => flash(done), fall);
    else fall();
  };
  const cmd = pack ? runCommand(pack, items[item], scenario) : "";
  const it = items[item];
  const sourceAgeMs = snap ? now - Date.parse(snap.generated_at) : NaN;
  const sourceLine = !snap
    ? (failed ? "SOURCE BROKEN — the lab route did not answer." : "Asking the lab route for the latest pack.")
    : `${snap.source.reason}${!Number.isFinite(sourceAgeMs) || sourceAgeMs > SOURCE_STALE_MS || failed ? " The route has stopped answering; this is its last reply." : ""}`;

  return (
    <div className={s.root} onDragOver={(e) => e.preventDefault()} onDrop={onDrop} data-testid="lab-root">
      <header className={s.nav}>
        <Link className={s.brand} href="/command-centre" title="Back to Mission Control">NEXUS</Link>
        <nav className={s.tabs} aria-label="Views">
          {(Object.keys(VIEWS) as ViewId[]).map((v) => (
            <Link key={v} href={`/command-centre/lab?view=${v}`} aria-current={v === view ? "page" : undefined}>{VIEWS[v]}</Link>
          ))}
        </nav>
        {pack?.label ? <span className={s.demo} data-testid="lab-demo-chip">{pack.label.split(/[.,:;]/)[0].toLowerCase().replace(/^./, (c) => c.toUpperCase())}</span> : null}
      </header>
      <div className={s.sub}>
        <div><div className={s.crumb}>Mission Control / Proving Ground</div><h1 className={s.h1}>{VIEWS[view]}</h1></div>
        <div className={s.ctl}>
          {pack ? <span className={s.sel}>{pack.title ?? "Unnamed product"}</span> : null}
          {pack && view === "simulation-lab" && it ? (
            <span className={s.env}><i />{it.kind === "run" ? (it.run.env || "environment not named") : "Simulated"}</span>
          ) : null}
          {pack && view === "simulation-lab" && cmd ? (
            <button className={s.primary} onClick={() => copy(cmd, "Run command copied")}>Copy run command</button>
          ) : null}
          <label className={s.tool} tabIndex={0} onKeyDown={(e) => { if (e.key === "Enter") fileInput.current?.click(); }}>
            Open run pack
            <input ref={fileInput} className={s.hiddenInput} type="file" accept=".json,application/json"
              onChange={(e) => { readFile(e.target.files?.[0]); e.target.value = ""; }} />
          </label>
        </div>
      </div>
      <div className={s.strip} data-testid="lab-source">{sourceLine}</div>
      {pack && age ? (
        <div className={cx(s.strip, (pack.label || stale) && s.note)} data-testid="lab-pack-strip">
          {pack.label ? <span data-testid="lab-label">{pack.label} </span> : null}
          {origin === "file" ? <b>Opened from this computer, not from the lab store. </b> : null}
          {pack.commit ? <>Commit <span className={s.mono}>{pack.commit.slice(0, 16)}</span></> : "No commit named, so nothing here counts as proof"}
          {` · snapshot taken ${age.text}`}
          {stale ? <b data-testid="lab-stale">{" · This snapshot is old: every colour is greyed. Run a lab cycle for a current one."}</b> : null}
        </div>
      ) : null}
      {fileProblem ? <div className={cx(s.strip, s.note)} role="alert">{fileProblem}</div> : null}
      {note ? <div className={s.strip}>Copy this: <code>{note}</code></div> : null}
      {!pack ? (
        <main className={cx(s.app, s.ops)}>
          <section className={cx(s.panel, s.stage)}>
            <div className={s.empty} data-testid="lab-empty">
              <h2>No run pack is open</h2>
              <p>Mission Control has no published lab pack to show yet, and it never shows sample figures in place of one. Open the run-pack.json a lab cycle wrote, or drop it anywhere on this page. Nothing leaves this computer.</p>
              <div className={s.drop}>Drop run-pack.json here</div>
            </div>
          </section>
        </main>
      ) : view === "operations-centre" ? (
        <OpsView pack={pack} items={items} scenario={scenario} screen={screen} stale={stale} />
      ) : view === "engineering-recovery" ? (
        <RecoveryView pack={pack} stale={stale} pick={pick} onPick={setPick} onCopy={copy} />
      ) : (
        <SimLabView pack={pack} items={items} item={item} step={step} scenario={scenario} stale={stale}
          onItem={(i) => { setItem(i); setStep(0); setNote(""); }} onStep={setStep} onScenario={(sc) => { setScenario(sc); setStep(0); }} />
      )}
      {toast ? <div className={s.toast} role="status">{toast}</div> : null}
    </div>
  );
}
