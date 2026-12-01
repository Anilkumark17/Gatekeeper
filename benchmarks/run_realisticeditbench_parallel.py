"""Compare three repair workflows on filtered RealisticEditBench instances."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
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
DISTINCT_CASES = {
    3: ("django__django-pull-20471", "sphinx-doc__sphinx-pull-13391"),
    4: ("sympy__sympy-pull-28869", "django__django-pull-18979"),
    5: ("sphinx-doc__sphinx-pull-13798", "sympy__sympy-pull-27422"),
    6: ("pylint-dev__pylint-pull-10546", "django__django-pull-19602"),
}
EXTRA_TEST_DEPS = {
    "sphinx-doc/sphinx": (
        "sphinx>=8.2,<8.3", "html5lib", "defusedxml", "typing-extensions",
    ),
    "pylint-dev/pylint": ("pylint>=3.3,<3.4",),
    "matplotlib/matplotlib": (
        "numpy>=1.26,<2.3", "contourpy", "cycler", "fonttools", "kiwisolver",
        "packaging", "pillow", "pyparsing", "python-dateutil", "setuptools",
    ),
    "scikit-learn/scikit-learn": ("numpy>=1.26,<2.3", "scipy", "joblib", "threadpoolctl"),
    "astropy/astropy": (
        "numpy>=1.26,<2.3", "astropy-iers-data", "pyerfa", "pyyaml",
        "pytest-astropy", "packaging", "matplotlib>=3.10,<3.11",
    ),
    "pydata/xarray": (
        "numpy>=1.26,<2.3", "pandas>=2.2,<3", "packaging", "scipy",
        "dask[array]", "bottleneck", "numbagg", "cftime", "flox", "sparse",
    ),
}
ARTIFACT_PROJECTS = {"matplotlib/matplotlib", "scikit-learn/scikit-learn", "astropy/astropy", "pydata/xarray"}
# These additions can be installed on resume without rewriting existing campaign manifests.
ADDITIONAL_TEST_DEPS = {
    "sphinx-doc/sphinx": {"cython": "Cython>=3.0,<4", "setuptools": "setuptools"},
    "pydata/xarray": {"numexpr": "numexpr>=2.10,<3"},
}
TEST_INSTALL_TIMEOUT = 1800
SEED_FETCH_TIMEOUT = 1800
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
XFAIL = {**PASS, "call": "xfail"}
XPASS = {**PASS, "call": "xpass"}


def source_package(case: dict) -> str:
    return {
        "matplotlib/matplotlib": "lib/matplotlib",
        "scikit-learn/scikit-learn": "sklearn",
    }.get(case["repo"], case["repo"].split("/")[-1])


def supported_sources(case: dict) -> bool:
    package = source_package(case)
    paths = case["modified_files"]
    files = dict.fromkeys(paths, ("", 0))
    return bool(paths) and all(
        path.startswith(f"{package}/")
        and workspace.public_path(path)
        and workspace.source_path(path, files, set())
        for path in paths
    )


def select_cases(
    directory: Path, lengths: tuple[int, ...], *, distinct_repos: bool = False,
    case_ids: dict[int, tuple[str, ...]] | None = None,
) -> dict[str, dict]:
    cases = {}
    for length in lengths:
        rows = json.loads((directory / f"len_{length}.json").read_text(encoding="utf-8"))
        fixed = DISTINCT_CASES if distinct_repos else case_ids
        selected = fixed[length] if fixed is not None else REPOS
        field = "instance_id" if fixed is not None else "repo"
        for name in selected:
            case = next(
                (row for row in rows if row[field] == name and supported_sources(row)), None
            )
            if case is None:
                raise ValueError(
                    f"No compatible length-{length} instance for {name} in {directory}"
                )
            key = case["instance_id"]
            if not re.fullmatch(r"[\w.-]+-pull-\d+", key) or not re.fullmatch(
                r"[a-f0-9]{40}",
                case["base_commit"],
            ):
                raise ValueError(
                    f"Invalid instance ID or base commit for {name} at length {length}"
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


def truncated_node(node: str) -> bool:
    return "[" in node and not node.endswith("]")


def stage_selectors(inputs: Path, case: dict) -> tuple[list[str], list[str], frozenset[str]]:
    report = inputs / f"{case['instance_id']}-reference.json"
    reference = json.loads(report.read_text(encoding="utf-8"))
    resolved = reference.get("resolved_selectors")
    if resolved is None:
        resolved = [selectors(case, "fail_to_pass"), selectors(case, "pass_to_pass")]
    targets, regressions = resolved
    return targets, regressions, frozenset(reference.get("expected_failures", ()))


def apply_patch(root: Path, diff: str, remaining) -> None:
    args = ("apply", "--whitespace=nowarn", "--unidiff-zero")
    options = {"stdin": (diff.rstrip("\n") + "\n").encode(), "standalone": True}
    # Trust the hunk headers first. Some staged diffs have extra blank separators.
    try:
        workspace.git(root, remaining, *args, "-", **options)
    except workflow.Exhausted:
        raise
    except ValueError as original:
        try:
            workspace.git(root, remaining, *args, "--recount", "-", **options)
        except workflow.Exhausted:
            raise
        except ValueError as retry:
            raise original from retry


def advance_prefix(root: Path, case: dict, index: int) -> None:
    for diff in case["stages"][index]["patches"]:
        apply_patch(root, diff, lambda: TIMEOUT)


def test_artifacts(inputs: Path, case: dict) -> Path:
    name = case["instance_id"]
    if case["repo"] == "matplotlib/matplotlib":
        name += "-pybind11-2"
    return inputs / "native-test-artifacts" / name


def build_test_artifacts(inputs: Path, seed: Path, case: dict) -> None:
    destination = test_artifacts(inputs, case)
    if case["repo"] not in ARTIFACT_PROJECTS or destination.is_dir():
        return
    destination.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="native-build-", dir=destination.parent) as temporary:
        scratch = Path(temporary)
        source = scratch / "source"
        shutil.copytree(seed, source, symlinks=True)
        target = scratch / "installed"
        env = {**os.environ, "SETUPTOOLS_SCM_PRETEND_VERSION": case["version"]}
        print(f"Building test artifacts | {case['instance_id']}", flush=True)
        build_options = []
        if case["repo"] == "matplotlib/matplotlib":
            # This revision relies on pybind11 2.x distinguishing int and float in std::variant.
            constraints = scratch / "build-constraints.txt"
            constraints.write_text("pybind11<3\n", encoding="utf-8")
            build_options = ["--build-constraints", str(constraints)]
        subprocess.run(
            [
                "uv", "pip", "install", "--python", sys.executable,
                "--no-deps", "--target", str(target), *build_options, str(source),
            ],
            check=True,
            env=env,
            timeout=1800,
        )
        package = source_package(case)
        artifacts = scratch / "artifacts"
        if case["repo"] == "pydata/xarray":
            # Discover the Dask chunk manager while importing code from the tested checkout.
            (metadata,) = target.glob("xarray-*.dist-info")
            shutil.copytree(metadata, artifacts / metadata.name)
            artifacts.rename(destination)
            return
        (artifacts / package).mkdir(parents=True)
        installed = target / Path(package).name
        extensions = list(installed.rglob("*.so"))
        if not extensions:
            raise ValueError(f"No native extensions were built for {case['instance_id']}")
        for file in extensions + list(installed.rglob("*.dylib")) + [
            installed / "_version.py", installed / "version.py",
        ]:
            if file.is_file():
                output = artifacts / package / file.relative_to(installed)
                output.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(file, output)
        artifacts.rename(destination)


def check_project(
    python: Path,
    case: dict,
    original: Path,
    remaining,
    timeout: float,
    *,
    selectors_: list[str] | None = None,
    collect_only: bool = False,
    argv=None,
    expect=None,
) -> dict:
    if argv or not selectors_:
        raise ValueError("RealisticEditBench checks require repository test selectors")
    with TemporaryDirectory(prefix="realistic-tests-", dir=original.parent) as temporary:
        root = Path(temporary) / "checkout"
        shutil.copytree(original, root, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        if case["repo"] in ARTIFACT_PROJECTS:
            shutil.copytree(test_artifacts(python.parents[2], case), root, dirs_exist_ok=True)
        apply_patch(root, case["test_patch"], remaining)
        runtime = root / ".benchmark-runtime"
        runtime.mkdir()
        receipt = runtime / "outcomes.json"
        env = {
            "PATH": os.pathsep.join((str(python.parent), os.defpath)),
            "HOME": str(runtime),
            "TMPDIR": str(runtime),
            "XDG_CACHE_HOME": str(runtime),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "NO_COLOR": "1",
            "PYTHONHASHSEED": "0",
        }
        readable = (root, python.parent.parent, Path(sysconfig.get_path("include")))
        if case["repo"] == "scikit-learn/scikit-learn":
            readable += (Path("/opt/homebrew/opt/libomp/lib/libomp.dylib"),)
        command = sandbox_command(
            [
                str(python),
                "-I",
                "-B",
                str(CHECK_SCRIPT),
                case["repo"].split("/")[-1],
                str(receipt),
                str(PYTEST_BOOTSTRAP),
                *(["--collect-only"] if collect_only else []),
                *selectors_,
            ],
            readable=readable,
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


def score(run: dict, nodes: list[str], expected_failures: frozenset[str] = frozenset()) -> bool | None:
    if run["status"] in {"execution_error", "timeout"}:
        return None
    for node in nodes:
        outcomes = run["tests"].get(node)
        if outcomes == PASS or (node in expected_failures and outcomes in (XFAIL, XPASS)):
            continue
        return False
    return True


def resolve_selectors(check, targets: list[str], regressions: list[str]) -> tuple[list[str], list[str]]:
    partials = list(dict.fromkeys(node for node in targets + regressions if truncated_node(node)))
    if not partials:
        return targets, regressions
    functions = list(dict.fromkeys(node.partition("[")[0] for node in partials))
    result = check(selectors_=functions, collect_only=True)
    if result["exit_code"] != 0 or result["error"] or not result["collected"]:
        raise ValueError(f"Could not collect benchmark test IDs for {functions}\n{result['output']}")
    matches = {}
    for node in partials:
        # The dataset stores the portion of these IDs before the first space.
        matches[node] = [exact for exact in result["collected"] if exact.startswith(f"{node} ")]
        if not matches[node]:
            raise ValueError(f"No collected test ID matches the benchmark selector {node}")

    def expand(nodes):
        return list(dict.fromkeys(exact for node in nodes for exact in matches.get(node, [node])))

    return expand(targets), expand(regressions)


def download_seed(destination: Path, repo: str, commit: str) -> None:
    command = ["git", "fetch", "--no-tags", "--depth=1", f"https://github.com/{repo}.git", commit]
    for attempt in (1, 2):
        with TemporaryDirectory(prefix="checkout-", dir=destination.parent) as temporary:
            root = Path(temporary) / "seed"
            root.mkdir()
            workspace.git(root, lambda: 30, "init", "--quiet", "--template=")
            print(f"Fetching {repo} at {commit[:12]} | attempt {attempt}/2", flush=True)
            try:
                subprocess.run(command, cwd=root, check=True, timeout=SEED_FETCH_TIMEOUT)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                reason = (
                    f"timed out after {SEED_FETCH_TIMEOUT}s"
                    if isinstance(exc, subprocess.TimeoutExpired)
                    else f"exited with status {exc.returncode}"
                )
                if attempt == 2:
                    raise RuntimeError(
                        f"Git fetch for {repo} at {commit} {reason}. Use --resume to retry."
                    ) from exc
                print(f"Git fetch for {repo} {reason}. Retrying.", file=sys.stderr, flush=True)
                continue
            workspace.git(root, lambda: 30, "checkout", "--quiet", "--detach", commit)
            root.rename(destination)
            return


def fetch_seed(destination: Path, case: dict) -> None:
    commit = case["base_commit"]
    if not destination.is_dir():
        download_seed(destination, case["repo"], commit)
    actual = workspace.git(destination, lambda: 30, "rev-parse", "HEAD").decode().strip()
    dirty = workspace.git(
        destination, lambda: 30, "status", "--porcelain", "--untracked-files=all"
    ).splitlines()
    if actual == commit and dirty and case["repo"] == "sphinx-doc/sphinx":
        # Sphinx stores these deliberately Latin-1 fixtures as raw blobs despite
        # declaring a working-tree encoding. Git status re-encodes them to UTF-8.
        for path in ("tests/roots/test-root/wrongenc.inc", "tests/roots/test-warnings/wrongenc.inc"):
            entry = f" M {path}".encode()
            source = destination / path
            if entry not in dirty or source.is_symlink() or source.stat().st_mode & 0o111:
                continue
            raw = workspace.git(destination, lambda: 30, "hash-object", "--no-filters", "--", path)
            blob = workspace.git(destination, lambda: 30, "rev-parse", f"HEAD:{path}")
            if raw == blob:
                dirty.remove(entry)
    if actual != commit or dirty:
        raise ValueError(f"Seed checkout differs from the requested revision at {destination}")


def test_dependencies(cases: dict[str, dict]) -> tuple[str, ...]:
    repos = dict.fromkeys(case["repo"] for case in cases.values())
    return (*TEST_DEPS, *(dep for repo in repos for dep in EXTRA_TEST_DEPS.get(repo, ())))


def prepare_test_environment(inputs: Path, cases: dict[str, dict]) -> Path:
    python = inputs / "env/bin/python"
    receipt = inputs / "test-environment.json"
    create_env = not python.is_file() or not (inputs / "env/pyvenv.cfg").is_file()
    has_receipt = not create_env and receipt.is_file()
    installed = json.loads(receipt.read_text(encoding="utf-8")) if has_receipt else []
    additional = {
        name: requirement
        for case in cases.values()
        for name, requirement in ADDITIONAL_TEST_DEPS.get(case["repo"], {}).items()
    }
    names = {line.partition("==")[0].casefold() for line in installed}
    missing = tuple(requirement for name, requirement in additional.items() if name not in names)
    if has_receipt and not missing:
        return python

    uv = shutil.which("uv")
    if not uv:
        raise FileNotFoundError("uv is required to create the benchmark test environment")
    if create_env:
        receipt.unlink(missing_ok=True)
        subprocess.run(
            [uv, "venv", "--allow-existing", "--python", sys.executable, str(python.parent.parent)],
            check=True,
            timeout=120,
        )
    dependencies = missing if has_receipt else (*test_dependencies(cases), *missing)
    try:
        subprocess.run(
            [uv, "pip", "install", "--python", str(python), *dependencies],
            check=True,
            timeout=TEST_INSTALL_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"Benchmark test dependency installation timed out after {TEST_INSTALL_TIMEOUT}s. "
            "Use --resume to retry with the existing environment."
        ) from exc
    installed = subprocess.check_output(
        [uv, "pip", "freeze", "--python", str(python)], text=True, timeout=30
    )
    write_json(receipt, installed.splitlines())
    return python


def prepare(out: Path, limits: workflow.Limits, *, cases: dict[str, dict]) -> None:
    inputs = out / "inputs"
    inputs.mkdir(exist_ok=True)
    python = prepare_test_environment(inputs, cases)
    for key, case in cases.items():
        seed = inputs / key
        fetch_seed(seed, case)
        build_test_artifacts(inputs, seed, case)
        report = inputs / f"{key}-reference.json"
        if report.is_file() and json.loads(report.read_text(encoding="utf-8")).get("passed"):
            continue
        targets = selectors(case, "fail_to_pass")
        regressions = selectors(case, "pass_to_pass")
        print(f"Reference checks | {key}", flush=True)
        with TemporaryDirectory(prefix="reference-", dir=inputs) as temporary:
            root = Path(temporary) / "checkout"
            shutil.copytree(seed, root, ignore=shutil.ignore_patterns(".git"))
            for index in range(case["num_stages"]):
                advance_prefix(root, case, index)
            check = partial(
                check_project,
                python,
                case,
                root,
                lambda: limits.test_seconds,
                limits.test_seconds,
            )
            targets, regressions = resolve_selectors(check, targets, regressions)
            nodes = list(dict.fromkeys(targets + regressions))
            result = check(selectors_=nodes)
        expected_failures = frozenset(
            node for node in regressions if node not in targets and result["tests"].get(node) == XFAIL
        )
        passed = score(result, nodes, expected_failures) is True
        write_json(
            report,
            {
                **result,
                "passed": passed,
                "resolved_selectors": [targets, regressions],
                "expected_failures": sorted(expected_failures),
            },
        )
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
    targets, regressions, expected_failures = stage_selectors(inputs, case)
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
            package = case["repo"].split("/")[-1]
            prior = workspace.git(
                root, lambda: 30, "diff", "HEAD", "--no-ext-diff", "--", package
            ).decode()
            if prior:
                workspace.git(root, lambda: 30, "add", "--update", "--", package)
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
            diff = workspace.git(
                root, lambda: 30, "diff", "--no-ext-diff", "--", package
            ).decode()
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
                "all_suites_passed": score(after, nodes, expected_failures),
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
        "Regression tests may retain an expected failure observed on the reference solution. "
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
        "--distinct-repos",
        action="store_true",
        help="select two repositories per length, with a different pair at each length",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="print selected instances without running them"
    )
    args = parser.parse_args()
    try:
        cases = select_cases(
            args.dataset_dir, (args.stages,) if args.stages else LENGTHS,
            distinct_repos=args.distinct_repos,
        )
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    metadata = {key: case_metadata(case) for key, case in cases.items()}
    plan = campaign_plan(parser, args, metadata)
    plan["test_dependencies"] = list(test_dependencies(cases))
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
