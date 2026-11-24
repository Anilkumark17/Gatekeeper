"""Rank changed symbols and verify one candidate against a Node or Vitest test."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from argparse import ArgumentParser, Namespace, _SubParsersAction
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import NotRequired, TypedDict

from gatekeeper_graph.builder import build_graph
from gatekeeper_graph.context.agent import build_context
from gatekeeper_graph.context.commands import context_client
from gatekeeper_graph.context.pack import ContextPack
from gatekeeper_graph.contracts import contract_traces
from gatekeeper_graph.vitest import (
    VitestReport,
    VitestRunner,
    failure_question,
    failures,
    relative_test,
)


@dataclass(frozen=True)
class Candidate:
    id: str
    file: str
    start: int
    end: int
    score: float
    current: str
    replacement: str


def add_command(commands: _SubParsersAction[ArgumentParser]) -> None:
    command = commands.add_parser("diagnose", help="rank changed symbols and probe the top one")
    command.add_argument("pack", type=Path, nargs="?")
    command.add_argument("--vitest-report", type=Path)
    command.add_argument("--graph", type=Path, help="saved graph used with --vitest-report")
    command.add_argument("--root", type=Path, required=True)
    command.add_argument("--baseline", type=Path, required=True)
    command.add_argument(
        "--test", type=Path, help="test file, required for pack input or multiple failures"
    )
    command.add_argument(
        "--out", type=Path, help="JSON output, defaults to suggestions.json for Vitest"
    )


def _input(args: Namespace) -> tuple[ContextPack, Path, VitestRunner | None]:
    if args.pack is not None:
        if args.vitest_report is not None or args.graph is not None or args.test is None:
            raise ValueError("pack input requires --test and excludes --vitest-report and --graph")
        return ContextPack.model_validate_json(args.pack.read_bytes()), args.test, None
    if args.vitest_report is None or args.graph is None:
        raise ValueError("provide a pack, or --vitest-report with --graph")
    report = VitestReport.model_validate_json(args.vitest_report.read_bytes())
    failed = failures(report, args.root)
    if report.success or not failed:
        raise ValueError("Vitest report must contain failed assertions")
    test_files = {item.file for item in failed}
    test = relative_test(str(args.test), args.root) if args.test else None
    if test is None:
        if len(test_files) != 1:
            raise ValueError("multiple test files failed. Select one using --test")
        test = next(iter(test_files))
    selected = [item for item in failed if item.file == test]
    if not selected:
        raise ValueError("--test must identify a failed test file in the report")
    pack = build_context(
        failure_question(selected, args.root),
        args.graph,
        args.root,
        context_client(),
        active_file=test,
    )
    return pack, Path(test), VitestRunner(selected)


def diagnose(args: Namespace) -> int:
    try:
        for root in (args.root, args.baseline):
            if not root.is_dir():
                raise ValueError(f"source directory does not exist: {root}")
        pack, test, runner = _input(args)
        candidates = rank_changes(pack, args.root, args.baseline)
        graph = build_graph(args.root).graph
        result = probe(args.root, test, candidates[0] if candidates else None, runner=runner)
        traces = contract_traces(
            graph,
            {node.id for node in pack.nodes},
            (args.root / test).resolve().relative_to(args.root.resolve()).as_posix(),
            result["before_exit_code"],
            result.get("after_exit_code"),
        )
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    verified = result["verified"] is True
    report = {
        "schema": "gatekeeper.diagnosis.v1",
        "candidates": [
            {"id": candidate.id, "score": candidate.score, "file": candidate.file}
            for candidate in candidates
        ],
        "gaps": [gap.model_dump(mode="json") for gap in pack.gaps],
        "probe": result,
        "contract_mapping": "mapped" if traces else "not_mapped",
        "contracts": [trace.model_dump(mode="json") for trace in traces],
        "suggested_fix": (
            {
                "id": candidates[0].id,
                "file": candidates[0].file,
                "lines": [candidates[0].start, candidates[0].end],
                "replacement": candidates[0].replacement,
            }
            if verified
            else None
        ),
    }
    if runner is not None:
        report["vitest"] = {
            "failures": [item.model_dump(mode="json") for item in runner.failures],
            "runs": runner.reports,
            "question": pack.question,
        }
    text = json.dumps(report, indent=2) + "\n"
    destination = args.out or (Path("suggestions.json") if runner is not None else None)
    try:
        if destination is not None:
            protected = [args.pack, args.graph, args.vitest_report, args.root / test]
            protected.extend(args.root / candidate.file for candidate in candidates)
            protected.extend(args.baseline / candidate.file for candidate in candidates)
            if destination.resolve() in {path.resolve() for path in protected if path is not None}:
                raise ValueError("output would overwrite a diagnosis input")
            _write_report(destination, text)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(text, end="")
    return 0 if verified else 1


def _write_report(destination: Path, text: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=destination.parent, delete=False
        ) as handle:
            temporary = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def rank_changes(pack: ContextPack, root: Path, baseline: Path) -> list[Candidate]:
    """Use context scores to order symbols whose source differs from the baseline."""
    previous = build_graph(baseline).graph.nodes
    candidates = []
    for node in pack.nodes:
        old_node = previous.get(node.id)
        if node.file is None or node.range is None or old_node is None:
            continue
        if "#" not in node.id or old_node.range is None:
            continue
        start, end = node.range
        current = "".join(_lines(root, node.file)[start - 1 : end])
        old_start, old_end = old_node.range.start, old_node.range.end
        replacement = "".join(_lines(baseline, node.file)[old_start - 1 : old_end])
        if current and replacement and current != replacement:
            candidates.append(
                Candidate(node.id, node.file, start, end, node.score, current, replacement)
            )
    return sorted(candidates, key=lambda candidate: (-candidate.score, candidate.id))


class ProbeResult(TypedDict):
    verified: bool
    before_exit_code: int
    before_output: str
    after_exit_code: NotRequired[int]
    after_output: NotRequired[str]
    regression_exit_code: NotRequired[int]


def probe(
    root: Path,
    test: Path,
    candidate: Candidate | None,
    *,
    runner: Callable[[Path, Path], subprocess.CompletedProcess[str]] | None = None,
) -> ProbeResult:
    """Confirm the test goes from failure to success after restoring one symbol."""
    test_path = (root / test).resolve().relative_to(root.resolve())
    if not (root / test_path).is_file():
        raise ValueError(f"test file does not exist: {test_path}")
    with TemporaryDirectory(prefix="gatekeeper-probe-") as temporary:
        copy = Path(temporary) / "repo"
        ignored = (".git",) if runner is not None else (".git", "node_modules")
        shutil.copytree(root, copy, symlinks=True, ignore=shutil.ignore_patterns(*ignored))
        run = runner or _run_test
        before = run(copy, test_path)
        result: ProbeResult = {
            "verified": False,
            "before_exit_code": before.returncode,
            "before_output": before.stdout,
        }
        if before.returncode != 1 or candidate is None:
            return result
        lines = _lines(copy, candidate.file)
        span = slice(candidate.start - 1, candidate.end)
        if "".join(lines[span]) != candidate.current:
            raise ValueError(f"source changed during diagnosis: {candidate.file}")
        lines[span] = [candidate.replacement]
        (copy / candidate.file).write_bytes("".join(lines).encode("utf-8"))
        after = run(copy, test_path)
        result["verified"] = after.returncode == 0
        result["after_exit_code"] = after.returncode
        result["after_output"] = after.stdout
        if result["verified"]:
            regression = (
                runner.regression(copy)
                if isinstance(runner, VitestRunner)
                else subprocess.run(
                    ["node", "--test"],
                    cwd=copy,
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )
            )
            result["regression_exit_code"] = regression.returncode
            result["verified"] = regression.returncode == 0
        return result


def _lines(root: Path, file: str) -> list[str]:
    path = (root / file).resolve()
    path.relative_to(root.resolve())
    return path.read_bytes().decode("utf-8").splitlines(keepends=True)


def _run_test(root: Path, test: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["node", "--test", "--test-reporter=tap", "--", str(test)],
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=30,
        check=False,
    )
