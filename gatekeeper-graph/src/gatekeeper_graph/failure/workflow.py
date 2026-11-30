"""Orchestrate reproduction, causal probes, and test-backed repair."""

from __future__ import annotations

import difflib
import json
import shlex
import sqlite3
import subprocess
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from gatekeeper_graph.diagnosis import _write_report
from gatekeeper_graph.failure import completion, evidence, model, workspace
from gatekeeper_graph.failure.runner import Exhausted, all_passed, application_paths, check
from gatekeeper_graph.memory.graph import Memory
from gatekeeper_graph.memory.index import digest
from gatekeeper_graph.memory.runner import cost, sample
from gatekeeper_graph.memory.settings import Budget

Proposer = Callable[[Path, dict[str, Any], float, int], dict[str, Any]]
ERRORS = {"execution_error", "timeout"}


@dataclass(frozen=True)
class Limits:
    top_k: int = 8
    probes: int = 6
    test_seconds: float = 30
    total_seconds: float = 180
    retries: int = 1
    model_tokens: int = 4096

    def __post_init__(self) -> None:
        import math

        if min(self.top_k, self.probes, self.retries, self.model_tokens) < 0 or not all(
            math.isfinite(s) and s > 0 for s in (self.test_seconds, self.total_seconds)
        ):
            raise ValueError("count limits must be nonnegative and time limits finite and positive")


class Clock:
    def __init__(self, limits: Limits, *, deadline: float | None = None) -> None:
        self.started = time.monotonic()
        self.deadline = self.started + limits.total_seconds if deadline is None else deadline
        self.sample = sample()
        self.limits = limits
        self.test_seconds = 0.0
        self.model_seconds = 0.0

    def remaining(self) -> float:
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise Exhausted("total elapsed time limit reached")
        return left

    def metrics(self) -> dict[str, Any]:
        return {
            "wall_seconds": time.monotonic() - self.started,
            "test_seconds": self.test_seconds,
            "model_seconds": self.model_seconds,
            "local_resources": cost(self.sample),
            "remote_gpu_memory_bytes": None,
        }

    def run(
        self,
        report: dict[str, Any],
        root: Path,
        label: str,
        *,
        regression: bool = False,
    ) -> dict[str, Any]:
        failure = report["failure"]
        run = check(
            root,
            self.remaining,
            self.limits.test_seconds,
            selectors_=report["regressions"]
            if regression
            else [failure["test"]]
            if failure["test"]
            else None,
            argv=failure["argv"],
            expect=None if regression else failure["expected_symptom"],
        )
        self.test_seconds += run["seconds"]
        if run["status"] in ERRORS:
            report["infrastructure"].append(
                {
                    "phase": label,
                    "status": run["status"],
                    "detail": run["error"],
                }
            )
        return run


def _failure_status(failure: dict[str, Any], run: dict[str, Any]) -> str:
    if run["status"] in ERRORS:
        return "execution_error"
    node = failure["test"]
    if node and node not in run["tests"]:
        return "execution_error"
    if run["status"] != "failed" or (node and "failed" not in run["tests"][node].values()):
        return "not_reproduced"
    if failure["expected_symptom"] and not run["signature"]:
        return "not_reproduced"
    return "reproduced"


def _original_passed(failure: dict[str, Any], run: dict[str, Any]) -> bool:
    if failure["test"]:
        return all_passed(run) and run["collected"] == [failure["test"]]
    return run["status"] == "passed" and not (failure["expected_symptom"] and run["signature"])


def _selector(selector: str, files: workspace.FileState) -> str:
    path = selector.split("::", 1)[0]
    if not workspace.public_path(path) or not (
        path in files or ("::" not in selector and any(p.startswith(path + "/") for p in files))
    ):
        raise ValueError(f"pytest selection is outside the public snapshot: {selector}")
    return selector


