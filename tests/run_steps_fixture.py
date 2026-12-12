"""Builder for the UNI-2800 transcript fixture (S1-AC-3, R10). Run by tests, never hand-edited.

Pi-Dev-Ops is a PUBLIC repository, so nothing here is copied from a real transcript. The shape
(top-level key names, line types, content block types) was counted once from a real run; every
VALUE is synthetic: either a structural token (a type or tool name) or a string that starts with
the SYNTH- marker. provenance_violations() enforces that for every string leaf.
"""
from __future__ import annotations

import json
import uuid

SYNTH = "SYNTH-"
RECORDED_LINE_TYPES = frozenset((
    "assistant", "attachment", "user", "data-flow-records", "api-request", "session-owner", "atis-latch",
    "last-prompt", "api-request-blob", "tools-used", "queue-operation", "system", "api-request-shape"))
RECORDED_BLOCK_TYPES = frozenset((
    "text", "thinking", "tool_use", "tool_result", "server_tool_use", "advisor_tool_result", "tool_addition"))
RECORDED_TOP_KEYS = frozenset((
    "accountUuid advisorModel apiBlockIndex atis attachment base cacheControl commandUuid content cwd dataFlowOn "
    "deliveryId effort entrypoint failedHookErrorIndexes gitBranch hasOutput hash hookAdditionalContext hookCount "
    "hookErrors hookInfos id isSidechain keep lastPrompt leafUuid level madeBy message operation organizationUuid "
    "origin params parentUuid perTurnEffort permissionDecision permissionMode preventedContinuation "
    "promptCacheRequested promptId promptSource querySource queueSkipAttachments reason records rendered "
    "renderedBesideToolResult renderedInHumanTurn renderedRole requestDigest requestId requestRef requestedModel "
    "sandboxed serverClassifierContext serverClassifierRequest sessionId shape shapeHash snapshot "
    "sourceToolAssistantUUID stopReason subtype tail thinkingDisplay thinkingDurationMs timestamp toolDenialKind "
    "toolInputStreamMs toolUseID toolUseResult tools turnOrigin turnPosition type userType uuid v version "
    "wireToolInputs").split())
STRUCTURAL = RECORDED_LINE_TYPES | RECORDED_BLOCK_TYPES | {"user", "assistant", "Bash", "Write", "Read", "Edit", "TodoWrite"}
TOP_KEYS_ON_MESSAGES = ("toolUseResult", "content", "attachment", "snapshot", "wireToolInputs", "records", "hookAdditionalContext")


def _text(value):
    return {"type": "text", "text": value}


def _message(kind, content, **extra):
    line = {"type": kind, "message": {"role": kind, "content": content}}
    line.update(extra)
    return line


def _structural_lines(hidden):
    """One line per recorded top-level key (type and message aside), each carrying a hidden marker."""
    kinds = sorted(RECORDED_LINE_TYPES - {"user", "assistant"})
    return [{"type": kinds[index % len(kinds)], key: hidden("key-" + key)}
            for index, key in enumerate(sorted(RECORDED_TOP_KEYS - {"type", "message"}))]


def _spread_message_keys(lines, hidden):
    """The keys R5a says to ignore also ride on real user and assistant lines."""
    for number, line in enumerate(lines):
        if line["type"] in ("user", "assistant"):
            for key in TOP_KEYS_ON_MESSAGES:
                line.setdefault(key, hidden("msgkey-%s-%d" % (key, number)))


def build_lines(nonce=None):
    """(lines, present, absent): the JSONL objects, markers that must be kept, markers that must not."""
    nonce = nonce or uuid.uuid4().hex[:10]

    def mark(name):
        return "%s%s-%s" % (SYNTH, name, nonce)

    absent = {}

    def hidden(name):
        absent[name] = mark("ABSENT-" + name)
        return absent[name]

    present = {n: mark(n) for n in ("BRIEF", "ASSISTANT-TEXT", "ASSISTANT-STR", "COMMAND", "DESCRIPTION", "FILEPATH")}
    lines = [_message("user", [_text(present["BRIEF"])], toolUseResult={"stdout": hidden("toolUseResult-brief")})]
    lines.append(_message("assistant", [
        {"type": "thinking", "thinking": hidden("thinking")},
        _text(present["ASSISTANT-TEXT"]),
        {"type": "tool_use", "id": mark("call-1"), "name": "Bash",
         "input": {"command": present["COMMAND"], "description": present["DESCRIPTION"], "timeout": hidden("bash-extra")}},
        {"type": "tool_use", "id": mark("call-2"), "name": "Write",
         "input": {"file_path": present["FILEPATH"], "content": hidden("write-content")}}]))
    lines.append(_message("user", [
        {"type": "tool_result", "tool_use_id": mark("call-2"), "content": hidden("result-string"), "is_error": False},
        {"type": "tool_result", "tool_use_id": mark("call-1"), "is_error": True,
         "content": [_text(hidden("result-list"))]}], toolUseResult={"stdout": hidden("toolUseResult-results")}))
    lines.append(_message("user", [_text("<task-notification>" + hidden("task-notification"))]))
    lines.append(_message("user", [_text(hidden("numbered-lines-note") + "   1\tline")]))
    lines.append(_message("assistant", [
        {"type": "server_tool_use", "id": mark("srv-1"), "name": mark("srv-name"), "input": {"q": hidden("server-tool-use")}},
        {"type": "advisor_tool_result", "content": hidden("advisor-tool-result")},
        {"type": "tool_addition", "text": hidden("tool-addition")},
        {"type": "tool_use", "id": mark("call-3"), "name": "TodoWrite", "input": {"todos": [{"content": hidden("todo")}]}}]))
    lines.append(_message("assistant", present["ASSISTANT-STR"]))
    lines.append({"type": "api-request-blob", "content": [_text(hidden("api-request-blob-system"))]})
    lines.extend(_structural_lines(hidden))
    _spread_message_keys(lines[:8], hidden)
    return lines, present, absent


def write_fixture(path, nonce=None):
    lines, present, absent = build_lines(nonce)
    with open(str(path), "w", encoding="utf-8") as handle:
        handle.write("\n".join(json.dumps(line) for line in lines) + "\n")
    return present, absent


def string_leaves(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            for leaf in string_leaves(item):
                yield leaf
    elif isinstance(value, list):
        for item in value:
            for leaf in string_leaves(item):
                yield leaf


def provenance_violations(lines):
    """Every string leaf must be a structural token or carry the synthetic marker prefix."""
    bad = []
    for line in lines:
        bad.extend(leaf for leaf in string_leaves(line) if leaf not in STRUCTURAL and not leaf.replace("<task-notification>", "", 1).startswith(SYNTH))
    return bad
