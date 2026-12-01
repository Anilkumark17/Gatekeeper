"""Run Codex and local workflow comparisons on CodeFlowBench repository tasks."""

from __future__ import annotations

import argparse
import ast
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from contextlib import nullcontext
from dataclasses import asdict
from datetime import datetime
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

import httpx

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.evaluator import realistic_campaign, realistic_codex, realistic_workflows
from benchmarks.evaluator.isolation import SANDBOX, sandbox_command
from benchmarks.run_synthetic_parallel import (
    COMPLETE,
    archive_interrupted,
    campaign_directory,
    read_journey,
)
from benchmarks.run_synthetic_pipeline import (
    ARMS,
    REPO_ROOT,
    TIMEOUT,
    PortUnavailable,
    find_ripgrep,
    native_proposer,
    opencode_turn,
    running_model_settings,
    sandbox_public_check,
    stage_usage,
    write_json,
    write_text,
)

# isort: split
from gatekeeper_graph.failure import model, runner, workflow, workspace
from gatekeeper_graph.memory.graph import Memory
from gatekeeper_graph.memory.index import is_test

CODEX_ARMS = ("codex", "gatekeeper-codex")
PACKAGE = "codeflow_tasks"
TESTS = "codeflow_checks"
SCOPE = [PACKAGE, TESTS]
FIRST_STAGE_LOC_LIMIT = 10
MIN_REPO_FILES = 51
PASS = {"setup": "passed", "call": "passed", "teardown": "passed"}
REPOS = {
    "anaconda": "rhinstaller/anaconda",
    "chinese-calendar": "LKI/chinese-calendar",
    "core": "home-assistant/core",
    "flask-restful": "flask-restful/flask-restful",
    "mitmproxy": "mitmproxy/mitmproxy",
    "paranoid_crypto": "google/paranoid_crypto",
    "yt-dlp": "yt-dlp/yt-dlp",
}
TOKEN_COLUMNS = ("input_tokens", "output_tokens", "cached_input_tokens", "total_tokens")


class InsufficientRepositories(ValueError):
    """The requested repository count could not be filled."""


def task_from_subproblem(subproblem: dict, problem_id: str) -> dict:
    name, solution = subproblem["name"], subproblem["solution"]
    tree = ast.parse(solution)
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
    if len(functions) != 1 or functions[0].name != name:
        raise ValueError("Expected a single named top-level function")
    function = functions[0]
    if function.decorator_list:
        raise ValueError("Decorated functions require repository-specific fixtures")
    fixtures = []
    for example in subproblem.get("test_code") or []:
        args, kwargs = ast.literal_eval(example["input"])
        expected = ast.literal_eval(example["output"])
        if (
            not isinstance(args, (tuple, list))
            or not isinstance(kwargs, dict)
            or not all(isinstance(key, str) for key in kwargs)
        ):
            raise ValueError("Expected positional and keyword arguments")
        fixtures.append([repr(tuple(args)), repr(kwargs), repr(expected)])
    if not fixtures:
        raise ValueError("Missing input/output fixtures")

    tree.body = [
        node
        for node in tree.body
        if not (isinstance(node, ast.ImportFrom) and node.module == "__future__")
    ]
    reference = ast.unparse(tree)
    function.body = [
        ast.Raise(exc=ast.Call(func=ast.Name(id="NotImplementedError"), args=[], keywords=[]))
    ]
    return {
        "problem": problem_id,
        "name": name,
        "statement": subproblem["statement"],
        "dependencies": subproblem.get("dependencies") or [],
        "loc": sum(
            bool(line.strip()) and not line.lstrip().startswith("#")
            for line in solution.splitlines()
        ),
        "reference": reference,
        "stub": ast.unparse(tree),
        "fixtures": fixtures,
    }


def read_chains(rows: list[dict], stages: int) -> dict[str, list[list[dict]]]:
    projects = defaultdict(list)
    for problem in rows:
        chain, completed = [], set()
        for subproblem in problem["subproblems"][:stages]:
            try:
                task = task_from_subproblem(subproblem, problem["problem-id"])
            except (SyntaxError, TypeError, ValueError):
                break
            if task["name"] in completed or not completed.issuperset(task["dependencies"]):
                break
            chain.append(task)
            completed.add(task["name"])
        if chain:
            projects[problem["source_file"]].append(chain)
    return projects


