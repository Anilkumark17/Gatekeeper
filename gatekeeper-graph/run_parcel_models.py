# Replace the previous script from `def main():` through the end of the file
# with this block. Keep the imports, constants, and model adapters above it.
#
# Run the first 6 bugs in all four modes using two SSH-forwarded Ollama nodes:
#   gatekeeper-graph/.venv/bin/python run_parcel_models.py qwen  --bugs 4 --gpus node-a=11435 node-b=11436
#
# Each NAME=PORT entry is one worker on an existing SSH forward. With two
# workers, node A runs modes A/C and node B runs B/D. Stages remain sequential
# within each mode. Both endpoints must serve the same model digest and version.
# The script checks the SSH listeners every turn and never starts Ollama.
#
# Run the first 4 bugs with GPT-6.1 Sol at low reasoning effort:
#   export OPENAI_API_KEY="your-key"
#   gatekeeper-graph/.venv/bin/python run_parcel_models.py codex --bugs 4
#
# Omit --bugs to run all 10. --smoke is equivalent to --bugs 1.
# Omit --gpus for a single SSH worker on --ssh-port (default 11435).
# Each run writes progress.json, report.md, CSV metrics, and raw traces to a
# new directory under gatekeeper-graph/out/.

import argparse
import hashlib
import json
import multiprocessing as mp
import os
import platform
import sys
import tempfile
import time
from functools import partial
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gatekeeper-graph" / "src"))
sys.path.insert(0, str(ROOT / "benchmarks"))

import run_context_comparison as benchmark
import run_opencode_baseline as runner
from gatekeeper_graph.memory.opencode import OpenCodeConfig
from gatekeeper_graph.memory.settings import Budget

REPO = "parcel-dispatch"
ARMS = "ABCD"
QWEN = "qwen2.5-coder:14b"
CODEX = "openai/gpt-6.1-sol"
ASSETS = ROOT / "benchmarks" / "evaluator_assets"
SEEDS = ROOT / "benchmarks" / "seed_repos"

def parse_gpu(value):
    name, sep, port = value.partition("=")
    if not sep or not name or not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise argparse.ArgumentTypeError("Use NAME=PORT, for example node-a=11435")
    return name, int(port)


def ollama_json(endpoint, path, data=None):
    request = Request(
        endpoint.removesuffix("/v1") + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=100) as response:
        return json.load(response)


def check_qwen(endpoint, model_name=QWEN):
    benchmark.verify_ssh_listener(endpoint)
    detail = ollama_json(endpoint, "/api/show", {"model": model_name})
    if "tools" not in detail.get("capabilities", []):
        raise RuntimeError(f"{endpoint} does not advertise tool calling for {model_name}")

    models = ollama_json(endpoint, "/api/tags")["models"]
    model = next((entry for entry in models if entry["name"] == model_name), None)
    if not model or not model.get("digest"):
        raise RuntimeError(f"{endpoint} does not report a digest for {model_name}")
    return {
        "model": f"ollama/{model_name}",
        "digest": model["digest"],
        "ollama_version": ollama_json(endpoint, "/api/version")["version"],
        "ssh_listener_verified": True,
    }


def fingerprint():
    private = ASSETS / REPO
    inputs = [
        *sorted((private / "prompts").glob("*.md")),
        *sorted((private / "hidden_tests").glob("test_*.py")),
        private / "requirements.json",
        private / "measurement_labels.json",
        *sorted((SEEDS / REPO / "tests").rglob("*.py")),
    ]
    runner_files = [
        "benchmarks/run_opencode_baseline.py",
        "benchmarks/evaluator/run_evaluator.py",
        "benchmarks/evaluator/measurement.py",
        "benchmarks/resource_sampling.py",
    ]

    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    return {
        "assets": {str(path.relative_to(ROOT)): digest(path) for path in inputs},
        "seed_sources": runner.source_hashes(SEEDS / REPO),
        "runner_revision": {name: digest(ROOT / name) for name in runner_files},
        "launcher_revision": digest(Path(__file__)),
        "runner_platform": platform.platform(),
        "sample_interval": 1.0,
        "test_timeout": 120.0,
    }


