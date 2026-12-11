#!/usr/bin/env python3
"""Run one headless Claude Code session in a probe folder and report which model
each subagent message came from. Reads the stream-json transcript; never trusts
what a model says about itself.

usage: probe_explore_model.py <probe-dir> <label> [timeout-seconds] [prompt]

The probe folder needs one file that defines compute_widget_total. The transcript is
written to the system temp folder. Runs on the logged-in subscription account; an API key
in the environment is removed before the session starts.
"""
import collections
import json
import os
import subprocess
import sys
import tempfile

probe_dir, label = sys.argv[1], sys.argv[2]
limit = int(sys.argv[3]) if len(sys.argv) > 3 else 420
PROMPT = (
    "Use the Agent tool exactly once with subagent_type \"Explore\" and this prompt: "
    "'Find which file under the current folder defines the function named "
    "compute_widget_total and report its path and line number.' "
    "Do not search yourself. Then reply with the subagent's answer in one line."
)
if len(sys.argv) > 4:
    PROMPT = sys.argv[4]
env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
out_path = os.path.join(tempfile.gettempdir(), f"explore-probe-{label}.jsonl")
try:
    proc = subprocess.run(
        ["claude", "-p", PROMPT, "--output-format", "stream-json", "--verbose"],
        cwd=probe_dir, env=env, capture_output=True, text=True, timeout=limit,
    )
except subprocess.TimeoutExpired:
    print(f"PROBE_TIMEOUT label={label} limit={limit}s")
    sys.exit(3)
open(out_path, "w").write(proc.stdout)

main = collections.Counter()
sub = collections.Counter()
sub_usage = collections.Counter()
agent_calls = []
result = None
for line in proc.stdout.splitlines():
    try:
        ev = json.loads(line)
    except ValueError:
        continue
    if ev.get("type") == "result":
        result = ev
    if ev.get("type") != "assistant":
        continue
    msg = ev.get("message", {})
    model = msg.get("model", "?")
    if ev.get("parent_tool_use_id"):
        sub[model] += 1
        for k, v in (msg.get("usage") or {}).items():
            if isinstance(v, int):
                sub_usage[k] += v
    else:
        main[model] += 1
        for block in msg.get("content", []):
            if block.get("type") == "tool_use" and block.get("name") in ("Agent", "Task"):
                agent_calls.append(block.get("input", {}).get("subagent_type"))

print(f"label={label} exit={proc.returncode}")
print(f"main_models={dict(main)}")
print(f"agent_calls={agent_calls}")
print(f"subagent_models={dict(sub)}")
print(f"subagent_usage={dict(sub_usage)}")
print("subagent_context_tokens=%d" % (sub_usage["cache_creation_input_tokens"] + sub_usage["cache_read_input_tokens"] + sub_usage["input_tokens"]))
if result:
    print(f"model_usage={json.dumps(result.get('modelUsage'))[:1500]}")
    print(f"answer={str(result.get('result'))[:300]}")
if proc.returncode != 0:
    print("stderr:", proc.stderr[-600:])
print(f"transcript={out_path}")