def _target_paths(
    report: dict[str, Any],
    files: workspace.FileState,
    *,
    baseline_suite: bool = True,
) -> set[str]:
    selectors = list(report["regressions"])
    if report["failure"]["test"]:
        selectors.append(report["failure"]["test"])
    protected = {node.split("::", 1)[0] for node in selectors if "::" in node or node in files}
    if baseline_suite:
        protected.update(
            node.split("::", 1)[0]
            for node in (report.get("regression_before") or {}).get("collected", [])
        )
    return protected


def _verify(
    report: dict[str, Any],
    original: Path,
    patch: str,
    clock: Clock,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": "rejected",
        "reason": None,
        "original": None,
        "regressions": None,
    }
    files = workspace.file_state(report["snapshot"]["files"])
    if report["failure"]["status"] != "reproduced":
        result["reason"] = "a reproduced failure is required"
        return result
    with TemporaryDirectory(prefix="verify-", dir=original.parent) as tmp:
        patched = workspace.fresh_copy(original, Path(tmp) / "patched")
        try:
            paths = workspace.patch_paths(patch, patched, clock.remaining)
            if report.get("regression_before") is None:
                report["regression_before"] = clock.run(
                    report,
                    original,
                    "regression-before",
                    regression=True,
                )
            before = report["regression_before"]
            if before["status"] in ERRORS or not before["collected"]:
                result.update(
                    status="inconclusive", reason="public regression inventory unavailable"
                )
                return result
            protected = _target_paths(report, files)
            if not all(workspace.source_path(path, files, protected) for path in paths):
                raise ValueError("only existing production Python sources can be patched")
            workspace.apply_diff(patched, patch, clock.remaining)
            actual = workspace.snapshot(patched, report["snapshot"]["scope"], clock.remaining)
            if (
                set(actual) != set(files)
                or {key for key in files if files[key] != actual[key]} != set(paths)
                or any(files[key][1] != actual[key][1] for key in paths)
            ):
                raise ValueError("patch must only change the declared source contents")
            result["canonical_diff"] = workspace.make_diff(
                original,
                {path: (patched / path).read_bytes() for path in paths},
                clock.remaining,
            )
        except Exhausted:
            raise
        except (ValueError, OSError) as exc:
            result["reason"] = str(exc)
            return result
        result["original"] = clock.run(report, patched, "verification-original")
        result["regressions"] = clock.run(
            report,
            patched,
            "verification-regressions",
            regression=True,
        )
        frames = []
        for check in (result["original"], result["regressions"]):
            if check["status"] != "passed":
                frames.extend(
                    evidence.frames(
                        check["output"], files, patched, provenance=evidence.VERIFICATION_TRACE
                    )
                )
        for path in set(paths) & {frame["path"] for frame in frames}:
            clock.remaining()
            mapper = difflib.SequenceMatcher(
                None,
                (original / path).read_bytes().splitlines(),
                (patched / path).read_bytes().splitlines(),
            )
            for frame in frames:
                if frame["path"] != path:
                    continue
                patched_line = frame["line"]
                for _, old_start, old_end, new_start, new_end in mapper.get_opcodes():
                    if new_start < patched_line <= new_end:
                        offset = min(patched_line - new_start - 1, max(0, old_end - old_start - 1))
                        frame.update(line=old_start + offset + 1, patched_line=patched_line)
                        break
        result["frames"] = frames
    result["original_passed"] = _original_passed(report["failure"], result["original"])
    result["regressions_passed"] = all_passed(result["regressions"])
    result["coverage_retained"] = sorted(result["regressions"]["collected"]) == sorted(
        before["collected"]
    )
    if result["original"]["status"] in ERRORS or result["regressions"]["status"] in ERRORS:
        result.update(status="inconclusive", reason="verification could not complete")
    elif result["original_passed"] and result["regressions_passed"] and result["coverage_retained"]:
        result["status"] = "verified"
    else:
        result["reason"] = (
            "original check, public regressions, or test identities failed verification"
        )
    return result