def run_worker(output, scratch, slot, arms, bugs, model, identity, reference_paths):
    if model == "codex":
        runner.OpenCode = CodexOpenCode
        config_type = CodexConfig
        before_turn = None
    else:
        config_type = OpenCodeConfig
        before_turn = partial(benchmark.verify_ssh_listener, slot["endpoint"])

    ollama_model = slot.get("model", QWEN)
    config = config_type(
        base_url=slot["endpoint"],
        model=CODEX if model == "codex" else f"ollama/{ollama_model}",
        context_limit=8192,
        output_limit=2048,
        timeout=600,
        turn_tokens=100000,
        retries=1,
        normalize_text_tools=model == "qwen" and ollama_model == QWEN,
    )
    budget = Budget(files=12, nodes=16, tokens=420)
    incomplete = False

    for arm in arms:
        folder = output / f"{REPO}-{arm}"
        folder.mkdir()
        trace = folder / "stages.jsonl"

        def initialize(metadata):
            topology = metadata["run_metadata"]
            match_inputs = {
                **identity,
                "opencode": topology["opencode_version"],
                "adapter": topology["revision"],
                "model": topology["model"],
                "budget": topology["budget"],
            }
            benchmark.write_json(
                folder / "manifest.json",
                {
                    **metadata,
                    "arm": arm,
                    "node": slot["name"],
                    "match_inputs": match_inputs,
                    "reference_source_paths": reference_paths,
                },
            )
            trace.touch(exist_ok=False)

        def checkpoint(step):
            with trace.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(step) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            benchmark.write_json(
                folder / "progress.json",
                {
                    "node": slot["name"],
                    "attempted": step["stage_num"],
                    "planned": bugs,
                    "last_stage": step["stage_id"],
                    "last_stop": step["opencode"]["stop_reason"],
                },
            )

        result = runner.run_benchmark_for_mode(
            REPO,
            benchmark.MODES[arm],
            list(range(1, bugs + 1)),
            ASSETS,
            SEEDS,
            scratch,
            config=config,
            budget=budget,
            record_metrics=True,
            sample_interval=1.0,
            test_timeout=120.0,
            on_start=initialize,
            on_stage=checkpoint,
            before_turn=before_turn,
        )
        stages = result["stages"]
        incomplete |= len(stages) != bugs or any(
            stage["opencode"]["stop_reason"] in {"error", "unknown"} for stage in stages
        )

    raise SystemExit(2 if incomplete else 0)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("model", choices=("qwen", "codex"))
    parser.add_argument("--model", dest="ollama_model", help=f"Ollama model tag (default: {QWEN})")
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--bugs", type=int, help="Run the first N bugs in order")
    size.add_argument("--smoke", action="store_true", help="Run one bug per mode")
    workers = parser.add_mutually_exclusive_group()
    workers.add_argument("--gpus", nargs="+", type=parse_gpu, metavar="NAME=PORT")
    workers.add_argument("--ssh-port", type=int, default=11435)
    args = parser.parse_args()

    os.chdir(ROOT)
    manifest = json.loads((ROOT / "benchmarks" / "manifest.json").read_text())
    registered = manifest["repositories"][REPO]["stages"]
    bugs = 1 if args.smoke else args.bugs if args.bugs is not None else len(registered)
    if not 1 <= bugs <= len(registered):
        parser.error(f"--bugs must be between 1 and {len(registered)}")

    endpoints = {}
    ollama_model = args.ollama_model or QWEN
    if args.model == "qwen":
        gpu_list = args.gpus or [("ollama", args.ssh_port)]
        names, ports = zip(*gpu_list)
        if len(gpu_list) > len(ARMS) or len(set(names)) != len(names) or len(set(ports)) != len(ports):
            parser.error("Supply up to four distinct GPU names and SSH ports")
        slots = []
        for name, port in gpu_list:
            endpoint = f"http://127.0.0.1:{port}/v1"
            endpoints[endpoint] = check_qwen(endpoint, ollama_model)
            slots.append({"name": name, "endpoint": endpoint, "model": ollama_model})
        first = next(iter(endpoints.values()))
        if any(identity != first for identity in endpoints.values()):
            parser.error("The SSH endpoints must serve the same Qwen digest and Ollama version")
    else:
        if args.ollama_model:
            parser.error("--model selects the Ollama tag in qwen mode")
        if args.gpus or args.ssh_port != 11435:
            parser.error("The GPU and SSH flags apply to qwen")
        if not os.environ.get("OPENAI_API_KEY"):
            parser.error("Set OPENAI_API_KEY before running codex")
        slots = [{"name": "openai-api", "endpoint": OPENAI_BASE}]

    output = ROOT / "gatekeeper-graph" / "out" / f"parcel-{args.model}-{uuid4().hex[:8]}"
    output.mkdir(parents=True, exist_ok=False)
    scratch = Path(tempfile.mkdtemp(prefix="parcel-model-benchmark-")).resolve()
    identity = fingerprint()
    reference_paths = sorted({
        path for stage in registered.values() for path in stage["touched_source_files"]
    })
    lanes = [(slot, ARMS[i::len(slots)]) for i, slot in enumerate(slots)]
    benchmark.write_json(output / "experiment.json", {
        "arms": list(ARMS),
        "repositories": {REPO: bugs},
        "model": CODEX if args.model == "codex" else f"ollama/{ollama_model}",
        "workers": [{"node": slot["name"], "endpoint": slot["endpoint"], "arms": arms}
                    for slot, arms in lanes],
        "scratch": str(scratch),
    })
    if endpoints:
        benchmark.write_json(output / "endpoint-identities.json", endpoints)

    ctx = mp.get_context("spawn")
    processes = [
        ctx.Process(
            target=run_worker,
            name=slot["name"],
            args=(output, scratch / f"worker-{i}", slot, arms, bugs,
                  args.model, identity, reference_paths),
        )
        for i, (slot, arms) in enumerate(lanes)
    ]
 # In run_parcel_models.py, replace everything from `started = time.monotonic()`
