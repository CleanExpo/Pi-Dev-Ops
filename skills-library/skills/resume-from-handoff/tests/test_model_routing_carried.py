#!/usr/bin/env python3
"""Handoffs carry the model routing rule (UNI-3982).

Founder, 14/12/2026, after a resumed session again did everything itself: "I dont know why
I need to contiually point this out ... start using OpenAI GPT6-3 Astra". The routing rule
lives in skills/context-cockpit/references/model-routing.md, but the handoff template did not
carry it and the resume skill never read it, so every resumed session started from Claude
alone. These tests hold both ends of the handoff to the rule:

- session-handoff's required output has a "Model routing" item and table (task, model,
  effort, reason, start) and makes a handoff without it INCOMPLETE;
- resume-from-handoff's Phase 3 report carries the routing table, checked against
  model-routing.md, and Phase 4 launches routed work through `codex exec` before building
  anything itself, and the two field lessons from the first Astra run are kept.

Design (after the first discovery sweep found 27 ways to satisfy word-level checks with
unrelated text): every check compares an exact heading, an exact line or an exact sentence,
and reads only active text, so fenced examples, HTML comments and similarly named headings
cannot stand in for the rule. Model ids and efforts are read from model-routing.md, never
copied here, so a change there fails these tests until both skills follow it.
Plain unittest; exits 1 on any failure.
"""
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
ROUTING = REPO / "skills" / "context-cockpit" / "references" / "model-routing.md"
HANDOFF = REPO / "skills" / "session-handoff" / "SKILL.md"
RESUME = REPO / "skills" / "resume-from-handoff" / "SKILL.md"
ROUTING_ABS = "`~/.claude/skills/context-cockpit/references/model-routing.md`"


