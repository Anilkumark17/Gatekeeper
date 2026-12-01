"""Schedule variable-length RealisticEditBench journeys on the Ollama ports."""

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
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from functools import partial
from multiprocessing import get_context, parent_process
from multiprocessing.connection import wait
from multiprocessing.reduction import DupFd
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import quote

import httpx

from benchmarks.evaluator.isolation import SANDBOX, sandbox_command
from benchmarks.run_synthetic_parallel import (
    COMPLETE,
    DEFAULT_MODELS,
    DEFAULT_PORTS,
    HEALTH_INTERVAL,
    PORT_UNAVAILABLE,
    RETRY_INTERVAL,
    JourneyInterrupted,
    archive_interrupted,
    campaign_directory,
    check_port,
    endpoint,
    mode_directory,
    model_identity,
    read_journey,
    stop_workers,
)
from benchmarks.run_synthetic_pipeline import (
    ARMS,
    OUTPUT,
    REPO_ROOT,
    TEMPERATURE,
    TIMEOUT,
    PortUnavailable,
    find_ripgrep,
    write_json,
)

# isort: split
from gatekeeper_graph.failure.workflow import Limits
from gatekeeper_graph.memory.opencode import OPENCODE_VERSION


def comparison_parser(description: str, lengths: tuple[int, ...]) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--out", type=Path, required=True, help="campaign output directory")
    parser.add_argument(
        "--resume", action="store_true", help="resume or create the campaign at --out"
    )
    parser.add_argument(
        "--model", action="append", help=f"Ollama tag (default: {DEFAULT_MODELS[0]})"
    )
    parser.add_argument(
        "--arm", action="append", choices=ARMS, help="workflow to run (default: all)"
    )
    parser.add_argument("--stages", type=int, choices=lengths, help="chain length (default: all)")
    parser.add_argument("--opencode-bin", default="opencode")
    parser.add_argument("--rg-bin", type=Path)
    parser.add_argument("--ports", nargs="+", type=int, default=DEFAULT_PORTS, metavar="PORT")
    parser.add_argument("--trials", type=int, help="repeated journeys (default: 1)")
    parser.add_argument("--gpu", action="append", default=[], metavar="PORT=DESCRIPTION")
    parser.add_argument(
        "--test-timeout", type=float, default=90, help="timeout per test suite (default: 90s)"
    )
    thinking = parser.add_mutually_exclusive_group()
    thinking.add_argument("--thinking", action=argparse.BooleanOptionalAction, default=False)
    thinking.add_argument(
        "--both-thinking", action="store_true", help="run with thinking on and off"
    )
    return parser


def campaign_plan(parser, args, inputs: dict) -> dict:
    ports = tuple(args.ports)
    if any(not 1 <= port <= 65535 for port in ports) or len(set(ports)) != len(ports):
        parser.error("--ports requires distinct port numbers from 1 to 65535")
    if args.trials is not None and args.trials < 1:
        parser.error("--trials must be positive")
    gpu = dict.fromkeys(map(str, ports))
    for label in args.gpu:
        port, separator, description = label.partition("=")
        if not separator or not description.strip() or port not in gpu or gpu[port] is not None:
            parser.error("--gpu requires one PORT=DESCRIPTION per configured port")
        gpu[port] = description.strip()
    try:
        limits = Limits(total_seconds=TIMEOUT, test_seconds=args.test_timeout, model_tokens=0)
    except ValueError as exc:
        parser.error(str(exc))
    return {
        "benchmark": "realisticeditbench",
        "schema_version": 1,
        "inputs": inputs,
        "models": list(dict.fromkeys(args.model or DEFAULT_MODELS)),
        "arms": list(dict.fromkeys(args.arm or ARMS)),
        "trials": args.trials,
        "thinking_modes": [True, False] if args.both_thinking else [args.thinking],
        "ports": list(ports),
        "gpu": gpu,
        "limits": asdict(limits),
        "output_limit": OUTPUT,
        "temperature": TEMPERATURE,
        "opencode_version": OPENCODE_VERSION,
    }


class _WorkerLock:
    """Share the controller's locked file description with spawned workers."""

    def __init__(self, fd: int):
        self.fd = fd

    def __reduce__(self):
        return self._restore, (DupFd(self.fd),)

    @staticmethod
    def _restore(duplicate):
        fd = duplicate.detach()
        os.set_inheritable(fd, False)
        return _WorkerLock(fd)


def run_worker(config: Path, journey, args: tuple, lock: _WorkerLock | None = None) -> None:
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
        os.chdir(config)
        journey(*args)
    except PortUnavailable as exc:
        print(f"Ollama transport failure | {exc}", file=sys.stderr, flush=True)
        raise SystemExit(PORT_UNAVAILABLE) from exc
    except JourneyInterrupted:
        raise SystemExit(130) from None
    finally:
        if lock is not None:
            os.close(lock.fd)


