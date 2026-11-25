"""Conditional repair with a shared public-test acceptance gate."""

from __future__ import annotations

import itertools
import shutil
import subprocess
import time
from argparse import Namespace
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import BaseModel

from gatekeeper_graph.benchmark import Answer, Edit, _agent
from gatekeeper_graph.builder import build_graph
from gatekeeper_graph.context.analyse import analyse
from gatekeeper_graph.context.commands import context_client
from gatekeeper_graph.context.eval_context import MeasuredClient
from gatekeeper_graph.context.expand import expand
from gatekeeper_graph.context.graph_index import GraphIndex
from gatekeeper_graph.context.search import SearchIndex
from gatekeeper_graph.context.shortlist import build_shortlist
from gatekeeper_graph.diagnosis import _write_report
from gatekeeper_graph.llm.base import LLMClient
from gatekeeper_graph.models import NodeKind
from gatekeeper_graph.reasoning import assess, load_items
from gatekeeper_graph.verification import run_suite


class Outcome(BaseModel):
    accepted: bool = False
    route: str = "unresolved"
    candidates: tuple[str, ...] = ()
    edits: tuple[Edit, ...] = ()
    seconds: float = 0
    tokens: int | None = 0
    agent_called: bool = False
    attempts: int = 0


def check_patch(
    root: Path, edits: tuple[Edit, ...], oracle: str | None = None, runner: str = "node"
) -> bool:
    if not edits:
        return False
    with TemporaryDirectory(prefix="gatekeeper-check-") as temporary:
        copy = Path(temporary) / "app"
        ignored = (".git",)
        shutil.copytree(root, copy, symlinks=True, ignore=shutil.ignore_patterns(*ignored))
        try:
            before = (
                run_suite(copy, runner, Path(temporary) / "before.json") if oracle is None else None
            )
            changed_files: set[str] = set()
            for edit in edits:
                path = (copy / edit.file).resolve()
                relative = path.relative_to(copy.resolve())
                if relative.parts[0] != "src" or not edit.old:
                    return False
                changed_files.add(relative.as_posix())
                source = path.read_text()
                if source.count(edit.old) != 1:
                    return False
                path.write_text(source.replace(edit.old, edit.new))
            if oracle is not None:
                (copy / "oracle.mjs").write_text(oracle)
                return (
                    subprocess.run(
                        ["node", "--test", "oracle.mjs"],
                        cwd=copy,
                        capture_output=True,
                        timeout=30,
                        check=False,
                    ).returncode
                    == 0
                )
            after = run_suite(copy, runner, Path(temporary) / "after.json")
            if not after.passed or before is None or not before.names <= after.names:
                return False
            if after.skipped > before.skipped:
                return False
            return not (
                load_items(copy)
                and any(
                    finding.status != "verified"
                    for finding in assess(copy, run_checks=True)
                    if changed_files.intersection(finding.files)
                )
            )
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return False


def repair_prompt(root: Path, question: str, scored: list[str]) -> str:
    sources = "\n".join(
        f"FILE {path.relative_to(root)}\n{path.read_text()}"
        for path in sorted((root / "src").glob("*"))
        if path.is_file()
    )
    context = "\n".join(scored[:12])
    prompt = (
        "Repair this repository. Use only this working directory. Return JSON with ranked "
        "path#symbol candidates and exact source edits. Each old text must match once. "
        "Do not change tests. All source, public tests and Git history are available. "
        "The source snapshot below should suffice without extra tool calls.\n"
        f"Symptom: {question}\nRetrieved ids: {context}\n{sources}\n"
        "Public tests:\n"
        + "\n".join(
            p.read_text() for p in sorted(root.rglob("*.test.*")) if "node_modules" not in p.parts
        )
    )
    return prompt


def conditional_repair(
    root: Path,
    question: str,
    baseline: Path | None,
    strategy: str,
    work: Path,
    agent_args: Namespace | None = None,
    runner: str = "node",
    *,
    intent_client: LLMClient | None = None,
) -> Outcome:
    started = time.perf_counter()
    work.mkdir(parents=True, exist_ok=True)
    result = Outcome()
    graph = build_graph(root).graph
    scored: list[str] = []
    if strategy in {"graph", "retrieval"}:
        client = MeasuredClient(intent_client or context_client())
        intent = analyse(question, graph, client).intent
        index = GraphIndex(graph)
        shortlist = build_shortlist(intent, index, SearchIndex.build(graph))
        scored = [item.node_id for item in shortlist]
        if strategy == "graph":
            reached, _ = expand(intent.problem_type, intent.confidence, scored[:3], index)
            scored.extend(node for node in reached.nodes if node not in scored)
        result.tokens = client.tokens
    elif strategy != "git":
        raise ValueError("strategy must be git, retrieval, or graph")

    changes: dict[str, Edit] = {}
    if baseline is not None:
        previous = build_graph(baseline).graph
        for node in graph.nodes.values():
            old = previous.nodes.get(node.id)
            if node.kind in {NodeKind.FILE, NodeKind.MODULE, NodeKind.CONTRACT, NodeKind.EXTERNAL}:
                continue
            if old is None or node.range is None or old.range is None or not node.file:
                continue
            current_text = "".join(
                (root / node.file)
                .read_text()
                .splitlines(keepends=True)[node.range.start - 1 : node.range.end]
            )
            previous_text = "".join(
                (baseline / node.file)
                .read_text()
                .splitlines(keepends=True)[old.range.start - 1 : old.range.end]
            )
            if current_text != previous_text:
                changes[node.id] = Edit(file=node.file, old=current_text, new=previous_text)
    order = sorted(changes) if strategy == "git" else [key for key in scored if key in changes]
    result.candidates = tuple(order[:3])
    # Shared bounds keep the test-search budget equivalent across ablations.
    proposals = itertools.chain(
        itertools.combinations(order[:6], 1), itertools.combinations(order[:6], 2)
    )
    for proposal in itertools.islice(proposals, 12):
        result.attempts += 1
        edits = tuple(changes[key] for key in proposal)
        if check_patch(root, edits, runner=runner):
            result.accepted = True
            result.route = "verified"
            result.edits = edits
            result.candidates = tuple(
                [*proposal, *(key for key in order if key not in proposal)][:3]
            )
            result.seconds = time.perf_counter() - started
            return result
    if agent_args is not None:
        result.agent_called = True
        prompt = repair_prompt(root, question, scored)
        response = _agent(root, prompt, work, agent_args)
        answer: Answer = response.answer
        result.candidates = answer.candidates
        result.edits = answer.edits
        result.accepted = check_patch(root, answer.edits, runner=runner)
        result.route = "agent_verified" if result.accepted else "rejected"
        used = response.usage
        if result.tokens is not None and used:
            result.tokens += used["input_tokens"] + used["output_tokens"]
        else:
            result.tokens = None
    result.seconds = time.perf_counter() - started
    return result


def command(args: Namespace) -> int:
    if args.runner == "vitest" and not (args.root / "node_modules/vitest/vitest.mjs").is_file():
        raise ValueError("install the repository's Vitest dependencies first")
    with TemporaryDirectory(prefix="gatekeeper-repair-") as temporary:
        result = conditional_repair(
            args.root.resolve(),
            args.question,
            args.baseline,
            args.strategy,
            Path(temporary),
            args if args.agent_model else None,
            runner=args.runner,
        )
    _write_report(args.out, result.model_dump_json(indent=2) + "\n")
    print(result.model_dump_json(indent=2))
    return 0 if result.accepted else 1
