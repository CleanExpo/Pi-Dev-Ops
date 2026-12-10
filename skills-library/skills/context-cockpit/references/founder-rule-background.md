# Founder rule background (on demand, not auto-loaded)

Moved word for word from CLAUDE.md on 14/11/2026 so the always-loaded instruction closure stays under its
byte baseline (scripts/check-context-entrypoint.py). The rules themselves stay in CLAUDE.md; this file
holds the quotes, file locations and why-stories behind them. Do not @-import this file.

## Subscription accounts only (Release and financial boundaries)

(founder, 26/10/2026: "We are using Accounts not API calls")

## TypeSafe Jev exception (Release and financial boundaries)

(founder, 28/10/2026: "I give JEV TYPESAFE API Authority to be used - HARD CODE THIS CHANGE")

## Brand logos and visual checking: approved logo specifications and file locations

- NRPG = National Restoration Professionals Group. APPROVED LOGO (Phill picked 25/10/2026): "The Reveal": NRPG in Inter Tight Black, left part an outline, right part solid blue (#1F5BFF light / #4F86FF dark) along one diagonal sweep; descriptor NATIONAL RESTORATION PROFESSIONALS GROUP in Inter Tight Medium. Files (outlined SVG + transparent PNG): Mini `/Volumes/Storage Unit/Unite-Group/brand-assets/nrpg/03-reveal/`; MacBook `~/session-handoffs/brand-assets/nrpg/03-reveal/`. RETIRED: the blue/navy shield (23/10) and the round gold "NRP Restoration" badge; never use either.
- Trade Hall APPROVED LOGO (Phill picked 25/10/2026): "The Floor": seven booths seen from above forming an H, the middle booth orange (#F26B1D), navy #0F2742 or white on dark; "Trade Hall" in Inter Tight Black. Files: Mini `/Volumes/Storage Unit/Unite-Group/brand-assets/trade-hall/03-floor/`; MacBook `~/session-handoffs/brand-assets/trade-hall/03-floor/`. RETIRED: the three-arches logo; never use it.
- Synthex logo: use the clean navy tile cut from Synthex `public/synthex-logo.png` (Mini `.../brand-assets/synthex/01-clean-tile/`). Never the old cropped copy with a white border.

## Close-out and clean data: founder quote

Phill: "once a task is complete, close it down correctly, push and test everything until green and there is no dirty data entering the system - HARD CODE THIS IN". 

## Continuous 1% improvement: founder quote

Phill: "continue finding the 1%s that are going to benefit and increase efficiencies, productivities, security, system repeatabilities, and perform as a full agentic self learning and upgrading System..HARD CODE THIS IS IN AND START MAKING IT HAPPEN!"

## Repeated finding means fix the design: founder quote

Phill: "doing the same thing 9 times and not thinking to dive deeper and actually find the source to resolve and fix is the real issue ... This needs to stop."

## Repeated finding means fix the design: why

Why: the vendor-routing register, 02-04/11/2026. Nine Codex rounds, about 50 findings, but only about four kinds. Each instance was patched alone: the guard grew to 1089 lines, the selftest to 111 cases, the mutation check passed 2 hours, and its timeout kill left a broken guard in the real file.

## Ownership, solo founder, Supabase and production identity: 20/11/2026

Phill said these rules apply globally: every machine, every repo, every agent. Their binding text is the section "Binding text of the 20/11/2026 rules" below, not CLAUDE.md: CLAUDE.md only points here, and this file is not auto-loaded. Read that section before any OpenRouter, review-lane, Supabase or production step. Where CLAUDE.md's subscription-only rule names OpenRouter, the OpenRouter exception below still applies.

- Ownership: "without needing me to babysit you". "If something has a failure and it was merged, it's not on me, it's on you".
- Solo founder: there is no second human. Asking for a second human approver stalls every PR; the second and third reviews are the independent model lanes, enforced by nexus/release-receipt.
- OpenRouter review lane: approved 19/11/2026 with a $5/day cap; on 20/11/2026 Phill fixed the two models (Kimi `moonshotai/kimi-k3.1-pro`, DeepSeek `deepseek/deepseek-v4.1-flash-1017`) after free models were picked instead and wasted his time. CARSI course research may use the same two models at $20/day; no other OpenRouter use. It is a standing exception to the subscription-only rule. Detail: skills/pr-release-gate/references/openrouter-lane.md.
- Supabase: full authority, given six times on 20/11/2026. The supabase-write-gate break-glass file stays a hand-written founder file; that authority is exercised through reviewed migrations and the deploy pipeline, not by creating the file.
- Production identity: a project named "prod" is not proof. `restoreassist-prod-2026` is the RestoreAssist sandbox; read the live app's configured project before acting.
- Cheap checks first: "spend the time now to save 10x time later".

## Binding text of the 20/11/2026 rules (moved out of CLAUDE.md for the byte budget; these still bind)

- **Standing exception to the subscription-only rule: OpenRouter (founder, 19-20/11/2026).** Only `moonshotai/kimi-k3.1-pro` and `deepseek/deepseek-v4.1-flash-1017`: code review at $5/day, CARSI course research at $20/day. Corroboration only; never the independent shell-capable review. Every other OpenRouter use stays closed.
- **Solo founder (20/11/2026):** Phill is the only human gate; never ask for a second human approver. Gates, receipt and Never self-certify are unchanged.
- **Ownership, Supabase and production identity (20/11/2026):** own work from idea to shipped; ask Phill only for founder-only steps, in one list. Supabase authority is given: use reviewed migrations, never create the break-glass file. Prove production from the live app: `restoreassist-prod-2026` is the RestoreAssist sandbox.
