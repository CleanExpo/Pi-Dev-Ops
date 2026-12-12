// Nexus Simulation Lab — small shared pieces. Every colour goes through toneClass, so a
// pack word can only reach a colour the allow-list in lib/lab/tone.ts grants.
import type { ReactNode } from "react";

import type { Tone } from "@/lib/lab/tone";
import s from "./lab.module.css";

const TONE_CLASS: Record<Tone, string> = { ok: s.tOk, bad: s.tBad, warn: s.tWarn, halt: s.tHalt, none: "" };

export function toneClass(t: Tone): string {
  return TONE_CLASS[t];
}

export function cx(...names: (string | false | null | undefined)[]): string {
  return names.filter(Boolean).join(" ");
}

const TAGS = {
  sim: ["SIMULATED", s.tagSim, "Produced by the crowd model. A ranking aid, never proof."],
  ver: ["VERIFIED", s.tagVer, "Observed on the real product by a named run on this commit."],
  rec: ["RECORDED", s.tagRec, "Written by the lab, but not linked to a run on this commit, so it is not shown as proof."],
  ass: ["ASSUMED", s.tagSim, "A stated guess nobody has measured."],
} as const;

/** The provenance tag every figure carries (console.md law 3). */
export function Tag({ kind }: { kind: keyof typeof TAGS }) {
  const [text, cls, title] = TAGS[kind];
  return <span className={cx(s.tag, cls)} title={title} data-tag={text}>{text}</span>;
}

export function Pill({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <span className={cx(s.pill, toneClass(tone))}>{children}</span>;
}

export function Dot({ tone, dashed, title }: { tone: Tone; dashed?: boolean; title?: string }) {
  return <span className={cx(s.dot, toneClass(tone), dashed && s.dashed)} title={title} />;
}

/** The browser window the stage draws: tab, address bar with its provenance tag, body. */
export function BrowserChrome({ tab, url, kind, children }: { tab: string; url: string; kind: keyof typeof TAGS; children: ReactNode }) {
  return (
    <>
      <div className={s.tabsrow}>
        <div className={s.lights} aria-hidden="true"><i /><i /><i /></div>
        <div className={s.btab}><span>{tab}</span></div>
      </div>
      <div className={s.addr}>
        <span aria-hidden="true">{"← → ↻"}</span>
        <div className={s.url}>{url}</div>
        <Tag kind={kind} />
      </div>
      <div className={s.view}>{children}</div>
    </>
  );
}

/** Step marks. The tick is not here: it follows green, so stepGlyph in lib/lab/steps.ts owns it. */
export const GLYPH: Record<string, string> = {
  fail: "✕", gap: "!", halt: "■", unmeasured: "?", assumed: "·",
};
