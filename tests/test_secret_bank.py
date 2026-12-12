"""tests/test_secret_bank.py - UNI-2800 Slice 1: the one secret bank (S1-AC-1 snapshot, S1-AC-2 bank half, L3).

Python 3.9 safe and never imports app.server: it runs on 3.9 and 3.12 with equal pass counts (L5).
Tests named *_mutant_* copy the module into a temp tree, apply one edit and prove the named test
goes red there (tests/mutation_harness.py). Samples come from committed expected data, never the live bank.
"""
from __future__ import annotations

import ast
import os
import re
import sys
import tempfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import scripts.secret_bank as bank  # noqa: E402
import secret_bank_expected as expected  # noqa: E402
import mutation_harness as harness  # noqa: E402
from mutation_harness import assert_goes_red  # noqa: E402
from secret_bank_samples import KEY_HEADERS, key_block, sample_for  # noqa: E402

TEST = "test_secret_bank.py"
BANK_PATH = ROOT / "scripts" / "secret_bank.py"
LITERAL_NAMES = ("SCANNER_PATTERNS", "TRANSCRIPT_PATTERNS", "SECRETS_CHECK_PATTERNS",
                 "REDACTION_BANK", "REQUIRED_TAGS")


def _tuples(rows):
    return [tuple(r) for r in rows]


def test_lists_equal_the_a733d64f_snapshot():
    assert _tuples(bank.SCANNER_PATTERNS) == _tuples(expected.EXPECTED_SCANNER)
    assert _tuples(bank.TRANSCRIPT_PATTERNS) == _tuples(expected.EXPECTED_TRANSCRIPT)
    assert _tuples(bank.SECRETS_CHECK_PATTERNS) == _tuples(expected.EXPECTED_SECRETS_CHECK)
    assert [len(bank.SCANNER_PATTERNS), len(bank.TRANSCRIPT_PATTERNS), len(bank.SECRETS_CHECK_PATTERNS)] == [10, 16, 14]


def test_each_bank_name_is_a_plain_literal_assignment():
    tree = ast.parse(BANK_PATH.read_text(encoding="utf-8"))
    found = {}
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            if getattr(target, "id", None) in LITERAL_NAMES:
                found[target.id] = ast.literal_eval(node.value)
    assert sorted(found) == sorted(LITERAL_NAMES)
    assert _tuples(found["REDACTION_BANK"]) == _tuples(bank.REDACTION_BANK)
    assert tuple(found["REQUIRED_TAGS"]) == tuple(bank.REQUIRED_TAGS)


def test_redaction_bank_order_membership_and_tags():
    got = _tuples(bank.REDACTION_BANK)
    assert got[:2] == _tuples(expected.ADDITIONS)  # the additions come first
    assert got == _tuples(expected.expected_bank())
    patterns = [p for p, _ in got]
    union = {e[0] for e in expected.EXPECTED_SCANNER + expected.EXPECTED_TRANSCRIPT + expected.EXPECTED_SECRETS_CHECK}
    assert set(patterns) == {expected.LINEAR_FORMS.get(p, p) for p in union} | {p for p, _ in expected.ADDITIONS}
    assert len(patterns) == len(set(patterns)), "a pattern appears twice"
    tags = [t for _, t in got]
    assert len(tags) == len(set(tags)) == len(bank.REQUIRED_TAGS) == 29
    assert tuple(tags) == tuple(bank.REQUIRED_TAGS)


def _jwt_corpus():
    """Fixed-seed short strings from the characters that decide a JWT match, with `eyJ` runs planted in half."""
    import random
    rng = random.Random(2800)
    pieces = ["eyJ", ".", "-", "_", " ", "=", "x", "J"] + ["a" * n for n in (1, 7, 9, 10, 11, 19, 20, 21)]
    rows = []
    noise = lambda: "".join(rng.choice(pieces) for _ in range(rng.randint(0, 4)))  # noqa: E731
    for _ in range(20000):
        rows.append("".join(rng.choice(pieces) for _ in range(rng.randint(0, 24))))
        lengths = [rng.randint(7, 22) for _ in range(3)]
        rows.append(noise() + "eyJ" + "a" * lengths[0] + rng.choice("..- ") + rng.choice(["", "eyJ"]) + "a" * lengths[1]
                    + rng.choice("..- ") + "a" * lengths[2] + noise())
    for tag in ("JWT", "JWT_SERVICE_ROLE"):
        sample, _secret = sample_for(tag)
        rows += [sample, "x" + sample, "Bearer_" + sample, "=" + sample + ".tail", sample + sample]
    return rows