def active_lines(text: str) -> list:
    """Lines with HTML comments removed, each tagged True when inside a ``` fence."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    out, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            out.append((line, True))
            continue
        out.append((line, fenced))
    return out


def section(text: str, heading: str) -> list:
    """The tagged lines under the one unfenced line equal to `heading`, up to the next '## '."""
    lines = active_lines(text)
    starts = [i for i, (l, f) in enumerate(lines) if not f and l.rstrip() == heading]
    if len(starts) != 1:
        raise AssertionError(f"expected exactly one heading {heading!r}, found {len(starts)}")
    s = starts[0]
    end = next((j for j in range(s + 1, len(lines)) if not lines[j][1]
                and lines[j][0].startswith("## ")), len(lines))
    return lines[s + 1:end]


def prose(lines: list) -> str:
    """Unfenced text of a section, whitespace collapsed so line wrapping does not matter."""
    return " ".join(" ".join(l.split()) for l, f in lines if not f and l.strip())


def routing(label: str) -> tuple:
    """(model, effort) that model-routing.md assigns to `label`; exactly one active rule."""
    pat = re.compile(r"^- \*\*" + re.escape(label) + r":?\**\s*Codex `([^`\s]+)`[^`]*?effort `([^`\s]+)`")
    hits = [pat.match(l) for l, f in active_lines(ROUTING.read_text()) if not f]
    hits = [h for h in hits if h]
    if len(hits) != 1:
        raise AssertionError(f"model-routing.md must name exactly one {label} rule, found {len(hits)}")
    return hits[0].group(1), hits[0].group(2)


def numbered_steps(lines: list) -> dict:
    """{step number: step text} for the top-level numbered list of a section."""
    steps, cur = {}, None
    for l, f in lines:
        m = re.match(r"^(\d+)\. ", l) if not f else None
        if m:
            cur = int(m.group(1))
            steps[cur] = []
        elif l.startswith("## "):
            cur = None
        if cur is not None:
            steps[cur].append((l, f))
    return steps


class RoutingSource(unittest.TestCase):
    def test_routing_reference_names_one_hard_and_one_routine_rule(self):
        self.assertTrue(ROUTING.is_file())
        self.assertTrue(all(routing("Hard implementation")))
        self.assertTrue(all(routing("Routine implementation")))


class HandoffCarriesRouting(unittest.TestCase):
    def setUp(self):
        self.lines = section(HANDOFF.read_text(), "## Required output — Session Handoff")
        self.text = prose(self.lines)
        self.active = [l.rstrip() for l, f in self.lines if not f]

    def test_required_output_lists_model_routing_then_quality_check(self):
        self.assertIn("10. Model routing (required; see below)", self.active)
        self.assertIn("11. Handoff quality check (a handoff with no Model routing section is INCOMPLETE)",
                      self.active)

    def test_table_has_task_model_effort_reason_start_columns(self):
        self.assertIn("| Task | Model | Effort | Reason (one line) | Start |", self.active)

    def test_table_rows_use_the_routed_models_and_efforts(self):
        for label in ("Hard implementation", "Routine implementation"):
            model, effort = routing(label)
            row = f"| Codex `{model}` | {effort} |"
            self.assertTrue(any(l.startswith("| <task> ") and row in l for l in self.active),
                            f"no table row for {label}: {row}")
        self.assertTrue(any(l.startswith("| <task> | Claude `claude-opus-5-5`") for l in self.active))

    def test_rules_around_the_table(self):
        for sentence in (
            f"Read {ROUTING_ABS} (the Library copy, from any repo), then write one row for each remaining task in §7 and §8:",
            "Take every model id and effort from that file, never from memory;",
            "While its interim rule holds (the Claude verdict lane is held), Claude builds releasable code and Astra reviews it, so route those rows that way.",
            "`deferred: <blocker>` for a §7 item that must not start until a decision or another owner clears it.",
            "A handoff with no Model routing section is INCOMPLETE, whatever its other sections say.",
        ):
            self.assertIn(sentence, self.text)


class ResumeRoutesFirst(unittest.TestCase):
    def setUp(self):
        self.full = RESUME.read_text()
        self.phase3 = prose(section(self.full, "## Phase 3 — Reconciliation report"))
        self.phase4 = section(self.full, "## Phase 4 — Resume the work")

    def test_phase1_extracts_routing(self):
        p1 = [l.rstrip() for l, f in section(self.full, "## Phase 1 — Load the handoff (read-only)") if not f]
        self.assertIn("- Model routing (task, model, effort, reason, start; absent in handoffs written before 14/12/2026)", p1)

    def test_phase3_report_carries_the_checked_table(self):
        for sentence in (
            "- **Model routing:** the table Phase 4 will act on (task, model, effort, one-line reason, start).",
            f"Read {ROUTING_ABS} (the Library copy, from any repo) and check the handoff's Model routing section against it;",
            "where they differ, that file wins, including its interim rule while the Claude verdict lane is held.",
            "When the handoff has no such section, write the table yourself from that file and say so.",
        ):
            self.assertIn(sentence, self.phase3)

    def _route_step(self):
        steps = numbered_steps(self.phase4)
        route = [n for n, ls in steps.items() if prose(ls).startswith(f"{n}. **Route the work before building anything itself**")]
        first = [n for n, ls in steps.items() if prose(ls).startswith(f"{n}. Run the handoff's **First command to run**")]
        self.assertEqual(len(route), 1, "Phase 4 needs exactly one routing step")
        self.assertEqual(len(first), 1, "Phase 4 needs exactly one first-command step")
        return steps, route[0], first[0]

    def test_routing_step_comes_before_any_building(self):
        steps, route, first = self._route_step()
        self.assertLess(route, first)
        start_here = [n for n, ls in steps.items() if "**Start here**" in prose(ls)]
        self.assertTrue(start_here and all(route < n for n in start_here))
        text = prose(steps[route])
        for sentence in (
            "Act on the Model routing table stated in the Phase 3 report.",
            "Launch each task routed to Codex whose `Start` is `now`, with its brief in a file, from the task's worktree;",
            "leave a `deferred: <blocker>` task alone until the blocker clears:",
            "Take each command's model and effort from the routing table, not from this example",
            "Codex runs on the ChatGPT subscription login, never an API key.",
            "runs the tests and fault checks itself, and commits.",
        ):
            self.assertIn(sentence, text)

    def test_codex_commands_are_exact_and_roles_keep_their_sandboxes(self):
        steps, route, _ = self._route_step()
        model, effort = routing("Hard implementation")
        stem = f"codex exec -m {model} -c model_reasoning_effort={effort}"
        tail = "-C <worktree> -o <out.md> - < <brief.md>"
        cmds = [" ".join(l.split()) for l, f in steps[route] if f and l.strip().startswith("codex exec")]
        self.assertEqual(cmds, [
            f"{stem} -s workspace-write {tail} # build",
            f"{stem} -s read-only {tail} # review of Claude-written code",
        ])
        others = [l for n, ls in steps.items() if n != route for l, f in ls if "codex exec" in l]
        self.assertEqual(others, [], "codex exec belongs only in the routing step")

    def test_field_lessons_from_the_first_astra_run(self):
        lessons = prose(section(self.full, "## Field lessons (moved from local memories, UNI-3365)"))
        for sentence in (
            "Astra's workspace-write sandbox cannot write the git index of a worktree:",
            "so `git add` and `git commit` fail inside `codex exec`",
            "Do not widen the sandbox. Astra edits the files; Claude commits after its own test and fault runs pass on the result.",
            "Put every Codex brief in a file and pass it on stdin (`- < brief.md`).",
            "The release-gate hook refuses a heredoc whose text contains git words (commit, push, merge), so a brief typed inline as a heredoc is blocked before Codex starts",
        ):
            self.assertIn(sentence, lessons)


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=2).result
    sys.exit(0 if result.wasSuccessful() else 1)