def write_task(root: Path, task: dict, *, reference: bool) -> None:
    module = root / PACKAGE / f"{task['module']}.py"
    module.parent.mkdir(exist_ok=True)
    previous = (
        module.read_text(encoding="utf-8")
        if module.exists()
        else "from __future__ import annotations\n"
    )
    code = task["reference"] if reference else task["stub"]
    module.write_text(previous + "\n\n" + code + "\n", encoding="utf-8")


def write_tests(root: Path, task: dict, number: int, *, all_fixtures: bool) -> list[str]:
    name = task["name"]
    path = root / TESTS / f"test_stage_{number:02d}.py"
    path.parent.mkdir(exist_ok=True)
    lines = [f"from {PACKAGE} import {task['module']} as subject", ""]
    selectors = []
    for index, (args, kwargs, expected) in enumerate(
        task["fixtures"] if all_fixtures else task["fixtures"][:1], 1
    ):
        function = f"test_example_{index:02d}"
        lines.extend(
            [
                "",
                f"def {function}():",
                f"    assert subject.{name}(*{args}, **{kwargs}) == {expected}",
            ]
        )
        selectors.append(f"{path.relative_to(root).as_posix()}::{function}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return selectors


def run_checks(root: Path, remaining, seconds: float, *, selectors_: list[str], **kwargs) -> dict:
    with TemporaryDirectory(prefix="codeflow-check-", dir=root.parent) as temporary:
        check_root = Path(temporary) / "workspace"
        check_root.mkdir()
        for directory in SCOPE:
            shutil.copytree(root / directory, check_root / directory, symlinks=True)
        # A local config keeps pytest's collection within the sandboxed workspace.
        (check_root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
        isolation = runner.public_check_sandbox.set(sandbox_public_check)
        try:
            return runner.check(check_root, remaining, seconds, selectors_=selectors_, **kwargs)
        finally:
            runner.public_check_sandbox.reset(isolation)


def score(receipt: dict, selectors: list[str]) -> tuple[bool | None, list[str]]:
    outcomes = receipt["tests"]
    failed = [node for node in selectors if "failed" in outcomes.get(node, {}).values()]
    if failed:
        return False, failed
    if selectors and all(outcomes.get(node) == PASS for node in selectors):
        return True, []
    return None, []


def validated_chain(chain: list[dict], parent: Path, limits: workflow.Limits) -> list[dict]:
    """Find the runnable prefix with the original CodeFlowBench outputs."""
    validated = []
    with TemporaryDirectory(prefix="codeflow-reference-", dir=parent) as temporary:
        root = Path(temporary)
        selectors = []
        for number, task in enumerate(chain, 1):
            fixture = task | {"module": "tasks"}
            write_task(root, fixture, reference=True)
            selectors.extend(write_tests(root, fixture, number, all_fixtures=True))
            receipt = run_checks(
                root, lambda: limits.test_seconds, limits.test_seconds, selectors_=selectors
            )
            if score(receipt, selectors)[0] is not True:
                if receipt["status"] in {"execution_error", "timeout"}:
                    detail = receipt["error"] or "\n".join(receipt["output"].splitlines()[-6:])
                    print(
                        f"{task['problem']} | {task['name']} | {receipt['status']}\n{detail}",
                        file=sys.stderr,
                        flush=True,
                    )
                break
            validated.append(task)
    return validated


def select_tasks(
    chains: list[list[dict]], count: int, parent: Path, limits: workflow.Limits
) -> list[dict]:
    chains = sorted(chains, key=lambda chain: (-len(chain), chain[0]["problem"]))
    validated = {}
    for first, chain in enumerate(chains):
        if not 0 < chain[0]["loc"] < FIRST_STAGE_LOC_LIMIT:
            continue
        if first not in validated:
            validated[first] = validated_chain(chain, parent, limits)
        if not validated[first]:
            continue
        tasks, names = [], set()
        for index in (first, *(index for index in range(len(chains)) if index != first)):
            if index not in validated:
                validated[index] = validated_chain(chains[index], parent, limits)
            for task in validated[index]:
                if task["name"] in names:
                    break
                tasks.append(task | {"module": f"chain_{index + 1:03d}"})
                names.add(task["name"])
                if len(tasks) == count:
                    return tasks
    return []


def copy_repo_seed(source: Path, destination: Path, repo: str, tasks: list[dict]) -> dict | None:
    revision = workspace.git(source, lambda: 30, "rev-parse", "HEAD").decode().strip()
    if workspace.git(source, lambda: 30, "status", "--porcelain", "--untracked-files=no"):
        raise ValueError(f"Repository checkout has tracked changes at {source}")
    tree = workspace.git(source, lambda: 30, "ls-tree", "-rz", "--full-tree", revision)
    entries = [entry.split(b"\t", 1) for entry in tree.split(b"\0") if entry]
    blobs = [
        (metadata.split()[0], os.fsdecode(path))
        for metadata, path in entries
        if metadata.split()[1] == b"blob"
    ]
    if len(blobs) < MIN_REPO_FILES:
        return None
    names = "|".join(re.escape(task["name"]) for task in tasks)
    target = re.compile(rb"\b(?:def|class)\s+(?:" + names.encode() + rb")\s*[(\[:]")
    with TemporaryDirectory(prefix="codeflow-seed-", dir=destination.parent) as temporary:
        seed = Path(temporary) / "seed"
        seed.mkdir()
        copied = 0
        for mode, path in blobs:
            source_file = source / path
            parts = Path(path).parts
            if (
                mode not in {b"100644", b"100755"}
                or not workspace.public_path(path)
                or parts[0] in {PACKAGE, TESTS}
                or is_test(path)
                or any(part in {"test", "tests", "testing"} for part in parts)
            ):
                continue
            if path.endswith(".py") and target.search(source_file.read_bytes()):
                continue
            output = seed / path
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_file, output)
            copied += 1
        seed.rename(destination)
    return {"repo": repo, "commit": revision, "repo_files": len(blobs), "context_files": copied}


def excluded_repositories(args, current_manifest: Path | None) -> set[str]:
    roots = list(args.exclude_repos_from)
    for root in roots:
        if not root.exists():
            raise ValueError(f"Repository history does not exist at {root}")
    if args.distinct_repos:
        roots.append(args.out.resolve().parent)
    manifests = set()
    for root in roots:
        root = root.resolve()
        manifests.update(root.glob("*/codeflowbench/*/manifest.json"))
        manifests.update(root.glob("codeflowbench/*/manifest.json"))
        direct = root if root.is_file() else root / "manifest.json"
        if direct.is_file():
            manifests.add(direct)

    excluded = set()
    for path in sorted(manifests):
        if path.resolve() == current_manifest:
            continue
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if manifest.get("benchmark") == "codeflowbench":
            excluded.update(case["repo"].casefold() for case in manifest["inputs"].values())
    return excluded


def prepare_cases(
    args, rows: list[dict], directory: Path, limits: workflow.Limits, *, excluded: set[str]
) -> dict:
    projects = read_chains(rows, args.stages)
    stats = (
        json.loads(args.repo_stats.read_text(encoding="utf-8")) if args.repo_stats.is_file() else {}
    )
    mappings = {project: row.get("github_repo") for project, row in stats.items()} | REPOS
    ordered = list(dict.fromkeys(["core", "yt-dlp", "mitmproxy", *projects]))
    cases = {}
    for project in ordered:
        repo = mappings.get(project)
        chains = projects.get(project, [])
        if not repo or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            continue
        if repo.casefold() in excluded:
            print(f"Skipping {repo} | selected in another campaign", flush=True)
            continue
        key = repo.replace("/", "__")
        if key in cases or sum(len(chain) for chain in chains) < args.stages:
            continue
        if args.inputs and not (args.inputs / key / ".git").exists():
            continue
        print(f"Checking CodeFlowBench fixtures for {repo}", flush=True)
        tasks = select_tasks(chains, args.stages, directory, limits)
        if not tasks:
            continue
        try:
            with TemporaryDirectory(prefix="codeflow-clone-", dir=directory) as temporary:
                checkout = Path(temporary)
                source = args.inputs.resolve() / key if args.inputs else checkout / "repo"
                if not args.inputs:
                    subprocess.run(
                        [
                            "git",
                            "clone",
                            "--depth=1",
                            "--no-tags",
                            "--quiet",
                            f"https://github.com/{repo}.git",
                            str(source),
                        ],
                        check=True,
                        timeout=600,
                    )
                candidate_seed = checkout / "seed"
                metadata = copy_repo_seed(source, candidate_seed, repo, tasks)
                if metadata:
                    seed = directory / key
                    if seed.exists():
                        seed.rename(checkout / "previous-seed")
                    candidate_seed.rename(seed)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"Could not prepare {repo} | {exc}", file=sys.stderr, flush=True)
            continue
        if metadata:
            cases[key] = metadata | {"length": len(tasks), "stages": tasks, "first_files": 1}
            print(
                f"Selected {repo} | {metadata['repo_files']:,} tracked files | "
                f"first stage: 1 source file, {tasks[0]['loc']} reference lines",
                flush=True,
            )
            if len(cases) == args.repos:
                return cases
    raise InsufficientRepositories(
        f"Requested {args.repos} repositories with {args.stages} stages, found {len(cases)}"
    )


