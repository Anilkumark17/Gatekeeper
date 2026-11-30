"""Compare three workflows on the Clinic Billing and Parcel Dispatch journeys."""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from dataclasses import asdict
from multiprocessing import get_context
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote, urlsplit

import httpx

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.evaluator.isolation import sandbox_command
from benchmarks.run_synthetic_pipeline import (
    ARMS,
    CONTEXT,
    DATASETS,
    OUTPUT,
    REPO_ROOT,
    SANDBOX,
    TEMPERATURE,
    TIMEOUT,
    benchmark_inputs,
    checkpoint,
    find_ripgrep,
    run_arm,
    summarize,
    write_json,
)

from gatekeeper_graph.failure.model import _require_ssh_listener
from gatekeeper_graph.failure.workflow import Limits
from gatekeeper_graph.memory.opencode import OPENCODE_VERSION

DEFAULT_MODELS = ("bonsai-2:27b-32k",)
DEFAULT_PORTS = (11435, 11436)


def thinking_controls(metadata: dict, enabled: bool) -> dict:
    thinking = metadata.get("thinking") or {}
    values = thinking.get("values", [])
    boolean_only = True in values and not any(isinstance(value, str) for value in values)
    if not enabled and False in values:
        native, effort = False, "none"
    elif enabled and "medium" in values:
        native, effort = "medium", "medium"
    elif enabled and boolean_only:
        native, effort = True, "medium"
    else:
        raise ValueError(f"Ollama thinking metadata cannot confirm the requested mode: {values!r}")
    return {
        "native_think": native,
        "reasoning_effort": effort,
        "native_true_matches_medium": (
            True if boolean_only else
            thinking.get("default") == "medium" if "medium" in values and True not in values
            else None
        ),
    }


def model_identity(name: str, url: str, thinking: bool) -> dict:
    port = urlsplit(url).port
    assert port is not None
    _require_ssh_listener(port)
    with httpx.Client(base_url=url, timeout=15, trust_env=False) as client:
        def metadata(method, path, **kwargs):
            try:
                return client.request(method, path, **kwargs).raise_for_status().json()
            except httpx.HTTPError as exc:
                raise RuntimeError(f"{method} {url}{path}: {type(exc).__name__}: {exc}") from exc

        tags = metadata("GET", "/api/tags")["models"]
        tag = next((tag for tag in tags if tag["name"] == name), None)
        if not tag or not tag.get("digest"):
            raise ValueError(f"{name} is unavailable at {url}")
        version = metadata("GET", "/api/version")["version"]
        show = metadata("POST", "/api/show", json={"model": name})
        contexts = [
            line.split()[1:] for line in (show.get("parameters") or "").splitlines()
            if line.split()[:1] == ["num_ctx"]
        ]
        if contexts != [[str(CONTEXT)]]:
            raise ValueError(f"{name} at {url} must declare num_ctx {CONTEXT} in its Modelfile")
        controls = thinking_controls(show, thinking)

    return {
        "name": name, "endpoint": url, "digest": tag["digest"], "ollama_version": version,
        "model_context": CONTEXT,
        "thinking_metadata": show["thinking"],
        **controls,
    }


def assignments(ports: tuple[int, ...], trials: int) -> list[dict]:
    jobs = [(repo, arm) for arm in ARMS for repo in DATASETS]
    return [
        {"trial": trial, "dataset": repo, "arm": arm,
         "port": ports[(position + trial - 1) % len(ports)]}
        for trial in range(1, trials + 1)
        for position, (repo, arm) in enumerate(jobs)
    ]


def run_model(pool, out, name, identities, binary, ripgrep, stages, limits, jobs, inputs,
              update, record_error) -> None:
    queues = {port: deque(job for job in jobs if job["port"] == port) for port in identities}
    running = {}
    free = deque(queues)
    model_dir = quote(name, safe="")
    while free or running:
        while free:
            port = free.popleft()
            if not queues[port]:
                continue
            job = queues[port].popleft()
            repo, arm, trial = job["dataset"], job["arm"], job["trial"]
            future = pool.submit(
                run_arm, out / f"trial-{trial:03d}" / model_dir / repo / arm, repo,
                DATASETS[repo], arm, identities[port], binary, ripgrep, stages, limits, trial,
                inputs[repo],
            )
            running[future] = job
        if not running:
            break
        done, _ = wait(running, timeout=1, return_when=FIRST_COMPLETED)
        update()
        for future in done:
            job = running.pop(future)
            free.append(job["port"])
            try:
                future.result()
            except Exception as exc:
                record_error(
                    f"{name} | {job['dataset']} | {job['arm']} | trial {job['trial']} "
                    f"| port {job['port']}", exc,
                )


