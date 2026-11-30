"""Compare three repair workflows on the first four stages of both synthetic datasets."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from dataclasses import asdict
from multiprocessing import get_context
from pathlib import Path
from urllib.parse import quote

import httpx
from run_synthetic_pipeline import (
    OPENCODE_CONTEXT,
    OUTPUT,
    SANDBOX,
    WRAPPED_ARM,
    checkpoint,
    find_ripgrep,
    model_identity,
    run_arm,
    summarize,
    write_json,
)
from synthetic_reproductions import DATASETS

# isort: split
from gatekeeper_graph.failure.workflow import Limits

DEFAULT_MODEL = "bonsai-2:27b"
ARMS = ("full-gatekeeper", "opencode", WRAPPED_ARM)
DEFAULT_PORTS = (11435, 11436)
CONTEXT = OPENCODE_CONTEXT
TIMEOUT = 600


def run_model(
    pool: ProcessPoolExecutor,
    out: Path,
    name: str,
    identities: dict[int, dict],
    binary: Path,
    ripgrep: Path,
    stages: int,
    limits: Limits,
    thinking: bool | None,
    update,
    record_error,
) -> None:
    jobs = deque((repo, arm) for arm in ARMS for repo in DATASETS)
    free = deque(identities)
    running = {}
    model_dir = out / quote(name, safe="").replace("%3A", "-")
    while jobs or running:
        while jobs and free:
            repo, arm = jobs.popleft()
            port = free.popleft()
            future = pool.submit(
                run_arm,
                out,
                model_dir / repo / arm,
                repo,
                DATASETS[repo],
                arm,
                identities[port],
                binary,
                ripgrep,
                CONTEXT,
                stages,
                limits,
                shared_deadline=True,
                thinking=thinking,
                ssh_port=port,
            )
            running[future] = (port, repo, arm)
        done, _ = wait(running, timeout=1, return_when=FIRST_COMPLETED)
        update()
        for future in done:
            port, repo, arm = running.pop(future)
            free.append(port)
            try:
                future.result()
            except Exception as exc:
                record_error(f"{name} | {repo} | {arm} | port {port}", exc)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new campaign output directory")
    parser.add_argument(
        "--model",
        action="append",
        help=f"Ollama tag, repeat for more models (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--stages",
        type=int,
        choices=range(1, 5),
        default=4,
        help="number of stages per dataset and configuration (default: 4)",
    )
    parser.add_argument("--opencode-bin", default="opencode")
    parser.add_argument("--rg-bin", type=Path, help="ripgrep executable for sandboxed OpenCode")
    parser.add_argument(
        "--ports",
        nargs="+",
        type=int,
        default=DEFAULT_PORTS,
        metavar="PORT",
        help="local Ollama SSH-forward ports, one worker per port (default: 11435 11436)",
    )
    parser.add_argument(
        "--thinking",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="enable or disable model thinking in all workflows (omit to use their defaults)",
    )
    parser.add_argument("--tokens", type=int, default=60_000, help="per-stage model token budget")
    args = parser.parse_args()
    if args.tokens < 192:
        parser.error("--tokens must be at least 192")
    ports = tuple(args.ports)
    if any(not 1 <= port <= 65535 for port in ports) or len(set(ports)) != len(ports):
        parser.error("--ports requires distinct port numbers from 1 to 65535")
    executable = shutil.which(args.opencode_bin)
    if executable is None or sys.platform != "darwin" or not SANDBOX.is_file():
        parser.error("this comparison requires OpenCode and macOS sandbox-exec")
    binary = Path(executable).resolve()
    try:
        ripgrep = find_ripgrep(args.rg_bin)
        out = args.out.resolve()
        out.mkdir(parents=True)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    models = tuple(dict.fromkeys(args.model or (DEFAULT_MODEL,)))
    limits = Limits(total_seconds=TIMEOUT, model_tokens=args.tokens)
    (out / "gatekeeper.toml").write_text(
        f"[llm]\nnum_ctx = {CONTEXT}\nnum_predict = {OUTPUT}\ntemperature = 0.0\n",
        encoding="utf-8",
    )
    manifest_path = out / "manifest.json"
    manifest = {
        "models": list(models),
        "datasets": list(DATASETS),
        "arms": list(ARMS),
        "stages": args.stages,
        "limits": asdict(limits),
        "ports": list(ports),
        "context_limits": dict.fromkeys(ARMS, CONTEXT),
        "thinking": args.thinking,
        "model_identity": {},
        "errors": {},
    }
    rows: list[dict] = []
    seen: set[Path] = set()

    def update() -> None:
        checkpoint(out, seen, rows, models=models, arms=ARMS)

    def record_error(label: str, exc: Exception) -> None:
        manifest["errors"][label] = f"{type(exc).__name__}: {exc}"
        print(f"{label} | {exc}", file=sys.stderr, flush=True)
        write_json(manifest_path, manifest)

    write_json(manifest_path, manifest)
    write_json(out / "results.json", rows)
    summarize(out, rows, models=models, arms=ARMS)
    try:
        with ProcessPoolExecutor(
            max_workers=len(ports),
            mp_context=get_context("spawn"),
            initializer=os.chdir,
            initargs=(out,),
        ) as pool:
            for name in models:
                try:
                    identities = {
                        port: model_identity(name, f"http://127.0.0.1:{port}") for port in ports
                    }
                    if len({identity["digest"] for identity in identities.values()}) != 1:
                        raise ValueError(
                            f"the selected SSH forwards serve different digests for {name}"
                        )
                except (OSError, ValueError, RuntimeError, httpx.HTTPError) as exc:
                    record_error(f"{name} | setup failed", exc)
                    continue
                manifest["model_identity"][name] = identities
                write_json(manifest_path, manifest)
                run_model(
                    pool,
                    out,
                    name,
                    identities,
                    binary,
                    ripgrep,
                    args.stages,
                    limits,
                    args.thinking,
                    update,
                    record_error,
                )
    finally:
        update()
    print(f"Results saved to {out / 'comparison.md'}", flush=True)
    return int(bool(manifest["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
