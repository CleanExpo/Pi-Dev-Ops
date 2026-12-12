// Nexus Simulation Lab — the Simulation Lab view: journey left, the browser window centre,
// Expected against Actual right, the replay strip below (port of lab-console.html).
"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { frameSrc, num, pct, secs } from "@/lib/lab/format";
import type { LabPack } from "@/lib/lab/pack";
import { expected, itemTitle, stepGlyph, stepsOf, stepTone, subline, type Item, type Scenario, type StepView } from "@/lib/lab/steps";
import { cellMeaning, cellTone, cellWord, cellWords, runTag, shown, tone } from "@/lib/lab/tone";
import { BrowserChrome, cx, GLYPH, Tag, toneClass } from "./bits";
import s from "./lab.module.css";
import { Replay } from "./Replay";
import { DecisionMap } from "./DecisionMap";

interface Props {
  pack: LabPack; items: Item[]; item: number; step: number; scenario: Scenario; stale: boolean;
  onItem: (i: number) => void; onStep: (i: number) => void; onScenario: (s: Scenario) => void;
}

export function SimLabView({ pack, items, item, step, scenario, stale, onItem, onStep, onScenario }: Props) {
  const it = items[item];
  const st = stepsOf(pack, it, scenario);
  const cur = st[step];
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);

  useEffect(() => {
    if (!playing) return;
    const t = setInterval(() => {
      if (step >= st.length - 1) setPlaying(false);
      else onStep(step + 1);
    }, 1600 / speed);
    return () => clearInterval(t);
  }, [playing, speed, step, st.length, onStep]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === "TEXTAREA" || tag === "INPUT" || tag === "SELECT") return;
      if (e.key === "ArrowRight" || e.key === "ArrowDown") { e.preventDefault(); setPlaying(false); onStep(Math.min(st.length - 1, step + 1)); }
      else if (e.key === "ArrowLeft" || e.key === "ArrowUp") { e.preventDefault(); setPlaying(false); onStep(Math.max(0, step - 1)); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [step, st.length, onStep]);

  if (!it) {
    return (
      <main className={cx(s.app, s.ops)}>
        <section className={cx(s.panel, s.stage)}>
          <div className={s.empty}><h2>Nothing to show yet</h2><p>This pack has no recorded run and no simulation. Ingest a run, then run a lab cycle.</p></div>
        </section>
      </main>
    );
  }
  const runs = items.map((x, i) => [x, i] as const).filter(([x]) => x.kind === "run");
  const sims = items.map((x, i) => [x, i] as const).filter(([x]) => x.kind === "journey");

  return (
    <main className={s.app}>
      <section className={cx(s.panel, s.left)} aria-label="Journey">
        <div className={s.ph}>
          <select className={s.jsel} aria-label="Journey" value={item} onChange={(e) => { setPlaying(false); onItem(Number(e.target.value)); }}>
            {runs.length ? <optgroup label="Recorded runs">{runs.map(([x, i]) => <option key={i} value={i}>{itemTitle(pack, x)}</option>)}</optgroup> : null}
            {sims.length ? <optgroup label="Simulated customers">{sims.map(([x, i]) => <option key={i} value={i}>{itemTitle(pack, x)}</option>)}</optgroup> : null}
          </select>
        </div>
        <ol className={s.steps}>
          {st.map((x, i) => (
            <li key={i}>
              <button className={cx(s.st, toneClass(shown(stepTone(pack, x), stale)), x.cls === "unmeasured" && s.dashed, x.beyond && s.beyond)}
                aria-current={i === step} data-step-class={x.cls} onClick={() => { setPlaying(false); onStep(i); }}>
                <span className={s.ic}>{stepGlyph(pack, x, GLYPH, stale)}</span>
                <span><b>{i + 1}. {x.title}</b><small>{subline(x, it, pack)}</small></span>
              </button>
            </li>
          ))}
          {!st.length ? <li className={s.muted}>No steps.</li> : null}
        </ol>
      </section>
      <section className={cx(s.panel, s.stage)} aria-label="Stage">
        {it.kind === "run" ? (
          <BrowserChrome tab={`${pack.title ?? "Product"} — ${cur ? cur.title : ""}`} url={cur?.url || "no address recorded"} kind={runTag(pack, it.run)}>
            <Screenshot frame={cur?.frame} />
          </BrowserChrome>
        ) : (
          <BrowserChrome tab={`Decision map — ${itemTitle(pack, it).split(" · ")[0]}`} url={`simulated customer ${it.j.id} · not a recording`} kind="sim">
            <DecisionMap pack={pack} persona={it.j.persona} st={st} step={step} stale={stale} />
          </BrowserChrome>
        )}
      </section>
      <section className={cx(s.panel, s.right)} aria-label="This step">
        {cur ? <ThisStep pack={pack} it={it} cur={cur} step={step} total={st.length} scenario={scenario} stale={stale} /> : <div className={s.ph}><h2 className={s.pt}>No step</h2></div>}
      </section>
      <section className={cx(s.panel, s.time)} aria-label="Replay">
        <Replay pack={pack} it={it} st={st} step={step} scenario={scenario} stale={stale} playing={playing} speed={speed}
          onStep={(i) => { setPlaying(false); onStep(i); }} onScenario={(sc) => { setPlaying(false); onScenario(sc); }}
          onSpeed={setSpeed} onPlay={() => { if (playing) setPlaying(false); else { if (step >= st.length - 1) onStep(0); setPlaying(true); } }} />
      </section>
    </main>
  );
}

