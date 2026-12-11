# Field lessons

Short lessons moved from local memory files into this skill (UNI-3365 step 6). One lesson per bullet.

- When citing a saved receipt in a spec for the Judge, say exactly what the output shows ("the two entries returned", not "three", "complete history" or "only these commits") and copy numbers from the original output file. Before a Judge run, grep the spec for counts and for "complete", "only", "all" and "every", and check each against the saved receipt; three Judge runs on RA-8145 (02/11/2026) lost points for wording alone.
- When a long command runs in the background as `program > log; tail log`, the completion notice shows the exit code of `tail`, not of the program. Write the program's own exit status to the log on its own line, and read it and the program's verdict line before reporting a result.
- Count figures that go into a document from a named commit (`git grep <pattern> <sha> -- <paths>`) and state the commit beside the figure; re-run before quoting if a builder has touched the tree since.
- Never write a clock time into a note, card or message from a sense of elapsed time: read `date` in the same command (`stat -f` for a file's time), and write "time not recorded" if it was not read.
- In the reliability ledger, `verify` works only straight after a PASS attempt (state VERIFY_REQUIRED), and a VERIFIED task cannot be re-verified or blocked. Write the single receipt when the end-to-end proof is in hand; if something changes later, update the board card and track it as a new incident.
