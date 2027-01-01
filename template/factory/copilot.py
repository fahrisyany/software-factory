#!/usr/bin/env python3
"""Runs one agent with GitHub Copilot CLI, and answers the way factory.py expects from Claude.

  copilot.py <usd> <model> [--schema <json schema>] [other Copilot flags]

The prompt comes on stdin. 1 AI credit is $0.01, so the factory's dollar caps hold.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

LOWEST_CAP = 30  # Copilot refuses a smaller limit


def main(usd, model, *flags):
    flags, prompt, schema = list(flags), sys.stdin.read(), None
    if "--schema" in flags:
        at = flags.index("--schema")
        schema = flags[at + 1]
        del flags[at:at + 2]
        prompt += "\n\nAnswer with only one JSON object that matches this JSON schema:\n" + schema
    cap = max(LOWEST_CAP, round(float(usd) * 100))
    with tempfile.TemporaryDirectory() as folder:
        usage = Path(folder) / "usage.json"
        done = subprocess.run(
            ["copilot", "-s", "--model", model, "--max-ai-credits", str(cap),
             "--usage-output-file", str(usage), "--no-ask-user", "--no-auto-update",
             "--disable-builtin-mcps", *flags],  # unused tools cost tokens on every call
            input=prompt, text=True, errors="replace", capture_output=True)
        try:
            credits = json.loads(usage.read_text())["totalNanoAiu"] / 1e9
        except (OSError, ValueError, KeyError, TypeError):
            credits = None  # unknown, so the factory counts the whole cap

    said = done.stdout.strip()
    answer = {"result": said}
    if done.returncode:
        answer["result"] = (said + "\n" + done.stderr.strip()).strip()
        if credits is not None and credits >= cap * 0.9:
            answer["subtype"] = "error_max_budget_usd"
    elif schema:
        try:  # the object may come wrapped in a code block or a sentence
            answer["structured_output"] = json.loads(said[said.index("{"):said.rindex("}") + 1])
        except ValueError:
            pass  # factory.py reports that the answer couldn't be read
    if credits is None:
        print(answer["result"])
    else:
        print(json.dumps({**answer, "total_cost_usd": round(credits / 100, 4)}))
    return done.returncode


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
