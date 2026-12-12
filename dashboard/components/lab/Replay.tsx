// Nexus Simulation Lab — the replay bar: play, the time ruler with a mark per step and a flag
// on the first failure, speed and scenario switches, and a thumbnail strip.
"use client";

import { useEffect, useRef } from "react";

import { clock, frameSrc } from "@/lib/lab/format";
import type { LabPack } from "@/lib/lab/pack";
import { SCENARIOS, stepGlyph, stepTone, timeModel, type Item, type Scenario, type StepView } from "@/lib/lab/steps";
import { shown } from "@/lib/lab/tone";
import { cx, GLYPH, toneClass } from "./bits";
import s from "./lab.module.css";

interface Props {
  pack: LabPack; it: Item; st: StepView[]; step: number; scenario: Scenario; stale: boolean; playing: boolean; speed: number;
  onStep: (i: number) => void; onScenario: (sc: Scenario) => void; onSpeed: (v: number) => void; onPlay: () => void;
}

export function Replay({ pack, it, st, step, scenario, stale, playing, speed, onStep, onScenario, onSpeed, onPlay }: Props) {
  const tm = timeModel(st);
  const pos = (v: number) => `${((100 * v) / tm.total).toFixed(2)}%`;
  const strip = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = strip.current?.querySelector<HTMLElement>('[aria-current="true"]');
    const box = strip.current;
    if (el && box) box.scrollLeft = Math.max(0, el.offsetLeft - box.offsetLeft - box.clientWidth / 2 + el.offsetWidth / 2);
  }, [step]);
  const flagAt = st.findIndex((x) => !x.ok && !x.beyond && (x.cls === "fail" || x.cls === "halt" || x.cls === "gap"));
  let ticks: number[] = [];
  let tickStep = 0;
  if (tm.timed) {
    tickStep = [500, 1000, 2000, 5000, 10000, 30000, 60000, 300000].find((v) => tm.total / v <= 10) ?? 600000;
    for (let i = 0; i * tickStep <= tm.total; i += 1) ticks.push(i * tickStep);
  } else ticks = [];

  return (
    <>
      <div className={s.rp}>
        <b className={s.pt}>Replay</b>
        <button className={s.playbtn} aria-label={playing ? "Pause" : "Play"} onClick={onPlay}>{playing ? "❚❚" : <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M3 1.5v11l9-5.5z" fill="currentColor" /></svg>}</button>
        <span className={s.clock}>{tm.timed ? `${clock(tm.starts[step] ?? 0)} / ${clock(tm.total)}` : `step ${st.length ? step + 1 : 0} / ${st.length}`}</span>
        <div className={s.ruler}>
          <div className={s.track} />
          <div className={s.fill} style={{ width: pos(tm.starts[step] ?? 0) }} />
          {ticks.map((v) => (
            <span key={v}>
              <span className={s.lab} style={{ left: `clamp(20px, ${pos(v)}, calc(100% - 20px))` }}>{clock(v).slice(0, tickStep < 1000 ? 7 : 5)}</span>
              <span className={s.tk} style={{ left: pos(v) }} />
            </span>
          ))}
          {st.map((x, k) => (
            <button key={k} className={cx(s.mk, toneClass(shown(stepTone(pack, x), stale)))} style={{ left: pos(tm.starts[k]) }}
              aria-label={`Step ${k + 1}: ${x.title}`} onClick={() => onStep(k)} />
          ))}
          {flagAt >= 0 ? (
            <span className={cx(s.flag, stale && s.flagGrey)} data-testid="lab-fail-flag" style={{ left: `clamp(70px, ${pos(tm.starts[flagAt])}, calc(100% - 70px))` }}>
              {"✕ "}{tm.timed ? `${clock(tm.starts[flagAt])} ` : ""}(Step {flagAt + 1})
            </span>
          ) : null}
          <span className={s.head} style={{ left: pos(tm.starts[step] ?? 0) }} />
        </div>
        <div className={s.seg} aria-label="Speed">
          {[0.5, 1, 2].map((v) => <button key={v} aria-pressed={speed === v} onClick={() => onSpeed(v)}>{v}x</button>)}
        </div>
        {it.kind === "journey" ? (
          <div className={s.seg} aria-label="Scenario">
            {SCENARIOS.map((v) => <button key={v} aria-pressed={scenario === v} onClick={() => onScenario(v)}>{v}</button>)}
          </div>
        ) : null}
      </div>
      <div className={s.film}>
        <button className={s.arrow} aria-label="Earlier steps" onClick={() => strip.current?.scrollBy({ left: -560, behavior: "smooth" })}>{"‹"}</button>
        <div className={s.filmstrip} ref={strip}>
          {st.map((x, k) => {
            const t = shown(stepTone(pack, x), stale);
            const src = frameSrc(x.frame);
            return (
              <button key={k} className={cx(s.th, x.beyond && s.beyond)} aria-current={k === step} onClick={() => onStep(k)}>
                {/* eslint-disable-next-line @next/next/no-img-element -- data: URL thumbnails only */}
                <span className={s.im}>{src ? <img alt="" loading="lazy" src={src} /> : x.cell || "no screenshot"}</span>
                <span className={s.cap}><span>{k + 1}. {x.title}</span><b className={cx(s.g, toneClass(t) || s.tNone)}>{stepGlyph(pack, x, GLYPH, stale)}</b></span>
              </button>
            );
          })}
        </div>
        <button className={s.arrow} aria-label="Later steps" onClick={() => strip.current?.scrollBy({ left: 560, behavior: "smooth" })}>{"›"}</button>
      </div>
    </>
  );
}