def direct_edit(root, stage, prompt, before, clock, codex, adapter) -> str:
    request = (
        f"{prompt}\n\nRepair the current production code and preserve all earlier behavior. "
        f"\n\nObserved test failure\n{before['output'][-2500:]}"
    )
    if codex:
        turn, changes = realistic_codex.candidate_edit(
            codex, root, stage / "codex-turn.json", request, clock, SCOPE
        )
        reason = turn["status"]
    else:
        turn = opencode_turn(root, stage, request, adapter, "opencode.json", clock)
        reason = turn["stop_reason"]
        initial = workspace.snapshot(root, SCOPE, clock.remaining)
        changes = realistic_workflows.source_changes(
            adapter.root, initial, SCOPE, PACKAGE, clock.remaining
        )
    if changes:
        diff = workspace.make_diff(root, changes, clock.remaining)
        workspace.apply_diff(root, diff, clock.remaining)
        write_text(stage / "submission.diff", diff)
        return "submitted"
    return reason


def checked_stage(
    root, stage, prompt, selectors, clock, arm, identity, memory, codex, adapter, exchanges
):
    if arm == "gatekeeper-codex":
        proposer = partial(realistic_codex.wrapped_proposal, codex, root, stage, clock, SCOPE)
    elif arm == "gatekeeper-opencode":
        proposer = partial(realistic_workflows.wrapped_proposal, root, stage, adapter, clock, SCOPE)
    else:
        proposer = partial(
            native_proposer,
            thinking=identity["native_think"],
            ssh_port=urlsplit(identity["endpoint"]).port,
            request_log=stage / "native-requests.ndjson",
            remaining=clock.remaining,
        )

    def track_turn(source, evidence, seconds, tokens):
        exchanges.append(bool(model._retry_feedback(evidence)))
        return proposer(source, evidence, seconds, tokens)

    return realistic_workflows.gatekeeper_stage(
        root,
        stage,
        prompt,
        selectors,
        memory,
        clock,
        proposer=track_turn,
        scope=SCOPE,
        check=run_checks,
    )["termination_reason"]


