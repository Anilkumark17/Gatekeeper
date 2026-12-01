"""Use Codex as the repair proposer for Gatekeeper's pytest workflow."""

from __future__ import annotations

import argparse
import json
import os
from contextlib import suppress
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from gatekeeper_graph.benchmark import Edit
from gatekeeper_graph.failure import workflow
from gatekeeper_graph.failure.runner import execute
from gatekeeper_graph.memory.graph import Memory
from gatekeeper_graph.memory.opencode import default_store
from gatekeeper_graph.memory.settings import Budget, memory_path

MODEL = "gpt-5.6-luna"
EFFORT = "low"


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edits: list[Edit]


def propose(root: Path, report: dict[str, Any], timeout: float, _tokens: int) -> dict[str, Any]:
    failure = report["failure"]
    paths = dict.fromkeys(path for cause in report["ranking"] for path in cause["paths"])
    ranked = "\n".join(paths)
    prompt = (
        "Repair the reproduced failure below. Inspect the workspace and return exact "
        "text replacements for existing production Python files. Use paths relative to the "
        "workspace. Each old snippet must occur exactly once. Preserve the public tests. "
        "Gatekeeper will apply and verify the proposal in a fresh copy.\n\n"
        f"Task\n{report['task_prompt']}\n\n"
        f"Failing test\n{failure['identity']}\n\n"
        f"Reproduction output\n{failure['reproduction']['output'][-2500:]}\n\n"
        f"Graph-ranked files\n{ranked}\n"
    )
    schema = root.parent / "codex-schema.json"
    answer = root.parent / "codex-answer.json"
    schema.write_text(json.dumps(Proposal.model_json_schema()), encoding="utf-8")
    command = [
        "codex",
        "-a",
        "never",
        "exec",
        "--ignore-user-config",
        "--ephemeral",
        "--skip-git-repo-check",
        "--sandbox",
        "read-only",
        "--model",
        MODEL,
        "-c",
        f'model_reasoning_effort="{EFFORT}"',
        "--json",
        "--output-schema",
        str(schema),
        "--output-last-message",
        str(answer),
        "-",
    ]
    result = execute(command, root, os.environ.copy(), timeout, stdin=prompt.encode())
    tokens = None
    for line in result.output.splitlines():
        with suppress(json.JSONDecodeError):
            event = json.loads(line)
            if isinstance(event, dict) and event.get("type") == "turn.completed":
                usage = event.get("usage")
                if isinstance(usage, dict):
                    input_tokens = usage.get("input_tokens")
                    output_tokens = usage.get("output_tokens")
                    if type(input_tokens) is int and type(output_tokens) is int:
                        tokens = input_tokens + output_tokens
    metadata = {"model": MODEL, "reasoning_effort": EFFORT, "tokens": tokens}

    if result.returncode != 0:
        status = "timeout" if result.error == "timeout" else "transport_error"
        return {**metadata, "status": status, "detail": result.error or result.output[-2000:]}
    try:
        proposal = Proposal.model_validate_json(answer.read_bytes())
    except (OSError, ValidationError) as exc:
        return {**metadata, "status": "invalid_model_output", "detail": str(exc)}
    return {
        **metadata,
        "status": "proposed" if proposal.edits else "no_patch",
        "edits": [edit.model_dump() for edit in proposal.edits],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--test", required=True, help="failing pytest node ID")
    parser.add_argument("--out", required=True, type=Path, help="new directory outside the target")
    parser.add_argument("--question", default="Repair the reported pytest failure.")
    parser.add_argument("--regression", action="append", default=[], help="public pytest selector")
    parser.add_argument("--store", type=Path, default=default_store())
    args = parser.parse_args()

    root, out = args.root.resolve(), args.out.resolve()
    if not root.is_dir() or out.exists() or out.is_relative_to(root):
        parser.error("use an existing target and a new output directory outside it")
    budget = Budget(files=20, depth=3, nodes=60)
    graph_run = "graph-only:codex-repair"
    memory = Memory(memory_path(args.store, root, graph_run), root, graph_run)
    with memory.graph(budget):
        pass

    report = workflow.diagnose(
        root,
        out,
        memory.path,
        graph_run,
        test=args.test,
        command=None,
        expect=None,
        trace=None,
        regressions=args.regression,
        public_paths=[],
        recent=[],
        revision=None,
        controls=[],
        budget=budget,
        limits=workflow.Limits(total_seconds=300, retries=0, model_tokens=0),
        use_model=True,
        proposer=propose,
        prompt=args.question,
    )
    print(workflow.summary(report), end="")
    print(f"Run artifacts: {out}")
    return 0 if report["status"] == "verified" else 1


if __name__ == "__main__":
    raise SystemExit(main())