@pytest.mark.parametrize("original", sorted(expected.LINEAR_FORMS))
def test_each_token_form_covers_every_match_of_its_original_and_takes_whole_tokens(original):
    linear = re.compile(expected.LINEAR_FORMS[original])
    plain = re.compile(original)
    assert linear.pattern in [p for p, _ in bank.REDACTION_BANK]
    hits = 0
    for text in _jwt_corpus():
        spans = [m.span() for m in linear.finditer(text)]
        for match in plain.finditer(text):
            hits += 1
            assert any(a <= match.start() and match.end() <= b for a, b in spans), (text, match.group())
        for a, b in spans:  # a whole token: nothing token-like glued on either side, and it holds a JWT start
            assert (a == 0 or not re.match(r"[A-Za-z0-9_.-]", text[a - 1])) and (b == len(text) or not re.match(r"[A-Za-z0-9_.-]", text[b]))
            assert "eyJ" in text[a:b], "redacts a token that holds no JWT start: %r" % text[a:b]
    assert hits > 500  # the corpus really exercises the pattern


def test_bank_complete_is_true_for_the_shipped_bank():
    assert bank.bank_complete() is True


def test_bank_complete_is_false_for_any_missing_or_malformed_bank(monkeypatch):
    full = list(bank.REDACTION_BANK)
    for index in range(len(full)):
        monkeypatch.setattr(bank, "REDACTION_BANK", full[:index] + full[index + 1:])
        assert bank.bank_complete() is False, "dropping %s went unnoticed" % full[index][1]
    for broken in ([], None, [("only-one",)], [1, 2], "text"):
        monkeypatch.setattr(bank, "REDACTION_BANK", broken)
        assert bank.bank_complete() is False
    monkeypatch.setattr(bank, "REDACTION_BANK", full)
    monkeypatch.setattr(bank, "REQUIRED_TAGS", ())
    assert bank.bank_complete() is False  # an empty requirement is not completeness


def test_every_bank_entry_compiles_and_matches_its_own_sample():
    entries = expected.expected_bank()
    assert len(entries) == 29
    for pattern, tag in entries:
        text, secret = sample_for(tag)
        assert secret.startswith("FAKE") or "FAKE" in secret
        assert re.search(pattern, text), "sample for %s does not match its own pattern" % tag


@pytest.mark.parametrize("header", KEY_HEADERS)
def test_key_block_pattern_takes_header_body_and_end(header):
    text, secret = key_block(header)
    cut = re.sub(expected.KEY_BLOCK, "[X]", "before " + text + " tail\nafter")  # the END line is taken whole
    assert cut == "before [X]\nafter"
    assert secret not in cut


def test_key_block_without_an_end_line_is_taken_to_the_end_of_the_field():
    text, secret = key_block("RSA ", with_end=False)
    assert re.sub(expected.KEY_BLOCK, "[X]", "lead-in " + text + "\nmore") == "lead-in [X]"