def evaluate(root, stage, prior_tasks, limits):
    with TemporaryDirectory(prefix="codeflow-evaluation-", dir=stage) as temporary:
        check_root = Path(temporary) / "workspace"
        check_root.mkdir()
        shutil.copytree(root / PACKAGE, check_root / PACKAGE, symlinks=True)
        old, current = [], []
        for number, task in enumerate(prior_tasks, 1):
            old.extend(current)
            current = write_tests(check_root, task, number, all_fixtures=True)
        check = partial(run_checks, check_root, lambda: limits.test_seconds, limits.test_seconds)
        target_receipt = check(selectors_=current)
        previous_receipt = check(selectors_=old) if old else None
    write_json(stage / "evaluation.json", {"target": target_receipt, "previous": previous_receipt})
    result, _ = score(target_receipt, current)
    previous_pass, failed = score(previous_receipt, old) if previous_receipt else (None, [])
    return {
        "target_passed": result,
        "previous_tests_failed": None if previous_pass is None else not previous_pass,
        "previous_failed_nodes": failed,
        "previous_test_count": len(old),
        "evaluation_status": target_receipt["status"],
        "previous_evaluation_status": previous_receipt["status"] if previous_receipt else None,
    }


def log_progress(label: str, message: str) -> None:
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    print(f"[{stamp}] {label} | {message}", flush=True)


