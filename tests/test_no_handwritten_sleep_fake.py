"""tests/test_no_handwritten_sleep_fake.py: the shared `time.sleep` takes one kind of fake.

RA-8670. `mod.time` is the standard `time` module, so a fake put on its `sleep`
serves every caller in the process. Nine test files each wrote their own raising
fake; a sleep no test meant to count (another thread, or `subprocess` waiting on
a child) used up a fake's count and main went red. The fix has one owner,
`mesh_helpers.install_sleep_fake`, whose fake answers only to the code under
test. This check keeps it the only owner: it reads every Python file under
`tests/` and `swarm/` and refuses a replacement that is not provably harmless.

A site is any of:
    f(<x>.time, "sleep", ...)       monkeypatch.setattr, patch.object, setattr
    f("<x>.time.sleep", ...)        mock.patch, monkeypatch.setattr
    <x>.time.sleep bound in any way: `=`, a tuple, a loop, `with ... as`, `del`

A site may put there only what returns at once and decides nothing. It is an
allow-list, and each entry is proven from the file, never taken on a name: a
shape nobody thought of, or one that cannot be proven, is refused.
    lambda s: <constant>            exactly one parameter
    lambda s: <list>.append(s)      the parameter or a constant, exactly one
    patch(...) with no replacement  a MagicMock
    patch(..., side_effect=<list>.append), patch(..., return_value=<constant>)
`<list>` is a name whose every binding in the file is `name = [...]`. `patch`
is a name whose every binding in the file is `from unittest.mock import patch`.
The first two entries hold whatever installs them; the last two only for `patch`.

Named limits, none of them checked here:
  - a replacement reached through another name (`clock = mod.time`, then
    `setattr(clock, "sleep", f)`) or passed by keyword (`name="sleep"`);
  - a name rebound where the file cannot show it (`globals()`, `exec`, another
    module assigning into this one);
  - a two-argument read such as `getattr(mod.time, "sleep")` has the shape of a
    site and is refused; nothing in the repository does it;
  - `asyncio.sleep` fakes, which belong to one event loop, not to every thread;
  - a module that did `from time import sleep` owns that name; patching it is
    not patching the shared one, and is not a site;
  - a recording fake or mock still records every caller: other threads, and the
    standard library on the test's own thread. It cannot hang a loop, but an
    exact-count assertion on it can fail. Use the helper when the count matters.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCANNED = ("tests", "swarm")
HELPER_HOME = "tests/mesh_helpers.py"  # install_sleep_fake: the one permitted owner
WHY = "puts its own fake on the shared time.sleep; call mesh_helpers.install_sleep_fake (RA-8670)"
UNREADABLE = "cannot be parsed, so it cannot be cleared (RA-8670)"

_TIME_NAME = re.compile(r"^_*time(_\w*)?$|^\w*_time$")
_TIME_SLEEP_PATH = re.compile(r"(^|\.)time\.sleep$")


def _is_time(node: ast.expr) -> bool:
    """True for `time`, `mod.time`, `_time`...: a name chain whose last part is the time module."""
    last = node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")
    return bool(_TIME_NAME.match(last))


def _is_text(node: ast.expr, pattern: re.Pattern) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and bool(pattern.search(node.value))


class _File:
    """One parsed file, and what its names can be proven to hold."""

    def __init__(self, tree: ast.Module) -> None:
        self.nodes = list(ast.walk(tree))
        self.assigned: dict[int, ast.expr | None] = {}  # id(target) -> value, plain `target = value` only
        for node in self.nodes:
            if isinstance(node, ast.Assign):
                self.assigned.update((id(target), node.value) for target in node.targets)
            elif isinstance(node, ast.AnnAssign):
                self.assigned[id(node.target)] = node.value

    def _binders(self, name: str) -> list[ast.AST]:
        """Every node that gives `name` a meaning, in any scope of the file."""
        def binds(node: ast.AST) -> bool:
            if isinstance(node, ast.Name):
                return node.id == name and not isinstance(node.ctx, ast.Load)
            if isinstance(node, ast.alias):  # `import a.b` binds `a`; a star import may bind anything
                return node.name == "*" or (node.asname or node.name.split(".")[0]) == name
            if isinstance(node, ast.arg):    # a parameter
                return node.arg == name
            # a def, a class, `except ... as`, `case ... as`; `case {**rest}`
            return name in (getattr(node, "name", None), getattr(node, "rest", None))
        return [node for node in self.nodes if binds(node)]

    def is_list(self, node: ast.expr) -> bool:
        """A name bound only by `name = [...]`, wherever in the file it is bound."""
        binders = self._binders(node.id) if isinstance(node, ast.Name) else []
        return bool(binders) and all(isinstance(self.assigned.get(id(b)), ast.List) for b in binders)

    def is_mock_patch(self, func: ast.expr | None) -> bool:
        """`patch` or `patch.object`, where `patch` can only be `unittest.mock`'s."""
        if isinstance(func, ast.Attribute) and func.attr == "object":
            func = func.value
        if not (isinstance(func, ast.Name) and func.id == "patch"):
            return False
        ours = {id(alias) for node in self.nodes
                if isinstance(node, ast.ImportFrom) and node.module == "unittest.mock" and not node.level
                for alias in node.names if alias.name == "patch" and alias.asname in (None, "patch")}
        binders = self._binders("patch")
        return bool(binders) and all(id(b) in ours for b in binders)

    def is_list_append(self, node: ast.expr) -> bool:
        return isinstance(node, ast.Attribute) and node.attr == "append" and self.is_list(node.value)

    def returns_at_once(self, value: ast.expr | None) -> bool:
        """A one-parameter lambda that yields a constant, or appends its parameter or a constant to a list."""
        if not isinstance(value, ast.Lambda):
            return False
        spec = value.args
        params = spec.posonlyargs + spec.args
        if len(params) != 1 or spec.vararg or spec.kwonlyargs or spec.kwarg or spec.defaults:
            return False
        body = value.body
        if isinstance(body, ast.Constant):
            return True
        if not (isinstance(body, ast.Call) and len(body.args) == 1 and not body.keywords):
            return False
        item = body.args[0]
        plain = isinstance(item, ast.Constant) or (isinstance(item, ast.Name) and item.id == params[0].arg)
        return plain and self.is_list_append(body.func)

    def harmless(self, func: ast.expr | None, values: list, keywords: list) -> bool:
        if (keywords or not values) and not self.is_mock_patch(func):
            return False  # a keyword, or no replacement at all, means something only for a mock patch
        for keyword in keywords:
            recording = keyword.arg == "side_effect" and self.is_list_append(keyword.value)
            fixed = keyword.arg == "return_value" and isinstance(keyword.value, ast.Constant)
            if not (recording or fixed):
                return False
        return all(self.returns_at_once(value) for value in values)

    def replacement(self, node: ast.AST) -> tuple[ast.expr | None, list, list] | None:
        """(installer, values, keywords) when `node` replaces the shared sleep, else None."""
        if isinstance(node, ast.Call) and node.args:
            first, rest = node.args[0], node.args[1:]
            if _is_time(first) and rest and _is_text(rest[0], re.compile(r"^sleep$")):
                return node.func, rest[1:], node.keywords
            if _is_text(first, _TIME_SLEEP_PATH):
                return node.func, rest, node.keywords
        if (isinstance(node, ast.Attribute) and node.attr == "sleep" and _is_time(node.value)
                and not isinstance(node.ctx, ast.Load)):
            return None, [self.assigned.get(id(node))], []  # any binding but a plain `=` has no value: refused
        return None


