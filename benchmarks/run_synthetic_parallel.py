"""Compare three workflows on the Clinic Billing and Parcel Dispatch journeys."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from functools import partial
from multiprocessing import get_context, parent_process
from multiprocessing.connection import wait
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from threading import Thread
from urllib.parse import quote, urlsplit

import httpx

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.evaluator.isolation import sandbox_command
from benchmarks.run_synthetic_pipeline import (
    ARMS,
    DATASETS,
    OUTPUT,
    PortUnavailable,
    REPO_ROOT,
    SANDBOX,
    TEMPERATURE,
    TIMEOUT,
    benchmark_inputs,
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
HEALTH_INTERVAL = 3
RETRY_INTERVAL = 10
PORT_UNAVAILABLE = 75
COMPLETE = "complete.json"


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
    try:
        _require_ssh_listener(port)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise PortUnavailable(f"Ollama port {port} | {exc}") from exc
    with httpx.Client(base_url=url, timeout=15, trust_env=False) as client:
        def metadata(method, path, **kwargs):
            try:
                return client.request(method, path, **kwargs).raise_for_status().json()
            except httpx.TransportError as exc:
                raise PortUnavailable(f"Ollama port {port} | {path} | {exc}") from exc
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 429 or exc.response.status_code >= 500:
                    raise PortUnavailable(f"Ollama port {port} | {path} | {exc}") from exc
                raise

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
        if len(contexts) != 1 or len(contexts[0]) != 1 or not contexts[0][0].isdecimal():
            raise ValueError(f"{name} at {url} must declare one integer num_ctx in its Modelfile")
        context = int(contexts[0][0])
        if name == "qwen3:14b-8k" and context != 8192:
            raise ValueError(f"{name} at {url} must declare num_ctx 8192 (found {context})")
        if context <= OUTPUT:
            raise ValueError(f"{name} at {url} must declare num_ctx greater than {OUTPUT}")
        controls = thinking_controls(show, thinking)

    return {
        "name": name, "endpoint": url, "digest": tag["digest"], "ollama_version": version,
        "model_context": context,
        "thinking_metadata": show["thinking"],
        **controls,
    }


def assignments(ports: tuple[int, ...], trials: int, arms: tuple[str, ...] = ARMS) -> list[dict]:
    jobs = [(repo, arm) for arm in arms for repo in DATASETS]
    stride = len(jobs) if len(ports) > len(jobs) else 1
    return [
        {"trial": trial, "dataset": repo, "arm": arm,
         "port": ports[(position + (trial - 1) * stride) % len(ports)]}
        for trial in range(1, trials + 1)
        for position, (repo, arm) in enumerate(jobs)
    ]


def campaign_directory(path: Path, *, resume: bool = False) -> Path:
    out = path.resolve()
    if resume:
        out.mkdir(parents=True, exist_ok=True)
        return out
    try:
        out.mkdir(parents=True)
    except FileExistsError:
        out = Path(mkdtemp(prefix=f"{out.name}-", dir=out.parent))
    return out


class JourneyInterrupted(BaseException):
    pass


def run_worker(config_dir: Path, *args) -> None:
    def interrupt(_signum, _frame):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise JourneyInterrupted

    def watch_controller(sentinel):
        wait([sentinel])
        os.kill(os.getpid(), signal.SIGTERM)

    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, interrupt)
    try:
        controller = parent_process()
        assert controller is not None
        Thread(target=watch_controller, args=(controller.sentinel,), daemon=True).start()
        os.chdir(config_dir)
        run_arm(*args)
    except PortUnavailable as exc:
        print(f"Ollama transport failure | {exc}", file=sys.stderr, flush=True)
        raise SystemExit(PORT_UNAVAILABLE) from exc
    except JourneyInterrupted:
        raise SystemExit(130) from None


def stop_workers(workers) -> None:
    workers = [worker for worker in workers if worker.pid is not None]
    for worker in workers:
        if worker.is_alive():
            worker.terminate()
    deadline = time.monotonic() + 5
    for worker in workers:
        worker.join(timeout=max(0, deadline - time.monotonic()))
        if worker.is_alive():
            worker.kill()
            worker.join()
        worker.close()


def endpoint(port: int) -> str:
    return f"http://127.0.0.1:{port}"


def check_port(port: int) -> None:
    try:
        with httpx.Client(base_url=endpoint(port), timeout=3, trust_env=False) as client:
            if not client.get("/api/version").raise_for_status().json().get("version"):
                raise ValueError("Ollama did not report a version")
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        raise PortUnavailable(f"Ollama port {port} | {exc}") from exc


def run_jobs(pending: dict, ports: tuple[int, ...], check_ports, make_worker, complete) -> None:
    queues = {port: deque() for port in ports}
    for folder, job in pending.items():
        queues[job["port"]].append(folder)
    running = {}
    try:
        while pending:
            for port, (worker, folder) in list(running.items()):
                exitcode = worker.exitcode
                if exitcode is None:
                    continue
                if exitcode == PORT_UNAVAILABLE:
                    raise PortUnavailable(f"Ollama port {port} | interrupted {folder}")
                if exitcode:
                    raise RuntimeError(f"Journey exited with status {exitcode} | {folder}")
                complete(folder, pending[folder])
                del pending[folder]
                del running[port]
                worker.close()
            if not pending:
                break
            # Check idle ports as well as ports with ongoing journeys before dispatching more work.
            check_ports()
            for port, queue in queues.items():
                if port not in running and queue:
                    folder = queue.popleft()
                    worker = make_worker(folder, pending[folder])
                    running[port] = worker, folder
                    worker.start()
            if running:
                wait([worker.sentinel for worker, _ in running.values()], timeout=HEALTH_INTERVAL)
    finally:
        stop_workers(worker for worker, _ in running.values())


def read_journey(
    folder: Path, name: str, thinking: bool, job: dict, stages: int,
    *, expected_endpoint: str | None = None,
) -> list[dict]:
    rows = []
    for stage in range(1, stages + 1):
        stage_id = f"stage_{stage:02d}"
        path = folder / stage_id / "result.json"
        row = json.loads(path.read_text(encoding="utf-8"))
        if expected_endpoint is None:
            expected_endpoint = row["endpoint"]
        expected = {
            "model": name, "thinking": thinking, "dataset": job["dataset"], "arm": job["arm"],
            "trial": job["trial"], "endpoint": expected_endpoint, "stage": stage_id,
        }
        if any(row.get(key) != value for key, value in expected.items()):
            raise ValueError(f"Journey result does not match the campaign | {path}")
        if row["usage"]["request_settings_verified"] is False:
            raise ValueError(f"Observed provider settings differ from the campaign | {path}")
        rows.append(row)
    return rows


def load_manifest(out: Path, plan: dict, provenance: dict) -> dict:
    path = out / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    ports = tuple(plan["ports"])
    trials = plan["trials"]
    if trials is None:
        trials = manifest.get("trials", len(ports)) if manifest is not None else len(ports)
    plan = dict(plan, trials=trials, assignments=assignments(ports, trials, tuple(plan["arms"])))
    if manifest is not None:
        port_settings = {"ports", "gpu", "assignments"}
        changed = [
            key for key, value in plan.items() if key not in port_settings and manifest.get(key) != value
        ]
        if changed:
            raise ValueError(
                f"Cannot resume {out}; campaign settings differ for {', '.join(changed)}. "
                "Use the original settings or choose a new --out directory."
            )
        return manifest | plan
    if any(item.name not in {".campaign.lock", "manifest.tmp"} for item in out.iterdir()):
        raise ValueError(f"{out} is nonempty and has no campaign manifest")
    manifest = dict(provenance | plan, context_limit=None, model_identity={}, errors={})
    write_json(path, manifest)
    return manifest


def archive_interrupted(out: Path, folder: Path) -> None:
    if folder.exists():
        archive = out / "interrupted" / folder.relative_to(out).parent
        archive.mkdir(parents=True, exist_ok=True)
        destination = Path(mkdtemp(prefix=f"{folder.name}-", dir=archive)) / "journey"
        folder.rename(destination)


def mode_directory(thinking: bool) -> str:
    return "thinking" if thinking else "no-thinking"


def run_configuration(
    ctx, probes, out, config_dir, name, thinking, pending, manifest,
    binary, ripgrep, limits, save_manifest, complete,
) -> None:
    ports = tuple(manifest["ports"])
    both_modes = len(manifest["thinking_modes"]) > 1
    identities_by_mode = manifest["model_identity"]
    recorded = identities_by_mode.setdefault(mode_directory(thinking), {}) if both_modes else identities_by_mode
    other_mode = identities_by_mode.get(mode_directory(not thinking), {}).get(name, {}) if both_modes else {}
    other_identity = next(iter(other_mode.values()), None)
    stages = manifest["stages"]
    config_dir.mkdir(parents=True, exist_ok=True)
    get_identity = partial(model_identity, name, thinking=thinking)

    def check_ports():
        list(probes.map(check_port, ports))

    def make_worker(folder, job):
        archive_interrupted(out, folder)
        repo = job["dataset"]
        return ctx.Process(
            target=run_worker,
            args=(
                config_dir, folder, repo, DATASETS[repo], job["arm"], identities[str(job["port"])],
                binary, ripgrep, stages, limits, job["trial"], manifest["inputs"][repo],
            ),
        )

    label = f"{name} | {mode_directory(thinking)}"
    print(f"{label} | {len(pending)} journeys remaining", flush=True)
    while pending:
        try:
            reported = probes.map(get_identity, map(endpoint, ports))
            identities = dict(zip(map(str, ports), reported, strict=True))
            first = identities[str(ports[0])]
            model_keys = ("digest", "ollama_version", "model_context")
            keys = (*model_keys, "native_think", "reasoning_effort")
            if any(value[key] != first[key] for value in identities.values() for key in keys):
                raise ValueError(f"Model settings differ across Ollama ports | {label}")
            saved = recorded.get(name, {})
            saved_identity = next(iter(saved.values()), None)
            if saved_identity and (
                any(first[key] != saved_identity[key] for key in keys)
                or any(port in saved and saved[port] != value for port, value in identities.items())
            ):
                raise ValueError(f"Model settings differ from the saved campaign | {label}")
            if other_identity and any(first[key] != other_identity[key] for key in model_keys):
                raise ValueError(f"Model digest, Ollama version or context differs between thinking settings | {name}")
            recorded[name] = saved | identities
            if len(manifest["models"]) == 1:
                manifest["context_limit"] = first["model_context"]
            save_manifest()
            (config_dir / "gatekeeper.toml").write_text(
                f"[llm]\nnum_ctx = {first['model_context']}\nnum_predict = {OUTPUT}\n"
                f"temperature = {TEMPERATURE}\n",
                encoding="utf-8",
            )
            run_jobs(pending, ports, check_ports, make_worker, complete)
        except PortUnavailable as exc:
            print(f"{label} | {exc} | waiting for all Ollama ports", file=sys.stderr, flush=True)
            time.sleep(RETRY_INTERVAL)
    print(f"{label} | complete", flush=True)


def run_campaign(
    out: Path, plan: dict, binary: Path, ripgrep: Path, limits: Limits, *, provenance: dict | None = None,
) -> None:
    manifest = load_manifest(out, plan, provenance or {})
    models = tuple(manifest["models"])
    thinking_modes = tuple(manifest["thinking_modes"])
    stages = manifest["stages"]
    jobs = manifest["assignments"]
    rows = []
    configurations = []
    ctx = get_context("spawn")

    def save_manifest():
        write_json(out / "manifest.json", manifest)

    def publish():
        rows.sort(key=lambda row: (
            models.index(row["model"]), row["dataset"], thinking_modes.index(row["thinking"]),
            ARMS.index(row["arm"]), row["trial"], row["stage"],
        ))
        write_json(out / "results.json", rows)
        summarize(out, rows, models=models, stages=stages, thinking_modes=thinking_modes)

    def complete(name, thinking, folder, job):
        url = endpoint(job["port"])
        result = read_journey(folder, name, thinking, job, stages, expected_endpoint=url)
        write_json(folder / COMPLETE, {"stages": stages, "endpoint": url})
        rows.extend(result)
        publish()

    for name in models:
        model_dir = quote(name, safe="")
        for thinking in thinking_modes:
            root = out / mode_directory(thinking) if len(thinking_modes) > 1 else out
            pending = {}
            for job in jobs:
                folder = root / f"trial-{job['trial']:03d}" / model_dir / job["dataset"] / job["arm"]
                marker = folder / COMPLETE
                if marker.is_file():
                    checkpoint = json.loads(marker.read_text(encoding="utf-8"))
                    rows.extend(read_journey(
                        folder, name, thinking, job, stages, expected_endpoint=checkpoint.get("endpoint"),
                    ))
                else:
                    pending[folder] = job
            if pending:
                if len(pending) < len(jobs):
                    loads = dict.fromkeys(manifest["ports"], 0)
                    for folder, job in pending.items():
                        port = job["port"]
                        if loads[port] > min(loads.values()):
                            port = min(loads, key=loads.__getitem__)
                            pending[folder] = job | {"port": port}
                        loads[port] += 1
                config_dir = root / "model-configs" / model_dir if len(models) > 1 else root
                configurations.append((name, thinking, config_dir, pending))

    manifest["errors"].clear()
    save_manifest()
    publish()
    print(f"Campaign output: {out}", flush=True)
    try:
        with ThreadPoolExecutor(max_workers=len(manifest["ports"])) as probes:
            for name, thinking, config_dir, pending in configurations:
                run_configuration(
                    ctx, probes, out, config_dir, name, thinking, pending, manifest,
                    binary, ripgrep, limits, save_manifest, partial(complete, name, thinking),
                )
    except (OSError, ValueError, KeyError, RuntimeError, httpx.HTTPError) as exc:
        manifest["errors"]["campaign"] = f"{type(exc).__name__}: {exc}"
        save_manifest()
        raise
    print(f"Results saved to {out / 'comparison.md'}", flush=True)


def main(*, default_models=DEFAULT_MODELS, default_stages=4, max_stages=10) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, required=True,
        help="campaign output directory (an existing path gets a suffix unless --resume is set)",
    )
    parser.add_argument("--resume", action="store_true", help="create or resume the campaign at --out")
    parser.add_argument("--model", action="append", help=f"Ollama tag (default: {', '.join(default_models)})")
    parser.add_argument("--arm", action="append", choices=ARMS, help="workflow to run (default: all)")
    parser.add_argument("--stages", type=int, choices=range(1, max_stages + 1), default=default_stages)
    parser.add_argument("--opencode-bin", default="opencode")
    parser.add_argument("--rg-bin", type=Path)
    parser.add_argument(
        "--ports", nargs="+", type=int, default=DEFAULT_PORTS, metavar="PORT",
        help="active Ollama ports (can change when resuming)",
    )
    parser.add_argument("--trials", type=int, help="repeated journeys (default: number of ports for a new campaign)")
    parser.add_argument("--gpu", action="append", default=[], metavar="PORT=DESCRIPTION")
    parser.add_argument("--test-timeout", type=float, default=30, help="per public or hidden check")
    thinking = parser.add_mutually_exclusive_group()
    thinking.add_argument("--thinking", action=argparse.BooleanOptionalAction, default=False)
    thinking.add_argument("--both-thinking", action="store_true", help="run with thinking on and off")
    args = parser.parse_args()
    ports = tuple(args.ports)
    if any(not 1 <= port <= 65535 for port in ports) or len(set(ports)) != len(ports):
        parser.error("--ports requires distinct port numbers from 1 to 65535")
    if args.trials is not None and args.trials < 1:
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
        out = campaign_directory(args.out, resume=args.resume)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    models = list(dict.fromkeys(args.model or default_models))
    arms = tuple(dict.fromkeys(args.arm or ARMS))
    thinking_modes = [True, False] if args.both_thinking else [args.thinking]
    plan = {
        "schema_version": 2, "models": models, "datasets": list(DATASETS), "arms": list(arms),
        "stages": args.stages, "trials": args.trials, "limits": asdict(limits), "ports": list(ports),
        "gpu": {str(port): label for port, label in gpu.items()},
        "output_limit": OUTPUT,
        "temperature": TEMPERATURE, "thinking": None if args.both_thinking else args.thinking,
        "thinking_modes": thinking_modes, "inputs": inputs, "opencode_version": OPENCODE_VERSION,
    }
    provenance = {
        "git_revision": revision,
        "python": platform.python_version(), "platform": platform.platform(),
        "opencode_binary": str(binary), "rg_binary": str(ripgrep),
    }
    try:
        with (out / ".campaign.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError(f"A benchmark process is already using {out}") from exc
            run_campaign(out, plan, binary, ripgrep, limits, provenance=provenance)
    except KeyboardInterrupt:
        print(f"Interrupted | checkpoints saved in {out}", file=sys.stderr, flush=True)
        return 130
    except (OSError, ValueError, KeyError, RuntimeError, httpx.HTTPError) as exc:
        parser.exit(1, f"Campaign stopped | {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
