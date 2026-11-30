"""Run the full synthetic repair journeys with the shared comparison runner."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from collections import Counter
from functools import partial
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from unittest.mock import patch

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "gatekeeper-graph" / "src"))

from benchmarks.evaluator.isolation import SANDBOX, assert_isolated, sandbox_command, sandbox_profile
from benchmarks.evaluator.measurement import TOKEN_FIELDS, provider_usage, synthetic_correctness
from benchmarks.evaluator.run_evaluator import run_evaluation
from benchmarks.synthetic_reproductions import DATASETS, Dataset, write_check

# isort: split
from gatekeeper_graph.failure import model, workflow, workspace
from gatekeeper_graph.failure.runner import all_passed, check, public_check_sandbox
from gatekeeper_graph.memory.graph import Memory
from gatekeeper_graph.memory.opencode import OpenCode, OpenCodeConfig
from gatekeeper_graph.memory.settings import Budget

MODELS = ("bonsai-2:27b-32k", "qwen3:14b-32k")
WRAPPED_ARM = "gatekeeper-opencode"
ARMS = ("full-gatekeeper", "opencode", WRAPPED_ARM)
ASSETS = REPO_ROOT / "benchmarks/evaluator_assets"
SEEDS = REPO_ROOT / "benchmarks/seed_repos"
PUBLIC_PATHS = ["src", "tests", "pyproject.toml"]
SEED_PATHS = [*PUBLIC_PATHS, "README.md"]
PUBLIC_BASELINE = ("tests/test_operations.py", "tests/test_public.py")
BUDGET = Budget(files=20, depth=3, nodes=60)
CONTEXT = 32_768
OUTPUT = 2048
TEMPERATURE = 0.0
TIMEOUT = 600


def write_json(path: Path, value) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def launcher(binary: Path, sandbox: Path) -> Path:
    profile_path = sandbox.parent / "profile.sb"
    profile_path.write_text(
        sandbox_profile(
            readable=(sandbox, sandbox.parent / "bin"),
            writable=(sandbox,),
            executables=(binary,),
            loopback=True,  # OpenCode's standalone server binds an ephemeral loopback port.
            protected=(sandbox / "workspace/.git",),
        ),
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


def sandbox_public_check(command: list[str], root: Path) -> list[str]:
    return sandbox_command(
        command, readable=(root,), writable=(root,),
        executables=(Path(command[3]),),
    )


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def seed_hash(root: Path) -> str:
    return workspace.fingerprint(workspace.snapshot(root, SEED_PATHS, lambda: TIMEOUT))


def stage_inputs(repo: str, number: int, root: Path, target: str) -> dict:
    inputs = ASSETS / repo
    return {
        "prompt": sha256(inputs / "prompts" / f"prompt_{number:02d}.md"),
        "public_target": sha256(root / target.split("::", 1)[0]),
        "hidden_suite": sha256(inputs / "hidden_tests" / f"test_stage_{number:02d}.py"),
    }


def benchmark_inputs(stages: int) -> dict:
    inputs = {}
    for repo, dataset in DATASETS.items():
        assert_isolated(SEEDS / repo, ASSETS)
        with TemporaryDirectory(prefix="synthetic-inputs-") as temporary:
            root = Path(temporary)
            (root / "tests").mkdir()
            inputs[repo] = {
                "seed": seed_hash(SEEDS / repo),
                "requirements": sha256(ASSETS / repo / "requirements.json"),
                "stages": [
                    stage_inputs(repo, number, root, write_check(root, dataset, number))
                    for number in range(1, stages + 1)
                ],
            }
    return inputs


def setup_seed(repo: str, root: Path) -> None:
    seed = SEEDS / repo
    root.mkdir(parents=True)
    for name in SEED_PATHS:
        source, destination = seed / name, root / name
        if source.is_dir():
            shutil.copytree(
                source, destination, symlinks=True,
                ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"),
            )
        else:
            shutil.copy2(source, destination, follow_symlinks=False)
    if any(path.is_symlink() for path in root.rglob("*")):
        raise ValueError(f"the seed for {repo} contains symbolic links")
    env = {
        "PATH": os.defpath,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z",
        "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z",
    }
    for args in (
        ("init", "--quiet", "--template=", "--initial-branch=main"),
        ("add", "--all"),
        ("commit", "--quiet", "-m", "Benchmark seed"),
    ):
        subprocess.run(
            ["git", "-c", "user.name=Gatekeeper Benchmark", "-c",
             "user.email=benchmark@example.invalid", *args],
            cwd=root, env=env, check=True, timeout=30,
        )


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
    clock: workflow.Clock,
) -> dict:
    target = selectors[-1]
    limits = clock.limits
    patched = stage / "verification-workspace"
    initial = workspace.snapshot(root, PUBLIC_PATHS, clock.remaining, patched)
    before = check(patched, clock.remaining, limits.test_seconds, selectors_=selectors)
    write_json(stage / "public-before.json", before)
    if all_passed(before):
        return {"status": "already_passes", "public_passed": True, "termination_reason": "already_passes"}
    if before["status"] != "failed" or "failed" not in before["tests"].get(target, {}).values():
        return {
            "status": "public_check_failed_to_reproduce",
            "public_passed": False,
            "termination_reason": "public_check_timeout" if before["status"] == "timeout"
            else "public_check_failed_to_reproduce",
        }

    request = (
        f"{prompt}\n\nRead the relevant production source and apply the smallest safe edit. "
        f"Preserve public tests and working behavior. Check your edit with `python -m pytest -q "
        f"{target}`. "
        "The benchmark runs the regression suite after your turn.\n\n"
        f"Observed public check\n{before['output'][-2500:]}"
    )
    turn = opencode_turn(
        root,
        stage,
        request,
        adapter,
        "opencode.json",
        clock,
    )
    stop = turn["stop_reason"]
    result = {
        "status": stop
        if stop in {"timeout", "error", "unknown"}
        else "no_patch",
        "public_passed": False,
        "stop": stop,
        "termination_reason": stop if stop in {"timeout", "error", "unknown"} else "no_patch",
    }
    try:
        edits = candidate_changes(adapter.root, initial, clock.remaining)
        if not edits:
            return result
        diff = workspace.make_diff(root, edits, clock.remaining)
        (stage / "proposed.diff").write_text(diff, encoding="utf-8")
        workspace.apply_diff(patched, diff, clock.remaining)
        public = check(patched, clock.remaining, limits.test_seconds, selectors_=selectors)
        write_json(stage / "public-after.json", public)
        if all_passed(public) and sorted(public["collected"]) == sorted(before["collected"]):
            workspace.apply_diff(root, diff, clock.remaining)
            return {**result, "status": "verified", "public_passed": True,
                    "termination_reason": "verified"}
        return {
            **result, "status": "rejected_patch",
            "termination_reason": "public_check_timeout" if public["status"] == "timeout"
            else "public_rejected_patch",
        }
    except workflow.Exhausted as exc:
        return {**result, "status": "budget_exhausted", "termination_reason": "stage_deadline",
                "detail": str(exc)}
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return {**result, "status": "verification_error", "termination_reason": "verification_error",
                "detail": str(exc)}


def opencode_turn(
    source: Path,
    stage: Path,
    prompt: str,
    adapter: OpenCode,
    artifact: str,
    clock: workflow.Clock,
    seed_root: Path | None = None,
) -> dict:
    candidate = adapter.root
    shutil.rmtree(candidate)
    shutil.copytree(
        source, candidate, symlinks=True,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"),
    )
    if seed_root is not None:
        shutil.copytree(seed_root / ".git", candidate / ".git")
        shutil.copy2(seed_root / "README.md", candidate)
    temporary = str(candidate.parent / "tmp")
    path = os.pathsep.join(
        [
            str(stage.parent / "bin"),
            str(Path(sys.executable).parent),
            "/opt/homebrew/bin",
            os.defpath,
        ]
    )
    environment = {
        "HOME": temporary,
        "TMPDIR": temporary,
        "PATH": path,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
    }
    clock.remaining()
    with patch.dict(os.environ, environment, clear=True):
        try:
            turn = adapter.turn(prompt, verbose=False, deadline=clock.deadline)
        except (OSError, ValueError, subprocess.SubprocessError):
            write_json(stage / artifact, {"model_telemetry": {"events": []}})
            raise
    write_json(stage / artifact, turn)
    return turn


def candidate_changes(
    candidate: Path, initial: workspace.FileState, remaining: workspace.Remaining
) -> dict[str, bytes]:
    if candidate.resolve() != candidate:
        raise ValueError("the agent workspace moved")
    after = workspace.snapshot(candidate, PUBLIC_PATHS, remaining)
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
    return {name: (candidate / name).read_bytes() for name in paths}


def opencode_proposer(
    stage: Path,
    adapter: OpenCode,
    clock: workflow.Clock,
    seed_root: Path,
    source: Path,
    report: dict,
    _timeout: float,
    _tokens: int,
) -> dict:
    failure = report["failure"]
    paths = list(dict.fromkeys(path for item in report["ranking"] for path in item["paths"]))
    ranked_paths = "\n".join(paths[:12])
    probes = "\n".join(f"{probe['path']}: {probe['outcome']}" for probe in report["probes"])
    prompt = (
        f"{report['task_prompt']}\n\n"
        "Apply the repair to production source. Preserve existing public tests. "
        "Gatekeeper will verify your edit in a clean workspace.\n\n"
        f"Public reproduction {failure['test']}\n{failure['reproduction']['output'][-2500:]}\n"
        f"\nGraph-ranked source files\n{ranked_paths}\n"
    )
    if probes:
        prompt += f"\nPublic probe outcomes\n{probes}\n"
    if report["model_attempts"]:
        prompt += (
            "\nThe previous candidate was discarded. This checkout contains the original source.\n"
        )
        prompt += model._retry_feedback(report)
    attempt = len(report["model_attempts"]) + 1
    turn = opencode_turn(
        source,
        stage,
        prompt,
        adapter,
        f"opencode-attempt-{attempt:02d}.json",
        clock,
        seed_root,
    )
    stop = turn["stop_reason"]
    usage = provider_usage(
        [turn["model_telemetry"]["events"]],
        coverage_known=turn["model_telemetry"]["http_hook_loaded"],
    )
    result = {"status": "no_patch", "tokens": usage["tokens"]["total_tokens"],
              "opencode_stop": stop}
    initial = workspace.file_state(report["snapshot"]["files"])
    try:
        changes = candidate_changes(adapter.root, initial, clock.remaining)
        edits = [
            {"file": name, "old": (source / name).read_bytes().decode(), "new": content.decode()}
            for name, content in changes.items()
        ]
    except workflow.Exhausted:
        raise
    except (OSError, ValueError) as exc:
        return {**result, "status": "invalid_model_edit", "detail": str(exc)}
    if edits:
        return {**result, "status": "proposed", "edits": edits}
    if stop in {"timeout", "error", "unknown"}:
        result["status"] = stop
    return result


def gatekeeper_stage(
    root: Path,
    stage: Path,
    prompt: str,
    selectors: list[str],
    memory: Memory,
    clock: workflow.Clock,
    *,
    proposer: workflow.Proposer = model.propose,
) -> dict:
    limits = clock.limits
    with memory.graph(BUDGET):
        pass
    clock.remaining()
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
        deadline=clock.deadline,
        use_model=True,
        proposer=proposer,
        model_after_probes=True,
        prompt=prompt,
    )
    status = report["status"]
    public_passed = False
    public_check_timed_out = False
    if status == "verified":
        clock.remaining()
        workflow.apply(stage / "diagnosis", report, deadline=clock.deadline)
        public_passed = True
    elif status == "not_reproduced" and all_passed(report["failure"]["reproduction"]):
        public = check(
            stage / "diagnosis/snapshot", clock.remaining, limits.test_seconds, selectors_=selectors
        )
        write_json(stage / "public-after.json", public)
        public_check_timed_out = public["status"] == "timeout"
        public_passed = all_passed(public)
        status = "already_passes" if public_passed else "public_regression"
    attempts = report["model_attempts"]
    last_attempt = attempts[-1] if attempts else {}
    last_stop = last_attempt.get("status")
    reason = status
    if status == "unresolved" and last_stop:
        reason = (
            "public_rejected_patch"
            if last_attempt.get("verification_status") == "rejected" else last_stop
        )
    if status == "unresolved" and report.get("verification") and not last_stop:
        reason = "public_rejected_patch"
    if not public_passed and (
        public_check_timed_out or any(
            item["status"] == "timeout" and item["phase"] != "model"
            for item in report["infrastructure"]
        )
    ):
        reason = "public_check_timeout"
    return {
        "status": status,
        "public_passed": public_passed,
        "probes": len(report["probes"]),
        "stop": attempts[-1]["status"] if attempts else None,
        **(
            {"opencode_stop": attempts[-1]["opencode_stop"]}
            if attempts and "opencode_stop" in attempts[-1]
            else {}
        ),
        "termination_reason": reason,
    }


def stage_usage(stage: Path, identity: dict, arm: str) -> dict:
    native = arm == "full-gatekeeper"
    if native:
        log = stage / "native-requests.ndjson"
        streams = [[json.loads(line) for line in log.read_text().splitlines()]] if log.exists() else []
        observed = True
    else:
        turns = [
            json.loads(path.read_text())["model_telemetry"]
            for path in sorted(stage.glob("opencode*.json"))
        ]
        streams = [turn["events"] for turn in turns]
        observed = all(turn.get("http_hook_loaded", False) for turn in turns)
    events = [event for stream in streams for event in stream]
    requests = [event for event in events if event["type"] == "request"]

    def settings_match(request):
        if request.get("model") != identity["name"]:
            return False
        if native:
            return (
                request.get("path") == "/api/generate"
                and request.get("think") == identity["native_think"]
                and request.get("options") == {
                    "num_ctx": CONTEXT, "num_predict": OUTPUT, "temperature": TEMPERATURE,
                }
            )
        return (
            request.get("path") == "/v1/chat/completions"
            and request.get("temperature") == TEMPERATURE
            and request.get("max_tokens") == OUTPUT
            and request.get("reasoning_effort") == identity["reasoning_effort"]
            and request.get("nested_reasoning_effort", identity["reasoning_effort"])
            == identity["reasoning_effort"]
            and (not request.get("stream") or request.get("include_usage") is True)
        )

    thinking_observed = sum(
        event["type"] == "thinking" or event.get("thinking_observed") is True
        for event in events
    )
    mismatches = sum(not settings_match(request) for request in requests)
    return {
        **provider_usage(streams, coverage_known=observed),
        "request_settings_verified": (
            False if mismatches or (thinking_observed and identity["native_think"] is False)
            else True if observed and requests else None
        ),
        "request_settings_mismatches": mismatches,
        "requests_with_observed_thinking": thinking_observed,
        "provider_finish_reasons": dict(Counter(
            reason for event in events
            if (reason := event.get("finish_reason") or (
                event.get("reason") if event["type"] == "finish" else None
            ))
        )),
    }


def running_model_settings(identity: dict) -> dict:
    result = {"loaded_context": None, "digest": None, "error": None}
    try:
        with httpx.Client(base_url=identity["endpoint"], timeout=3, trust_env=False) as client:
            models = client.get("/api/ps").raise_for_status().json()["models"]
        running = next(
            (item for item in models if identity["name"] in (item.get("name"), item.get("model"))),
            {},
        )
        return {**result, "loaded_context": running.get("context_length"),
                "digest": running.get("digest")}
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        return {**result, "error": f"GET /api/ps: {type(exc).__name__}: {exc}"}


def run_arm(
    folder: Path,
    repo: str,
    dataset: Dataset,
    arm: str,
    identity: dict,
    binary: Path,
    ripgrep: Path,
    stages: int,
    limits: workflow.Limits,
    trial: int,
    expected: dict,
) -> None:
    root = folder / "workspace"
    setup_seed(repo, root)
    if seed_hash(root) != expected["seed"]:
        raise ValueError(f"{repo} seed changed after campaign setup")
    port = urlsplit(identity["endpoint"]).port
    assert port is not None
    adapter = None
    if arm in {"opencode", WRAPPED_ARM}:
        sandbox = folder / "agent"
        candidate = sandbox / "workspace"
        candidate.mkdir(parents=True)
        (sandbox / "tmp").mkdir()
        tools = folder / "bin"
        tools.mkdir()
        shutil.copy2(ripgrep, tools / "rg")
        config = OpenCodeConfig(
            binary=str(launcher(binary, sandbox)),
            base_url=identity["endpoint"] + "/v1",
            model=f"ollama/{identity['name']}",
            context_limit=CONTEXT,
            output_limit=OUTPUT,
            timeout=limits.total_seconds,
            temperature=TEMPERATURE,
            retries=0,
            thinking=identity["native_think"] is not False,
            enforce_ollama_request=True,
        )
        adapter = OpenCode(
            candidate, sandbox / "state", repo, "continued", config, BUDGET,
            auto=True, trace_context=True,
        )
        write_json(folder / "opencode-config.json", adapter.metadata())
    if arm != "opencode":
        memory = Memory(folder / "workspace.sqlite3", root, repo)
    model_env = {
        "GATEKEEPER_LLM_BASE_URL": identity["endpoint"],
        "GATEKEEPER_LLM_MODEL": identity["name"],
        "GATEKEEPER_LLM_PROVIDER": "ollama_http",
    }

    selectors = list(PUBLIC_BASELINE)
    for number in range(1, stages + 1):
        stage_id = f"stage_{number:02d}"
        stage = folder / stage_id
        stage.mkdir()
        if number == 7:
            (root / "src" / dataset.package / "tracking.py").touch()
        target = write_check(root, dataset, number)
        selectors.append(target)
        prompt = (ASSETS / repo / "prompts" / f"prompt_{number:02d}.md").read_text().strip()
        fingerprints = stage_inputs(repo, number, root, target)
        if (fingerprints != expected["stages"][number - 1]
                or sha256(ASSETS / repo / "requirements.json") != expected["requirements"]):
            raise ValueError(f"{repo}/{stage_id} inputs changed after campaign setup")
        (stage / "prompt.txt").write_text(prompt + "\n", encoding="utf-8")
        label = f"{identity['name']} | {repo} | {arm} | trial {trial} | {stage_id}"
        print(f"{label} | started on {identity['endpoint']}", flush=True)
        isolation = public_check_sandbox.set(sandbox_public_check)
        clock = workflow.Clock(limits)
        try:
            if arm == "opencode":
                assert adapter is not None
                result = native_stage(root, stage, prompt, selectors, adapter, clock)
            else:
                proposer = (
                    partial(opencode_proposer, stage, adapter, clock, root)
                    if adapter is not None else partial(
                        model.propose, thinking=identity["native_think"], ssh_port=port,
                        request_log=stage / "native-requests.ndjson", remaining=clock.remaining,
                    )
                )
                with patch.dict(os.environ, model_env):
                    result = gatekeeper_stage(
                        root, stage, prompt, selectors, memory, clock, proposer=proposer,
                    )
        except workflow.Exhausted as exc:
            result = {"status": "budget_exhausted", "public_passed": False,
                      "termination_reason": "stage_deadline", "detail": str(exc)}
        except subprocess.TimeoutExpired as exc:
            result = {"status": "timeout", "public_passed": False,
                      "termination_reason": "operation_timeout", "detail": str(exc)}
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            result = {"status": "execution_error", "public_passed": False,
                      "termination_reason": "execution_error", "detail": str(exc)}
        finally:
            repair_seconds = time.monotonic() - clock.started
            public_check_sandbox.reset(isolation)
        if repair_seconds >= limits.total_seconds and not result["public_passed"]:
            result["termination_reason"] = "stage_deadline"

        usage = stage_usage(stage, identity, arm)
        running = running_model_settings(identity) if usage["observed_requests"] else None
        if running and (
            running["loaded_context"] not in (None, CONTEXT)
            or running["digest"] not in (None, identity["digest"])
        ):
            usage["request_settings_verified"] = False

        evaluation_started = time.monotonic()
        try:
            evaluation = run_evaluation(
                root, repo, stage_id, ASSETS, detailed=True, timeout=limits.test_seconds,
                baseline_dir=SEEDS / repo / "tests", isolate_suites=True,
            ).to_dict()
        except (OSError, ValueError, RuntimeError) as exc:
            evaluation = {"status": "ERROR", "summary": None, "suites": [], "error": str(exc)}
        hidden_seconds = time.monotonic() - evaluation_started
        write_json(stage / "evaluation.json", evaluation)
        row = {
            "model": identity["name"], "dataset": repo, "arm": arm, "stage": stage_id,
            "endpoint": identity["endpoint"], "trial": trial,
            "thinking": identity["native_think"] is not False,
            "public_selectors": selectors,
            "seed_fingerprint": expected["seed"],
            "inputs": fingerprints,
            **result,
            **synthetic_correctness(evaluation, stage_id, result["public_passed"]),
            "repair_seconds": round(repair_seconds, 3),
            "hidden_evaluation_seconds": round(hidden_seconds, 3),
            "usage": usage,
            "running_model": running,
            "reported_tokens": usage["tokens"]["total_tokens"],
            "cumulative": evaluation["status"],
            "suites": evaluation["summary"],
        }
        write_json(stage / "result.json", row)
        print(f"{label} | {row['termination_reason']} | {repair_seconds:.1f}s repair", flush=True)


def checkpoint(out: Path, seen: set[Path], rows: list[dict], *, models: tuple[str, ...]) -> None:
    new = set(out.glob("trial-*/*/*/*/stage_*/result.json")) - seen
    if not new:
        return
    rows.extend(json.loads(path.read_text(encoding="utf-8")) for path in new)
    seen.update(new)
    rows.sort(key=lambda row: (
        models.index(row["model"]), row["dataset"], ARMS.index(row["arm"]),
        row["trial"], row["stage"],
    ))
    write_json(out / "results.json", rows)
    summarize(out, rows, models=models)


def summarize(out: Path, rows: list[dict], *, models: tuple[str, ...]) -> None:
    lines = [
        "# Synthetic pipeline comparison", "",
        "Pass counts use the number of scored stages as the denominator. False acceptances use "
        "public passes with a known hidden result. Cumulative hidden correctness includes all "
        "hidden suites through the current stage. All suites also includes the seed baseline.",
        "",
        "| Model | Dataset | Workflow | Stages | Public pass | Current hidden pass | "
        "Cumulative hidden pass | All suites pass | Current false accepts | "
        "Cumulative false accepts | Repair median (s) | Hidden eval median (s) |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    def count(group, key):
        values = [row[key] for row in group if row[key] is not None]
        return f"{sum(values)}/{len(values)}" if values else "—"

    def middle(group, key):
        return f"{median(row[key] for row in group):.2f}" if group else "—"

    groups = {}
    for name in models:
        for repo in DATASETS:
            for arm in ARMS:
                key = name, repo, arm
                group = [r for r in rows if (r["model"], r["dataset"], r["arm"]) == key]
                groups[key] = group
                accepted = [r for r in group if r["public_passed"]]
                cells = [
                    *key, len(group), count(group, "public_passed"),
                    count(group, "stage_hidden_passed"), count(group, "cumulative_hidden_passed"),
                    count(group, "all_suites_passed"), count(accepted, "false_acceptance"),
                    count(accepted, "cumulative_false_acceptance"), middle(group, "repair_seconds"),
                    middle(group, "hidden_evaluation_seconds"),
                ]
                lines.append("| " + " | ".join(map(str, cells)) + " |")

    lines.extend([
        "", "## Provider usage and termination", "",
        "Token sums include observed provider counts. A partial sum shows its request coverage. "
        "Cached input and reasoning are already included in input and output respectively. "
        "Unknown request coverage means at least one turn lacks request telemetry.",
        "",
        "| Model | Dataset | Workflow | Input | Output | Cached input | Reasoning | Total | "
        "Input and output coverage | Unobserved stages | Settings verified | Termination reasons |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ])
    for key, group in groups.items():
        usage = [r["usage"] for r in group]
        requests = sum(u["observed_requests"] for u in usage)
        unknown = sum(u["requests"] is None for u in usage)
        denominator = f"{requests}+?" if unknown else str(requests)
        fields = []
        for field in TOKEN_FIELDS:
            observed = sum(u["field_reports"][field] for u in usage)
            total = sum(u["observed_tokens"][field] or 0 for u in usage)
            fields.append(f"{total:,} ({observed}/{denominator})" if observed else "—")
        complete = sum(u["complete_input_output_requests"] for u in usage)
        reasons = Counter(r["termination_reason"] for r in group)
        cells = [
            *key, *fields, f"{complete}/{denominator}" if requests or unknown else "—",
            unknown, count(usage, "request_settings_verified"),
            ", ".join(f"{key} ×{n}" for key, n in sorted(reasons.items())) or "—",
        ]
        lines.append("| " + " | ".join(map(str, cells)) + " |")
    (out / "comparison.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    from benchmarks.run_synthetic_parallel import main as run_comparison

    return run_comparison(default_models=MODELS, default_stages=10, max_stages=10)


if __name__ == "__main__":
    raise SystemExit(main())
