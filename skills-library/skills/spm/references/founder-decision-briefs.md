# Founder decisions in specs and builder briefs

Single owner of this rule. Other skills link here; they do not restate it.

When a lead turns a founder decision into a spec or builder brief, the decision may carry a
scope ("remove the standard-derived values", "retire the old logo"). Inside that scope some
items will have an origin nobody can show: a value, rate, hour count, label or rule with no
source, no commit message, no ticket and no owner.

**Rule.** An item whose origin is unknown is never removed, replaced or changed on the strength
of the founder's scope alone. It becomes a founder question (a `grill-me` item, one question at
a time, with a sourced recommendation) and the brief tells the builder to leave it untouched
until the answer is recorded. The decision covers the items whose origin is known and in scope.

How to apply:

1. List every item the decision could touch.
2. For each, find its origin (commit, ticket, wiki page, vendor document). Record the source.
3. Known origin and in scope: the brief may change it.
4. Unknown origin: write it into the brief under "Held for founder question" and raise the grill item.
5. The builder reports any further unknown-origin item it meets as BLOCKED on that item only and carries on with the rest.

Why: a removal made on the assumption that an unexplained value was wrong is a guess recorded as
a decision, and it cannot be told apart later from a considered change.