def run_journey(
    folder,
    key,
    arm,
    identity,
    count,
    trial,
    case,
    *,
    seeds,
    limits,
    codex=None,
    binary=None,
    ripgrep=None,
):
    trial_start = time.monotonic()
    endpoint = identity["endpoint"]
    backend = f"port {urlsplit(endpoint).port}" if endpoint else "Codex"
    label = f"{backend} | {case['repo']} | {arm} | trial {trial}"
    log_progress(label, f"started trial ({count} stages)")
    folder.mkdir(parents=True)
    root = folder / "workspace"
    shutil.copytree(seeds / key, root)
    workspace.git(root, lambda: 30, "init", "--quiet", "--template=")
    adapter = None
    if arm in {"opencode", "gatekeeper-opencode"}:
        adapter = realistic_workflows.setup_opencode(folder, key, identity, binary, ripgrep, limits)
    memory = (
        None if arm in {"codex", "opencode"} else Memory(folder / "workspace.sqlite3", root, key)
    )
    thinking = None if codex else identity["native_think"] is not False
    environment = (
        {}
        if codex
        else {
            "GATEKEEPER_LLM_BASE_URL": identity["endpoint"],
            "GATEKEEPER_LLM_MODEL": identity["name"],
            "GATEKEEPER_LLM_PROVIDER": "ollama_http",
        }
    )
    public = []
    for number, task in enumerate(case["stages"][:count], 1):
        stage_start = time.monotonic()
        stage = folder / f"stage_{number:02d}"
        stage_label = f"{label} | {stage.name} | {task['name']}"
        log_progress(stage_label, "started")
        stage.mkdir()
        write_task(root, task, reference=False)
        public.extend(write_tests(root, task, number, all_fixtures=False))
        prompt = (
            f"CodeFlowBench task from {task['problem']}\n\n{task['statement']}\n\n"
            f"Implement {task['name']} in {PACKAGE}/{task['module']}.py. "
            "Keep the earlier tasks working and preserve the test files."
        )
        write_text(stage / "prompt.txt", prompt + "\n")
        clock = workflow.Clock(limits)
        exchanges = []
        try:
            with patch.dict(os.environ, environment):
                if arm in {"codex", "opencode"}:
                    before = run_checks(
                        root, clock.remaining, limits.test_seconds, selectors_=public[-1:]
                    )
                    write_json(stage / "public-before.json", before)
                    outcome = direct_edit(root, stage, prompt, before, clock, codex, adapter)
                else:
                    outcome = checked_stage(
                        root,
                        stage,
                        prompt,
                        public,
                        clock,
                        arm,
                        identity,
                        memory,
                        codex,
                        adapter,
                        exchanges,
                    )
        except workflow.Exhausted:
            outcome = "stage_deadline"
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            outcome = "execution_error"
            write_text(stage / "error.txt", str(exc) + "\n")
        repair_seconds = time.monotonic() - clock.started

        if codex:
            usage = realistic_codex.stage_usage(stage) | {"request_settings_verified": None}
            turns = usage["codex_turns"]
        else:
            usage = stage_usage(stage, identity, arm)
            turns = (
                len(exchanges)
                if arm == "full-gatekeeper"
                else len(list(stage.glob("opencode*.json")))
            )
            if usage["observed_requests"]:
                running = running_model_settings(identity)
                if running["error"]:
                    raise PortUnavailable(running["error"])
                if running["loaded_context"] not in (None, identity["model_context"]) or running[
                    "digest"
                ] not in (None, identity["digest"]):
                    usage["request_settings_verified"] = False
        evaluation = evaluate(root, stage, case["stages"][:number], limits)
        row = {
            "repo": case["repo"],
            "dataset": key,
            "arm": arm,
            "model": identity["name"],
            "thinking": thinking,
            "endpoint": identity["endpoint"],
            "trial": trial,
            "stage": stage.name,
            "task": task["name"],
            "problem": task["problem"],
            "usage": usage,
            "outcome": outcome,
            "model_turns": turns,
            "feedback_turns": sum(exchanges[:turns]),
            "repair_seconds": round(repair_seconds, 3),
            **evaluation,
            "stage_wall_seconds": round(time.monotonic() - stage_start, 3),
            "trial_wall_seconds": round(time.monotonic() - trial_start, 3)
            if number == count
            else None,
        }
        write_json(stage / "result.json", row)
        log_progress(stage_label, f"finished in {row['stage_wall_seconds']:.2f}s | {outcome}")
    log_progress(label, f"finished trial in {time.monotonic() - trial_start:.2f}s")


