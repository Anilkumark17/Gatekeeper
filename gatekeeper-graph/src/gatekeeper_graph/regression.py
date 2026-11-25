"""Conservative, evidence-backed selection of Node regression test files."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import BaseModel, ConfigDict

from gatekeeper_graph.builder import BuildResult
from gatekeeper_graph.context.graph_index import GraphIndex
from gatekeeper_graph.diagnosis import _write_report
from gatekeeper_graph.extractor.types import ImportKind
from gatekeeper_graph.ignore import DEFAULT_IGNORED_DIRS
from gatekeeper_graph.incremental import IncrementalBuilder
from gatekeeper_graph.models import EdgeType
from gatekeeper_graph.reasoning import MANIFEST, load_items
from gatekeeper_graph.resolver.config import load_config
from gatekeeper_graph.resolver.core import resolve_specifier
from gatekeeper_graph.resolver.vitest_config import read_config
from gatekeeper_graph.reverse_index import DEPENDENCY_TYPES
from gatekeeper_graph.vitest import VitestReport

CACHE = Path(".gatekeeper/regression.json")
REPORTER = Path(__file__).with_name("node_events.mjs")
Mode = Literal["full", "file", "impact"]
_SAFE_BUILTINS = {
    "assert",
    "assert/strict",
    "test",
    "util",
    "events",
    "buffer",
    "path",
    "url",
    "string_decoder",
    "perf_hooks",
}
_SYMBOL_EDGES = DEPENDENCY_TYPES - {EdgeType.IMPORTS}


class Execution(BaseModel):
    passed: bool
    tests: dict[str, dict[str, int]]
    skipped: int
    failed_files: tuple[str, ...]
    seconds: float
    detail: str = ""


def execute(root: Path, tests: tuple[str, ...] = (), runner: str = "node") -> Execution:
    if runner == "vitest":
        return _vitest(root, tests)
    started = time.perf_counter()
    try:
        result = subprocess.run(
            ["node", "--test", f"--test-reporter={REPORTER}", *[f"./{t}" for t in tests]],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        inventory: dict[str, Counter[str]] = {}
        failures = set()
        skipped = 0
        for line in result.stdout.splitlines():
            event = json.loads(line)
            entry = event["entry"]
            if entry is None:
                continue
            path = Path(entry).resolve().relative_to(root.resolve()).as_posix()
            inventory.setdefault(path, Counter())
            if event["type"] == "test:fail":
                failures.add(path)
            elif event["type"] == "test:pass":
                if event["skip"]:
                    skipped += 1
                else:
                    # Names are only compared within their entry file; preserve duplicates.
                    name = str(event["name"]).replace(str(root.resolve()), "<root>")
                    inventory[path][name] += 1
        passed = result.returncode == 0 and bool(inventory) and not failures
        return Execution(
            passed=passed,
            tests={p: dict(c) for p, c in inventory.items()},
            skipped=skipped,
            failed_files=tuple(sorted(failures)),
            seconds=time.perf_counter() - started,
            detail="" if passed else result.stderr[-2000:],
        )
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        return Execution(
            passed=False,
            tests={},
            skipped=0,
            failed_files=(),
            seconds=time.perf_counter() - started,
            detail=type(error).__name__,
        )


def inputs(root: Path) -> dict[str, str]:
    result = {}
    for directory, folders, filenames in os.walk(root):
        folders[:] = sorted(
            f
            for f in folders
            if f not in DEFAULT_IGNORED_DIRS | {".venv", ".pytest_cache", "__pycache__"}
        )
        for name in sorted(filenames):
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            if relative.startswith(".gatekeeper/") and relative != MANIFEST.as_posix():
                continue
            if name == ".DS_Store":
                continue
            resolved = path.resolve()
            resolved.relative_to(root.resolve())
            result[relative] = hashlib.sha256(resolved.read_bytes()).hexdigest()
    return result


def profile(root: Path, runner: str = "node") -> str:
    version = subprocess.run(
        ["node", "--version"], capture_output=True, text=True, check=True
    ).stdout
    environment = {k: v for k, v in os.environ.items() if k not in {"_", "SHLVL"}}
    engine = hashlib.sha256()
    for source in sorted(Path(__file__).parent.rglob("*.py")):
        engine.update(source.read_bytes())
    payload = json.dumps(
        {
            "root": str(root.resolve()),
            "node": version,
            "env": environment,
            "reporter": hashlib.sha256(REPORTER.read_bytes()).hexdigest(),
            "engine": engine.hexdigest(),
            "runner": runner,
            "runner_package": (root / "node_modules/vitest/package.json").read_text()
            if runner == "vitest"
            else None,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


class State(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1] = 1
    profile: str
    files: dict[str, str]
    structures: dict[str, str]
    bodies: dict[str, str]
    file_dependencies: dict[str, tuple[str, ...]]
    symbol_dependencies: dict[str, tuple[str, ...]]
    tests: dict[str, dict[str, int]]
    uncertain: tuple[str, ...]


class Report(BaseModel):
    mode: Mode
    route: Literal["full", "selected", "cached"]
    passed: bool
    changed: tuple[str, ...]
    selected: tuple[str, ...]
    reused: tuple[str, ...]
    reasons: tuple[str, ...]
    requirements: dict[str, str]
    executed_test_files: int
    executed_tests: int
    seconds: float
    test_seconds: float


def _closure(seeds: set[str], dependencies: dict[str, set[str]]) -> set[str]:
    seen = set()
    pending = list(seeds)
    while pending:
        item = pending.pop()
        if item in seen:
            continue
        seen.add(item)
        pending.extend(dependencies.get(item, ()))
    return seen


def state(
    root: Path, build: BuildResult, tests: dict[str, dict[str, int]], runner: str = "node"
) -> State:
    index = GraphIndex(build.graph)
    config = load_config(root)
    _, runner_files, config_issues = read_config(root)
    files = frozenset(build.extractions)
    file_links: dict[str, set[str]] = {file: set() for file in files}
    reasons: dict[str, set[str]] = {}
    structures, bodies = {}, {}
    lazy = set()
    for file, extraction in build.extractions.items():
        problems = set(extraction.uncertain)
        raw = (root / file).read_bytes().removeprefix(b"\xef\xbb\xbf")
        if hashlib.sha256(raw).hexdigest() != extraction.source_digest:
            problems.add("source changed while indexing")
        masked = bytearray()
        offset = 0
        for identity, start, end in extraction.lazy_bodies:
            masked.extend(raw[offset:start])
            masked.extend(identity.encode())
            bodies[identity] = hashlib.sha256(raw[start:end]).hexdigest()
            lazy.add(identity)
            offset = end
        masked.extend(raw[offset:])
        structures[file] = hashlib.sha256(masked).hexdigest()
        specs = [(ref.specifier, ref.kind) for ref in extraction.imports]
        specs += [
            (ref.from_specifier, ImportKind.NAMED)
            for ref in extraction.exports
            if ref.from_specifier
        ]
        if any(ref.is_star for ref in extraction.exports):
            problems.add("star re-export")
        for specifier, kind in specs:
            if kind is ImportKind.DYNAMIC:
                problems.add("dynamic import")
            target = resolve_specifier(file, specifier, files, config)
            if target in files:
                file_links[file].add(target)
                if kind is ImportKind.NAMESPACE:
                    problems.add("namespace import")
            elif specifier.removeprefix("node:") not in _SAFE_BUILTINS and not (
                runner == "vitest" and specifier in {"vitest", "vitest/config"}
            ):
                problems.add("external or unresolved loading: " + specifier)
        reasons[file] = problems
    file_deps, symbol_deps, uncertain = {}, {}, set(config_issues)
    if runner_files and runner != "vitest":
        uncertain.add("Bundler config requires the matching Vitest runner")
    items = load_items(root)
    for test in tests:
        reachable = _closure({test, *runner_files}, file_links)
        if test not in files:
            uncertain.add("Test file is outside the parsed graph: " + test)
        seeds: set[str] = set()
        for item in items:
            if test in item.tests:
                seeds.update(item.symbols)
                reachable.update(symbol.split("#", 1)[0] for symbol in item.symbols)
        reachable = _closure(reachable, file_links)
        seeds.update(reachable)
        for file in reachable:
            uncertain.update(file + ": " + reason for reason in reasons.get(file, ()))
            seeds.update(node.id for node in index.symbols_in_file(file) if node.id not in lazy)
        symbol_links = {
            node: {
                edge.target
                for edge in index.dependencies(node, _SYMBOL_EDGES)
                if edge.evidence.file in reachable and not edge.target.startswith("external:")
            }
            for node in build.graph.nodes
            if not node.startswith("external:")
        }
        file_deps[test] = tuple(sorted(reachable))
        symbol_deps[test] = tuple(sorted(_closure(seeds, symbol_links)))
    return State(
        profile=profile(root, runner),
        files=inputs(root),
        structures=structures,
        bodies=bodies,
        file_dependencies=file_deps,
        symbol_dependencies=symbol_deps,
        tests=tests,
        uncertain=tuple(sorted(uncertain)),
    )


class Verifier:
    def __init__(self, root: Path, runner: str = "node") -> None:
        self.runner = runner
        self.root = root.resolve()
        self.indexer = IncrementalBuilder(self.root, verification=True)

    def verify(self, mode: Mode = "impact", *, prime: bool = False) -> Report:
        started = time.perf_counter()
        execution: Execution | None
        old = None
        reasons = []
        if not prime:
            try:
                old = State.model_validate_json((self.root / CACHE).read_bytes())
                if (
                    not old.tests
                    or set(old.tests) != set(old.file_dependencies)
                    or set(old.tests) != set(old.symbol_dependencies)
                ):
                    raise ValueError("Incomplete checkpoint")
            except (OSError, ValueError):
                reasons.append("No valid passing full-suite checkpoint")
        before = inputs(self.root)
        changed = (
            set(before)
            if old is None
            else {
                file
                for file in before.keys() | old.files.keys()
                if before.get(file) != old.files.get(file)
            }
        )
        try:
            build = self.indexer.build()
            current = state(self.root, build, old.tests if old else {}, self.runner)
        except (OSError, ValueError) as error:
            execution = execute(self.root, runner=self.runner)
            preserved = old is None or all(
                test in execution.tests and Counter(names) <= Counter(execution.tests[test])
                for test, names in old.tests.items()
            )
            stable = inputs(self.root) == before
            requirements = {item.id: "needs_review" for item in load_items(self.root)}
            report = Report(
                mode=mode,
                route="full",
                passed=execution.passed
                and not execution.skipped
                and preserved
                and stable
                and not requirements,
                changed=tuple(sorted(changed)),
                selected=tuple(sorted(execution.tests)),
                reused=(),
                reasons=("Graph unavailable; full suite only: " + type(error).__name__,),
                requirements=requirements,
                executed_test_files=len(execution.tests),
                executed_tests=sum(sum(n.values()) for n in execution.tests.values()),
                seconds=time.perf_counter() - started,
                test_seconds=execution.seconds,
            )
            _write_report(
                self.root / ".gatekeeper/last-verification.json",
                report.model_dump_json(indent=2) + "\n",
            )
            return report
        selected = set()
        full = mode == "full" or prime or old is None
        if old is not None and not full:
            if old.profile != current.profile:
                reasons.append("Runtime, environment, or verification profile changed")
            if any(
                Path(file).name.startswith(("vitest.config.", "vite.config.")) for file in changed
            ):
                reasons.append("Runner configuration changed")
            if old.uncertain or current.uncertain:
                reasons.append(
                    "Incomplete static coverage: "
                    + "; ".join(sorted(set(old.uncertain + current.uncertain)))
                )
            if set(old.bodies) != set(current.bodies):
                reasons.append("Function inventory changed")
            if any(file not in build.extractions for file in changed):
                reasons.append("Deleted, configuration, metadata, or unparsed input changed")
            if any(
                file not in set().union(*(set(d) for d in old.file_dependencies.values()))
                for file in changed
            ):
                reasons.append("Changed input has no checked dependency mapping")
            full = bool(reasons)
            if not full:
                body_only = {
                    file
                    for file in changed
                    if old.structures.get(file) == current.structures.get(file)
                }
                functions = {
                    name for name in old.bodies if old.bodies[name] != current.bodies[name]
                }
                for test in old.tests:
                    dependencies = set(old.file_dependencies[test]) | set(
                        current.file_dependencies[test]
                    )
                    symbols = set(old.symbol_dependencies[test]) | set(
                        current.symbol_dependencies[test]
                    )
                    if (mode == "file" and changed & dependencies) or (
                        mode == "impact"
                        and ((changed - body_only) & dependencies or functions & symbols)
                    ):
                        selected.add(test)
        route: Literal["full", "selected", "cached"] = (
            "full" if full else "selected" if selected else "cached"
        )
        execution = (
            execute(self.root, tuple(sorted(selected)) if not full else (), self.runner)
            if full or selected
            else None
        )
        passed = execution.passed if execution else True
        if execution and execution.skipped:
            reasons.append("Skipped checks prevent evidence reuse")
            passed = False
        if old and execution and not prime:
            expected = set(old.tests) if full else selected
            if any(
                test not in execution.tests
                or not Counter(old.tests[test]) <= Counter(execution.tests[test])
                for test in expected
            ):
                reasons.append("Original executed test inventory was not preserved")
                passed = False
        after = inputs(self.root)
        if after != before:
            passed = False
            reasons.append("Inputs changed during verification")
        checks = dict(old.tests) if old else {}
        if execution:
            checks.update(execution.tests)
        requirements = {}
        for item in load_items(self.root):
            if (
                item.runner != self.runner
                or not item.tests
                or any(s not in build.graph.nodes for s in item.symbols)
                or not set(item.tests) <= set(checks)
            ):
                requirements[item.id] = "needs_review"
                passed = False
            elif execution and set(item.tests) & set(execution.failed_files):
                requirements[item.id] = "violated"
            elif passed:
                requirements[item.id] = "verified"
            else:
                requirements[item.id] = "stale"
        if passed:
            updated = (
                current.model_copy(update={"tests": checks})
                if set(checks) == set(current.tests)
                else state(self.root, build, checks, self.runner)
            )
            _write_report(self.root / CACHE, updated.model_dump_json(indent=2) + "\n")
        report = Report(
            mode=mode,
            route=route,
            passed=passed,
            changed=tuple(sorted(changed)),
            selected=tuple(sorted(execution.tests if full and execution else selected)),
            reused=tuple(sorted(set(old.tests) - selected)) if old and not full else (),
            reasons=tuple(reasons),
            requirements=requirements,
            executed_test_files=len(execution.tests) if execution else 0,
            executed_tests=sum(sum(names.values()) for names in execution.tests.values())
            if execution
            else 0,
            seconds=time.perf_counter() - started,
            test_seconds=execution.seconds if execution else 0,
        )
        _write_report(
            self.root / ".gatekeeper/last-verification.json",
            report.model_dump_json(indent=2) + "\n",
        )
        return report


def _vitest(root: Path, tests: tuple[str, ...]) -> Execution:
    started = time.perf_counter()
    try:
        with TemporaryDirectory(prefix="gatekeeper-test-events-") as temporary:
            path = Path(temporary) / "report.json"
            result = subprocess.run(
                [
                    "node",
                    str(root / "node_modules/vitest/vitest.mjs"),
                    "run",
                    *tests,
                    "--reporter=json",
                    f"--outputFile={path}",
                ],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            report = VitestReport.model_validate_json(path.read_bytes())
        inventory, failures, skipped = {}, set(), 0
        for suite in report.testResults:
            file = Path(suite.name).resolve().relative_to(root.resolve()).as_posix()
            names: Counter[str] = Counter()
            if suite.status == "failed":
                failures.add(file)
            for check in suite.assertionResults:
                if check.status in {"passed", "failed"}:
                    names[check.fullName] += 1
                else:
                    skipped += 1
                if check.status == "failed":
                    failures.add(file)
            inventory[file] = dict(names)
        return Execution(
            passed=result.returncode == 0
            and report.success
            and not report.numUnhandledErrors
            and bool(inventory)
            and not failures,
            tests=inventory,
            skipped=skipped,
            failed_files=tuple(sorted(failures)),
            seconds=time.perf_counter() - started,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        return Execution(
            passed=False,
            tests={},
            skipped=0,
            failed_files=(),
            seconds=time.perf_counter() - started,
            detail=type(error).__name__,
        )