def load_manifest(out: Path, plan: dict, provenance: dict) -> dict:
    path = out / "manifest.json"
    if path.is_file():
        manifest = json.loads(path.read_text(encoding="utf-8"))
    else:
        if any(item.name not in {".campaign.lock", "manifest.tmp"} for item in out.iterdir()):
            raise ValueError(f"{out} is nonempty and has no campaign manifest")
        manifest = {**provenance, "model_identity": {}, "errors": {}}
    plan = {**plan, "trials": plan["trials"] or manifest.get("trials", 1)}
    if path.is_file():
        changed = [
            key for key in plan if key not in {"ports", "gpu"} and manifest.get(key) != plan[key]
        ]
        if changed:
            raise ValueError(
                f"Campaign settings differ for {', '.join(changed)}. Choose a new --out directory."
            )
    return manifest | plan


def run_repository_jobs(pending, ports, check_ports, make_worker, complete):
    running = {}
    try:
        while pending:
            for port, (process, folder, job) in list(running.items()):
                status = process.exitcode
                if status is None:
                    continue
                if status == PORT_UNAVAILABLE:
                    raise PortUnavailable(f"Ollama port {port} | interrupted {folder}")
                if status:
                    raise RuntimeError(f"Journey exited with status {status} | {folder}")
                complete(folder, job)
                del pending[folder]
                del running[port]
                process.close()
            if not pending:
                break
            check_ports()
            active = {folder for _, folder, _ in running.values()}
            queued = iter((folder, job) for folder, job in pending.items() if folder not in active)
            for port in ports:
                if port in running:
                    continue
                item = next(queued, None)
                if item is None:
                    break
                folder, job = item
                job = {**job, "port": port}
                process = make_worker(folder, job)
                running[port] = process, folder, job
                process.start()
            wait(
                [process.sentinel for process, _, _ in running.values()],
                timeout=HEALTH_INTERVAL,
            )
    finally:
        stop_workers(process for process, _, _ in running.values())


def run_configuration(
    ctx, probes, out, config, name, thinking, pending, manifest, journey, complete, lock
):
    ports = tuple(manifest["ports"])
    config.mkdir(parents=True, exist_ok=True)
    recorded = manifest["model_identity"].setdefault(name, {})
    mode = mode_directory(thinking)
    label = f"{name} | {mode}"

    def check_ports():
        list(probes.map(check_port, ports))

    def make_worker(folder, job):
        archive_interrupted(out, folder)
        manifest["assignments"].append({"model": name, "thinking": thinking, **job})
        write_json(out / "manifest.json", manifest)
        dataset = job["dataset"]
        expected = manifest["inputs"][dataset]
        args = (
            folder,
            dataset,
            job["arm"],
            identities[str(job["port"])],
            expected["length"],
            job["trial"],
            expected,
        )
        return ctx.Process(target=run_worker, args=(config, journey, args, lock))

    print(f"{label} | {len(pending)} journeys remaining", flush=True)
    while pending:
        try:
            reported = probes.map(
                partial(model_identity, name, thinking=thinking), map(endpoint, ports)
            )
            identities = dict(zip(map(str, ports), reported, strict=True))
            first = identities[str(ports[0])]
            model_keys = ("digest", "ollama_version", "model_context")
            keys = (*model_keys, "native_think", "reasoning_effort")
            saved = recorded.get(mode, {})
            differences = []
            for source, endpoints in (("active", identities), ("saved", saved)):
                for port, value in endpoints.items():
                    for key in keys:
                        if value[key] != first[key]:
                            differences.append(
                                f"{source} port {port} {key}={value[key]!r}, "
                                f"port {ports[0]} {key}={first[key]!r}"
                            )
            if differences:
                raise ValueError(
                    f"Ollama settings differ across ports or from the saved campaign | {label}\n"
                    + "\n".join(differences)
                )
            if any(saved[port] != value for port, value in identities.items() if port in saved):
                raise ValueError(f"Ollama settings differ from the saved endpoint | {label}")
            other = recorded.get(mode_directory(not thinking), {})
            if any(value[key] != first[key] for value in other.values() for key in model_keys):
                raise ValueError(f"Ollama settings differ between thinking modes | {name}")
            recorded[mode] = saved | identities
            write_json(out / "manifest.json", manifest)
            (config / "gatekeeper.toml").write_text(
                f"[llm]\nnum_ctx = {first['model_context']}\nnum_predict = {OUTPUT}\n"
                f"temperature = {TEMPERATURE}\n",
                encoding="utf-8",
            )
            run_repository_jobs(pending, ports, check_ports, make_worker, complete)
        except PortUnavailable as exc:
            print(f"{label} | {exc} | waiting for all Ollama ports", file=sys.stderr, flush=True)
            time.sleep(RETRY_INTERVAL)


