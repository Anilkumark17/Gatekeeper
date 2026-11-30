"""Compare OpenCode and standalone Gatekeeper on two cumulative repair journeys."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from dataclasses import asdict
from multiprocessing import get_context
from pathlib import Path
from unittest.mock import patch

import httpx
from run_context_comparison import verify_ssh_listener, write_json
from run_opencode_baseline import REPO_ROOT, setup_workspace
from synthetic_reproductions import DATASETS, Dataset, checks, write_check

# isort: split
from gatekeeper_graph.failure import workflow, workspace
from gatekeeper_graph.failure.runner import all_passed, check
from gatekeeper_graph.memory.graph import Memory
from gatekeeper_graph.memory.opencode import OpenCode, OpenCodeConfig
from gatekeeper_graph.memory.settings import Budget

from benchmarks.evaluator.measurement import model_measurement
from benchmarks.evaluator.run_evaluator import run_evaluation

MODELS = ("bonsai-2:27b", "qwen3:14b")
ARMS = ("opencode", "full-gatekeeper")
ASSETS = REPO_ROOT / "benchmarks/evaluator_assets"
SEEDS = REPO_ROOT / "benchmarks/seed_repos"
PUBLIC_PATHS = ["src", "tests", "pyproject.toml"]
BUDGET = Budget(files=20, depth=3, nodes=60)
GATEKEEPER_CONTEXT = 8192
OPENCODE_CONTEXT = 32_768
OUTPUT = 2048
SANDBOX = Path("/usr/bin/sandbox-exec")


def model_identity(name: str, url: str) -> dict:
    verify_ssh_listener(url)
    with httpx.Client(base_url=url, timeout=15, trust_env=False) as client:
        tags = client.get("/api/tags").raise_for_status().json()["models"]
        tag = next((tag for tag in tags if tag["name"] == name), None)
        if not tag or not tag.get("digest"):
            raise ValueError(f"{name} is unavailable at {url}")
        version = client.get("/api/version").raise_for_status().json()["version"]
    return {"name": name, "endpoint": url, "digest": tag["digest"], "ollama_version": version}


def launcher(binary: Path, sandbox: Path, campaign: Path) -> Path:
    # OpenCode can read its own checkout and state. Evaluator inputs and scores stay outside.
    profile_path = sandbox.parent / "profile.sb"
    denied = " ".join(f"(subpath {json.dumps(str(p))})" for p in (REPO_ROOT, campaign))
    agent = json.dumps(str(sandbox))
    tools = json.dumps(str(sandbox.parent / "bin"))
    prefix = json.dumps(str(Path(sys.prefix).resolve()))
    git_dir = json.dumps(str(sandbox / "workspace/.git"))
    profile_path.write_text(
        "(version 1) (allow default) (deny network*)\n"
        '(allow network-bind network-inbound (local tcp "localhost:*"))\n'
        '(allow network-outbound (remote tcp "localhost:*"))\n'
        f"(deny file-read-data {denied})\n"
        f"(allow file-read-data (subpath {agent}) (subpath {prefix}) (subpath {tools}) "
        f"(literal {json.dumps(str(binary))}))\n"
        "(deny file-write*)\n"
        f'(allow file-write* (subpath {agent}) (literal "/dev/null"))\n'
        f"(deny file-write* (subpath {git_dir}))\n",
        encoding="utf-8",
    )
    path = sandbox.parent / "launch-opencode"
    path.write_text(
        "#!/bin/sh\nexec "
        + shlex.join([str(SANDBOX), "-f", str(profile_path), str(binary)])
        + ' "$@"\n',
        encoding="utf-8",
    )
    path.chmod(0o700)
    return path


def find_ripgrep(explicit: Path | None) -> Path:
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache").expanduser()
    candidates = (
        [str(explicit.expanduser())]
        if explicit
        else ["rg", str(cache / "opencode/bin/rg"), str(Path.home() / ".cache/opencode/bin/rg")]
    )
    for candidate in candidates:
        if executable := shutil.which(candidate):
            return Path(executable).resolve()
    raise FileNotFoundError("ripgrep is required by OpenCode. Install rg or set --rg-bin.")


def native_stage(
    root: Path,
    stage: Path,
    prompt: str,
    selectors: list[str],
    adapter: OpenCode,
    limits: workflow.Limits,
) -> dict:
    target = selectors[-1]
    clock = workflow.Clock(limits)
    patched = stage / "verification-workspace"
    initial = workspace.snapshot(root, PUBLIC_PATHS, clock.remaining, patched)
    before = check(patched, clock.remaining, limits.test_seconds, selectors_=selectors)
    write_json(stage / "public-before.json", before)
    if all_passed(before):
        return {"status": "already_passes", "public_passed": True, "reported_tokens": 0}
    if before["status"] != "failed" or "failed" not in before["tests"].get(target, {}).values():
        return {"status": "public_check_failed_to_reproduce", "public_passed": False}

    candidate = adapter.root
    shutil.rmtree(candidate)
    shutil.copytree(root, candidate)
    request = (
        f"{prompt}\n\nRead the relevant production source and apply the smallest safe edit. "
        f"Preserve public tests and working behavior. Check your edit with `python -m pytest -q "
        f"{target}`. "
        "The benchmark runs the regression suite after your turn.\n\n"
        f"Observed public check\n{before['output'][-2500:]}"
    )
    temporary = str(candidate.parent / "tmp")
    path = os.pathsep.join(
        [
            str(stage.parent / "bin"),
            str(Path(sys.executable).parent),
            "/opt/homebrew/bin",
            os.defpath,
        ]
    )
    with patch.dict(os.environ, {"HOME": temporary, "TMPDIR": temporary, "PATH": path}, clear=True):
        turn = adapter.turn(request, verbose=False)
    write_json(stage / "opencode.json", turn)
    usage = model_measurement(turn, {})["usage_by_request_kind"]
    totals = [kind["total_tokens"] for kind in usage.values()]
    stop = turn["stop_reason"]
    result = {
        "status": stop
        if stop in {"timeout", "error", "unknown", "turn_token_budget"}
        else "no_patch",
        "public_passed": False,
        "stop": stop,
        "reported_tokens": sum(totals) if totals and all(t is not None for t in totals) else None,
    }
    verification = workflow.Clock(limits)
    try:
        after = workspace.snapshot(candidate, PUBLIC_PATHS, verification.remaining)
        if initial.keys() != after.keys():
            raise ValueError("the patch must edit existing production files")
        paths = [name for name in initial if initial[name] != after[name]]
        if not all(
            name.startswith("src/")
            and workspace.source_path(name, initial, set())
            and initial[name][1] == after[name][1]
            for name in paths
        ):
            raise ValueError("the patch edited a protected file or changed file permissions")
        if not paths:
            return result
        diff = workspace.make_diff(
            root, {name: (candidate / name).read_bytes() for name in paths}, verification.remaining
        )
        (stage / "proposed.diff").write_text(diff, encoding="utf-8")
        workspace.apply_diff(patched, diff, verification.remaining)
        public = check(patched, verification.remaining, limits.test_seconds, selectors_=selectors)
        write_json(stage / "public-after.json", public)
        if all_passed(public) and sorted(public["collected"]) == sorted(before["collected"]):
            workspace.apply_diff(root, diff, verification.remaining)
            return {**result, "status": "verified", "public_passed": True}
        return {**result, "status": "rejected_patch"}
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return {**result, "status": "verification_error", "detail": str(exc)}


def gatekeeper_stage(
    root: Path,
    stage: Path,
    prompt: str,
    selectors: list[str],
    memory: Memory,
    limits: workflow.Limits,
) -> dict:
    with memory.graph(BUDGET):
        pass
    report = workflow.diagnose(
        root,
        stage / "diagnosis",
        memory.path,
        memory.run,
        test=selectors[-1],
        command=None,
        expect=None,
        trace=None,
        regressions=selectors,
        public_paths=PUBLIC_PATHS,
        recent=[],
        revision=None,
        controls=[],
        budget=BUDGET,
        limits=limits,
        use_model=True,
        model_after_probes=True,
        prompt=prompt,
    )
    status = report["status"]
    public_passed = False
    if status == "verified":
        workflow.apply(stage / "diagnosis", report)
        public_passed = True
    elif status == "not_reproduced" and all_passed(report["failure"]["reproduction"]):
        clock = workflow.Clock(limits)
        public = check(
            stage / "diagnosis/snapshot", clock.remaining, limits.test_seconds, selectors_=selectors
        )
        write_json(stage / "public-after.json", public)
        public_passed = all_passed(public)
        status = "already_passes" if public_passed else "public_regression"
    attempts = report["model_attempts"]
    return {
        "status": status,
        "public_passed": public_passed,
        "probes": len(report["probes"]),
        "stop": attempts[-1]["status"] if attempts else None,
        "reported_tokens": report["metrics"]["reported_model_tokens"],
    }


def run_arm(
    out: Path,
    folder: Path,
    repo: str,
    dataset: Dataset,
    arm: str,
    identity: dict,
    binary: Path,
    ripgrep: Path,
    opencode_context: int,
    stages: int,
    limits: workflow.Limits,
) -> None:
    root = setup_workspace(SEEDS / repo, folder / "workspace")
    if stages >= 7:
        (root / "src" / dataset.package / "tracking.py").touch()
    if arm == "opencode":
        sandbox = folder / "agent"
        candidate = sandbox / "workspace"
        candidate.mkdir(parents=True)
        (sandbox / "tmp").mkdir()
        tools = folder / "bin"
        tools.mkdir()
        shutil.copy2(ripgrep, tools / "rg")
        config = OpenCodeConfig(
            binary=str(launcher(binary, sandbox, out)),
            base_url=identity["endpoint"] + "/v1",
            model=f"ollama/{identity['name']}",
            context_limit=opencode_context,
            output_limit=OUTPUT,
            timeout=limits.total_seconds,
            temperature=0.0,
            turn_tokens=limits.model_tokens,
            retries=0,
        )
        adapter = OpenCode(
            candidate,
            sandbox / "state",
            repo,
            "continued",
            config,
            BUDGET,
            auto=True,
            trace_context=True,
        )
        write_json(folder / "opencode-config.json", adapter.metadata())
    else:
        adapter = None
        memory = Memory(folder / "workspace.sqlite3", root, repo)
        model_env = {
            "GATEKEEPER_LLM_BASE_URL": identity["endpoint"],
            "GATEKEEPER_LLM_MODEL": identity["name"],
            "GATEKEEPER_LLM_PROVIDER": "ollama_http",
        }

    regressions = ["tests/test_operations.py", "tests/test_public.py"]
    for number in range(1, stages + 1):
        stage_id = f"stage_{number:02d}"
        stage = folder / stage_id
        stage.mkdir()
        target = write_check(root, dataset, number)
        prompt = (ASSETS / repo / "prompts" / f"prompt_{number:02d}.md").read_text().strip()
        (stage / "prompt.txt").write_text(prompt + "\n", encoding="utf-8")
        selectors = [*regressions, target]
        label = f"{identity['name']} | {repo} | {arm} | {stage_id}"
        print(f"{label} | started on {identity['endpoint']}", flush=True)
        started = time.monotonic()
        try:
            verify_ssh_listener(identity["endpoint"])
            if adapter is not None:
                result = native_stage(root, stage, prompt, selectors, adapter, limits)
            else:
                with patch.dict(os.environ, model_env):
                    result = gatekeeper_stage(root, stage, prompt, selectors, memory, limits)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            result = {"status": "execution_error", "public_passed": False, "detail": str(exc)}
        wall = round(time.monotonic() - started, 3)
        if result["public_passed"]:
            regressions.append(target)
        evaluation = run_evaluation(
            root,
            repo,
            stage_id,
            ASSETS,
            detailed=True,
            timeout=limits.test_seconds,
            baseline_dir=SEEDS / repo / "tests",
        ).to_dict()
        write_json(stage / "evaluation.json", evaluation)
        current = next(
            (suite for suite in evaluation["suites"] if suite["stage"] == stage_id), None
        )
        row = {
            "model": identity["name"],
            "dataset": repo,
            "arm": arm,
            "stage": stage_id,
            "endpoint": identity["endpoint"],
            **result,
            "wall_seconds": wall,
            "stage_hidden_passed": bool(current and current["passed"]),
            "cumulative": evaluation["status"],
            "suites": evaluation["summary"],
        }
        write_json(stage / "result.json", row)
        print(
            f"{label} | {row['status']} | cumulative {row['cumulative']} | {wall:.1f}s", flush=True
        )


def checkpoint(out: Path, seen: set[Path], rows: list[dict]) -> None:
    # Workers publish to separate stage paths. Only the parent writes the merged reports.
    new = set(out.glob("*/*/*/stage_*/result.json")) - seen
    if not new:
        return
    rows.extend(json.loads(path.read_text(encoding="utf-8")) for path in new)
    seen.update(new)
    rows.sort(
        key=lambda row: (
            MODELS.index(row["model"]),
            list(DATASETS).index(row["dataset"]),
            ARMS.index(row["arm"]),
            row["stage"],
        )
    )
    write_json(out / "results.json", rows)
    summarize(out, rows)


def summarize(out: Path, rows: list[dict]) -> None:
    lines = [
        "# Synthetic pipeline comparison",
        "",
        "Each arm carries forward only changes accepted by the public checks. Hidden tests score "
        "the resulting workspace after each stage.",
        "",
        "| Model | Dataset | Arm | Attempts | Public passes | Hidden passes | All suites pass |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for name in MODELS:
        for repo in DATASETS:
            for arm in ARMS:
                trials = [
                    r for r in rows if (r["model"], r["dataset"], r["arm"]) == (name, repo, arm)
                ]
                lines.append(
                    f"| {name} | {repo} | {arm} | {len(trials)} | "
                    f"{sum(r['public_passed'] for r in trials)} | "
                    f"{sum(r['stage_hidden_passed'] for r in trials)} | "
                    f"{sum(r['cumulative'] == 'PASS' for r in trials)} |"
                )
    (out / "comparison.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new campaign output directory")
    parser.add_argument("--stages", type=int, default=10, help="run the first N stages per journey")
    parser.add_argument("--opencode-port", type=int, choices=(11435, 11436), default=11435)
    parser.add_argument("--gatekeeper-port", type=int, choices=(11435, 11436), default=11436)
    parser.add_argument("--opencode-bin", default="opencode")
    parser.add_argument("--rg-bin", type=Path, help="ripgrep executable for sandboxed OpenCode")
    parser.add_argument(
        "--opencode-context-limit",
        type=int,
        default=OPENCODE_CONTEXT,
        help="context tokens available on the OpenCode Ollama endpoint (default: %(default)s)",
    )
    parser.add_argument("--timeout", type=float, default=300, help="per-stage workflow timeout")
    parser.add_argument("--test-timeout", type=float, default=30, help="per-check timeout")
    parser.add_argument("--tokens", type=int, default=60_000, help="per-stage model token budget")
    args = parser.parse_args()
    if not all(1 <= args.stages <= len(checks(dataset)) for dataset in DATASETS.values()):
        parser.error("--stages must be between 1 and 10")
    if args.tokens < 192:
        parser.error("--tokens must be at least 192")
    if args.opencode_context_limit <= OUTPUT:
        parser.error(f"--opencode-context-limit must exceed the {OUTPUT}-token output allowance")
    if args.opencode_port == args.gatekeeper_port:
        parser.error("OpenCode and Gatekeeper need separate SSH forwards for parallel runs")
    executable = shutil.which(args.opencode_bin)
    if executable is None or not SANDBOX.is_file() or sys.platform != "darwin":
        parser.error("this comparison requires OpenCode and macOS sandbox-exec")
    binary = Path(executable).resolve()
    try:
        ripgrep = find_ripgrep(args.rg_bin)
        limits = workflow.Limits(
            total_seconds=args.timeout,
            test_seconds=args.test_timeout,
            model_tokens=args.tokens,
        )
        out = args.out.resolve()
        out.mkdir(parents=True)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    (out / "gatekeeper.toml").write_text(
        f"[llm]\nnum_ctx = {GATEKEEPER_CONTEXT}\nnum_predict = {OUTPUT}\ntemperature = 0.0\n",
        encoding="utf-8",
    )
    rows: list[dict] = []
    seen: set[Path] = set()
    ports = dict(zip(ARMS, (args.opencode_port, args.gatekeeper_port), strict=True))
    manifest = {
        "models": list(MODELS),
        "datasets": list(DATASETS),
        "arms": list(ARMS),
        "stages": args.stages,
        "limits": asdict(limits),
        "context_limits": {
            "opencode": args.opencode_context_limit,
            "full-gatekeeper": GATEKEEPER_CONTEXT,
        },
        "ports": ports,
        "model_identity": {},
        "errors": {},
    }
    write_json(out / "manifest.json", manifest)
    write_json(out / "results.json", rows)
    try:
        # Each workflow has its own environment and workspace. Both arms finish a dataset
        # before the next one starts, and only one model is active at a time.
        with ProcessPoolExecutor(
            max_workers=len(ARMS),
            mp_context=get_context("spawn"),
            initializer=os.chdir,
            initargs=(out,),
        ) as pool:
            for name in MODELS:
                try:
                    identities = {
                        arm: model_identity(name, f"http://127.0.0.1:{port}")
                        for arm, port in ports.items()
                    }
                    if len({identity["digest"] for identity in identities.values()}) != 1:
                        raise ValueError(f"the two SSH forwards serve different digests for {name}")
                except (OSError, ValueError, RuntimeError, httpx.HTTPError) as exc:
                    manifest["errors"][name] = str(exc)
                    print(f"{name} | setup failed | {exc}", file=sys.stderr, flush=True)
                    write_json(out / "manifest.json", manifest)
                    continue
                manifest["model_identity"][name] = identities
                write_json(out / "manifest.json", manifest)
                for repo, dataset in DATASETS.items():
                    pending = {
                        pool.submit(
                            run_arm,
                            out,
                            out / name.replace(":", "-") / repo / arm,
                            repo,
                            dataset,
                            arm,
                            identities[arm],
                            binary,
                            ripgrep,
                            args.opencode_context_limit,
                            args.stages,
                            limits,
                        ): arm
                        for arm in ARMS
                    }
                    while pending:
                        done, _ = wait(pending, timeout=1, return_when=FIRST_COMPLETED)
                        checkpoint(out, seen, rows)
                        for future in done:
                            arm = pending.pop(future)
                            try:
                                future.result()
                            except Exception as exc:
                                label = f"{name} | {repo} | {arm}"
                                manifest["errors"][label] = f"{type(exc).__name__}: {exc}"
                                print(
                                    f"{label} | worker failed | {exc}", file=sys.stderr, flush=True
                                )
                                write_json(out / "manifest.json", manifest)
    finally:
        checkpoint(out, seen, rows)
        summarize(out, rows)
    print(f"Results saved to {out / 'comparison.md'}", flush=True)
    return int(bool(manifest["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
