"""Codex edits and token accounting for the RealisticEditBench comparison."""

from __future__ import annotations

import json
import os
import shutil
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmarks.evaluator.measurement import provider_usage, token_counts
from benchmarks.evaluator.realistic_workflows import source_changes
from benchmarks.run_synthetic_pipeline import write_json, write_text

# isort: split
from gatekeeper_graph.failure import model, runner, workflow, workspace

DEFAULT_MODEL = "gpt-5.6-luna"
DEFAULT_EFFORT = "low"


@dataclass(frozen=True)
class Codex:
    binary: Path
    model: str
    reasoning_effort: str

    def turn(self, root: Path, artifact: Path, prompt: str, timeout: float) -> dict:
        filesystem = (
            '{ ":root" = "deny", ":minimal" = "read", '
            f'{json.dumps(str(root))} = "write", '
            f'{json.dumps(str(root / ".git"))} = "read" }}'
        )
        command = [
            str(self.binary),
            "-a",
            "never",
            "exec",
            "--ignore-user-config",
            "--ignore-rules",
            "--ephemeral",
            "--model",
            self.model,
            "-c",
            f"model_reasoning_effort={json.dumps(self.reasoning_effort)}",
            "-c",
            'default_permissions="realisticeditbench"',
            "-c",
            f"permissions.realisticeditbench.filesystem={filesystem}",
            "-c",
            "permissions.realisticeditbench.network.enabled=false",
            "-c",
            'web_search="disabled"',
            "-c",
            'shell_environment_policy.inherit="core"',
            "--disable",
            "apps",
            "--disable",
            "hooks",
            "--json",
            "-C",
            str(root),
            "-",
        ]
        write_text(artifact.with_suffix(".txt"), prompt + "\n")
        run = runner.execute(
            command,
            root,
            os.environ.copy(),
            timeout,
            stdin=prompt.encode(),
            output_limit=2_000_000,
        )
        usage = {}
        completed = False
        for line in run.output.splitlines():
            with suppress(ValueError):
                event = json.loads(line)
                if isinstance(event, dict) and event.get("type") == "turn.completed":
                    completed = True
                    if isinstance(event.get("usage"), dict):
                        usage = event["usage"]
        status = "timeout" if run.error == "timeout" else "error"
        if run.returncode == 0 and completed:
            status = "completed"
        result = {"status": status, "usage": usage, "seconds": round(run.seconds, 3)}
        write_json(
            artifact,
            {
                **result,
                "model": self.model,
                "reasoning_effort": self.reasoning_effort,
                "events": run.output,
                "exit_code": run.returncode,
                "error": run.error,
            },
        )
        if status == "error":
            raise RuntimeError(f"Codex failed. See {artifact}")
        return result


def provider_counts(usage: dict) -> dict:
    return {
        "prompt_tokens": usage.get("input_tokens"),
        "completion_tokens": usage.get("output_tokens"),
        "prompt_tokens_details": {"cached_tokens": usage.get("cached_input_tokens")},
        "reasoning_tokens": usage.get("reasoning_tokens"),
        "total_tokens": usage.get("total_tokens"),
    }


def stage_usage(stage: Path) -> dict:
    turns = [json.loads(path.read_text()) for path in sorted(stage.glob("codex-*.json"))]
    return provider_usage(
        [
            [
                {"type": "request", "id": 1},
                {"type": "usage", "id": 1, "usage": provider_counts(turn["usage"])},
            ]
            for turn in turns
        ]
    ) | {"codex_turns": len(turns)}


def candidate_edit(codex, root, artifact, prompt, clock, scope, *, initial=None):
    with TemporaryDirectory(prefix="codex-workspace-", dir=root.parent) as temporary:
        candidate = Path(temporary) / "workspace"
        shutil.copytree(root, candidate, symlinks=True)
        result = codex.turn(candidate, artifact, prompt, clock.remaining())
        if result["status"] == "timeout":
            return result, {}
        if initial is None:
            initial = workspace.snapshot(root, scope, clock.remaining)
        try:
            changes = source_changes(candidate, initial, scope, scope[0], clock.remaining)
        except workflow.Exhausted:
            raise
        except (OSError, ValueError) as exc:
            return result | {"status": "invalid_edit", "detail": str(exc)}, {}
        return result, changes


def wrapped_proposal(codex, root, stage, clock, scope, source, report, _seconds, _tokens):
    attempt = len(report["model_attempts"]) + 1
    reproduction = report["failure"]["reproduction"]["output"][-2500:]
    paths = dict.fromkeys(path for entry in report["ranking"] for path in entry["paths"])
    ranked = "\n".join(list(paths)[:12])
    probes = "\n".join(f"{probe['path']} {probe['outcome']}" for probe in report["probes"])
    prompt = (
        f"{report['task_prompt']}\n\nEdit production Python files to fix the observed failure. "
        "Gatekeeper will verify the edit in a clean checkout.\n\n"
        f"Observed failure\n{reproduction}\n\nGraph-ranked files\n{ranked}"
    )
    if probes:
        prompt += f"\n\nProbe outcomes\n{probes}"
    if attempt > 1:
        prompt += "\n\n" + model._retry_feedback(report)
    result, changes = candidate_edit(
        codex,
        root,
        stage / f"codex-attempt-{attempt:02d}.json",
        prompt,
        clock,
        scope,
        initial=workspace.file_state(report["snapshot"]["files"]),
    )
    return {
        "status": ("proposed" if changes else "no_patch")
        if result["status"] == "completed"
        else result["status"],
        "tokens": token_counts(provider_counts(result["usage"]))["total_tokens"],
        "edits": [
            {"file": name, "old": (source / name).read_bytes().decode(), "new": content.decode()}
            for name, content in changes.items()
        ],
    }
