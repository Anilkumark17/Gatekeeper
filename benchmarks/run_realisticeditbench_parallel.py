"""Compare three repair workflows on filtered RealisticEditBench instances."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from contextlib import suppress
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.evaluator.isolation import sandbox_command
from benchmarks.evaluator.realistic_campaign import (
    campaign_plan,
    comparison_parser,
    run_cli_campaign,
)
from benchmarks.evaluator.realistic_check import django_node
from benchmarks.evaluator.realistic_workflows import (
    gatekeeper_stage,
    plain_opencode,
    setup_opencode,
    wrapped_proposal,
)
from benchmarks.run_synthetic_pipeline import (
    REPO_ROOT,
    TIMEOUT,
    PortUnavailable,
    native_proposer,
    running_model_settings,
    stage_cells,
    stage_usage,
    write_json,
    write_text,
)

# isort: split
from gatekeeper_graph.failure import model, runner, workflow, workspace
from gatekeeper_graph.memory.graph import Memory

LENGTHS = (3, 4, 5, 6)
REPOS = ("django/django", "sympy/sympy")
TEST_DEPS = (
    "asgiref>=3.9,<4",
    "sqlparse>=0.5,<0.6",
    "mpmath>=1.1,<1.4",
    "pytest>=8,<9",
    "hypothesis>=6,<7",
)
CHECK_SCRIPT = Path(__file__).with_name("evaluator") / "realistic_check.py"
PYTEST_BOOTSTRAP = Path(runner.__file__).with_name("_check.py")
PASS = {"setup": "passed", "call": "passed", "teardown": "passed"}


def supported_sources(case: dict) -> bool:
    package = case["repo"].split("/")[-1]
    paths = case["modified_files"]
    files = dict.fromkeys(paths, ("", 0))
    return bool(paths) and all(
        path.startswith(f"{package}/")
        and workspace.public_path(path)
        and workspace.source_path(path, files, set())
        for path in paths
    )


def select_cases(directory: Path, lengths: tuple[int, ...]) -> dict[str, dict]:
    cases = {}
    for length in lengths:
        rows = json.loads((directory / f"len_{length}.json").read_text(encoding="utf-8"))
        for repo in REPOS:
            case = next(
                (row for row in rows if row["repo"] == repo and supported_sources(row)), None
            )
            if case is None:
                raise ValueError(
                    f"No compatible length-{length} instance for {repo} in {directory}"
                )
            key = case["instance_id"]
            if not re.fullmatch(r"[\w.-]+-pull-\d+", key) or not re.fullmatch(
                r"[a-f0-9]{40}",
                case["base_commit"],
            ):
                raise ValueError(
                    f"Invalid instance ID or base commit for {repo} at length {length}"
                )
            if (
                key in cases
                or case["num_stages"] != length
                or len(case["stages"]) != length
                or not all(case[field] for field in ("test_patch", "fail_to_pass", "pass_to_pass"))
            ):
                raise ValueError(f"Incomplete or duplicate benchmark instance {key}")
            cases[key] = case
    return cases


def case_metadata(case: dict) -> dict:
    return {
        "repo": case["repo"],
        "base_commit": case["base_commit"],
        "length": case["num_stages"],
        "stage_locs": case["stage_locs"],
        "url": case["url"],
        "sha256": hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest(),
    }


def selectors(case: dict, field: str) -> list[str]:
    names = case[field]
    if case["repo"] == "django/django":
        names = [django_node(label.partition(" (")[2].removesuffix(")")) for label in names]
    return list(dict.fromkeys(names))


def apply_patch(root: Path, diff: str, remaining) -> None:
    workspace.git(
        root,
        remaining,
        "apply",
        "--whitespace=nowarn",
        "--recount",
        "--unidiff-zero",
        "-",
        stdin=(diff.rstrip("\n") + "\n").encode(),
        standalone=True,
    )


def advance_prefix(root: Path, case: dict, index: int) -> None:
    for diff in case["stages"][index]["patches"]:
        apply_patch(root, diff, lambda: TIMEOUT)


def check_project(
    python: Path,
    case: dict,
    original: Path,
    remaining,
    timeout: float,
    *,
    selectors_: list[str] | None = None,
    argv=None,
    expect=None,
) -> dict:
    if argv or not selectors_:
        raise ValueError("RealisticEditBench checks require repository test selectors")
    with TemporaryDirectory(prefix="realistic-tests-", dir=original.parent) as temporary:
        root = Path(temporary) / "checkout"
        shutil.copytree(original, root, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        apply_patch(root, case["test_patch"], remaining)
        runtime = root / ".benchmark-runtime"
        runtime.mkdir()
        receipt = runtime / "outcomes.json"
        env = {
            "PATH": os.defpath,
            "HOME": str(runtime),
            "TMPDIR": str(runtime),
            "XDG_CACHE_HOME": str(runtime),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "NO_COLOR": "1",
            "PYTHONHASHSEED": "0",
        }
        command = sandbox_command(
            [
                str(python),
                "-I",
                "-B",
                str(CHECK_SCRIPT),
                case["repo"].split("/")[-1],
                str(receipt),
                str(PYTEST_BOOTSTRAP),
                *selectors_,
            ],
            readable=(root, python.parent.parent),
            writable=(root,),
            executables=(python, CHECK_SCRIPT, PYTEST_BOOTSTRAP),
        )
        result = runner.execute(command, root, env, min(remaining(), timeout))
        evidence = {}
        if receipt.is_file() and not receipt.is_symlink() and not runtime.is_symlink():
            with suppress(OSError, ValueError):
                evidence = json.loads(receipt.read_text(encoding="utf-8"))
        output = result.output.replace(str(root) + "/", "").replace(str(root), ".")
    collected, tests = evidence.get("collected", []), evidence.get("results", {})
    status = "execution_error"
    if result.error == "timeout":
        status = "timeout"
    elif not result.error and set(selectors_) == set(collected) and tests:
        if result.returncode == 0:
            status = "passed"
        elif result.returncode == 1:
            status = "failed"
    match = runner._ERROR.search(output)
    return {
        "status": status,
        "command": selectors_,
        "exit_code": result.returncode,
        "output": output,
        "signature": (expect if expect in output else None)
        if expect
        else (match[1] if match else None),
        "tests": tests,
        "collected": collected,
        "seconds": result.seconds,
        "error": result.error,
    }


def score(run: dict, nodes: list[str]) -> bool | None:
    if run["status"] in {"execution_error", "timeout"}:
        return None
    return all(run["tests"].get(node) == PASS for node in nodes)


def fetch_seed(destination: Path, case: dict) -> None:
    commit = case["base_commit"]
    if not destination.is_dir():
        with TemporaryDirectory(prefix="checkout-", dir=destination.parent) as temporary:
            root = Path(temporary) / "seed"
            root.mkdir()
            workspace.git(root, lambda: 30, "init", "--quiet", "--template=")
            subprocess.run(
                [
                    "git",
                    "fetch",
                    "--quiet",
                    "--depth=1",
                    f"https://github.com/{case['repo']}.git",
                    commit,
                ],
                cwd=root,
                check=True,
                timeout=300,
            )
            workspace.git(root, lambda: 30, "checkout", "--quiet", "--detach", "FETCH_HEAD")
            root.rename(destination)
    actual = workspace.git(destination, lambda: 30, "rev-parse", "HEAD").decode().strip()
    dirty = workspace.git(destination, lambda: 30, "status", "--porcelain", "--untracked-files=all")
    if actual != commit or dirty:
        raise ValueError(f"Seed checkout differs from the requested revision at {destination}")


def prepare(out: Path, limits: workflow.Limits, *, cases: dict[str, dict]) -> None:
    inputs = out / "inputs"
    inputs.mkdir(exist_ok=True)
    python = inputs / "env/bin/python"
    if not (inputs / "test-environment.json").is_file():
        uv = shutil.which("uv")
        if not uv:
            raise FileNotFoundError("uv is required to create the benchmark test environment")
        subprocess.run(
            [uv, "venv", "--allow-existing", "--python", sys.executable, str(python.parent.parent)],
            check=True,
            timeout=120,
        )
        subprocess.run(
            [uv, "pip", "install", "--python", str(python), *TEST_DEPS], check=True, timeout=300
        )
        installed = subprocess.check_output(
            [uv, "pip", "freeze", "--python", str(python)], text=True, timeout=30
        )
        write_json(inputs / "test-environment.json", installed.splitlines())

    for key, case in cases.items():
        seed = inputs / key
        fetch_seed(seed, case)
        report = inputs / f"{key}-reference.json"
        if report.is_file() and json.loads(report.read_text(encoding="utf-8")).get("passed"):
            continue
        targets = selectors(case, "fail_to_pass")
        regressions = selectors(case, "pass_to_pass")
        nodes = list(dict.fromkeys(targets + regressions))
        print(f"Reference checks | {key}", flush=True)
        with TemporaryDirectory(prefix="reference-", dir=inputs) as temporary:
            root = Path(temporary) / "checkout"
            shutil.copytree(seed, root, ignore=shutil.ignore_patterns(".git"))
            for index in range(case["num_stages"]):
                advance_prefix(root, case, index)
            result = check_project(
                python,
                case,
                root,
                lambda: limits.test_seconds,
                limits.test_seconds,
                selectors_=nodes,
            )
        passed = score(result, nodes) is True
        write_json(report, {"passed": passed, **result})
        if not passed:
            raise ValueError(f"Reference checks did not pass for {key}. See {report}")


def task_prompt(case: dict, prefix: int, prior: str) -> str:
    issue = model.task_context(case["description"] or case["pr_description"] or "")
    prompt = (
        "Complete the remaining production-code edits for this pull request. "
        "Preserve behavior outside the requested change and leave the test files intact.\n\n"
        f"{case['title']}\n\n{issue}\n\n"
        f"This checkout already contains {prefix} of {case['num_stages']} reference edits."
    )
    if prior:
        prompt += f"\n\nPrior edits already applied\n```diff\n{prior.rstrip()}\n```"
    return prompt


def repair(
    root,
    stage,
    case,
    prompt,
    targets,
    regressions,
    public_check,
    arm,
    identity,
    adapter,
    limits,
    before,
) -> dict:
    if score(before, targets) is True:
        return {"public_passed": True, "termination_reason": "already_passes"}
    target = next(
        (node for node in targets if "failed" in before["tests"].get(node, {}).values()), None
    )
    if target is None or before["status"] != "failed":
        return {"public_passed": False, "termination_reason": f"test_{before['status']}"}
    passing_regressions = [node for node in regressions if before["tests"].get(node) == PASS]
    public = [*passing_regressions[:8], target]
    package = case["repo"].split("/")[-1]
    options = [
        package,
        "tests",
        "conftest.py",
        "README.md",
        "README.rst",
        "pyproject.toml",
        "pytest.ini",
    ]
    scope = [path for path in options if (root / path).exists()]
    clock = workflow.Clock(limits)
    if arm == "opencode":
        assert adapter is not None
        return plain_opencode(
            root,
            stage,
            prompt,
            public,
            adapter,
            clock,
            scope=scope,
            check=public_check,
            before=before,
        )
    memory = Memory(stage / "workspace.sqlite3", root, case["instance_id"])
    if arm == "full-gatekeeper":
        proposer = partial(
            native_proposer,
            thinking=identity["native_think"],
            ssh_port=urlsplit(identity["endpoint"]).port,
            request_log=stage / "native-requests.ndjson",
            remaining=clock.remaining,
        )
    else:
        assert adapter is not None
        proposer = partial(wrapped_proposal, root, stage, adapter, clock, scope)
    model_env = {
        "GATEKEEPER_LLM_BASE_URL": identity["endpoint"],
        "GATEKEEPER_LLM_MODEL": identity["name"],
        "GATEKEEPER_LLM_PROVIDER": "ollama_http",
    }
    with patch.dict(os.environ, model_env):
        return gatekeeper_stage(
            root,
            stage,
            prompt,
            public,
            memory,
            clock,
            proposer=proposer,
            scope=scope,
            check=public_check,
        )


def run_journey(
    folder: Path,
    key: str,
    arm: str,
    identity: dict,
    stages: int,
    trial: int,
    expected: dict,
    *,
    binary: Path,
    ripgrep: Path,
    limits: workflow.Limits,
    cases: dict[str, dict],
    inputs: Path,
) -> None:
    case = cases[key]
    if expected != case_metadata(case):
        raise ValueError(f"Benchmark inputs changed for {key}")
    targets, regressions = selectors(case, "fail_to_pass"), selectors(case, "pass_to_pass")
    nodes = list(dict.fromkeys(targets + regressions))
    public_check = partial(check_project, inputs / "env/bin/python", case)
    thinking = identity["native_think"] is not False
    folder.mkdir(parents=True)
    adapter = None
    if arm != "full-gatekeeper":
        adapter = setup_opencode(folder, key, identity, binary, ripgrep, limits)
    with TemporaryDirectory(prefix="realistic-journey-", dir=folder) as temporary:
        prefix_root = Path(temporary) / "prefix"
        shutil.copytree(inputs / key, prefix_root, symlinks=True)
        for prefix in range(stages):
            stage = folder / f"stage_{prefix + 1:02d}"
            stage.mkdir()
            root = Path(temporary) / "workspace"
            shutil.copytree(prefix_root, root, symlinks=True)
            prior = workspace.git(root, lambda: 30, "diff", "HEAD", "--no-ext-diff").decode()
            if prior:
                workspace.git(root, lambda: 30, "add", "--update")
            prompt = task_prompt(case, prefix, prior)
            write_text(stage / "prompt.txt", prompt + "\n")
            label = f"{key} | {arm} | trial {trial} | {stage.name} | {prefix} prior edits"
            print(f"{label} | started on {identity['endpoint']}", flush=True)
            before = public_check(
                root, lambda: limits.test_seconds, limits.test_seconds, selectors_=nodes
            )
            write_json(stage / "before.json", before)
            started = time.monotonic()
            try:
                result = repair(
                    root,
                    stage,
                    case,
                    prompt,
                    targets,
                    regressions,
                    public_check,
                    arm,
                    identity,
                    adapter,
                    limits,
                    before,
                )
            except workflow.Exhausted as exc:
                result = {
                    "public_passed": False,
                    "termination_reason": "stage_deadline",
                    "detail": str(exc),
                }
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                result = {
                    "public_passed": False,
                    "termination_reason": "execution_error",
                    "detail": str(exc),
                }
            repair_seconds = time.monotonic() - started
            usage = stage_usage(stage, identity, arm)
            running = running_model_settings(identity) if usage["observed_requests"] else None
            if running and running["error"]:
                raise PortUnavailable(running["error"])
            if running and (
                running["loaded_context"] not in (None, identity["model_context"])
                or running["digest"] not in (None, identity["digest"])
            ):
                usage["request_settings_verified"] = False
            diff = workspace.git(root, lambda: 30, "diff", "--no-ext-diff").decode()
            after = before
            evaluation_seconds = 0.0
            if diff:
                write_text(stage / "response.diff", diff)
                after = public_check(
                    root, lambda: limits.test_seconds, limits.test_seconds, selectors_=nodes
                )
                evaluation_seconds = after["seconds"]
            write_json(stage / "evaluation.json", after)
            row = {
                "model": identity["name"],
                "dataset": key,
                "repo": case["repo"],
                "arm": arm,
                "endpoint": identity["endpoint"],
                "trial": trial,
                "stage": stage.name,
                "thinking": thinking,
                "chain_length": case["num_stages"],
                "prior_edits": prefix,
                "input_sha256": expected["sha256"],
                **result,
                "stage_hidden_passed": score(after, targets),
                "all_suites_passed": score(after, nodes),
                "repair_seconds": round(repair_seconds, 3),
                "hidden_evaluation_seconds": round(evaluation_seconds, 3),
                "usage": usage,
                "running_model": running,
                "reported_tokens": usage["tokens"]["total_tokens"],
            }
            write_json(stage / "result.json", row)
            print(
                f"{label} | {row['termination_reason']} | {repair_seconds:.1f}s repair", flush=True
            )
            shutil.rmtree(root)
            if prefix + 1 < stages:
                advance_prefix(prefix_root, case, prefix)


def summarize(out: Path, rows: list[dict], *, stages: dict[str, int]) -> None:
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["dataset"]].append(row)
    lines = [
        "# RealisticEditBench comparison",
        "",
        "Each stage starts with the listed number of reference edits. "
        "All tests covers the dataset's fail-to-pass and pass-to-pass tests. "
        "— means unavailable. † marks a partial token count.",
    ]
    columns = (
        "Model",
        "Workflow",
        "Trial",
        "Thinking",
        "Prior edits",
        "Public pass",
        "Targets pass",
        "All tests pass",
        "Repair time (s)",
        "Input tokens",
        "Output tokens",
        "Cached tokens",
        "Total tokens",
        "Termination reason",
    )
    for key in stages:
        lines += [
            "",
            f"## {key} · {stages[key]} stages",
            "",
            "| " + " | ".join(columns) + " |",
            "| " + " | ".join(["---"] * len(columns)) + " |",
        ]
        for row in grouped[key]:
            cells = (
                f"`{row['model']}`",
                row["arm"],
                str(row["trial"]),
                "On" if row["thinking"] else "Off",
                str(row["prior_edits"]),
                *stage_cells(row),
            )
            lines.append("| " + " | ".join(cells) + " |")
    write_text(out / "comparison.md", "\n".join(lines) + "\n")


def main() -> int:
    parser = comparison_parser(__doc__, LENGTHS)
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=REPO_ROOT / "realisticeditbench_filtered",
        help="directory containing the filter's len_N.json outputs",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="print selected instances without running them"
    )
    args = parser.parse_args()
    try:
        cases = select_cases(args.dataset_dir, (args.stages,) if args.stages else LENGTHS)
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    metadata = {key: case_metadata(case) for key, case in cases.items()}
    plan = campaign_plan(parser, args, metadata)
    plan["test_dependencies"] = list(TEST_DEPS)
    if args.dry_run:
        print(
            json.dumps(
                {
                    "instances": metadata,
                    "models": plan["models"],
                    "arms": plan["arms"],
                    "trials": plan["trials"] or 1,
                    "thinking_modes": plan["thinking_modes"],
                },
                indent=2,
            )
        )
        return 0

    return run_cli_campaign(
        parser,
        args,
        plan,
        prepare=partial(prepare, cases=cases),
        journey=partial(run_journey, cases=cases),
        render=summarize,
    )


if __name__ == "__main__":
    raise SystemExit(main())