def run_campaign(out, manifest, journey, prepare, render, *, lock):
    models, modes = manifest["models"], manifest["thinking_modes"]
    inputs, arms = manifest["inputs"], manifest["arms"]
    stages = {dataset: case["length"] for dataset, case in inputs.items()}
    journeys = [
        (trial, dataset, arm)
        for trial in range(1, manifest["trials"] + 1)
        for dataset in inputs
        for arm in arms
    ]
    rows, configurations = [], []

    def publish():
        rows.sort(
            key=lambda row: (
                models.index(row["model"]),
                row["dataset"],
                modes.index(row["thinking"]),
                ARMS.index(row["arm"]),
                row["trial"],
                row["stage"],
            )
        )
        write_json(out / "results.json", rows)
        render(out, rows, stages=stages)

    def complete(name, thinking, folder, job):
        url = endpoint(job["port"])
        count = stages[job["dataset"]]
        result = read_journey(folder, name, thinking, job, count, expected_endpoint=url)
        write_json(folder / COMPLETE, {"stages": count, "endpoint": url})
        rows.extend(result)
        publish()

    manifest["assignments"] = []
    for name in models:
        for thinking in modes:
            model_dir = quote(name, safe="")
            root = out / mode_directory(thinking) if len(modes) > 1 else out
            pending = {}
            for trial, dataset, arm in journeys:
                job = {"trial": trial, "dataset": dataset, "arm": arm}
                folder = root / f"trial-{trial:03d}" / model_dir / dataset / arm
                marker = folder / COMPLETE
                if marker.is_file():
                    saved = json.loads(marker.read_text(encoding="utf-8"))
                    rows.extend(
                        read_journey(
                            folder,
                            name,
                            thinking,
                            job,
                            stages[dataset],
                            expected_endpoint=saved["endpoint"],
                        )
                    )
                    continue
                pending[folder] = job
            if pending:
                configurations.append((name, thinking, root / "model-configs" / model_dir, pending))

    manifest["errors"].clear()
    write_json(out / "manifest.json", manifest)
    publish()
    print(f"Campaign output: {out}", flush=True)
    try:
        if configurations:
            prepare()
        ctx = get_context("spawn")
        with ThreadPoolExecutor(max_workers=len(manifest["ports"])) as probes:
            for name, thinking, config, pending in configurations:
                run_configuration(
                    ctx,
                    probes,
                    out,
                    config,
                    name,
                    thinking,
                    pending,
                    manifest,
                    journey,
                    partial(complete, name, thinking),
                    lock,
                )
    except (
        OSError,
        ValueError,
        KeyError,
        RuntimeError,
        httpx.HTTPError,
        subprocess.SubprocessError,
    ) as exc:
        manifest["errors"]["campaign"] = f"{type(exc).__name__}: {exc}"
        write_json(out / "manifest.json", manifest)
        raise
    print(f"Results saved to {out / 'comparison.md'}", flush=True)


def run_cli_campaign(parser, args, plan, *, prepare, journey, render) -> int:
    executable = shutil.which(args.opencode_bin)
    if executable is None or sys.platform != "darwin" or not SANDBOX.is_file():
        parser.error("This comparison requires OpenCode and macOS sandbox-exec")
    binary = Path(executable).resolve()
    try:
        with TemporaryDirectory(prefix="realistic-sandbox-") as temporary:
            root = Path(temporary).resolve()
            subprocess.run(
                sandbox_command(
                    [sys.executable, "-I", "-B", "-c", "pass"], readable=(root,), writable=(root,)
                ),
                cwd=root,
                env={"PATH": os.defpath, "HOME": str(root), "TMPDIR": str(root)},
                check=True,
                timeout=5,
            )
        ripgrep = find_ripgrep(args.rg_bin)
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True, timeout=10
        )
        out = campaign_directory(args.out, resume=args.resume)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    limits = Limits(**plan["limits"])
    provenance = {
        "git_revision": revision.strip(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "opencode_binary": str(binary),
        "rg_binary": str(ripgrep),
    }
    try:
        with (out / ".campaign.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError(f"A benchmark controller or worker is still using {out}") from exc
            manifest = load_manifest(out, plan, provenance)
            run_campaign(
                out,
                manifest,
                partial(
                    journey, binary=binary, ripgrep=ripgrep, limits=limits, inputs=out / "inputs"
                ),
                partial(prepare, out, limits),
                render,
                lock=_WorkerLock(lock.fileno()),
            )
    except KeyboardInterrupt:
        print(f"Interrupted | checkpoints saved in {out}", file=sys.stderr, flush=True)
        return 130
    except (
        OSError,
        ValueError,
        KeyError,
        RuntimeError,
        httpx.HTTPError,
        subprocess.SubprocessError,
    ) as exc:
        parser.exit(1, f"Campaign stopped | {exc}\n")
    return 0
