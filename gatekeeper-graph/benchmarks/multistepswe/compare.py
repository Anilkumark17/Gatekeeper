"""Compare native Harbor Codex with Gatekeeper-wrapped Codex on Multi-step SWE."""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import shutil
import subprocess
import sys
import tomllib
from datetime import datetime
from pathlib import Path
from tempfile import mkdtemp
from typing import Any

import toml

TASKS = ("bitmagic-block-kernels", "mmtf-spark-2.4-to-4.0")
ARMS = {"codex": "codex", "gatekeeper-codex": "harbor_agent:GatekeeperCodex"}
MODEL = "openai/gpt-5.6-luna"
EFFORT = "low"
CODEX_VERSION = "0.166.0"
HERE = Path(__file__).resolve().parent


def preflight(task_configs: dict[str, dict[str, Any]]) -> None:
    native = platform.system() == "Linux" and platform.machine() == "x86_64"
    if not native or "avx2" not in Path("/proc/cpuinfo").read_text().split():
        raise ValueError("Use a native Linux x86-64 Docker host with AVX2 for this pair")
    info = subprocess.run(
        ["docker", "info", "--format", "{{.Architecture}} {{.NCPU}} {{.MemTotal}}"],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    architecture, cpu_count, available_bytes = info.stdout.split()
    environments = [
        section
        for config in task_configs.values()
        for section in (config["environment"], config["verifier"]["environment"])
    ]
    cpus = max(section["cpus"] for section in environments)
    memory = max(section["memory_mb"] for section in environments)
    if architecture not in {"x86_64", "amd64"} or (
        int(cpu_count) < cpus or int(available_bytes) < memory * 1024**2
    ):
        raise ValueError(
            f"Published task resources require x86-64 Docker with {cpus} CPUs and {memory} MiB RAM"
        )


def first_step_copy(source: Path, destination: Path, task_config: dict[str, Any]) -> Path:
    step = task_config["steps"][0]
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns("steps"))
    shutil.copytree(source / "steps" / step["name"], destination / "steps" / step["name"])
    (destination / "task.toml").write_text(
        toml.dumps({**task_config, "steps": [step]}), encoding="utf-8"
    )
    return destination


def seconds(timing: dict[str, str] | None) -> float | None:
    if not timing or not timing.get("started_at") or not timing.get("finished_at"):
        return None
    return round(
        (
            datetime.fromisoformat(timing["finished_at"])
            - datetime.fromisoformat(timing["started_at"])
        ).total_seconds(),
        3,
    )


