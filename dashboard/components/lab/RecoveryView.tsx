// Nexus Simulation Lab — Engineering Recovery: Fix next, Prove next and the lab bar gate by
// gate, with the chosen cell's evidence and a brief to copy into a ticket.
"use client";

import { useState } from "react";

import { frameSrc, num, pct } from "@/lib/lab/format";
import type { LabPack, QueueRow } from "@/lib/lab/pack";
import { cellBrief, evidenceStep, expected, opOf } from "@/lib/lab/steps";
import { CELL_ORDER, cellTone, cellWord, cellWords, isDashed, shown, tone } from "@/lib/lab/tone";
import { cx, Dot, Pill, Tag, toneClass } from "./bits";
import s from "./lab.module.css";

interface Props { pack: LabPack; stale: boolean; pick: string | null; onPick: (cell: string) => void; onCopy: (text: string, done: string) => void }

export function RecoveryView({ pack, stale, pick, onPick, onCopy }: Props) {
  const q = pack.queues ?? {};
  const table = (title: string, rows: QueueRow[] | undefined, stopKey: "stops_optimistic" | "stops_pessimistic", note: string) => (
    <div className={s.cardFlush}>
      <div className={s.cardHead}><h2 className={s.pt}>{title}</h2><Tag kind="sim" /><span className={s.muted}>{note}</span></div>
      <div className={s.tablewrap}>
        <table className={s.table}>
          <thead><tr><th>Cell</th><th>What the person does</th><th>Rank</th><th>Status</th><th className={s.num}>Finishers at risk</th><th className={s.num}>First stop for</th></tr></thead>
          <tbody>
            {!rows ? <tr><td colSpan={6} className={s.muted}>This pack carries no queue, so nothing is known about it.</td></tr>
              : !rows.length ? <tr><td colSpan={6} className={s.muted}>Nothing in this queue.</td></tr>
              : rows.map((r) => {
                const c = pack.cells[r.cell];
                return (
                  <tr key={r.cell} className={s.row} tabIndex={0} aria-selected={pick === r.cell}
                    onClick={() => onPick(r.cell)} onKeyDown={(e) => { if (e.key === "Enter") onPick(r.cell); }}>
                    <td className={s.mono}>{r.cell}</td><td>{r.label ?? "not given"}</td><td>{r.rank ?? "not given"}</td>
                    <td><Pill tone={shown(c ? cellTone(pack, c) : tone(r.status), stale)}>{c ? cellWord(pack, c) : "not on the map"}</Pill></td>
                    <td className={s.num}>{num(r.at_risk)}</td><td className={s.num}>{num(r[stopKey])}</td>
                  </tr>
                );
              })}
          </tbody>
        </table>
      </div>
    </div>
  );
  return (
    <main className={cx(s.app, s.recovery)}>
      <section className={cx(s.panel, s.stage, s.bare)} aria-label="Queues">
        {table("Fix next", q.defects, "stops_optimistic", "Failing or a known gap. Ship-blocking rank first, then customers lost.")}
        {table("Prove next", q.proof, "stops_pessimistic", "Not proven on this commit. Ship-blocking rank first, then finishers at risk.")}
        {pack.bar ? (
          <div className={s.cardFlush}>
            <div className={s.cardHead}><h2 className={s.pt}>Lab bar, gate by gate</h2></div>
            <div className={s.tablewrap}>
              <table className={s.table}>
                <thead><tr><th>Result</th><th>Gate</th><th>Now</th><th>Held up by</th></tr></thead>
                <tbody>
                  {(pack.bar.gates ?? []).map((g, i) => (
                    <tr key={g.id ?? i}>
                      <td><Pill tone={shown(tone(g.result), stale)}>{g.result ?? "not given"}</Pill></td>
                      <td>{g.says || g.id || "not given"}</td><td className={s.mono}>{g.text ?? ""}</td>
                      <td className={cx(s.mono, s.dim)}>{g.result === "PASS" ? "" : g.detail ?? ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ) : null}
      </section>
      <section className={cx(s.panel, s.right)} aria-label="Selected cell and totals">
        <Detail pack={pack} pick={pick} stale={stale} onCopy={onCopy} />
        <BarCard pack={pack} stale={stale} />
        <BandCard pack={pack} />
        <EvidenceCard pack={pack} stale={stale} />
      </section>
    </main>
  );
}

function Detail({ pack, pick, stale, onCopy }: { pack: LabPack; pick: string | null; stale: boolean; onCopy: Props["onCopy"] }) {
  const [shownBrief, setShownBrief] = useState<string | null>(null);
  const c = pick ? pack.cells[pick] : undefined;
  if (!pick || !c) {
    return <div className={s.tcard}><div className={s.thead}><h2 className={s.k}>Selected cell</h2></div><p className={s.muted}>{pick ? `Cell ${pick} is not on this pack's map.` : "Choose a row to see its evidence."}</p></div>;
  }
  const x = opOf(pack, pick);
  const shot = evidenceStep(pack, pick);
  const src = frameSrc(shot?.frame);
  const brief = cellBrief(pack, pick);
  return (
    <div className={s.tcard} data-testid="lab-cell-detail">
      <div className={s.thead}><h2 className={s.k}>Cell {pick}</h2><Pill tone={shown(cellTone(pack, c), stale)}>{cellWord(pack, c)}</Pill></div>
      <p style={{ margin: "0 0 8px" }}><b>{x.state.title ?? ""}.</b> {x.op?.label ?? ""}. In short: {cellWords(c.status)}.</p>
      <div className={cx(s.box, s.boxExp)} style={{ marginBottom: 8 }}><b>Expected.</b> {expected(pack, pick) || "not given"}</div>
      <div className={s.kv}>
        <span>Ship-blocking rank</span><b>{c.rank ?? "not given"}</b>
        <span>Passes / failures counted <Tag kind="ver" /></span><b>{num(c.passes)} / {num(c.fails)}</b>
        <span>Last observed</span><b>{(c.last || "never").slice(0, 16)}</b>
        <span>Where</span><b>{c.env || "nowhere yet"}</b>
        <span>Customers who pass through <Tag kind="sim" /></span><b>{pct(c.share)}</b>
        <span>Would-be finishers at risk <Tag kind="sim" /></span><b>{num(c.at_risk)}</b>
      </div>
      {c.note ? <p className={s.muted} style={{ margin: "8px 0 0" }}>{c.note}</p> : null}
      {/* eslint-disable-next-line @next/next/no-img-element -- data: URL from the pack only */}
      {src ? <img className={s.thumb} alt="Screenshot from the run that observed this cell" src={src} /> : null}
      <div className={s.ref} style={{ marginTop: 6 }}>{c.refs?.length ? c.refs[c.refs.length - 1] : "no evidence file"}</div>
      <div style={{ marginTop: 10 }}>
        <button className={s.tool} onClick={() => { setShownBrief(brief); onCopy(brief, "Brief copied"); }}>Copy this as a brief</button>
      </div>
      {shownBrief ? <textarea className={s.copy} readOnly aria-label="Brief to copy" value={shownBrief} /> : null}
    </div>
  );
}

function BarCard({ pack, stale }: { pack: LabPack; stale: boolean }) {
  const b = pack.bar;
  if (!b) return <div className={s.tcard}><div className={s.thead}><h2 className={s.k}>Lab bar</h2></div><p className={s.muted}>This pack carries no lab bar, so whether it is met is unknown.</p></div>;
  const gates = b.gates ?? [];
  const n = (r: string) => gates.filter((g) => g.result === r).length;
  const met = b.met === true ? "MET" : b.met === false ? "NOT MET" : "UNKNOWN";
  return (
    <div className={s.tcard}>
      <div className={s.thead}><h2 className={s.k}>Lab bar</h2><Pill tone={shown(met === "MET" ? "ok" : met === "NOT MET" ? "bad" : "none", stale)}>{met}</Pill></div>
      <div className={s.big}>{num(b.passed)}<span className={s.dim} style={{ fontSize: 15 }}> of {num(b.total)} gates</span></div>
      <div className={s.gchips}>{gates.map((g, i) => <i key={g.id ?? i} className={cx(toneClass(shown(tone(g.result), stale)), isDashed(g.result) && s.dashed)} title={`${g.result}: ${g.says || g.id} (${g.text ?? ""})`} />)}</div>
      <div className={s.muted} style={{ fontSize: 13 }}>{n("PASS")} pass · {n("FAIL")} fail · {n("UNKNOWN")} not measured</div>
      <p className={s.dim} style={{ margin: "8px 0 0", fontSize: 11 }}>Meeting the lab bar is not a release decision. That verdict is readiness-architect&apos;s, then Phill&apos;s.</p>
    </div>
  );
}

/** Every figure here is SIMULATED, so none is coloured. */
function BandCard({ pack }: { pack: LabPack }) {
  const sim = pack.sim;
  const bd = sim?.band;
  if (!sim || !bd) return <div className={s.tcard}><div className={s.thead}><h2 className={s.k}>Customers who finish</h2></div><p className={s.muted}>No simulation in this pack.</p></div>;
  const x = (v: number | undefined) => `${typeof v === "number" ? Math.min(100, Math.max(0, 100 * v)).toFixed(1) : 0}%`;
  const width = typeof bd.high === "number" && typeof bd.low === "number" ? Math.max(0, bd.high - bd.low) : 0;
  return (
    <div className={s.tcard} data-testid="lab-band">
      <div className={s.thead}><h2 className={s.k}>Customers who finish</h2><Tag kind="sim" /></div>
      <div className={s.band}>
        <div className={s.rail} />
        <div className={s.span} style={{ left: x(bd.low), width: x(width) }} />
        <div className={cx(s.tick, s.tickC)} style={{ left: x(bd.ceiling) }} title="The ceiling" />
        <div className={s.tick} style={{ left: x(bd.low) }} /><div className={s.tick} style={{ left: x(bd.high) }} />
        <div className={s.lab} style={{ left: x(bd.low), top: 30 }}>{pct(bd.low, 0)}</div>
        <div className={s.lab} style={{ left: x(bd.high), top: 30 }}>{pct(bd.high, 0)}</div>
      </div>
      <div className={s.kv}>
        <span>If everything worked (the ceiling)</span><b>{pct(bd.ceiling)}</b>
        <span>With today&apos;s known defects</span><b>{pct(bd.high)}</b>
        <span>Counting only what is proven</span><b>{pct(bd.low)}</b>
        <span>Swing caused by the unproven</span><b>{typeof bd.width === "number" ? `${(100 * bd.width).toFixed(1)} pts` : "not given"}</b>
        <span>Would-be finishers on proven cells only</span><b>{pct(sim.vouched?.share)}</b>
        <span>Decisions resting on a guess <Tag kind="ass" /></span><b>{pct(sim.policy_sources?.prior)}</b>
      </div>
      <p className={s.dim} style={{ margin: "8px 0 0", fontSize: 11 }}>{num(sim.journeys)} simulated customers, seed {String(sim.seed ?? "not given")}. A model for ranking what to prove next. It measures nothing.</p>
    </div>
  );
}

function EvidenceCard({ pack, stale }: { pack: LabPack; stale: boolean }) {
  const counts = pack.counts;
  if (!counts) return <div className={s.tcard}><div className={s.thead}><h2 className={s.k}>Evidence by cell</h2><Tag kind="ver" /></div><p className={s.muted}>This pack carries no counts, so how much is proven is unknown.</p></div>;
  const total = CELL_ORDER.reduce((a, k) => a + (counts[k] ?? 0), 0);
  const tones = { proven: pack.commit ? "ok" : "none", defect: "bad", gap: "warn" } as const;
  return (
    <div className={s.tcard}>
      <div className={s.thead}><h2 className={s.k}>Evidence by cell</h2><Tag kind="ver" /></div>
      <div className={s.big}>{num(counts.proven)}<span className={s.dim} style={{ fontSize: 15 }}> of {num(total)} proven, as the lab counted them</span></div>
      <div className={s.stack}>
        {total > 0 ? CELL_ORDER.map((k) => counts[k] ? (
          <i key={k} className={cx(toneClass(shown((tones as Record<string, "ok" | "bad" | "warn" | "none">)[k] ?? "none", stale)), k === "unmeasured" && s.dashed)} style={{ width: `${(100 * counts[k]) / total}%` }} title={`${counts[k]} ${k}`} />
        ) : null) : null}
      </div>
      <div className={s.legend}>
        {CELL_ORDER.map((k) => counts[k] ? <span key={k} title={cellWords(k)}><Dot tone={shown((tones as Record<string, "ok" | "bad" | "warn" | "none">)[k] ?? "none", stale)} dashed={k === "unmeasured"} />{counts[k]} {k}</span> : null)}
      </div>
    </div>
  );
}
