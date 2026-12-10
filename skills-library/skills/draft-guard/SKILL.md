---
name: draft-guard
description: Use before any email, message or reply draft is saved, shown or handed to Phill to send. Runs check_draft.py, which refuses bracketed placeholders, unfinished markers and a recipient that is not a real sender on the thread.
version: 1
updated: 2026-11-22
---

# draft-guard

On 10 Nov 2026 a client reply went out with seven `[FILL IN: ...]` blocks in the body. On 16 Nov 2026 more
drafts carried `[amount]`, `[payment date]` and `[date]`, and one was addressed to `toby@` while the thread's
real sender was `tobyb@`. Nothing between draft and send looked. This is that check (UNI-3421).

## Rule

A draft for Phill to send contains no placeholder. An unknown fact is researched, or written as
"I'll confirm X by <date>". A decision Phill must make goes in the handoff as one recommended question,
never as a bracket in the body.

## Run it

Write the body to a file, then:

```bash
python3 ~/.claude/skills/draft-guard/scripts/check_draft.py --body-file <file> --to <address> --thread-from <each real sender on the thread>
```

Use `--new-thread` instead of `--thread-from` only for a first message. Without `--to` the output says
`recipient: NOT CHECKED`. Exit 0 and `DRAFT_CLEAN` are required before the draft is saved or shown. Exit 1 names
each line; fix the draft and run it again.

It refuses any square bracket left after removing markdown links, reference links, checkboxes and quoted reply
lines (so any new placeholder wording is caught), `{{ }}`, `<< >>`, and the words TODO, TBC, TBD, XXX, FILL IN,
CONFIRM BEFORE SENDING.

## Callers

- `mail-overseer` step 4 (replies): run it before create_draft. That skill file is not tracked in this repo yet, so
  its copy on each machine needs the same one-line pointer.
- `telegram-draft-for-review`: run it on `draft_text` before posting for review. That skill is vendored from
  Pi-Dev-Ops, so the one-line pointer has to be added there upstream and re-vendored; it is not edited here.
- Any other agent drafting for Phill (CCW, card enquiries, client replies).

## Not covered

A link label can still hide a placeholder: `[amount](https://example.com)` is a valid link, so it passes. The
check cannot tell a real label from a placeholder one without a word list, which is the design it avoids.

Dated promises in a sent email (UNI-3421 fix item 3) are not tracked by this check. Record each promised date in the
handoff with an owner until a tracker exists.

Tests: `python3 ~/.claude/skills/draft-guard/scripts/test_check_draft.py`. Known-bad fixtures:
`references/known-bad-drafts/`.