def main(*, default_models=DEFAULT_MODELS, default_stages=4, max_stages=4) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new campaign output directory")
    parser.add_argument("--model", action="append", help=f"Ollama tag (default: {', '.join(default_models)})")
    parser.add_argument("--stages", type=int, choices=range(1, max_stages + 1), default=default_stages)
    parser.add_argument("--opencode-bin", default="opencode")
    parser.add_argument("--rg-bin", type=Path)
    parser.add_argument("--ports", nargs="+", type=int, default=DEFAULT_PORTS, metavar="PORT")
    parser.add_argument("--trials", type=int, help="repeated journeys (default: number of ports)")
    parser.add_argument("--gpu", action="append", default=[], metavar="PORT=DESCRIPTION")
    parser.add_argument("--test-timeout", type=float, default=30, help="per public or hidden check")
    parser.add_argument("--thinking", action=argparse.BooleanOptionalAction, default=False)
    args = parser.parse_args()
    ports = tuple(args.ports)
    if any(not 1 <= port <= 65535 for port in ports) or len(set(ports)) != len(ports):
        parser.error("--ports requires distinct port numbers from 1 to 65535")
    trials = args.trials if args.trials is not None else len(ports)
    if trials < 1:
        parser.error("--trials must be positive")
    gpu = dict.fromkeys(ports)
    for label in args.gpu:
        port, separator, description = label.partition("=")
        if not separator or not description.strip() or port not in set(map(str, ports)):
            parser.error("--gpu requires PORT=DESCRIPTION for a configured port")
        if gpu[int(port)] is not None:
            parser.error("--gpu accepts one description per port")
        gpu[int(port)] = description.strip()
    executable = shutil.which(args.opencode_bin)
    if executable is None or sys.platform != "darwin" or not SANDBOX.is_file():
        parser.error("this comparison requires OpenCode and macOS sandbox-exec")
    binary = Path(executable).resolve()
    try:
        with TemporaryDirectory(prefix="synthetic-sandbox-") as temporary:
            root = Path(temporary).resolve()
            probe = subprocess.run(
                sandbox_command(
                    [sys.executable, "-I", "-B", "-c", "import pytest"],
                    readable=(root,), writable=(root,),
                ),
                cwd=root, env={"PATH": os.defpath, "HOME": str(root), "TMPDIR": str(root)},
                capture_output=True, text=True, timeout=5,
            )
        if probe.returncode:
            detail = probe.stderr.strip() or f"exit code {probe.returncode}"
            raise ValueError(f"Python could not start under the benchmark sandbox ({detail})")
        ripgrep = find_ripgrep(args.rg_bin)
        limits = Limits(total_seconds=TIMEOUT, test_seconds=args.test_timeout, model_tokens=0)
        inputs = benchmark_inputs(args.stages)
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True, timeout=10,
        ).strip()
        out = args.out.resolve()
        out.mkdir(parents=True)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    models = tuple(dict.fromkeys(args.model or default_models))
    (out / "gatekeeper.toml").write_text(
        f"[llm]\nnum_ctx = {CONTEXT}\nnum_predict = {OUTPUT}\ntemperature = {TEMPERATURE}\n",
        encoding="utf-8",
    )
    jobs = assignments(ports, trials)
    manifest_path = out / "manifest.json"
    manifest = {
        "models": models, "datasets": list(DATASETS), "arms": ARMS, "stages": args.stages,
        "trials": trials, "limits": asdict(limits), "ports": ports, "gpu": gpu,
        "assignments": jobs, "context_limit": CONTEXT, "output_limit": OUTPUT,
        "temperature": TEMPERATURE, "thinking": args.thinking, "inputs": inputs,
        "git_revision": revision, "python": platform.python_version(), "platform": platform.platform(),
        "opencode_version": OPENCODE_VERSION, "model_identity": {}, "errors": {},
    }
    rows = []
    seen: set[Path] = set()

    def update() -> None:
        checkpoint(out, seen, rows, models=models)

    def record_error(label, exc) -> None:
        manifest["errors"][label] = f"{type(exc).__name__}: {exc}"
        print(f"{label} | {exc}", file=sys.stderr, flush=True)
        write_json(manifest_path, manifest)

    write_json(manifest_path, manifest)
    write_json(out / "results.json", rows)
    summarize(out, rows, models=models)
    try:
        with ProcessPoolExecutor(
            max_workers=len(ports), mp_context=get_context("spawn"),
            initializer=os.chdir, initargs=(out,),
        ) as pool:
            for name in models:
                try:
                    identities = {
                        port: model_identity(name, f"http://127.0.0.1:{port}", args.thinking)
                        for port in ports
                    }
                    keys = ("digest", "ollama_version", "native_think", "reasoning_effort")
                    if len({tuple(value[k] for k in keys) for value in identities.values()}) != 1:
                        raise ValueError(f"model digest, Ollama version or thinking mode differs for {name}")
                except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
                    record_error(f"{name} | setup failed", exc)
                    continue
                manifest["model_identity"][name] = identities
                write_json(manifest_path, manifest)
                run_model(
                    pool, out, name, identities, binary, ripgrep, args.stages, limits, jobs,
                    inputs, update, record_error,
                )
    finally:
        update()
    for row in rows:
        if row["usage"]["request_settings_verified"] is False:
            label = " | ".join(str(row[key]) for key in ("model", "dataset", "arm", "trial", "stage"))
            record_error(label, ValueError("observed provider settings differ from campaign settings"))
    print(f"Results saved to {out / 'comparison.md'}", flush=True)
    return int(bool(manifest["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
