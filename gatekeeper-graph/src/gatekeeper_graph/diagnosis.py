"""Rank changed symbols and verify one candidate against a failing Node test."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from argparse import ArgumentParser, Namespace, _SubParsersAction
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NotRequired, TypedDict

from gatekeeper_graph.builder import build_graph
from gatekeeper_graph.context.pack import ContextPack
from gatekeeper_graph.contracts import contract_traces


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
    command.add_argument("pack", type=Path)
    command.add_argument("--root", type=Path, required=True)
    command.add_argument("--baseline", type=Path, required=True)
    command.add_argument("--test", type=Path, required=True, help="Node test file in the repo")


def diagnose(args: Namespace) -> int:
    try:
        pack = ContextPack.model_validate_json(args.pack.read_bytes())
        for root in (args.root, args.baseline):
            if not root.is_dir():
                raise ValueError(f"source directory does not exist: {root}")
        candidates = rank_changes(pack, args.root, args.baseline)
        graph = build_graph(args.root).graph
        result = probe(args.root, args.test, candidates[0] if candidates else None)
        traces = contract_traces(
            graph,
            {node.id for node in pack.nodes},
            (args.root / args.test).resolve().relative_to(args.root.resolve()).as_posix(),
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
    print(json.dumps(report, indent=2))
    return 0 if verified else 1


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


def probe(root: Path, test: Path, candidate: Candidate | None) -> ProbeResult:
    """Confirm the test goes from failure to success after restoring one symbol."""
    test_path = (root / test).resolve().relative_to(root.resolve())
    if not (root / test_path).is_file():
        raise ValueError(f"test file does not exist: {test_path}")
    with TemporaryDirectory(prefix="gatekeeper-probe-") as temporary:
        copy = Path(temporary) / "repo"
        shutil.copytree(
            root, copy, symlinks=True, ignore=shutil.ignore_patterns(".git", "node_modules")
        )
        before = _run_test(copy, test_path)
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
        after = _run_test(copy, test_path)
        result["verified"] = after.returncode == 0
        result["after_exit_code"] = after.returncode
        result["after_output"] = after.stdout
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
