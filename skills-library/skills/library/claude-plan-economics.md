# Claude plan economics — what a Max 20x actually buys, and how to not burn it in a day

Written 23/09/2026 from Anthropic's own docs, all fetched live that day, plus a measurement
over this estate's own 1,623 transcripts. Re-read the sources before trusting any number here;
prices and limits move.

Sources: `anthropic.com/claude-opus-5-5` · `support.claude.com/en/articles/14552983` (models,
usage and limits in Claude Code) · `.../9797557` (usage limit best practices) ·
`.../17007452` (what is a limit reset). **`r.jina.ai/<url>` is not needed for
support.claude.com, but openai.com needs it — see `openai-gpt6-models.md`.**

---

## Contents
- [0. The finding that matters more than any price](#0-the-finding-that-matters-more-than-any-price)
- [1. Prices, per 1M tokens](#1-prices-per-1m-tokens)
- [2. Limits — how the plan actually meters](#2-limits-how-the-plan-actually-meters)
- [3. The five habits, ranked by what they are worth here](#3-the-five-habits-ranked-by-what-they-are-worth-here)
- [4. Long-running and high-volume work — the shape that actually holds](#4-long-running-and-high-volume-work-the-shape-that-actually-holds)
- [5. This estate's configuration, as set 23/09/2026](#5-this-estates-configuration-as-set-23092026)
- [6. Model ids, and how to check one is real](#6-model-ids-and-how-to-check-one-is-real)
- [7. Two Opus 5.5 behaviours that are not price](#7-two-opus-55-behaviours-that-are-not-price)

## 0. The finding that matters more than any price

Measured 23/09/2026 over `~/.claude/projects/**/*.jsonl` — 1,623 files, 1,271 sessions with
usage records, 143,364 assistant turns:

| | |
|---|---|
| Total cache-read tokens | **40,502,836,167** |
| Mean context re-read per turn | 282,517 |
| **Median session** mean context | **58,721** |
| p90 session mean context | 177,986 |

Now the top eight sessions:

| turns | cache-read tokens | avg context per turn |
|---|---|---|
| 10,037 | 3,235,558,127 | 322,363 |
| 9,047 | 3,068,424,949 | 339,164 |
| 6,139 | 2,032,709,817 | 331,114 |
| 3,711 | 1,777,303,316 | 478,928 |
| 2,506 | 1,232,390,616 | 491,775 |
| 2,743 | 1,214,886,789 | 442,904 |
| 2,215 | 1,158,327,942 | 522,947 |
| 2,062 | 1,004,942,274 | 487,362 |

**Eight sessions out of 1,271 are 36.4% of every cache-read token this estate has ever spent.**

The mechanism, from Anthropic's own doc: *"Every turn sends the conversation so far — every
previous message in this session."* So cost per turn ≈ current context size, and total session
cost ≈ turns × average context. A session running at 500k context for 2,000 turns spends a
billion tokens **whether or not anything useful happened in it.**

The median session is fine. The estate does not have a usage problem; it has eight sessions.

### What this means in one sentence

> A Max 20x is not burned by doing too much work. It is burned by doing work inside a session
> that was never cleared.

---

## 1. Prices, per 1M tokens

| | Opus 5.5 | Opus 5 | Why it matters |
|---|---|---|---|
| **Cache reads** | **$0.20** | $0.50 | 60% cut. This is the line the estate actually spends on — see §0 |
| Input | $4 | $5 | |
| Output | $20 | $25 | |
| Cache writes | $5 | $6.25 | |

Opus 5.5 also uses **fewer tokens per task**. Anthropic measures the two effects together as
**~40% lower cost on typical workloads**, and >30% faster output. Fast mode is $8 / $40.

Applied to this estate's measured 40.5B cache reads, the rate change alone is the difference
between $20,251 and $8,101 of API-equivalent value.

**On a subscription none of that is billed** — but the plan meters the same tokens, so a 60%
cheaper read is 2.5× more work inside the same five-hour window.

---

## 2. Limits — how the plan actually meters

- **Two windows run at once:** a rolling **five-hour session** limit and a **weekly** limit.
  Both visible at `claude.ai/settings/usage`. The weekly page shows a separate bar for Fable.
- **Limits are shared across the whole account** — claude.ai, Desktop, Mobile, the terminal, and
  Claude Code inside VS Code / Cursor / JetBrains all draw on one pool.
- **Opus 5.5 raised the five-hour limits** on Pro, Max, Team and seat-based Enterprise.
- What consumes the limit: message length, attachment size, **current conversation length**,
  tool usage, model choice, **effort level**, artifacts, and multi-step tasks.

### Limit resets — free, savable, and easy to miss

Anthropic grants occasional **limit resets** to eligible plans. Verbatim from the doc:

> "Depending on the limit reset shown, either your five-hour session limit or your weekly usage
> limit go back to full right away… **You don't have to wait until you reach a limit to use it.**
> Once you use it, you can't undo it."

- Claim at **Settings → Usage → Resets → "Reset for free"**.
- **The button does not exist in Claude Code, the terminal, or mobile.** Browser or Desktop only.
- An unclaimed reset **expires** on the date shown, and is **lost entirely if you downgrade or
  cancel** first.
- A reset does not refund usage already billed and does not touch the usage-credit balance.

**With two Max accounts, check both.** Each account has its own reset.

---

## 3. The five habits, ranked by what they are worth here

Anthropic's own framing: *"Almost every 'I burned through my limit by lunchtime' report traces
back to one of these five."* Reordered below by what §0 says actually bites in this estate.

1. **`/clear` between tasks.** The single highest-value lever, and the one §0 indicts. The test
   Anthropic gives: *if your next prompt would make perfect sense in a brand-new terminal, clear
   before sending it.* `CLAUDE.md` and project files survive; only chat history goes. It cannot
   be undone — use `/compact` instead when the history still matters mid-task.
2. **Match the model to the job.** `/model opusplan` is built in: **Opus writes the plan, Sonnet
   executes it**, and switching does not clear the conversation, so Sonnet still sees everything
   Opus produced. Anthropic's split: Sonnet for most coding, Opus for hard debugging and
   cross-cutting change, Haiku for renames, log lines and boilerplate.
3. **Do not run at 1M context by default.** A `[1m]` suffix on the default model lets every
   session grow to 1M before compacting, so each turn re-reads up to 1M tokens. At 200k the
   harness auto-compacts and each turn re-reads at most 200k. §0's top eight sessions averaged
   322k–523k per turn; none of them could have done that at 200k.
4. **Point at files, do not paste them.** Anything pasted sits in context in full for the rest of
   the session. **`@file` injects the whole file plus its entire `CLAUDE.md` tree** — use a bare
   path when the goal is to save tokens. Trim stack traces to 20–30 lines.
5. **Keep `CLAUDE.md` lean.** Prepended to every turn. Anthropic's rule: *two strikes* — only add
   a note the second time you correct Claude on the same thing — and keep it under ~200 lines.
   *"Stale notes are worse than missing notes because they actively misdirect Claude."*
6. **Ask for a plan before anything touching more than two or three files.** A plan costs a few
   hundred tokens; a wrong 400-line diff costs thousands twice.

---

## 4. Long-running and high-volume work — the shape that actually holds

The failure mode is one immortal session. The shape that survives:

- **One session per task, cleared between tasks.** Not one session per day, and never one session
  per project.
- **Plan on Opus, execute on Sonnet** (`/model opusplan`). Most long jobs are mechanical after
  the plan.
- **Memory, not context, carries what must survive.** Anthropic's advice is to lean on project
  knowledge and prior-conversation search rather than re-supplying context. Here that is
  `~/.claude/projects/-Users-phillmcgurk/memory/` and `/session-handoff`. A 1M window used as a
  substitute for written memory is the most expensive possible way to remember something.
- **Fan work out to subagents.** A subagent carries its own context and returns a distilled
  verdict, so bulk greps and sweeps never enter the parent's per-turn re-read.
- **Split across accounts by weight, not by machine.** Daily driver on one Max; the long
  migration or audit on the other, where a 1M window is genuinely earned.

---

## 5. This estate's configuration, as set 23/09/2026

| Surface | Setting | Why |
|---|---|---|
| `~/.claude/settings.json` (MacBook) | `claude-opus-5-5` | 200k, auto-compacts. Was `claude-opus-5[1m]` |
| Mac Mini `~/.claude/settings.json` | `claude-opus-5-5` | was `opus[1m]` |
| Windows `%USERPROFILE%\.claude\settings.json` | `claude-opus-5-5` | was `opus[1m]` |
| `claude-b` alias (`~/.zshrc`) | `CLAUDE_CONFIG_DIR=~/.claude-b claude --model "claude-opus-5-5[1m]"` | Second Max account **and** the 1M window, for migrations and audits only |
| Pi-Dev-Ops `app/server/model_registry.py` | `ANTHROPIC_OPUS = "claude-opus-5-5"` | commit `89bbdb25`. SSOT; every consumer reads through it |

`settings.json` is gitignored, so all three machines were changed by hand. Re-check after any
machine rebuild — wired is not synced.

---

## 6. Model ids, and how to check one is real

| Model | id | State 28/11/2026 |
|---|---|---|
| Opus 5.5 | `claude-opus-5-5` | **Live, probed.** `[1m]` suffix accepted |
| Opus 5 | `claude-opus-5` | superseded by Opus 5.5 (history row; do not pin) |
| Sonnet 5.5 | `claude-sonnet-5-5` | current |
| Haiku 5.5 | `claude-haiku-5-5` | current |
| Haiku 4.5 | `claude-haiku-4-5-20251001` | older, still answers |

Sonnet 5.5 and Haiku 5.5 were announced in the Opus 5.5 post as *"will follow in the coming
weeks"* and have since shipped. Pin only an id you have probed on the surface you will use.

**Always probe with a negative control**, because a stale CLI refuses a brand-new model with the
same error it gives a typo:

```bash
claude -p "say OK" --model claude-opus-9-9-nonexistent   # must FAIL
claude -p "say OK" --model <the id you are checking>     # must return OK
```

`/model` inside a session is the authority on what this account can reach.

---

## 7. Two Opus 5.5 behaviours that are not price

- **Thinking cannot be disabled.** There is no thinking-off mode.
- **Cybersecurity work is transparently re-routed to `claude-opus-4-8`** by the model's own
  safeguards, and biology work to Opus 5. A cyber task may therefore report a different model
  than the one requested — that is the vendor's routing, not a harness bug. The Cyber
  Verification Program lifts it for verified practitioners.