# through the end of the file with this block. Keep its indentation.
#
# Run as before. The script prints the path to progress.md and refreshes it
# every five seconds. It shows each mode's node, completed turns, test counts,
# coding tokens, and latest stop reason. The final update records worker exits.

    from datetime import datetime
    from zoneinfo import ZoneInfo

    started = time.monotonic()
    timezone = ZoneInfo("Asia/Kolkata")
    started_at = datetime.now(timezone)
    model_name = f"{CODEX} (low reasoning)" if args.model == "codex" else f"ollama/{ollama_model}"

    nodes = {arm: slot["name"] for slot, arms in lanes for arm in arms}
    offsets = dict.fromkeys(ARMS, 0)
    counts = {
        arm: {
            "attempted": 0,
            "scored": 0,
            "current_passed": 0,
            "current_total": 0,
            "public_passed": 0,
            "public_total": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "last_stage": "—",
            "last_stop": "—",
        }
        for arm in ARMS
    }

    def publish_progress(exit_codes=None):
        for arm in ARMS:
            trace = output / f"{REPO}-{arm}" / "stages.jsonl"
            if not trace.is_file():
                continue

            count = counts[arm]
            with trace.open("rb") as stream:
                stream.seek(offsets[arm])
                while line := stream.readline():
                    if not line.endswith(b"\n"):
                        break
                    step = json.loads(line)
                    offsets[arm] = stream.tell()

                    opencode = step["opencode"]
                    stop = opencode["stop_reason"]
                    count["attempted"] += 1
                    count["scored"] += bool(step["session_verified"]) and stop not in {
                        "error", "unknown", "timeout",
                    }
                    count["last_stage"] = step["stage_id"]
                    count["last_stop"] = stop

                    for key in ("input_tokens", "output_tokens", "cache_read_tokens"):
                        count[key] += opencode["totals"].get(key, 0)

                    for suite in step["evaluation"]["suites"]:
                        if suite["stage"] == step["stage_id"]:
                            scope = "current"
                        elif suite["stage"] == "baseline":
                            scope = "public"
                        else:
                            continue
                        cases = suite["cases"]
                        count[f"{scope}_total"] += len(cases)
                        count[f"{scope}_passed"] += sum(
                            case["status"] == "PASS" for case in cases
                        )

        attempted = sum(count["attempted"] for count in counts.values())
        scored = sum(count["scored"] for count in counts.values())
        planned = bugs * len(ARMS)
        elapsed = round(time.monotonic() - started, 2)
        status = "Running"
        if exit_codes is not None:
            status = (
                "Finished" if attempted == planned and all(code == 0 for code in exit_codes.values())
                else "Stopped with incomplete turns or worker errors"
            )

        progress = {
            "attempted": attempted,
            "scored": scored,
            "planned": planned,
            "elapsed_seconds": elapsed,
        }
        if exit_codes is not None:
            progress["campaign_wall_seconds"] = elapsed
            progress["worker_exit_codes"] = exit_codes
        benchmark.write_json(output / "progress.json", progress)

        # In publish_progress(), replace the existing `updated = ...` line and
