# UNI-3562 — verification runtime storage

The existing contract resolver remains authoritative. Tracked contract.json, lock.json,
recipe pins and supersession retain their current identities and validation. Mutable
verification state and progress notes must never rewrite tracked legacy state.json,
notes.jsonl or ACTIVE.json. Legacy files remain preserved historical material; a legacy
PASS is not imported. Fresh full verification is the supported migration to current proof.

The single runtime-location function measures this worktree's canonical git directory,
then namespaces records by work ID and full contract digest under donectl-runtime/.
Linked worktrees therefore cannot reuse each other's proof. State records also bind the
branch/git-dir identity and current full HEAD. No new board, service, scheduler or ignore
exception is introduced. Existing release cleanliness checks remain unchanged.

Each state update persists an immutable content-addressed record before atomically
publishing its latest pointer. A per-work latest pointer spans contract digests, so
restoring old contract bytes cannot resurrect proof withdrawn under changed bytes. Refused/failed partial verification must withdraw earlier
PASS durably; refresh must remain serialised with verify. Missing, malformed or mismatched
runtime records and missing/corrupt output logs cannot replay PASS. Persisting a record or
output log unsuccessfully must not return PASS. A new successful full verification may
recover from an unreadable previous record without deleting that record or legacy bytes.
Progress notes remain clock/HEAD stamped, append-only and explicitly non-evidence.

Acceptance uses actual temporary git repositories and committed legacy bookkeeping:
status, full verify, refresh and note leave git status empty; legacy bytes stay identical;
separate worktrees isolate proof; process restart preserves withdrawal; corrupt/missing
records/logs and unavailable storage fail closed. Existing Done harness controls still run.
The new test must fail on the old source before the repair. Independent exact-final-SHA
review and release receipt remain required before installation/publication. This change
does not itself install on Mini/PC or certify native fleet enforcement.

Proof hashes establish byte consistency, not semantic validity. Before replay, the
reader validates field shapes, full revisions and an exact unique criterion matrix
against the locked contract. Required rows must retain the agreed recipe/required
flag, exit zero, PROVEN evidence and intact output. Missing published pointers,
records or logs invalidate integrity; a never-verified locked contract remains a
valid contract without claiming verification. Refresh and note storage failures
return structured nonzero refusals, preserving legacy bytes.