def token_cell(usage: dict, field: str) -> str:
    value, observed = usage["tokens"][field], usage["observed_tokens"][field]
    if value is not None:
        return f"{value:,}"
    return f"{observed:,}†" if observed is not None else "—"


def summarize(out, rows, *, inputs, stages, model_name):
    groups = defaultdict(list)
    for row in rows:
        groups[row["dataset"]].append(row)
    lines = [
        "# CodeFlowBench workflow comparison",
        "",
        f"Model `{model_name}`.",
        "Earlier tests are rerun after each stage against that workflow's cumulative edits.",
        "Feedback turns include a previous failure report or patch-validation feedback.",
        "Stage wall time includes repair and evaluation. Trial wall time includes workspace setup "
        "and all stages and appears on the last stage.",
        "† marks partial token counts. — indicates unavailable or inapplicable.",
        "",
    ]
    columns = (
        "Workflow",
        "Trial",
        "Thinking",
        "Stage",
        "Task",
        "Target tests",
        "Previous tests failed",
        "Input tokens",
        "Output tokens",
        "Cached input tokens",
        "Total tokens",
        "Model turns",
        "Feedback turns",
        "Stage wall (s)",
        "Trial wall (s)",
        "Outcome",
    )
    for key, case in inputs.items():
        chains = ", ".join(
            f"`{name}`" for name in dict.fromkeys(t["problem"] for t in case["stages"])
        )
        lines.extend(
            [
                f"## {case['repo']}",
                "",
                f"{case['repo_files']:,} tracked files at `{case['commit'][:12]}` · "
                f"{stages[key]} stages · First stage touches 1 source file and has "
                f"{case['stages'][0]['loc']} reference LOC.",
                f"CodeFlowBench chains {chains}.",
                "",
                "| " + " | ".join(columns) + " |",
                "| " + " | ".join(["---"] * len(columns)) + " |",
            ]
        )
        for row in sorted(
            groups[key],
            key=lambda r: (r["model"], str(r["thinking"]), r["trial"], r["arm"], r["stage"]),
        ):
            previous = row["previous_tests_failed"]
            prior = "Unavailable" if row["previous_test_count"] else "—"
            if previous is True:
                prior = f"Yes ({len(row['previous_failed_nodes'])}/{row['previous_test_count']})"
            elif previous is False:
                prior = "No"
            thinking = {True: "On", False: "Off", None: "—"}[row["thinking"]]
            result = {True: "PASS", False: "FAIL", None: "—"}[row["target_passed"]]
            wall = row["trial_wall_seconds"]
            cells = [
                row["arm"],
                str(row["trial"]),
                thinking,
                str(int(row["stage"].split("_")[-1])),
                f"`{row['task']}`",
                result,
                prior,
                *(token_cell(row["usage"], field) for field in TOKEN_COLUMNS),
                str(row["model_turns"]),
                str(row["feedback_turns"]),
                f"{row['stage_wall_seconds']:.2f}",
                f"{wall:.2f}" if wall is not None else "—",
                row["outcome"],
            ]
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")
    write_text(out / "comparison.md", "\n".join(lines))


def run_codex(out, manifest, journey, render):
    rows, pending = [], {}
    name = manifest["models"][0]
    identity = {"name": name, "endpoint": None}
    stages = {key: case["length"] for key, case in manifest["inputs"].items()}

    def publish():
        rows.sort(key=lambda row: (row["dataset"], row["trial"], row["arm"], row["stage"]))
        write_json(out / "results.json", rows)
        render(out, rows, stages=stages)

    for trial in range(1, manifest["trials"] + 1):
        for key, case in manifest["inputs"].items():
            for arm in CODEX_ARMS:
                folder = out / f"trial-{trial:03d}" / key / arm
                job = {"dataset": key, "arm": arm, "trial": trial}
                if (folder / COMPLETE).is_file():
                    rows.extend(read_journey(folder, name, None, job, case["length"]))
                else:
                    pending[folder] = job
    publish()
    for folder, job in pending.items():
        key = job["dataset"]
        case = manifest["inputs"][key]
        archive_interrupted(out, folder)
        journey(folder, key, job["arm"], identity, case["length"], job["trial"], case)
        result = read_journey(folder, name, None, job, case["length"])
        write_json(folder / COMPLETE, {"stages": case["length"], "endpoint": None})
        rows.extend(result)
        publish()