def summarize_trial(
    directory: Path, task: str, arm: str, steps: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    path = next(iter(sorted(directory.glob("*/result.json"))), None)
    result = json.loads(path.read_text()) if path else {}
    records = {item["step_name"]: item for item in result.get("step_results") or []}
    rows = []
    for item in steps:
        step = records.get(item["name"], {})
        verification = (step.get("verifier_result") or {}).get("rewards") or {}
        agent = step.get("agent_result") or {}
        error = step.get("exception_info") or result.get("exception_info") or {}
        rows.append(
            {
                "task": task,
                "arm": arm,
                "step": item["name"],
                "reward": verification.get("reward"),
                "agent_seconds": seconds(step.get("agent_execution")),
                "verifier_seconds": seconds(step.get("verifier")),
                "input_tokens": agent.get("n_input_tokens"),
                "cached_input_tokens": agent.get("n_cache_tokens"),
                "output_tokens": agent.get("n_output_tokens"),
                "exception": error.get("exception_type"),
                "harbor_result": str(path.relative_to(directory.parent)) if path else None,
            }
        )
    return rows


def write_results(out: Path, rows: list[dict[str, Any]]) -> None:
    (out / "results.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    columns = ("task", "step", "arm", "reward", "agent_seconds", "input_tokens", "output_tokens")
    lines = [
        "# Multi-step SWE Codex comparison",
        "",
        f"Codex CLI {CODEX_VERSION} with {MODEL} at {EFFORT} reasoning effort.",
        "",
        "| Task | Step | Arm | Reward | Agent seconds | Input tokens | Output tokens |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for row in rows:
        cells = [str(row[key]) if row[key] is not None else "—" for key in columns]
        lines.append("| " + " | ".join(cells) + " |")
    (out / "comparison.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmark", type=Path, required=True, help="Multi-step SWE checkout")
    parser.add_argument("--out", type=Path, required=True, help="Parent directory for new runs")
    parser.add_argument("--agent-seconds", type=float, help="Equal per-step cap for both arms")
    parser.add_argument(
        "--first-step", action="store_true", help="Run only the first official step"
    )
    parser.add_argument("--dry-run", action="store_true", help="Validate the four Harbor jobs")
    args = parser.parse_args()
    if args.agent_seconds is not None and (
        not math.isfinite(args.agent_seconds) or args.agent_seconds <= 0
    ):
        parser.error("--agent-seconds must be positive and finite")
    harbor = Path(sys.executable).with_name("harbor")
    if not harbor.is_file():
        parser.error("Install Harbor in the Python environment used to run this script")

    tasks = {name: args.benchmark.resolve() / "tasks" / name for name in TASKS}
    try:
        configs = {
            name: tomllib.loads((path / "task.toml").read_text()) for name, path in tasks.items()
        }
        if not args.dry_run:
            preflight(configs)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    parent = args.out.resolve()
    parent.mkdir(parents=True, exist_ok=True)
    out = Path(mkdtemp(prefix="run-", dir=parent))
    (out / "run-config.json").write_text(
        json.dumps(
            {
                "benchmark": str(args.benchmark.resolve()),
                "model": MODEL,
                "reasoning_effort": EFFORT,
                "codex_version": CODEX_VERSION,
                "agent_seconds": args.agent_seconds,
                "first_step": args.first_step,
                "dry_run": args.dry_run,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    python_paths = [str(HERE), str(HERE.parents[1] / "src")]
    if env.get("PYTHONPATH"):
        python_paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(python_paths)
    print(f"Artifacts {out}", flush=True)

    rows = []
    failed = False
    for name, source in tasks.items():
        config = configs[name]
        steps = config["steps"]
        if args.first_step:
            source = first_step_copy(source, out / "task-inputs" / name, config)
            steps = steps[:1]
        timeout_flags = []
        if args.agent_seconds is not None:
            budgets = {step["agent"]["timeout_sec"] for step in steps}
            if len(budgets) != 1:
                parser.error(f"{name} has mixed step budgets. Use the published limits.")
            timeout_flags = ["--agent-timeout-multiplier", str(args.agent_seconds / budgets.pop())]
        for arm, agent in ARMS.items():
            job = f"{name}-{arm}"
            command = [
                str(harbor),
                "run",
                "--path",
                str(source),
                "--agent",
                agent,
                "--model",
                MODEL,
                "--effort",
                EFFORT,
                "--agent-kwarg",
                f"version={CODEX_VERSION}",
                "--agent-kwarg",
                "disable_web_search=true",
                "--allow-agent-host",
                "api.openai.com",
                "--job-name",
                job,
                "--jobs-dir",
                str(out),
                *timeout_flags,
            ]
            if env.get("CODEX_FORCE_AUTH_JSON") or env.get("CODEX_AUTH_JSON_PATH"):
                command.extend(
                    ["--allow-agent-host", "chatgpt.com", "--allow-agent-host", "auth.openai.com"]
                )
            if args.dry_run:
                command.append("--dry-run")
            print(f"{name} {arm}", flush=True)
            finished = subprocess.run(command, env=env, check=False)
            failed |= finished.returncode != 0
            if not args.dry_run:
                trial = summarize_trial(out / job, name, arm, steps)
                rows.extend(trial)
                failed |= any(row["reward"] is None for row in trial)
                write_results(out, rows)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