def test_connection_uri_pattern_is_bounded_in_time_on_a_hostile_5mb_input():
    pattern = re.compile(expected.CONNECTION_URI)
    hostile = ("x://a:" + "b" * 250 + " ") * (5 * 1024 * 1024 // 258)
    started = time.time()
    assert pattern.search(hostile) is None
    assert time.time() - started < 20
    deep = ("a://a:" * 900000)[:5 * 1024 * 1024]
    started = time.time()
    assert pattern.search(deep) is None
    assert time.time() - started < 20


def test_connection_uri_pattern_matches_passwords_and_spares_plain_urls():
    pattern = re.compile(expected.CONNECTION_URI)
    assert pattern.search("dsn=redis://u:FAKEsecret1234@cache.internal:6379/0 next")
    assert pattern.search("HTTPS://user:FAKEpw@host.example/path")
    assert not pattern.search("https://example.com:8443/path and a@b")  # no "@" in the URI token itself
    assert not pattern.search("see mailto:someone@example.com for details")


# --- seen red: each mutant is the real module with one edit, run in a temp tree -----------------


def _bank_block():
    source = BANK_PATH.read_text(encoding="utf-8")
    start = source.index("REDACTION_BANK: list")
    return source, start, source.index("\n]\n", start) + 3


def _drop_tag(tag):
    """Edits that remove one REDACTION_BANK entry and its REQUIRED_TAGS tag (the detection lists keep theirs)."""
    source, start, end = _bank_block()
    block = source[start:end]
    entry = [line for line in block.splitlines() if line.endswith('", "%s"),' % tag)]
    assert len(entry) == 1
    return [("scripts/secret_bank.py", block, block.replace(entry[0] + "\n", "", 1)),
            ("scripts/secret_bank.py", '    "%s",\n' % tag, "")]


def test_mutant_deleting_one_entry_and_its_tag_turns_the_order_test_red():
    assert_goes_red(TEST, "test_redaction_bank_order_membership_and_tags", _drop_tag("AWS_KEY"))


def test_mutant_deleting_an_overlapping_entry_is_still_caught():
    assert_goes_red(TEST, "test_redaction_bank_order_membership_and_tags", _drop_tag("GITHUB_PAT_36"))


def test_mutant_deleting_only_the_entry_makes_the_bank_incomplete():
    edits = _drop_tag("STRIPE_TEST_KEY")[:1]
    assert_goes_red(TEST, "test_bank_complete_is_true_for_the_shipped_bank", edits)


def test_mutant_additions_appended_last_turns_the_order_test_red():
    source, start, end = _bank_block()
    block = source[start:end].split("\n")
    head, rows = block[0], [r for r in block[1:] if r.startswith("    (")]
    moved = [head] + rows[2:] + rows[:2] + ["]", ""]
    assert_goes_red(TEST, "test_redaction_bank_order_membership_and_tags",
                    [("scripts/secret_bank.py", source[start:end], "\n".join(moved))])


def test_mutant_one_changed_character_in_a_list_turns_the_snapshot_red():
    old = 'r"ghp_[0-9A-Za-z]{36}", "GitHub personal access token", "critical"'
    assert old in BANK_PATH.read_text(encoding="utf-8")
    assert_goes_red(TEST, "test_lists_equal_the_a733d64f_snapshot",
                    [("scripts/secret_bank.py", old, old.replace("{36}", "{35}"))])


def test_mutant_a_computed_bank_turns_the_literal_test_red():
    source, start, _ = _bank_block()
    edit = [("scripts/secret_bank.py", "REQUIRED_TAGS: tuple[str, ...] = (", "REQUIRED_TAGS: tuple[str, ...] = tuple(t for _p, t in REDACTION_BANK) + (")]
    assert_goes_red(TEST, "test_each_bank_name_is_a_plain_literal_assignment", edit)


# --- seen red for mesh/run_steps.py: one edit each, the named test must go red in the temp tree -------

RS = "mesh/run_steps.py"
RT = "test_run_steps.py"
LEAK = "test_planted_secrets_leave_nothing_at_every_cut_offset[text]"
MARKERS = "test_planted_markers_stay_out_and_controls_stay_in"
RUN_STEPS_MUTANTS = {
    "cap-before-redact": (RT, LEAK, [(RS, "return self._redact(value)[:FIELD_CAP]", "return self._redact(value[:FIELD_CAP])")]),
    "tool-result-content-copied": (RT, MARKERS, [(RS, 'length=_length(block.get("content")))', 'text=str(block.get("content")), length=_length(block.get("content")))')]),
    "unknown-block-text-copied": (RT, MARKERS, [(RS, '    else:\n        run.add(role, "unknown")\n\n\ndef _message', '    else:\n        run.add(role, "unknown", text=str(block))\n\n\ndef _message')]),
    "user-text-kept": (RT, "test_text_is_kept_only_for_the_assistant_and_the_first_user_brief", [(RS, 'keep = role == "assistant" or (brief and not value.startswith("<"))', "keep = True")]),
    "content-iterated-blindly": (RT, "test_string_content_is_one_text_step", [(RS, "if isinstance(content, str):\n        _text", "if False:\n        _text"), (RS, "elif isinstance(content, list):", "elif True:")]),
    "empty-reported-ok": (RT, "test_empty_and_blank_files_are_empty", [(RS, 'return "empty"', 'return "ok"')]),
    "unrecognised-reported-ok": (RT, "test_renamed_message_key_is_unrecognised_not_ok", [(RS, 'return "unrecognised"\n    if run.counts', 'return "ok"\n    if run.counts')]),
    "partial-reported-ok": (RT, "test_a_bad_line_is_partial_and_earlier_steps_are_kept", [(RS, 'return "partial"', 'return "ok"')]),
    "bank-incomplete-ignored": (RT, "test_a_bank_that_is_incomplete_refuses_and_says_which_tag", [(RS, "    if missing:\n        _warn(", "    if False:\n        _warn(")]),
    "root-insert-deleted": (RT, "test_the_node_launch_path_imports_the_bank_from_any_directory", [(RS, "if _ROOT not in sys.path:", "if False:")]),
    "deep-json-aborts-the-read": (RT, "test_hostile_content_never_raises_and_leaves_a_closed_outcome[1]", [(RS, "except Exception:  # noqa: BLE001 - undecodable", "except ValueError:  # noqa: BLE001 - undecodable")]),
    "unmarked-fixture-leaf": (RT, "test_fixture_provenance_every_string_is_structural_or_synthetic", [("tests/run_steps_fixture.py", '"name": mark("srv-name")', '"name": "web"')]),
    "aws-pattern-and-tag-deleted": (RT, LEAK, lambda: _drop_tag("AWS_KEY")),
}


@pytest.mark.parametrize("name", sorted(RUN_STEPS_MUTANTS))
def test_mutant_run_steps_goes_red(name):
    test_file, test_name, edits = RUN_STEPS_MUTANTS[name]
    edits = edits() if callable(edits) else edits  # built lazily: the temp tree's copy of this file has no AWS_KEY line to drop
    assert_goes_red(test_file, test_name, edits)


# --- harness proof (iii): the mutant is what runs, never the repo and never stale bytecode ---------------

_GHP = 'r"ghp_[0-9A-Za-z]{36}", "GitHub personal access token", "critical"'


def test_harness_refuses_a_mutant_run_that_imports_from_outside_the_temp_tree():
    edit = [("scripts/secret_bank.py", _GHP, _GHP.replace("{36}", "{35}"))]
    rc, out = harness.run_mutant(TEST, "test_lists_equal_the_a733d64f_snapshot", edit, import_from=ROOT)
    assert rc != 0 and "MUTANT NOT LOADED FROM THE TEMP TREE" in out, out[-800:]


def test_same_second_same_size_edit_hits_stale_bytecode_without_the_fix_and_the_harness_is_immune():
    node = "tests/%s::test_lists_equal_the_a733d64f_snapshot" % TEST
    with tempfile.TemporaryDirectory(prefix="uni2800-stale-") as tmp:
        root = Path(tmp)
        harness._copy_tree(root, TEST)
        keep = {"PYTHONDONTWRITEBYTECODE": ""}  # the old behaviour: bytecode written
        assert harness._pytest(root, node, keep)[0] == 0
        target = root / "scripts" / "secret_bank.py"
        stamp = os.stat(str(target))
        target.write_text(target.read_text(encoding="utf-8").replace(_GHP, _GHP.replace("{36}", "{35}"), 1), encoding="utf-8")
        os.utime(str(target), (stamp.st_atime, stamp.st_mtime))
        assert os.stat(str(target)).st_size == stamp.st_size
        assert harness._pytest(root, node, keep)[0] == 0, "the hazard must be real: the old harness passed this mutant"
    assert_goes_red(TEST, "test_lists_equal_the_a733d64f_snapshot", [("scripts/secret_bank.py", _GHP, _GHP.replace("{36}", "{35}"))])