def _evaluate(
    report: dict[str, Any],
    original: Path,
    patch: str,
    origin: str,
    clock: Clock,
) -> None:
    report["status"] = "unresolved"
    report["verification"] = None
    proposal = {"diff": patch, "origin": origin}
    report["proposal"] = proposal
    verdict = _verify(report, original, patch, clock)
    proposal["diff"] = verdict.pop("canonical_diff", patch)
    verdict["diff_sha256"] = digest(proposal["diff"].encode())
    verdict["snapshot_sha256"] = report["snapshot"]["sha256"]
    report["verification"] = verdict
    report["status"] = verdict["status"] if verdict["status"] == "verified" else "unresolved"


def _probe(
    report: dict[str, Any],
    modified: Path,
    probe: dict[str, Any],
    clock: Clock,
) -> None:
    probe["id"] = f"probe-{len(report['probes']) + 1}"
    probe["outcome"] = "inconclusive"
    report["probes"].append(probe)
    run = clock.run(report, modified, probe["id"])
    probe["run"] = run
    failure = report["failure"]
    original = failure["reproduction"]
    if _original_passed(failure, run):
        probe["outcome"] = "positive"
    elif (
        _failure_status(failure, run) == "reproduced"
        and run["exit_code"] == original["exit_code"]
        and run["signature"] == original["signature"]
    ):
        probe["outcome"] = "negative"
    report["ranking"] = evidence.rerank(report["initial_ranking"], report["probes"])
    probe["resulting_ranking"] = report["ranking"]


def _baseline_edits(
    failing: Path,
    good: Path,
    path: str,
) -> Iterator[tuple[str, bytes]]:
    if not (good / path).is_file():
        return
    old = (failing / path).read_bytes().splitlines(keepends=True)
    baseline = (good / path).read_bytes().splitlines(keepends=True)
    for kind, start, end, first, last in difflib.SequenceMatcher(
        None,
        old,
        baseline,
        autojunk=False,
    ).get_opcodes():
        if kind != "equal":
            yield (
                f"restore baseline lines at snapshot span {start + 1}-{max(start + 1, end)}",
                (b"".join([*old[:start], *baseline[first:last], *old[end:]])),
            )


def _probes(
    report: dict[str, Any],
    original: Path,
    good: Path | None,
    controls: list[Path],
    clock: Clock,
    *,
    accept_probe_fix: bool = True,
) -> None:
    files = workspace.file_state(report["snapshot"]["files"])
    protected = _target_paths(report, files)
    limit = clock.limits.probes
    for control in controls:
        if len(report["probes"]) >= limit:
            break
        patch = control.read_text()
        with TemporaryDirectory(prefix="control-", dir=original.parent) as tmp:
            modified = workspace.fresh_copy(original, Path(tmp) / "workspace")
            paths = workspace.patch_paths(patch, modified, clock.remaining)
            if len(paths) != 1 or not workspace.source_path(paths[0], files, protected):
                raise ValueError("controlled probe must change one public production dependency")
            workspace.apply_diff(modified, patch, clock.remaining)
            _probe(
                report,
                modified,
                {
                    "path": paths[0],
                    "change": "caller-supplied controlled substitution",
                    "diff": patch,
                },
                clock,
            )
    if good is None:
        report["gaps"].append("no verified baseline available for single-change restoration")
        return
    seen: set[str] = set()
    while len(report["probes"]) < limit:
        path = next(
            (
                name
                for candidate in report["ranking"]
                for name in candidate["paths"]
                if name not in seen and workspace.source_path(name, files, protected)
            ),
            None,
        )
        if path is None:
            break
        seen.add(path)
        for description, data in _baseline_edits(original, good, path):
            if len(report["probes"]) >= limit:
                break
            patch = workspace.make_diff(original, {path: data}, clock.remaining)
            with TemporaryDirectory(prefix="probe-", dir=original.parent) as tmp:
                modified = workspace.fresh_copy(original, Path(tmp) / "workspace")
                workspace.write_file(modified, path, data, files[path][1])
                probe = {
                    "path": path,
                    "change": description,
                    "diff": patch,
                    "baseline_commit": report["baseline"]["commit"],
                }
                _probe(report, modified, probe, clock)
            if probe["outcome"] == "positive":
                if not accept_probe_fix:
                    return
                _evaluate(report, original, patch, probe["id"], clock)
                probe["verification_status"] = report["verification"]["status"]
                if report["status"] == "verified":
                    return
    if len(report["probes"]) >= limit:
        report["gaps"].append("probe count limit reached")