def find_sites(repo_root: Path) -> list[tuple[str, int, str]]:
    """(file, line, problem) for every replacement of the shared sleep; problem is '' when harmless."""
    sites: list[tuple[str, int, str]] = []
    for folder in SCANNED:
        for path in sorted((repo_root / folder).rglob("*.py")):
            rel = path.relative_to(repo_root).as_posix()
            if rel == HELPER_HOME:
                continue
            try:
                file = _File(ast.parse(path.read_bytes()))
            except (SyntaxError, ValueError) as exc:
                sites.append((rel, getattr(exc, "lineno", None) or 1, UNREADABLE))
                continue
            found = [(node.lineno, parts) for node in file.nodes
                     if (parts := file.replacement(node)) is not None]
            sites.extend((rel, line, "" if file.harmless(*parts) else WHY)
                         for line, parts in sorted(found, key=lambda pair: pair[0]))
    return sites


def find_violations(repo_root: Path) -> list[str]:
    return [f"{rel}:{line}: {problem}" for rel, line, problem in find_sites(repo_root) if problem]


# ── the repository ───────────────────────────────────────────────────────────

def test_no_test_file_writes_its_own_fake_on_the_shared_sleep():
    assert find_violations(REPO_ROOT) == []


def test_the_scan_reaches_real_sites_in_both_folders():
    """Positive control for the test above: an empty answer from a scan that
    found no sites at all would read exactly like a clean repository."""
    seen = {rel.split("/")[0] for rel, _line, _problem in find_sites(REPO_ROOT)}
    assert seen == set(SCANNED)


# ── planted examples, each in a temporary tree ───────────────────────────────

RA_8670 = '''
def test_hold(runner, monkeypatch):
    sleeps = []

    def sleep(secs):
        sleeps.append(secs)
        if len(sleeps) == 4:
            raise Break()
    monkeypatch.setattr(runner.time, "sleep", sleep)
'''

MOCK = "from unittest.mock import patch\n"  # what makes `patch` provably the mock one
SEEN = "seen = []\n"                        # what makes `seen` provably a list
SET = "monkeypatch.setattr(mod.time, 'sleep', "

