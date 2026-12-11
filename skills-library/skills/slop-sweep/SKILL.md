---
name: slop-sweep
description: Runs a mechanical banned-pattern lint over client-facing copy (pages, components, emails, posts, docs) and fails on the Nexus doctrine's banned phrases, emoji, brand names a project must not show, and figures with no source. Use before shipping or committing any words a client or the public will read, when asked to "sweep for slop", "lint the copy" or "check for banned phrases", or when building a copy gate into a repo's checks.
---

# slop-sweep

A lint, not an editor. It finds the patterns the house has already banned and exits 1 so a
build or a person cannot miss them. Rewriting the words is a separate job: use `unslop` to
cut AI tells from prose, and `nexus-copywriter` or `brand-guardian` to judge claims, voice
and proof. This skill is the cheap first pass that runs every time.

## What it catches

| Kind | Rule | Source |
|---|---|---|
| banned phrase | leverage, unleash, transformative, holistic, synergy, journey, "in today's fast-paced world", "not just X, but Y", "it's important to note" | Nexus doctrine 4.6 (`~/2nd Brain/2nd Brain/Wiki/nexus-doctrine.md`), plus the console lint's own addition |
| emoji | any pictograph, dingbat or flag character | house rule: no emoji in client copy |
| brand name | names passed with `--exclude-brand` or a config file | doctrine 4.8: each brand speaks in its own voice; a client surface for one brand must not name the others |
| unsourced figure | in prose files only (.md, .mdx, .txt, .html): a percentage, an "Nx" multiplier, "N clients/customers/reviews", or "trusted by", with no `http`, `source:` or footnote on the same line | doctrine 4.7: one unverifiable specific claim fails client copy |

What it does not catch, so do not claim it does: invented testimonials, fake logos, a
real-looking number with a fake source, rhetorical questions, hedge stacks, and tone.
Those need a reader; run `nexus-copywriter` or `brand-guardian` for them.

## How to run it

```bash
python3 ~/.claude/skills/slop-sweep/scripts/slop_sweep.py <file-or-folder> [...]
python3 ~/.claude/skills/slop-sweep/scripts/slop_sweep.py --exclude-brand "Other Brand" src/app/portal
python3 ~/.claude/skills/slop-sweep/scripts/slop_sweep.py --config slop.json content/
```

- Stdlib Python 3, no install. Folders are walked for .md .mdx .txt .html .htm .ts .tsx .js
  .jsx .mjs .css .json, skipping `node_modules` and dot-folders.
- Config is JSON: `{"brands": ["Name"], "phrases": ["extra phrase"]}`. Keep one config per
  project in that project's repo; the brand list is per project, never global.
- Exit 0: scanned and clean. Exit 1: hits, each printed as `file:line  kind "label"  text`,
  a named path that does not exist, or **no files found** (an empty scan is not a pass).
  Exit 2: a config that is not valid JSON or not lists of strings.

**Done when:** the command exits 0 on the exact files you will ship, and you can quote the
`N file(s) clean` line.

## Wiring it into a repo

1. Point it at the client-facing paths only (the components, pages and content a client
   sees). Scanning the whole repo drowns the signal in test fixtures and internal docs.
2. Name the project's excluded brands in its config and commit the config.
3. Run it in the project's check script or CI so a hit fails the build.
4. Prove the gate can fail before trusting a pass: plant one banned phrase in a scratch copy
   of a real file, run it, see exit 1 and the named hit, then remove the plant.

**Done when:** the repo's check fails on a planted phrase and passes on the real tree.

## Fixing a hit

- Banned phrase: rewrite the sentence plainly. Say what happens, to whom, by when.
- Emoji: delete it. Use a real icon from the product's icon set if the UI needs one.
- Brand name: remove it from this surface. If the mention is genuinely required, it belongs
  on a surface for that brand, not here.
- Unsourced figure: add the source on the same line, or cut the number. Never invent a
  source to clear the lint.

Never weaken the rules to get a pass. A false positive gets a narrower rule and a test that
shows both the false positive passing and the real case still failing.

## Origin and tests

Ported from the Unite-Group portal console lint (`apps/web/scripts/check-console-copy.mjs`
on branch `uni-3712-portal-assistant`, UNI-3712), which checks phrases, emoji and five
portfolio brand names. This version takes brands as input and adds the unsourced-figure rule.

Tests: [`tests/test_slop_sweep.py`](tests/test_slop_sweep.py) runs the script on planted and
clean text: each banned pattern, emoji, a named brand, a config file, an unsourced figure
with and without a source, a code-file width that must not fire, an empty scan, a missing
named path and malformed configs. It was run red before the script existed, and a copy with the `leverage` rule and
the figure check removed fails two named tests.