/** A screenshot shows only when it is a data: image (proxy.ts image policy); otherwise it says why not. */
export function Screenshot({ frame }: { frame: string | undefined }) {
  const [broken, setBroken] = useState(false);
  const src = frameSrc(frame);
  useEffect(() => setBroken(false), [frame]);
  if (!frame) return <div className={s.none}>No screenshot was recorded for this step.</div>;
  if (!src) return <div className={s.none} data-testid="lab-shot-unavailable">Screenshot not available here: the pack points at a file on the machine that ran the lab, which Mission Control cannot open.</div>;
  if (broken) return <div className={s.none}>The recorded screenshot could not be drawn.</div>;
  // eslint-disable-next-line @next/next/no-img-element -- a data: URL from the pack; next/image adds nothing here
  return <img alt="Screenshot recorded at the end of this step" src={src} onError={() => setBroken(true)} />;
}

function ThisStep({ pack, it, cur, step, total, scenario, stale }: { pack: LabPack; it: Item; cur: StepView; step: number; total: number; scenario: Scenario; stale: boolean }) {
  const c = pack.cells[cur.cell];
  const exp = expected(pack, cur.cell);
  const t = shown(stepTone(pack, cur), stale);
  let chip: string;
  if (it.kind === "run") {
    chip = ({ pass: t === "ok" ? "✓ Passed" : "Passed", fail: "✕ Failed", gap: "! Known gap", elsewhere: "Passed on another commit", unmapped: "Passed, not on the map" } as Record<string, string>)[cur.cls] ?? "? Not measured";
  } else {
    chip = cur.beyond ? "Not reached" : cur.halted ? "■ Stopped" : cur.status === "proven" ? (t === "ok" ? "✓ Proven" : cellWord(pack, c)) : cur.status === "none" ? "No proof needed" : "Assumed";
  }
  const boxTone = tone(cur.cls);
  return (
    <>
      <div className={s.ph}><h2 className={s.pt}>Step {step + 1} of {total}</h2><span className={cx(s.chip, toneClass(t))} data-testid="lab-step-chip">{chip}</span></div>
      <div className={s.rbody}>
        <h3>Expected</h3>
        <div className={cx(s.box, s.boxExp)}>{exp || "This step names no cell on the map, so the lab has no expectation for it and cannot count it. Map it, or tag the test with its cell."}</div>
        {it.kind === "run" ? (
          <>
            <h3>Actual</h3>
            <div className={cx(s.box, boxTone === "bad" && s.boxBad, boxTone === "warn" && s.boxWarn)} data-testid="lab-actual">
              {cur.note || cur.outcome || "No note was recorded."}
              {cur.errs.length ? <div className={s.ref}>{cur.errs.length} console error(s): {cur.errs[0]}</div> : null}
              {cur.bad.length ? <div className={s.ref}>{cur.bad.length} failed response(s): {String(cur.bad[0].status ?? "")} {cur.bad[0].url ?? ""}</div> : null}
            </div>
            <div className={s.box}><div className={s.rows}>
              <span>Where</span><b>{it.run.env || "not named"}</b>
              <span>Commit</span><b className={s.mono}>{(it.run.commit || "not named").slice(0, 16)}</b>
              <span>Run</span><b className={s.mono}>{it.run.id ?? "not named"}</b>
              {it.who ? <><span>Persona</span><b>{pack.personas?.[it.who]?.label ?? it.who}</b></> : null}
              {typeof cur.ms === "number" ? <><span>Took</span><b>{secs(cur.ms)}</b></> : null}
              <span>Recorded as</span><b className={s.mono}>{cur.outcome ?? "not given"}</b>
            </div></div>
          </>
        ) : (
          <>
            <h3>Evidence</h3>
            <div className={cx(s.box, boxTone === "bad" && s.boxBad, boxTone === "warn" && s.boxWarn)}>
              {cur.beyond ? `Not reached in the ${scenario} scenario: this customer was stopped at step ${(cur.stopAt ?? 0) + 1}.`
                : `${cur.halted ? `Stopped here in the ${scenario} scenario, because ` : cur.status !== "proven" && cur.status !== "none" ? `The ${scenario} scenario lets this through, although ` : "The customer carries on: "}${cur.status === "proven" ? cellMeaning(pack, c) : cellWords(cur.status)}.`}
              {c?.note ? <div className={s.ref}>{c.note}</div> : null}
            </div>
            <div className={s.box}><div className={s.rows}>
              <span>Persona</span><b>{pack.personas?.[it.j.persona ?? ""]?.label ?? it.j.persona ?? "not given"}</b>
              {it.j.traits?.length ? <><span>Traits</span><b>{it.j.traits.join(", ")}</b></> : null}
              <span>Does</span><b>{cur.action}</b>
              <span>Customer</span><b className={s.mono}>{String(it.j.id)} · seed {String(pack.sim?.seed ?? "not given")}</b>
              {c ? <><span>Pass through <Tag kind="sim" /></span><b>{pct(c.share)} of customers</b></> : null}
            </div></div>
          </>
        )}
        {c ? (
          <Link className={s.primary} href={`/command-centre/lab?view=engineering-recovery&cell=${encodeURIComponent(cur.cell)}`}>
            {it.kind === "run" && !cur.ok ? "Inspect failure" : "Inspect cell"}
          </Link>
        ) : null}
        <div className={s.labline}>
          <Tag kind={it.kind === "run" ? runTag(pack, it.run) : "sim"} />{" "}
          {pack.bar ? `Lab bar ${num(pack.bar.passed)} of ${num(pack.bar.total)} gates · ` : ""}
          {num(pack.counts?.proven)} cells proven · <Link className={s.linkish} href="/command-centre/lab?view=engineering-recovery">what to fix and prove next</Link>
        </div>
        {cellTone(pack, c) === "none" && c?.status === "proven" ? <div className={s.ref}>Marked proven, but no pass on the target commit is linked, so it is not shown as proof.</div> : null}
      </div>
    </>
  );
}