REFUSED = {
    "the fake that turned main red": (RA_8670, 9),
    "a named function that only keeps state": (f"def f(s): seen.append(s)\n{SET}f)\n", 2),
    "plain assignment": ("mod.time.sleep = fake\n", 1),
    "the module itself": ("import time\ntime.sleep = fake\n", 2),
    "a dotted path": ("monkeypatch.setattr('mesh.runner.time.sleep', fake)\n", 1),
    "a mock that raises": (f"{MOCK}with patch.object(bm.time, 'sleep', side_effect=RuntimeError('stop')):\n    pass\n", 2),
    "a mock given a function": (f"{MOCK}with patch('plaud.time.sleep', new=fake):\n    pass\n", 2),
    "a lambda that calls out": (f"{SET}lambda s: stop())\n", 1),
    "a lambda that appends a call": (f"{SEEN}{SET}lambda s: seen.append(stop()))\n", 2),
    "builtin setattr": ("setattr(_time, 'sleep', fake)\n", 1),
    # Shapes that look harmless and are not: each one can raise in whichever thread sleeps next.
    "an append with nothing to append": (f"{SEEN}{SET}lambda s: seen.append())\n", 2),
    "an append to a list made on the spot": (f"{SET}lambda s: [].append())\n", 1),
    "an append of a name that may not exist": (f"{SEEN}{SET}lambda s: seen.append(other))\n", 2),
    "an append to something never shown to be a list": (f"{SET}lambda s: trap.append(s))\n", 1),
    "an append to a name that is also something else": (f"{SEEN}seen = Trap()\n{SET}lambda s: seen.append(s))\n", 3),
    "an append to a function argument": (f"def test(seen, monkeypatch):\n    {SET}lambda s: seen.append(s))\n", 2),
    "a mock recording into an unproven list": (f"{MOCK}with patch.object(bm.time, 'sleep', side_effect=trap.append):\n    pass\n", 2),
    "a lambda that takes no argument": (f"{SET}lambda: None)\n", 1),
    "a lambda that takes two": (f"{SET}lambda a, b: None)\n", 1),
    "removing the shared sleep": ("monkeypatch.delattr(mod.time, 'sleep')\n", 1),
    "a patch never shown to be unittest.mock's": ("with patch.object(bm.time, 'sleep'):\n    pass\n", 1),
    "a patch that is also something else": (f"{MOCK}patch = mine\nwith patch('plaud.time.sleep'):\n    pass\n", 3),
    "a return value given to something that is not a mock": (f"{SET}return_value=None)\n", 1),
    "assignment inside a tuple": ("mod.time.sleep, other = fake, 1\n", 1),
    "a loop that rebinds it": ("for mod.time.sleep in fakes:\n    pass\n", 1),
    "deleting it": ("del mod.time.sleep\n", 1),
}

HARMLESS = '''
from unittest.mock import patch
calls: list[float] = []
monkeypatch.setattr(runner.time, "sleep", lambda s: None)
monkeypatch.setattr(runner.time, "sleep", lambda secs: calls.append(secs))
with patch("plaud_actions.time.sleep"):
    pass
with patch.object(bm.time, "sleep"):
    pass
with patch.object(bm.time, "sleep", side_effect=calls.append):
    pass
with patch("plaud_actions.time.sleep", return_value=None):
    pass
runner.time.sleep = lambda _s: 0
'''

NOT_THE_SHARED_SLEEP = '''
sleeps = install_sleep_fake(monkeypatch, runner, lambda calls: len(calls) == 4)
monkeypatch.setattr(mod, "sleep", fake)              # the module's own `from time import sleep`
monkeypatch.setattr(mod.asyncio, "sleep", fake)      # one event loop, not every thread
monkeypatch.setattr(runner.time, "monotonic", fake)
stub = SimpleNamespace(time=SimpleNamespace(sleep=fake))
real = runner.time.sleep                             # a read, not a replacement
'''


def _plant(root: Path, rel: str, source: str) -> Path:
    for folder in SCANNED:
        (root / folder).mkdir(exist_ok=True)
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)
    return root


@pytest.mark.parametrize("case", REFUSED)
@pytest.mark.parametrize("rel", ["tests/test_planted.py", "swarm/inbox/__tests__/test_planted.py"])
def test_a_planted_fake_is_refused(tmp_path, case, rel):
    source, line = REFUSED[case]
    assert find_violations(_plant(tmp_path, rel, source)) == [f"{rel}:{line}: {WHY}"]


def test_harmless_replacements_are_seen_and_allowed(tmp_path):
    root = _plant(tmp_path, "tests/test_planted.py", HARMLESS)
    assert [line for _rel, line, _problem in find_sites(root)] == [4, 5, 6, 8, 10, 12, 14], "each one is a site"
    assert find_violations(root) == []


def test_what_is_not_the_shared_sleep_is_not_a_site(tmp_path):
    assert find_sites(_plant(tmp_path, "tests/test_planted.py", NOT_THE_SHARED_SLEEP)) == []


def test_only_the_helpers_home_is_exempt(tmp_path):
    root = _plant(tmp_path, HELPER_HOME, RA_8670)
    assert find_violations(root) == []
    _plant(tmp_path, "tests/mesh_helpers_two.py", RA_8670)
    assert find_violations(root) == [f"tests/mesh_helpers_two.py:9: {WHY}"]


def test_a_file_that_cannot_be_parsed_is_refused_not_skipped(tmp_path):
    root = _plant(tmp_path, "tests/test_planted.py", "def broken(:\n")
    assert find_violations(root) == [f"tests/test_planted.py:1: {UNREADABLE}"]