# `lines = [...]` block with the following.

        updated_at = datetime.now(timezone)
        lines = [
            "# Parcel Dispatch benchmark progress",
            "",
            f"**Model** `{model_name}`",
            f"**Started** {started_at:%d %b %Y, %H:%M:%S %Z}",
            f"**Last updated** {updated_at:%d %b %Y, %H:%M:%S %Z}",
            "",
            f"**{status}** · **{attempted}/{planned}** turns attempted · "
            f"**{scored}** scored · **{elapsed / 60:.1f} min** elapsed",
            "",
            "| Mode | Node | Turns | Latest stage | Latest stop | Current tests | Public tests | Input | Output | Cache reads |",
            "| --- | --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for arm, count in counts.items():
            current = (
                f"{count['current_passed']}/{count['current_total']}"
                if count["current_total"] else "—"
            )
            public = (
                f"{count['public_passed']}/{count['public_total']}"
                if count["public_total"] else "—"
            )
            lines.append(
                f"| {arm} | {nodes[arm]} | {count['attempted']}/{bugs} | "
                f"{count['last_stage']} | {count['last_stop']} | {current} | {public} | "
                f"{count['input_tokens']:,} | {count['output_tokens']:,} | "
                f"{count['cache_read_tokens']:,} |"
            )

        lines.extend([
            "",
            "Test counts are passed / reported cases across attempted turns. "
            "Public regression cases count each time they run.",
        ])
        if exit_codes is not None:
            lines.extend(["", "## Worker exits", ""])
            lines.extend(f"- `{node}` returned `{code}`." for node, code in exit_codes.items())
            lines.extend(["", "[Full report](report.md) · [Per-turn metrics](steps.csv)"])

        temporary = output / "progress.md.tmp"
        temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
        temporary.replace(output / "progress.md")

    print(output / "progress.md", flush=True)
    publish_progress()

    for process in processes:
        process.start()
    while any(process.is_alive() for process in processes):
        publish_progress()
        time.sleep(5)
    for process in processes:
        process.join()

    benchmark.report(output, ARMS, {REPO: bugs})
    exit_codes = {process.name: process.exitcode for process in processes}
    publish_progress(exit_codes)
    return 0 if all(code == 0 for code in exit_codes.values()) else 2


if __name__ == "__main__":
    raise SystemExit(main())