def _complete_proposal(
    report: dict[str, Any],
    original: Path,
    files: workspace.FileState,
    edits: dict[str, bytes],
    clock: Clock,
) -> None:
    follow_up = completion.missing_import(original, edits, files, report["verification"])
    if follow_up is None:
        return
    path, statement, source = follow_up
    patch = workspace.make_diff(original, {**edits, path: source}, clock.remaining)
    trial = report.copy()
    origin = f"{report['proposal']['origin']} with import completion"
    _evaluate(trial, original, patch, origin, clock)
    verdict = trial["verification"]
    report["model_attempts"][-1]["completion"] = {
        "path": path,
        "import": statement,
        "status": verdict["status"],
        "reason": verdict["reason"],
    }
    if trial["status"] == "verified":
        report.update(trial)


def _model_step(
    report: dict[str, Any],
    original: Path,
    clock: Clock,
    proposer: Proposer,
    expand_graph: Callable[[list[dict[str, Any]]], list[dict[str, Any]]],
) -> None:
    left = clock.limits.model_tokens
    limited = left > 0
    files = workspace.file_state(report["snapshot"]["files"])
    retry_frames: list[dict[str, Any]] = []
    for attempt in range(clock.limits.retries + 1):
        if limited and left < 192:
            report["gaps"].append("model token limit reached")
            break
        previous = report["model_attempts"][-1] if attempt else {}
        if previous.get("verification_status") == "rejected":
            for frame in report["verification"].get("frames", []):
                if frame not in retry_frames:
                    retry_frames.append(frame)
            if retry_frames:
                report["retry_frames"] = retry_frames
                ranking = expand_graph([*report["failure"]["frames"], *retry_frames])
                report["ranking"] = evidence.rerank(ranking, report["probes"])
        started = time.monotonic()
        try:
            with TemporaryDirectory(prefix="model-", dir=original.parent) as tmp:
                copy = workspace.fresh_copy(original, Path(tmp) / "workspace")
                response = proposer(copy, report, clock.remaining(), left)
        except Exhausted:
            raise
        except (ValueError, OSError) as exc:
            report["model_attempts"].append({"status": "configuration_error", "detail": str(exc)})
            break
        finally:
            clock.model_seconds += time.monotonic() - started
        used = response.get("tokens")
        entry = {key: value for key, value in response.items() if key != "edits"}
        report["model_attempts"].append(dict(entry, attempt=attempt + 1))
        if limited and type(used) is int and 0 <= used <= left:
            left -= used
        elif limited and used is not None:
            report["gaps"].append("reported model usage exceeded remaining token budget")
            break
        if response["status"] in {"transport_error", "timeout"}:
            report["infrastructure"].append({"phase": "model", "status": response["status"]})
        if response["status"] == "proposed":
            protected = _target_paths(report, files)
            edits: dict[str, bytes] = {}
            try:
                for edit in response["edits"]:
                    path = edit["file"]
                    if not workspace.source_path(path, files, protected):
                        raise ValueError(f"model edit is outside production source: {path}")
                    old, new = edit["old"].encode(), edit["new"].encode()
                    text = edits[path] if path in edits else (original / path).read_bytes()
                    if not old or text.count(old) != 1 or old == new:
                        raise ValueError("model edit requires a unique source snippet and a change")
                    edits[path] = text.replace(old, new, 1)
                _evaluate(
                    report,
                    original,
                    workspace.make_diff(original, edits, clock.remaining),
                    f"model attempt {attempt + 1}",
                    clock,
                )
                _complete_proposal(report, original, files, edits, clock)
                entry["verification_status"] = report["verification"]["status"]
                report["model_attempts"][-1].update(entry)
            except Exhausted:
                raise
            except ValueError as exc:
                report["model_attempts"][-1].update(status="invalid_model_edit", detail=str(exc))
            if report["status"] == "verified":
                break
        if limited and used is None:
            report["gaps"].append("model usage unavailable, so remaining token budget is unknown")
            break


