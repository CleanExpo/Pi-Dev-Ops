// Nexus Simulation Lab — the decision map a simulated customer walks. Every figure here is
// SIMULATED and drawn in neutral grey; only a cell's own evidence status can carry colour.
import { pct } from "@/lib/lab/format";
import type { LabPack } from "@/lib/lab/pack";
import type { StepView } from "@/lib/lab/steps";
import { cellTone, cellWord, cellWords, isDashed, shown, tone } from "@/lib/lab/tone";
import { cx, Dot, Pill, Tag } from "./bits";
import s from "./lab.module.css";

/** Screens in the order a persona meets them, end screens last (benchmark boardOrder). */
export function boardOrder(pack: LabPack, persona: string | undefined): string[] {
  const p = persona ? pack.personas?.[persona] : undefined;
  const first = p?.start ?? Object.keys(pack.states)[0];
  const seen = new Set<string>();
  const flow: string[] = [];
  const ends: string[] = [];
  const q: string[] = first ? [first] : [];
  const later: string[] = [];
  while (q.length || later.length) {
    const sid = (q.length ? q.shift() : later.shift()) as string;
    if (seen.has(sid) || !pack.states[sid]) continue;
    seen.add(sid);
    (pack.states[sid].end ? ends : flow).push(sid);
    for (const o of Object.values(pack.states[sid].options ?? {})) {
      if (o.to) q.push(o.to);
      if (o.on_fail) later.push(o.on_fail);
    }
  }
  return flow.concat(ends);
}

export function DecisionMap({ pack, persona, st, step, stale }: { pack: LabPack; persona: string | undefined; st: StepView[]; step: number; stale: boolean }) {
  const cur = st[step];
  const visited = new Map<string, number>();
  st.slice(0, step + 1).forEach((x, i) => { if (x.state && !visited.has(x.state)) visited.set(x.state, i + 1); });
  const reach = pack.sim?.states ?? {};
  const opts = cur?.state ? pack.states[cur.state]?.options ?? {} : {};
  return (
    <div className={s.mapwrap}>
      <div className={s.board}>
        {boardOrder(pack, persona).map((sid) => {
          const state = pack.states[sid];
          const isCur = cur?.state === sid;
          const share = reach[sid]?.share;
          return (
            <div key={sid} className={cx(s.node, visited.has(sid) && s.seen, isCur && s.cur, isCur && cur?.halted && s.stop, state.end && s.end)}>
              <div className={s.n}><span>{sid}</span><span>{visited.has(sid) ? `step ${visited.get(sid)}` : ""}</span></div>
              <div className={s.ttl}>{state.title ?? sid}</div>
              <div className={s.cells}>
                {state.end ? <Pill tone={shown(tone(state.end), stale)}>{state.end}</Pill>
                  : Object.entries(state.options ?? {}).map(([k, o]) => {
                    const c = pack.cells[`${sid}/${k}`];
                    return c ? <Dot key={k} tone={shown(cellTone(pack, c), stale)} dashed={isDashed(c.status)} title={`${o.label ?? k}: ${cellWords(c.status)}`} /> : null;
                  })}
              </div>
              <div className={s.reach} title={`SIMULATED: ${pct(share)} of simulated customers reach this screen`}>
                <i style={{ width: `${typeof share === "number" ? Math.min(100, Math.max(0, 100 * share)).toFixed(1) : 0}%` }} />
              </div>
            </div>
          );
        })}
      </div>
      {cur ? (
        <div className={s.card}>
          <h2 className={s.k}>What a customer can do at this screen <Tag kind="sim" /></h2>
          <div className={s.opts}>
            {Object.entries(opts).map(([k, o]) => {
              const c = pack.cells[`${cur.state}/${k}`];
              const t = shown(cellTone(pack, c), stale);
              return (
                <div key={k} className={cx(s.opt, k === cur.cell.split("/")[1] && s.took)}>
                  <Dot tone={t} dashed={isDashed(c?.status)} />
                  <span>{o.label ?? k}</span>
                  <span className={cx(s.dim, s.mono)}>{c ? `${pct(c.share)} of customers` : ""}</span>
                  <Pill tone={t}>{c ? cellWord(pack, c) : "nothing to prove"}</Pill>
                </div>
              );
            })}
          </div>
        </div>
      ) : null}
    </div>
  );
}
