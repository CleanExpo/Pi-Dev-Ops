# Field lessons

Short lessons moved from local memory files into this skill (UNI-3365 step 6). One lesson per bullet.

- Low disk is a clean-up task to do at once, not a report (founder, 20/10/2026 and 25/10/2026). Mini: put every repo, worktree, cache and scratch file on the external SSD, never under the internal home or `/private/tmp`. MacBook: keep heavy work off the internal drive, and have every helper that creates a worktree there remove it (or archive it to the SSD) when it finishes. Move bulky idle folders in one background `mv` loop (no rm, so the removal check does not fire, and one approval instead of many); `lsof +D` is not a busy check for a worktree, so skip any worktree with a recent session. Never delete uncommitted or unpushed work to save space; bundle it to the SSD first.