def _public_trace(path: Path, report: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    if not workspace.public_path(path.name) or path.is_symlink() or path.stat().st_size > 256_000:
        raise ValueError("trace must be a public regular file of at most 256 kB")
    text = path.read_text(errors="replace")
    try:
        value = json.loads(text)
    except ValueError:
        value = None
    if isinstance(value, dict) and value.get("stop_reason") == "timeout":
        report["infrastructure"].append({"phase": "reported_opencode", "status": "timeout"})
        return []
    if isinstance(value, dict) and "provider.transport" in json.dumps(value):
        report["infrastructure"].append({"phase": "reported_opencode", "status": "transport_error"})
        return []
    return evidence.frames(
        text,
        workspace.file_state(report["snapshot"]["files"]),
        root,
        provenance="caller-supplied public trace",
    )


def diagnose(
    root: Path,
    run: Path,
    graph_path: Path,
    graph_run: str | None,
    *,
    test: str | None,
    command: str | None,
    expect: str | None,
    trace: Path | None,
    regressions: list[str],
    public_paths: list[str],
    recent: list[str],
    revision: str | None,
    controls: list[Path],
    budget: Budget,
    limits: Limits,
    use_model: bool,
    proposer: Proposer = model.propose,
    model_after_probes: bool = False,
    prompt: str = "",
    deadline: float | None = None,
) -> dict[str, Any]:
    clock = Clock(limits, deadline=deadline)
    root, run = root.resolve(), run.resolve()
    if not root.is_dir() or run.is_relative_to(root) or run == graph_path.resolve().parent:
        raise ValueError(
            "run must be a new directory outside the target repository and graph store"
        )
    argv = shlex.split(command) if command else None
    if (test is None) == (not argv) or (test and "::" not in test):
        raise ValueError("provide a public pytest node ID or a nonempty application command")
    run.mkdir(parents=True, mode=0o700)
    report: dict[str, Any] = {
        "version": 1,
        "run_id": run.name,
        "root": str(root),
        "task_prompt": prompt,
        "status": "unresolved",
        "failure": {
            "identity": test or shlex.join(argv or []),
            "test": test,
            "argv": argv,
            "expected_symptom": expect,
            "status": "not_checked",
            "reproduction": None,
        },
        "snapshot": None,
        "source_graph": {"database": str(graph_path), "run": graph_run},
        "limits": asdict(limits),
        "graph_budget": asdict(budget),
        "probes": [],
        "gaps": [],
        "initial_ranking": [],
        "ranking": [],
        "infrastructure": [],
        "verification": None,
        "proposal": None,
        "model_attempts": [],
        "regressions": [],
    }
    original = run / "snapshot"
    try:
        selections = workspace.public_scope(root, public_paths)
        files = workspace.snapshot(root, selections, clock.remaining, original)
        report["snapshot"] = {
            "scope": selections,
            "explicit_scope": bool(public_paths),
            "files": files,
            "sha256": workspace.fingerprint(files),
        }
        if test:
            _selector(test, files)
        suites = regressions or sorted(
            name
            for name in files
            if name.endswith(".py")
            and Path(name).name != "conftest.py"
            and (Path(name).name.startswith("test_") or Path(name).name.endswith("_test.py"))
        )
        if not suites:
            raise ValueError("no default public pytest suite found, supply --regression")
        report["regressions"] = [_selector(item, files) for item in dict.fromkeys(suites)]
        graph, changes, imports = evidence.history(
            graph_path, root, graph_run, files, clock.remaining
        )
        report["source_graph"] = graph
        caller_trace = _public_trace(trace, report, root) if trace else []
        result = clock.run(report, original, "reproduction")
        failure = report["failure"]
        failure["reproduction"] = result
        failure["status"] = _failure_status(failure, result)
        failure["frames"] = (
            evidence.frames(
                result["output"],
                files,
                root,
                provenance="disposable reproduction",
            )
            + caller_trace
        )
        failure["command_paths"] = application_paths(argv, set(files)) if argv else []
        if failure["status"] != "reproduced":
            report["status"] = failure["status"]
        else:
            for name in recent:
                if name not in files:
                    raise ValueError(f"recent change is outside the public snapshot: {name}")
                changes.setdefault(name, []).append("caller-supplied public change path")
            for name in workspace.local_changes(root, files, clock.remaining):
                changes.setdefault(name, []).append("Git working tree differs from HEAD")
            with TemporaryDirectory(prefix="baseline-", dir=run) as temporary:
                good = _baseline(
                    report,
                    root,
                    original,
                    Path(temporary) / "workspace",
                    selections,
                    files,
                    changes,
                    revision,
                    clock,
                )
                memory = Memory(run / "diagnosis.sqlite3", original, run.name)

                def expand_graph(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
                    graph_evidence = evidence.expand(
                        memory,
                        failure,
                        frames,
                        changes,
                        imports,
                        files,
                        budget,
                        limits.top_k,
                        clock.remaining,
                        prompt=prompt,
                    )
                    report["diagnosis_graph"] = {
                        "database": str(memory.path),
                        "run": memory.run,
                        **graph_evidence,
                    }
                    return graph_evidence["ranking"]

                report["initial_ranking"] = report["ranking"] = expand_graph(failure["frames"])
                prefer_proposer = use_model and model_after_probes
                _probes(
                    report, original, good, controls, clock, accept_probe_fix=not prefer_proposer
                )
                if use_model and report["status"] != "verified":
                    _model_step(report, original, clock, proposer, expand_graph)
                if prefer_proposer and report["status"] != "verified":
                    for probe in report["probes"]:
                        if probe["outcome"] == "positive" and probe.get("baseline_commit"):
                            _evaluate(report, original, probe["diff"], probe["id"], clock)
                            probe["verification_status"] = report["verification"]["status"]
                            break
    except (Exhausted, subprocess.TimeoutExpired) as exc:
        report["status"] = "budget_exhausted"
        report["gaps"].append(str(exc))
    except (ValueError, OSError, sqlite3.Error) as exc:
        report["status"] = "execution_error"
        report["gaps"].append(str(exc))
    record(run, report, clock)
    return report


def _baseline(
    report: dict[str, Any],
    root: Path,
    original: Path,
    good: Path,
    selections: list[str],
    files: workspace.FileState,
    changes: dict[str, list[str]],
    revision: str | None,
    clock: Clock,
) -> Path | None:
    if not revision:
        return None
    report["baseline"] = {"requested": revision}
    try:
        commit, good_files = workspace.revision_snapshot(
            root,
            revision,
            selections,
            good,
            clock.remaining,
        )
    except Exhausted:
        raise
    except ValueError as exc:
        report["baseline"].update(status="unavailable", detail=str(exc))
        return None
    report["baseline"]["commit"] = commit
    if node := report["failure"]["test"]:
        test_file = node.split("::", 1)[0]
        test_directories = {"tests", "test", "public_tests"}
        test_config = {"pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg"}
        check_inputs = sorted(
            path
            for path in files.keys() | good_files.keys()
            if path == test_file
            or path in test_config
            or Path(path).name == "conftest.py"
            or Path(path).parts[0] in test_directories
        )
        report["baseline"]["replayed_public_check_inputs"] = [
            path for path in check_inputs if path in files
        ]
        for path in check_inputs:
            clock.remaining()
            if path in files:
                workspace.write_file(good, path, (original / path).read_bytes(), files[path][1])
            else:
                workspace.write_file(good, path, None)
    result = clock.run(report, good, "baseline-original")
    passed = _original_passed(report["failure"], result)
    report["baseline"].update(status="verified" if passed else "unverified", original=result)
    for name in files:
        if files[name] != good_files.get(name):
            changes.setdefault(name, []).append(f"content differs from baseline {commit}")
    return good if passed else None


def saved_snapshot(run: Path, report: dict[str, Any], clock: Clock) -> Path:
    original = run / "snapshot"
    if original.is_symlink() or not original.is_dir() or not report.get("snapshot"):
        raise ValueError("run has no intact source snapshot")
    workspace.validate_tree(original, set(report["snapshot"]["files"]))
    actual = workspace.snapshot(original, report["snapshot"]["scope"], clock.remaining)
    if workspace.fingerprint(actual) != report["snapshot"]["sha256"]:
        raise ValueError("saved snapshot has changed")
    return original


def verify(run: Path, report: dict[str, Any], patch: str | None) -> None:
    clock = Clock(Limits(**report["limits"]))
    original = saved_snapshot(run, report, clock)
    if patch is None:
        if not report["proposal"]:
            raise ValueError("run has no proposed diff, supply --patch")
        patch = report["proposal"]["diff"]
    report["regression_before"] = None
    try:
        _evaluate(report, original, patch, "explicit verification", clock)
    except (Exhausted, subprocess.TimeoutExpired) as exc:
        report["status"] = "budget_exhausted"
        report["gaps"].append(str(exc))
    record(run, report, clock, phase="verification")


def apply(
    run: Path,
    report: dict[str, Any],
    *,
    timeout: float | None = None,
    deadline: float | None = None,
) -> None:
    limits = Limits(**report["limits"])
    if timeout is not None:
        limits = replace(limits, total_seconds=min(limits.total_seconds, timeout))
    clock = Clock(limits, deadline=deadline)
    saved_snapshot(run, report, clock)
    verdict, proposal = report["verification"], report["proposal"]
    if (
        not verdict
        or verdict["status"] != "verified"
        or not proposal
        or (
            verdict["snapshot_sha256"] != report["snapshot"]["sha256"]
            or verdict["diff_sha256"] != digest(proposal["diff"].encode())
        )
    ):
        raise ValueError("patch has no matching successful verification")
    root = Path(report["root"])
    if not root.is_dir() or root.resolve() != root:
        raise ValueError("stale patch: live workspace moved")
    scope = workspace.public_scope(
        root,
        report["snapshot"]["scope"] if report["snapshot"]["explicit_scope"] else [],
    )
    actual = workspace.snapshot(root, scope, clock.remaining)
    if workspace.fingerprint(actual) != report["snapshot"]["sha256"]:
        raise ValueError("stale patch: live public inputs differ from the verified snapshot")
    paths = workspace.patch_paths(proposal["diff"], root, clock.remaining)
    protected = _target_paths(report, actual)
    if not all(workspace.source_path(path, actual, protected) for path in paths):
        raise ValueError("patch has a conflicting or protected path")

    def recheck() -> None:
        if (
            workspace.fingerprint(workspace.snapshot(root, scope, clock.remaining))
            != report["snapshot"]["sha256"]
        ):
            raise ValueError("stale patch: live public inputs changed during preflight")

    workspace.apply_diff(root, proposal["diff"], clock.remaining, recheck)
    report["application"] = {"status": "applied", "paths": paths}
    record(run, report, clock, phase="application")


def summary(report: dict[str, Any]) -> str:
    failure, proposal, verdict = report["failure"], report["proposal"], report["verification"]
    lines = [
        f"# Failure diagnosis {report['run_id']}",
        "",
        f"**{report['status']}** for `{failure['identity']}`",
        f"Reproduction **{failure['status']}**",
        f"Source graph run `{report['source_graph']['run']}`",
        f"Snapshot `{(report['snapshot'] or {}).get('sha256', 'unavailable')}`",
        "",
        "## Ranked causes",
        "",
    ]
    for candidate in report["ranking"]:
        lines.append(f"- {candidate['label']} ({candidate['uncertainty']})")
        for route in candidate["dependency_paths"]:
            lines.append(
                "  - " + " → ".join(f"{edge['kind']} ({edge['provenance']})" for edge in route)
            )
    if not report["ranking"]:
        lines.append("No causes ranked.")
    gaps = report.get("diagnosis_graph", {}).get("mapping_gaps", {})
    lines += ["", "## Mapping and probes", ""]
    for key, value in gaps.items():
        if value:
            detail = ", ".join(value) if isinstance(value, (dict, list)) else str(value)
            lines.append(f"- {key.replace('_', ' ').capitalize()} — {detail}")
    for probe in report["probes"]:
        lines.append(f"- {probe['id']} changed `{probe['path']}` ({probe['outcome']})")
    for gap in report["gaps"]:
        lines.append(f"- {gap}")
    for event in report["infrastructure"]:
        lines.append(f"- {event['phase']} — {event['status']}")
    lines += ["", "## Patch verification", ""]
    if verdict:
        lines.append(f"**{verdict['status']}**")
        if verdict["reason"]:
            lines.append(verdict["reason"])
        for name in ("original", "regressions"):
            if result := verdict[name]:
                lines.append(f"- {name.capitalize()} — {result['status']} ({result['command']})")
                for identity, stages in result["tests"].items():
                    lines.append(f"  - `{identity}` — {', '.join(stages.values())}")
    else:
        lines.append("No verification verdict.")
    if proposal:
        lines += ["", "````diff", proposal["diff"].rstrip(), "````"]
    metrics = report.get("metrics", {})
    if metrics:
        resources = metrics["local_resources"]
        tokens = metrics["reported_model_tokens"]
        lines += [
            "",
            "## Resources",
            "",
            f"Wall {metrics['wall_seconds']:.2f}s, tests {metrics['test_seconds']:.2f}s, "
            f"model {metrics['model_seconds']:.2f}s.",
            f"Reported model tokens {tokens if tokens is not None else 'unavailable'}.",
            f"Local process peak RSS {resources['process_peak_rss_bytes']} bytes, "
            f"child peak RSS {resources['child_peak_rss_bytes']} bytes.",
            "Remote GPU memory unavailable.",
        ]
    return "\n".join(lines) + "\n"


def record(
    run: Path,
    report: dict[str, Any],
    clock: Clock,
    *,
    phase: str = "diagnosis",
) -> None:
    usage = [entry.get("tokens") for entry in report["model_attempts"]]
    phases = report.setdefault("phase_metrics", {})
    phases[phase] = clock.metrics()
    report["metrics"] = {
        **phases["diagnosis"],
        **{
            key: sum(item[key] for item in phases.values())
            for key in ("wall_seconds", "test_seconds", "model_seconds")
        },
        "reported_model_tokens": sum(usage) if all(type(n) is int for n in usage) else None,
    }
    _write_report(run / "report.json", json.dumps(report, indent=2) + "\n")
    _write_report(run / "summary.md", summary(report))
    if report["proposal"]:
        _write_report(run / "proposed.diff", report["proposal"]["diff"])
