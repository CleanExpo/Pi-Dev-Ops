// Nexus Simulation Lab — Operations Centre: up to six journeys as tiles, each stepping on a
// shared tick. Kiosk monitors open ?view=operations-centre&screen=<1-6> to show one tile.
"use client";

import { useEffect, useState } from "react";

import type { LabPack } from "@/lib/lab/pack";
import { itemTitle, stepsOf, stepTone, type Item, type Scenario } from "@/lib/lab/steps";
import { KIOSK_SCREENS, runTag, shown, type ScreenChoice } from "@/lib/lab/tone";
import { cx, Pill, Tag, toneClass } from "./bits";
import { Screenshot } from "./SimLabView";
import s from "./lab.module.css";

export const OPS_TICK_MS = 2400;

interface Props { pack: LabPack; items: Item[]; scenario: Scenario; screen: ScreenChoice; stale: boolean }

export function OpsView({ pack, items, scenario, screen, stale }: Props) {
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const id = window.setInterval(() => setTick((t) => t + 1), OPS_TICK_MS);
    return () => window.clearInterval(id);
  }, []);
  const list = items.slice(0, KIOSK_SCREENS);

  if (screen.kind === "bad" || (screen.kind === "one" && screen.index >= list.length)) {
    const what = screen.kind === "bad" ? `"${screen.raw}"` : String(screen.index + 1);
    return (
      <main className={cx(s.app, s.ops)}>
        <section className={cx(s.panel, s.stage, s.bare)}>
          <div className={s.empty} data-testid="lab-bad-screen">
            <h2>Screen {what} has nothing to show</h2>
            <p>{screen.kind === "bad"
              ? `Screen addresses are whole numbers from 1 to ${KIOSK_SCREENS}.`
              : `This pack has ${list.length} journey${list.length === 1 ? "" : "s"} to show, so screen ${screen.index + 1} is empty.`}</p>
          </div>
        </section>
      </main>
    );
  }

  const solo = screen.kind === "one" ? screen.index : -1;
  return (
    <main className={cx(s.app, s.ops)}>
      <section className={cx(s.panel, s.stage, s.bare)} aria-label="Journeys">
        {!list.length ? (
          <div className={s.empty} data-testid="lab-ops-empty"><h2>Nothing to show</h2><p>This pack has no recorded run and no simulation.</p></div>
        ) : (
          <div className={cx(s.tiles, solo >= 0 && s.solo)}>
            {list.map((it, n) => (solo >= 0 && n !== solo ? null : <Tile key={n} n={n} pack={pack} it={it} scenario={scenario} tick={tick} stale={stale} />))}
          </div>
        )}
      </section>
    </main>
  );
}

function Tile({ n, pack, it, scenario, tick, stale }: { n: number; pack: LabPack; it: Item; scenario: Scenario; tick: number; stale: boolean }) {
  const st = stepsOf(pack, it, scenario);
  const i = st.length ? tick % st.length : 0;
  const cur = st[i];
  let word = "";
  if (cur) {
    if (it.kind === "run") word = cur.cls === "elsewhere" ? "passed on another commit" : cur.cls === "unmapped" ? "passed, not on the map" : (cur.outcome ?? "not measured");
    else word = cur.halted ? "stopped" : cur.beyond ? "not reached" : cur.status === "none" ? "leaves" : (cur.status ?? "assumed");
  }
  const t = cur && !cur.beyond ? shown(stepTone(pack, cur), stale) : "none";
  return (
    <div className={s.tile} data-testid="lab-tile">
      <div className={s.tileHd}><Pill tone="none">{n + 1}</Pill><b>{itemTitle(pack, it)}</b><Tag kind={it.kind === "run" ? runTag(pack, it.run) : "sim"} /></div>
      {it.kind === "run" && cur?.frame ? (
        <div className={s.tileBd}><Screenshot frame={cur.frame} /></div>
      ) : (
        <div className={cx(s.tileBd, s.tileSim)}>
          <b>{cur ? cur.title : "No steps"}</b>
          <div className={s.mini}>
            {st.map((x, k) => (
              <i key={k} className={cx(x.beyond ? "" : toneClass(shown(stepTone(pack, x), stale)), x.cls === "unmeasured" && s.dashed, x.beyond && s.beyond, k === i && s.on)} />
            ))}
          </div>
        </div>
      )}
      <div className={s.tileFt}>
        <Pill tone={t}>{word || "not given"}</Pill>
        <span className={s.tx}>{cur ? (it.kind === "run" ? cur.title : cur.action) : ""}</span>
        <span className={cx(s.dim, s.mono)}>{st.length ? `${i + 1}/${st.length}` : ""}</span>
      </div>
    </div>
  );
}