def run(args, plan, rows, limits):
    out = campaign_directory(args.out.resolve() / "codeflowbench" / args.mode, resume=args.resume)
    seeds = out / "inputs"
    with (out / ".campaign.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = out / "manifest.json"
        sweep_lock = args.out.resolve().parent / ".codeflowbench-repos.lock"
        with sweep_lock.open("a") if args.distinct_repos else nullcontext() as selection_lock:
            if selection_lock is not None:
                fcntl.flock(selection_lock, fcntl.LOCK_EX)
            excluded = excluded_repositories(args, path)
            if path.is_file():
                manifest = json.loads(path.read_text(encoding="utf-8"))
                changed = [key for key, value in plan.items() if manifest.get(key) != value]
                if changed:
                    raise ValueError(f"Resume settings changed for {', '.join(changed)}")
                overlaps = {
                    case["repo"]
                    for case in manifest["inputs"].values()
                    if case["repo"].casefold() in excluded
                }
                if overlaps:
                    repositories = ", ".join(sorted(overlaps))
                    raise ValueError(
                        f"Saved selection overlaps with other campaigns for {repositories}"
                    )
                if any(
                    case["stages"][0]["loc"] >= FIRST_STAGE_LOC_LIMIT
                    for case in manifest["inputs"].values()
                ):
                    raise ValueError("Saved selection includes a first stage of 10 or more lines")
                if any(not (seeds / key).is_dir() for key in manifest["inputs"]):
                    raise ValueError(f"A saved repository workspace is missing under {seeds}")
            else:
                seeds.mkdir(exist_ok=True)
                cases = prepare_cases(args, rows, seeds, limits, excluded=excluded)
                manifest = plan | {"inputs": cases, "model_identity": {}, "errors": {}}
            manifest["ports"] = list(args.ports) if args.mode == "local" else []
            write_json(path, manifest)
        render = partial(summarize, inputs=manifest["inputs"], model_name=manifest["models"][0])
        print(f"Campaign output: {out}", flush=True)
        if args.mode == "codex":
            codex = realistic_codex.Codex(
                Path(plan["binary"]), plan["models"][0], args.reasoning_effort
            )
            journey = partial(run_journey, seeds=seeds, limits=limits, codex=codex)
            run_codex(out, manifest, journey, render)
        else:
            journey = partial(
                run_journey,
                seeds=seeds,
                limits=limits,
                binary=Path(plan["binary"]),
                ripgrep=Path(plan["ripgrep"]),
            )
            realistic_campaign.run_campaign(
                out,
                manifest,
                journey,
                lambda: None,
                render,
                lock=realistic_campaign._WorkerLock(lock.fileno()),
            )
    print(f"Results saved to {out / 'comparison.md'}", flush=True)


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=("codex", "local"))
    parser.add_argument(
        "--out", type=Path, default=REPO_ROOT / "gatekeeper-graph/out/synthetic-matrix-qwen"
    )
    parser.add_argument("--resume", action="store_true", help="reuse completed trials")
    parser.add_argument("--model", help="Codex model or Ollama tag for the selected mode")
    thinking = parser.add_mutually_exclusive_group()
    thinking.add_argument(
        "--thinking",
        action=argparse.BooleanOptionalAction,
        help="enable or disable local model thinking (default: off)",
    )
    thinking.add_argument(
        "--both-thinking", action="store_true", help="run local mode with thinking on and off"
    )
    parser.add_argument("--trials", type=positive_int, default=3)
    parser.add_argument(
        "--stages", type=positive_int, default=5, help="CodeFlowBench tasks per repository"
    )
    parser.add_argument(
        "--ports", nargs="+", type=positive_int, default=(11437, 11438), metavar="PORT"
    )
    parser.add_argument(
        "--repos", type=positive_int, default=2, help="number of distinct repositories"
    )
    parser.add_argument(
        "--distinct-repos",
        action="store_true",
        help="reserve each repo for one campaign under the same --out parent",
    )
    parser.add_argument(
        "--exclude-repos-from",
        action="append",
        type=Path,
        default=[],
        metavar="PATH",
        help="exclude repos from a prior CodeFlowBench sweep, campaign, or manifest (repeatable)",
    )
    parser.add_argument("--dataset", type=Path, default=REPO_ROOT / "codeflowbench_repo.json")
    parser.add_argument(
        "--repo-stats",
        type=Path,
        default=REPO_ROOT / "codeflowbench_filtered/repo_stats_cache.json",
    )
    parser.add_argument("--inputs", type=Path, help="use clean local checkouts named owner__repo")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate fixtures and repository selection without model calls",
    )
    parser.add_argument("--codex-bin", default="codex")
    parser.add_argument("--opencode-bin", default="opencode")
    parser.add_argument("--reasoning-effort", default=realistic_codex.DEFAULT_EFFORT)
    args = parser.parse_args()
    if args.mode == "codex" and (args.both_thinking or args.thinking is not None):
        parser.error("--thinking, --no-thinking, and --both-thinking require --mode local")
    if max(args.ports) > 65535 or len(set(args.ports)) != len(args.ports):
        parser.error("--ports requires distinct port numbers from 1 to 65535")
    local = args.mode == "local"
    limits = workflow.Limits(total_seconds=TIMEOUT, test_seconds=90, model_tokens=0)
    try:
        dataset = args.dataset.read_bytes()
        rows = json.loads(dataset.decode("utf-8-sig"))
        plan = {
            "benchmark": "codeflowbench",
            "schema_version": 1,
            "mode": args.mode,
            "models": [args.model or ("qwen3:14b-8k" if local else realistic_codex.DEFAULT_MODEL)],
            "arms": list(ARMS if local else CODEX_ARMS),
            "thinking_modes": ([True, False] if args.both_thinking else [args.thinking is True])
            if local
            else [],
            "trials": args.trials,
            "stages": args.stages,
            "repos": args.repos,
            "dataset_sha256": hashlib.sha256(dataset).hexdigest(),
            "limits": asdict(limits),
        }
        if sys.platform != "darwin" or not SANDBOX.is_file():
            raise ValueError("CodeFlowBench checks require macOS sandbox-exec")
        with TemporaryDirectory(prefix="codeflow-sandbox-") as temporary:
            root = Path(temporary).resolve()
            subprocess.run(
                sandbox_command([sys.executable, "-I", "-B", "-c", "pass"], readable=(root,)),
                cwd=root,
                env={"PATH": os.defpath},
                check=True,
                timeout=5,
            )
        if args.inputs and not args.inputs.is_dir():
            raise ValueError(f"Local checkout directory does not exist at {args.inputs}")
        if args.dry_run:
            current = args.out.resolve() / "codeflowbench" / args.mode / "manifest.json"
            excluded = excluded_repositories(args, current if args.resume else None)
            with TemporaryDirectory(prefix="codeflow-selection-") as temporary:
                cases = prepare_cases(
                    args, rows, Path(temporary).resolve(), limits, excluded=excluded
                )
            selection = {
                key: {
                    **case,
                    "stages": [task["name"] for task in case["stages"]],
                    "first_stage_loc": case["stages"][0]["loc"],
                }
                for key, case in cases.items()
            }
            print(
                json.dumps(
                    plan | {"inputs": selection, "ports": list(args.ports) if local else []},
                    indent=2,
                )
            )
            return 0
        binary = shutil.which(args.opencode_bin if local else args.codex_bin)
        if binary is None:
            raise ValueError(f"Cannot find the {'OpenCode' if local else 'Codex'} CLI")
        plan["binary"] = str(Path(binary).resolve())
        if local:
            plan["ripgrep"] = str(find_ripgrep(None))
        else:
            version = subprocess.check_output([binary, "--version"], text=True, timeout=10).strip()
            plan.update(reasoning_effort=args.reasoning_effort, codex_version=version)
        run(args, plan, rows, limits)
    except KeyboardInterrupt:
        print("Interrupted. Completed trials can be resumed with --resume.", file=sys.stderr)
        return 130
    except InsufficientRepositories as exc:
        if args.distinct_repos:
            parser.exit(3, f"Campaign skipped | {exc}\n")
        parser.exit(1, f"Campaign stopped | {exc}\n")
    except (
        OSError,
        ValueError,
        KeyError,
        RuntimeError,
        subprocess.SubprocessError,
        httpx.HTTPError,
    ) as exc:
        parser.exit(1, f"Campaign stopped | {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
