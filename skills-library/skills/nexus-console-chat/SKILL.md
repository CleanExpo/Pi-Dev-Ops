---
name: nexus-console-chat
description: Recipe for a signed-in, spend-capped, streaming AI chat in a Next.js and Supabase app - refusal order, database-held daily caps with reserve-then-settle spend, SSE with abort, attachments, browser-only history - with the defects review found in the first build. Use when building or reviewing any portal chat, assistant console or "chat with the AI" page that calls a paid model for a signed-in user, or when adding a daily message or spend limit to a chat route.
---

# nexus-console-chat

The pattern behind the Unite-Group portal assistant (UNI-3712), written down so the next chat
does not relearn it. Source of truth: branch `uni-3712-portal-assistant` of CleanExpo/Unite-Group
at `ebf41c123` (not merged when this was written; read the live code before copying anything).
The main files are the route `apps/web/src/app/api/portal/chat/route.ts`, the helpers under
`apps/web/src/lib/portal/chat/` (protocol, server-request, quota, sse-client, store, history,
attachments, turns) and the migration `apps/web/supabase/migrations/20261202000000_portal_chat_quota.sql`.

This describes the design. It is not a code template: names, limits and the tenancy model
come from the target app.

## 1. One request, refusals before spend

The route checks everything that can refuse a request before it reserves any money, in this
order, and the order is part of the contract:

1. Session (401), then the app's own access rule for this user (401 or 403; a failed
   membership read is 503, never an allow).
2. `Origin` matches the app (403), `Content-Type` is JSON (415), body bytes under a cap read
   with a limit, not after parsing (413).
3. Validate the body (400, 413, 415 for a bad attachment).
4. Server config: model rate, AI client, service client, owner id from the server
   environment (503 if any is missing).
5. Count input tokens with a short timeout (413 `context_too_large`, 503 if it cannot be
   counted). An uncountable request is refused, not guessed.
6. Claim the quota (429 or 503). Only now can money be spent.
7. Stream.

Tenant and owner come from the session and the server environment. Never read them from the
request body. The model is pinned in code; changing it is a spec change, not a config change.

**Done when:** a test hits each refusal and asserts no quota claim was made for any of them.

## 2. Spend control lives in the database

- Kill switch and caps (messages per tenant per day, USD per tenant per day, USD per day
  overall) are rows the database reads, not environment variables the app reads.
- `claim(owner, tenant, reserve_micro_usd)` locks the tenant row, then the overall row
  (fixed order, the same in settle, so they cannot deadlock), checks every cap, adds one
  message and the reservation, and returns `'ok:<YYYY-MM-DD>'` (the day it reserved on, in
  the business time zone) or a refusal word.
- `reserve` is the worst case: counted input tokens plus the full output cap, at the model's
  rate, in integer micro-USD, rounded up.
- `settle(owner, tenant, reserve, actual, p_day)` lowers that day's rows by
  `reserve - actual`, never below the actual cost or zero. If actual exceeds the reserve the
  rows go up.
- The app fails closed: an RPC error, a bare `'ok'`, a malformed day or any unknown answer
  refuses the request.
- Functions are not `SECURITY DEFINER`; execute is revoked from `public`, `anon` and
  `authenticated` and granted to `service_role` only. The spend table has RLS forced and no
  client write grants.
- Prove the SQL on a throwaway local Postgres, never a real project (the branch's
  `apps/web/scripts/verify-portal-chat-quota-sql.mjs`: exit 0 held, 1 failed, 2 could not
  start Postgres, which is never a pass). Then a Supabase database branch, per the repo's
  migration rules.

**Done when:** the live SQL proof covers caps, concurrency, a midnight-straddling settle and
a missing `p_day`, and exits 0.

## 3. Streaming

- Server-sent events, one JSON object per `data:` line: `{"delta": "..."}` while text
  arrives, then `{"usage": {...}}` on a complete reply or `{"error": "..."}` on failure,
  then `data: [DONE]`. Headers `text/event-stream`, `no-cache, no-transform`.
- One `AbortController` stops the upstream model call on client disconnect, stream cancel or
  the whole-request budget. Keep the budget under the platform's `maxDuration` (50 s inside
  60 s in the build) so settle and the usage row always run before the function is killed.
- Settle first, in its own `try/finally`, then record usage, then send the last frames. A
  completed reply settles at measured tokens. A reply that started but did not complete
  settles at measured input plus the full output cap, because output tokens arrive only in
  the final event. A reply with no usage reported keeps the full reservation.
- The browser client treats a stream that ends without `[DONE]` as incomplete, never complete,
  and maps every refusal code to one plain sentence for the user.

## 4. Browser-only history and attachments

- Conversations live in IndexedDB in the user's browser; the server stores only the quota
  counters and one usage row. Keys carry a namespace of user id plus tenant
  (`chat|u:<id>|t:<slug>|`), and an id or slug outside a safe character set gets no
  namespace at all, so one owner never lists another's chats on a shared browser.
- Sign-out clears the whole chat database (the sign-out button has no user or tenant to hand),
  bounded by a short timeout so a stuck database never blocks sign-out.
- Attachment bytes are never stored: only name, type and size. Bytes travel only with the
  newest user turn; earlier attachments become a placeholder line. Types come from one
  allow-list (text, images, PDF) with per-file, per-turn and body-size budgets.
- Empty assistant turns are never sent back; the wire history starts with a user turn and
  alternates roles.

## 5. Platform wiring

- If a proxy or middleware guards API paths, exempt the chat route by **exact path match**.
  `/api/portal/chat/x`, `/api/portal/chatx` and the parent path stay private; signed-out
  visitors still go to sign-in before the route runs.
- Add smoke-route entries for every new page (the release mirror asked for
  `/portal/assistant` and its preview page, both a 307 to sign-in when signed out).
- Run a copy lint over the console's files (see `slop-sweep`).

## Defect kinds and guarded risks

| Kind | Found by | What happened or could happen | Rule now |
|---|---|---|---|
| Two clocks for the spend day | Review, twice | Round 1: the app's day check and the SQL settle each read their own clock, so a settle crossing midnight could lower the new day's reservation (`e1b32fecc` passed `p_day`). Round 2: the same kind again, because the app still computed the day. | Design change, not a patch (`33ce185bd`): the claim returns `'ok:<day>'`, the app carries it unchanged to settle, and the app-side clock is gone. One clock, the database's. |
| New pages unknown to smoke | Release mirror | The mirror asked for smoke entries for both new pages before a receipt (`ebf41c123`). | Add the smoke entry in the same change as the page. |
| Under-count on a broken stream | Spec, written into the route | Output tokens arrive only in the final event, so a stopped reply would settle low. | Incomplete reply settles at input plus the full output cap; no usage reported keeps the whole reserve. Over-count, never under. |
| Exemption wider than the route | Spec, written into the proxy | A prefix exemption would open sibling and child paths. | Exact-path match, with the siblings named in the comment and tests. |

Non-blocking review findings (P2) for the build are tracked on UNI-3711.

## Before you call it done

Signed-out request gets 401 and no claim; every refusal is tested; the SQL proof exits 0 on a
throwaway database and then on a Supabase branch; stop aborts the upstream call and settles;
reload keeps conversations; sign-out empties them; the network panel shows no chat content
sent anywhere except the chat route; and GitHub is green on the pushed head.
