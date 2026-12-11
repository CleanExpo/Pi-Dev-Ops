# Design gate — client-facing visuals

Founder rule (Phill, 12/11/2026): "skin deep AI slop ... not the required Specialised Skills,
Agents, Board Discussions, Senior Project Manager and Red overview". Two CCW console drafts reached
him in one morning: the first in a generic canvas look that ignored the Unite-Group portal, the
second in the portal's tokens but entirely dark. Neither had been rendered or critiqued. This page
is the pathway every client-facing visual now takes; `scripts/design_gate.py` enforces it.

## Scope

Any screen, console, portal page, dashboard, prototype, design canvas, mock-up or deck that a
client or Phill will look at. A prototype counts: "it is only a mock-up" is how draft 1 skipped
the Board. Internal tooling nobody outside the build sees is out of scope.

## Steps (in order; nothing is shown before step D passes)

A. **House-system brief, before the first pixel.** Write `design-brief.md` beside the spec:
   - `## Tokens`: `path:line` of the target product's real colour and type tokens, always in
     backticks (prose such as "5.4:1 contrast" is never read as a citation).
   - `## Shell`: `path:line` of the page frame the screen sits inside.
   - `## Images`: owned image files only (reference library, product photos, the product's own hero).
     No placeholders, no stock. No owned image for a subject means BLOCKED, never a grey box.
   - `## Ground`: `ground: #rrggbb`. Client screens are bright, calm and high contrast
     (Open Horizon spec, 25/10/2026). A dark ground needs `dark-approved: <who> <DD/MM/YYYY>`
     naming the founder's decision for that screen; a product's dark marketing site does not
     carry over to its client screens by default.
   The brand of the business being served (for example CCW) appears inside the content; the
   product that frames it (for example Unite-Group) owns the chrome.

B. **Board.** `ux-reviewer`, a design `domain-specialist` (`synthex-design` /
   `design-intelligence`, with `mobbin-ui-patterns` for references) and the judge seat, per
   `moa-board.md`. Seat 7's must_fix always includes "every colour, font and image traces to the
   brief".

C. **Render and record.** `playwright-cli` (or the browser pane on a served copy) at 1440 wide and
   390 wide; save both PNGs and record them under `## Renders` as `desktop:` and `phone:`. Look at
   every section. A page that cannot be rendered cannot be shown.

D. **Blind critic.** Dispatch the `design-critic` agent with only the brief, the renders and a
   screenshot of the live product it must sit inside. Record `verdict:` and `score:` under
   `## Critic`. Below 85 or FAIL: fix and return to C. Then run
   `python3 ~/.claude/skills/spm/scripts/design_gate.py design-brief.md`; exit 0 is the only
   permission to show it, and below that bar it may be labelled "preview" only.

## What this does not prove

The gate proves the work was grounded, bright, rendered and critiqued. It does not prove the
founder will like it: owner acceptance stays his, and his notes go back into the brief.
