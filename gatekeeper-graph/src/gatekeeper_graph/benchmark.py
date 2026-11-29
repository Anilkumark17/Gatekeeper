"""Paired seeded-bug evaluation with a coding agent and test-verified patches."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import statistics
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field

from gatekeeper_graph.builder import build_graph
from gatekeeper_graph.context.agent import build_context
from gatekeeper_graph.context.commands import context_client
from gatekeeper_graph.context.eval_context import MeasuredClient
from gatekeeper_graph.diagnosis import _write_report, probe, rank_changes
from gatekeeper_graph.llm.config import load_config
from gatekeeper_graph.store import save_graph

ARMS = ("agent", "documented", "gatekeeper")
TEST = "benchmark.test.mjs"


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    app: str
    cause: str
    old: str
    new: str
    question: str
    imports: str
    assertion: str


class Suite(BaseModel):
    version: int
    documents: dict[str, str]
    cases: tuple[Case, ...]


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file: str
    old: str
    new: str


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidates: tuple[str, ...] = Field(min_length=1, max_length=3)
    explanation: str
    edits: tuple[Edit, ...]


class AgentResponse(BaseModel):
    answer: Answer
    usage: dict[str, int]
    command: tuple[str, ...]


class RetrievalMetrics(BaseModel):
    added_seconds: float
    model_calls: int
    model_tokens: int | None
    context_nodes: tuple[str, ...]
    ranked_candidates: tuple[str, ...]
    probe_verified: bool
    fallback_reason: str | None


class Trial(BaseModel):
    case: str
    app: str
    arm: str
    status: Literal["error", "complete"] = "error"
    error: str | None = None
    seconds: float = 0
    top_three: bool = False
    fix_pass: bool = False
    total_tokens: int | None = None
    agent: AgentResponse | None = None
    gatekeeper: RetrievalMetrics | None = None


class ArmSummary(TypedDict):
    runs: int
    errors: int
    top_three_accuracy: float
    fix_pass_rate: float
    median_seconds: float | None
    median_tokens: float | None


class PairedSummary(TypedDict):
    correct_in_both: int
    median_gatekeeper_seconds: float | None
    median_baseline_seconds: float | None


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=GateKeeper benchmark",
            "-c",
            "user.email=benchmark@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=root,
        env={
            **os.environ,
            "GIT_AUTHOR_DATE": "2026-11-24T00:00:00Z",
            "GIT_COMMITTER_DATE": "2026-11-24T00:00:00Z",
        },
        check=True,
        capture_output=True,
        text=True,
    )


def test_app(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["node", "--test", TEST],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def prepare(case: Case, suite_path: Path, root: Path) -> tuple[str, Path]:
    fixtures = suite_path.parent.parent / "tests/fixtures"
    shutil.copytree(fixtures / case.app, root)
    overlay = suite_path.parent / "apps" / case.app
    if overlay.is_dir():
        shutil.copytree(overlay, root, dirs_exist_ok=True)
    (root / TEST).write_text(
        "import { test } from 'node:test';\nimport assert from 'node:assert/strict';\n"
        + case.imports
        + "\ntest('application behavior', () => {\n"
        + case.assertion
        + "\n});\n",
        encoding="utf-8",
    )
    healthy = test_app(root)
    if healthy.returncode != 0:
        raise ValueError(f"{case.id}: baseline test fails: {healthy.stdout}{healthy.stderr}")
    _git(root, "init", "-q")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "Initial application")
    good = root.parent / "known-good"
    shutil.copytree(root, good, ignore=shutil.ignore_patterns(".git"))
    target = root / case.cause.split("#")[0]
    source = target.read_text(encoding="utf-8")
    if source.count(case.old) != 1:
        raise ValueError(f"{case.id}: mutation must match exactly once")
    target.write_text(source.replace(case.old, case.new), encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "Update application")
    broken = test_app(root)
    if broken.returncode != 1:
        raise ValueError(f"{case.id}: mutation did not fail the test")
    return broken.stdout + broken.stderr, good


def verify_edits(root: Path, edits: tuple[Edit, ...]) -> bool:
    if not edits:
        return False
    with TemporaryDirectory(prefix="gatekeeper-fix-") as temporary:
        copy = Path(temporary) / "app"
        shutil.copytree(root, copy, ignore=shutil.ignore_patterns(".git"))
        for edit in edits:
            path = (copy / edit.file).resolve()
            relative = path.relative_to(copy.resolve())
            if relative.parts[0] != "src":
                return False
            source = path.read_text(encoding="utf-8")
            if not edit.old or source.count(edit.old) != 1:
                return False
            path.write_text(source.replace(edit.old, edit.new), encoding="utf-8")
        return test_app(copy).returncode == 0


def _gatekeeper(root: Path, good: Path, question: str, work: Path) -> RetrievalMetrics:
    started = time.perf_counter()
    graph = work / "graph.json"
    save_graph(build_graph(root).graph, graph)
    client = MeasuredClient(context_client())
    pack = build_context(question, graph, root, client)
    if pack.analysis.fallback_reason and "unavailable" in pack.analysis.fallback_reason:
        raise ValueError(pack.analysis.fallback_reason)
    candidates = rank_changes(pack, root, good)
    result = probe(root, Path(TEST), candidates[0] if candidates else None)
    evidence = {
        "context": pack.model_dump(mode="json", by_alias=True),
        "ranked_candidates": [candidate.id for candidate in candidates],
        "probe": result,
        "suggested_fix": (
            {
                "file": candidates[0].file,
                "old": candidates[0].current,
                "new": candidates[0].replacement,
            }
            if result["verified"]
            else None
        ),
    }
    text = json.dumps(evidence, indent=2)
    (root / "gatekeeper.json").write_text(text, encoding="utf-8")
    (work / "gatekeeper.json").write_text(text, encoding="utf-8")
    return RetrievalMetrics(
        added_seconds=time.perf_counter() - started,
        model_calls=client.calls,
        model_tokens=client.tokens,
        context_nodes=tuple(node.id for node in pack.nodes),
        ranked_candidates=tuple(candidate.id for candidate in candidates),
        probe_verified=result["verified"],
        fallback_reason=pack.analysis.fallback_reason,
    )


def _agent(root: Path, prompt: str, work: Path, args: argparse.Namespace) -> AgentResponse:
    provider = getattr(args, "agent_provider", "codex")
    if provider in {"groq", "ollama"}:
        return _text_agent(root, prompt, work, args)
    if provider != "codex":
        raise ValueError(f"unsupported coding agent provider: {provider}")
    schema = work / "answer.schema.json"
    schema.write_text(json.dumps(Answer.model_json_schema()), encoding="utf-8")
    answer_path = work / "answer.json"
    command = [
        "codex",
        "exec",
        "--ignore-user-config",
        "--ephemeral",
        "--sandbox",
        "read-only",
        "--model",
        args.agent_model,
        "-c",
        f'model_reasoning_effort="{args.effort}"',
        "--json",
        "--output-schema",
        str(schema),
        "--output-last-message",
        str(answer_path),
        "-C",
        str(root),
        "-",
    ]
    (work / "prompt.txt").write_text(prompt, encoding="utf-8")
    with (work / "events.jsonl").open("w") as events, (work / "stderr.log").open("w") as errors:
        result = subprocess.run(
            command,
            input=prompt,
            text=True,
            stdout=events,
            stderr=errors,
            timeout=args.timeout,
            check=False,
        )
    if result.returncode != 0:
        raise ValueError(f"coding agent exited {result.returncode}; see {work / 'stderr.log'}")
    answer = Answer.model_validate_json(answer_path.read_bytes())
    usage: dict[str, int] = {}
    for line in (work / "events.jsonl").read_text().splitlines():
        event = json.loads(line)
        if event.get("type") == "turn.completed":
            usage = event.get("usage", {})
    return AgentResponse(answer=answer, usage=usage, command=tuple(command))


def _text_agent(root: Path, prompt: str, work: Path, args: argparse.Namespace) -> AgentResponse:
    """One bounded source-edit proposal; source inspection is supplied as text, not tools."""
    from gatekeeper_graph.builder import discover_files
    from gatekeeper_graph.llm.config import LLMConfig
    from gatekeeper_graph.llm.factory import make_client

    files = [*discover_files(root), *root.glob("*.md")]
    for name in (
        "package.json",
        "tsconfig.json",
        "jsconfig.json",
        "gatekeeper.contracts.json",
        ".gatekeeper/reasoning.json",
    ):
        if (root / name).is_file():
            files.append(root / name)
    snapshot = "\n".join(
        f"FILE {path.relative_to(root)}\n{path.read_text()}" for path in sorted(set(files))
    )
    baseline = getattr(args, "baseline", None)
    if baseline is not None:
        snapshot += "\nHealthy reference source:\n" + "\n".join(
            f"REFERENCE {path.relative_to(baseline)}\n{path.read_text()}"
            for path in discover_files(baseline)
            if "src" in path.relative_to(baseline).parts[:1]
        )
    else:
        snapshot += "\nNo healthy reference revision is available.\n"
    user = (
        prompt + "\nRepository snapshot (all available code, tests and documentation):\n" + snapshot
    )
    work.mkdir(parents=True, exist_ok=True)
    (work / "prompt.txt").write_text(user)
    ollama = args.agent_provider == "ollama"
    client = getattr(args, "api_client", None) or make_client(
        LLMConfig(
            provider="ollama_http" if ollama else "langchain_groq",
            model=args.agent_model,
            base_url=getattr(args, "agent_base_url", None) or load_config().base_url,
            num_ctx=getattr(args, "agent_context", 8192) if ollama else 2048,
            num_predict=getattr(args, "max_output_tokens", 2048),
            timeout_s=args.timeout,
            retries=0,
        )
    )
    answer, stats = client.generate_structured(
        "You repair JavaScript/TypeScript from supplied repository text. Return JSON with ranked "
        "path#symbol candidates, explanation, and exact source edits. Do not edit tests or "
        "documentation. You have no shell tools. Preserve all stated requirements.",
        user,
        Answer,
    )
    (work / "answer.json").write_text(answer.model_dump_json(indent=2) + "\n")
    (work / "usage.json").write_text(stats.model_dump_json(indent=2) + "\n")
    usage = {}
    if stats.prompt_tokens is not None and stats.output_tokens is not None:
        usage = {"input_tokens": stats.prompt_tokens, "output_tokens": stats.output_tokens}
    label = "ollama-generate" if ollama else "groq-chat"
    return AgentResponse(answer=answer, usage=usage, command=(label, args.agent_model))


def _median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def summarize(results: list[Trial], total: int) -> dict[str, object]:
    arms: dict[str, ArmSummary] = {}
    for arm in ARMS:
        rows = [row for row in results if row.arm == arm]
        completed = [row for row in rows if row.status == "complete"]
        arms[arm] = {
            "runs": len(rows),
            "errors": len(rows) - len(completed),
            "top_three_accuracy": sum(bool(row.top_three) for row in rows) / total,
            "fix_pass_rate": sum(bool(row.fix_pass) for row in rows) / total,
            "median_seconds": _median([float(row.seconds) for row in completed]),
            "median_tokens": _median(
                [float(row.total_tokens) for row in completed if row.total_tokens is not None]
            ),
        }
    paired: dict[str, PairedSummary] = {}
    for baseline in ARMS[:2]:
        by_case = {str(row.case): row for row in results if row.arm == baseline and row.top_three}
        pairs = [
            (float(row.seconds), float(by_case[str(row.case)].seconds))
            for row in results
            if row.arm == "gatekeeper" and row.top_three and str(row.case) in by_case
        ]
        paired[baseline] = {
            "correct_in_both": len(pairs),
            "median_gatekeeper_seconds": _median([pair[0] for pair in pairs]),
            "median_baseline_seconds": _median([pair[1] for pair in pairs]),
        }
    all_complete = len(results) == total * len(ARMS) and all(
        row.status == "complete" for row in results
    )
    decision = "incomplete"
    if all_complete:
        assisted, documented = arms["gatekeeper"], arms["documented"]
        pair = paired["documented"]
        assisted_time = pair["median_gatekeeper_seconds"]
        baseline_time = pair["median_baseline_seconds"]
        speed_gain = (
            assisted_time is not None
            and baseline_time is not None
            and assisted_time < baseline_time
        )
        gain = assisted["top_three_accuracy"] > documented["top_three_accuracy"] or (
            assisted["top_three_accuracy"] >= documented["top_three_accuracy"] and speed_gain
        )
        decision = "continue" if assisted["top_three_accuracy"] >= 0.5 and gain else "stop"
    return {"cases": total, "arms": arms, "paired_times": paired, "proposal_stop_rule": decision}


def run(args: argparse.Namespace) -> int:
    suite_path = args.suite.resolve()
    suite = Suite.model_validate_json(suite_path.read_bytes())
    cases = [case for case in suite.cases if args.case is None or case.id == args.case]
    if not cases:
        raise ValueError("no cases selected")
    if len({case.id for case in cases}) != len(cases):
        raise ValueError("case ids must be unique")
    inputs = hashlib.sha256()
    files = [suite_path, *suite_path.parent.joinpath("apps").rglob("*")]
    for app in sorted({case.app for case in cases}):
        files.extend(suite_path.parent.parent.joinpath("tests/fixtures", app).rglob("*"))
    for path in sorted(files):
        if path.is_file() and path.name != ".DS_Store":
            inputs.update(path.relative_to(suite_path.parent.parent).as_posix().encode())
            inputs.update(path.read_bytes())
    if not args.dry_run and not context_client().is_available():
        raise ValueError(
            "context model is unavailable. Start the configured provider before running."
        )
    args.out.mkdir(parents=True, exist_ok=True)
    metadata = {
        "suite_sha256": hashlib.sha256(suite_path.read_bytes()).hexdigest(),
        "agent_model": args.agent_model,
        "effort": args.effort,
        "timeout": args.timeout,
        "seed": args.seed,
        "cases": [case.id for case in cases],
        "dry_run": args.dry_run,
        "inputs_sha256": inputs.hexdigest(),
        "context_llm": load_config().model_dump(mode="json"),
        "codex_version": subprocess.run(
            ["codex", "--version"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        if not args.dry_run
        else None,
    }
    manifest = args.out / "run.json"
    if manifest.is_file() and json.loads(manifest.read_text()) != metadata:
        raise ValueError("output contains a different run configuration")
    _write_report(manifest, json.dumps(metadata, indent=2) + "\n")
    result_path = args.out / "results.json"
    results = (
        [Trial.model_validate(row) for row in json.loads(result_path.read_text())]
        if result_path.is_file()
        else []
    )
    completed = {(row.case, row.arm) for row in results if row.status == "complete"}
    if args.dry_run:
        for case in cases:
            with TemporaryDirectory(prefix="gatekeeper-case-") as temporary:
                prepare(case, suite_path, Path(temporary) / "app")
            print(f"{case.id} healthy=pass planted=fail", flush=True)
        return 0
    jobs = [(case, arm) for case in cases for arm in ARMS]
    random.Random(args.seed).shuffle(jobs)
    for case, arm in jobs:
        if (case.id, arm) in completed:
            continue
        work = args.out.resolve() / "runs" / case.id / arm
        work.mkdir(parents=True, exist_ok=True)
        row = Trial(case=case.id, app=case.app, arm=arm)
        started = time.perf_counter()
        try:
            with TemporaryDirectory(prefix="gatekeeper-case-") as temporary:
                original = Path(temporary) / "original"
                failure, good = prepare(case, suite_path, original)
                root = Path(temporary) / "app"
                shutil.copytree(original, root)
                if arm != "agent":
                    (root / "CLAUDE.md").write_text(
                        "Read DECISIONS.md for the application behavior contract.\n",
                        encoding="utf-8",
                    )
                    (root / "DECISIONS.md").write_text(suite.documents[case.app] + "\n")
                prompt = (
                    "Diagnose this application using only the current working directory. "
                    "You have the source, a failing test, and Git history. "
                    "Read CLAUDE.md and DECISIONS.md if present. "
                    "Read gatekeeper.json if present for diagnostic context and probe evidence. "
                    "Return up to three ranked root-cause symbol ids using path#symbol syntax "
                    "(example src/helper.mjs#calculate). "
                    "Return exact source replacements as edits. "
                    "Include only code changes needed to make the test pass. "
                    "Keep the source and tests read-only. "
                    "The evaluator will apply your edits and test them.\n"
                    f"Symptom: {case.question}\nTest command: node --test {TEST}\n{failure}"
                )
                # Exclude fixture preparation from the measured diagnostic loop.
                started = time.perf_counter()
                added = (
                    _gatekeeper(root, good, case.question, work) if arm == "gatekeeper" else None
                )
                response = _agent(root, prompt, work, args)
                elapsed = time.perf_counter() - started
                answer = response.answer
                try:
                    fixed = verify_edits(root, answer.edits)
                except (OSError, ValueError):
                    fixed = False
                usage = response.usage
                agent_tokens = (
                    usage.get("input_tokens", 0) + usage.get("output_tokens", 0) if usage else None
                )
                extra_tokens = added.model_tokens if added is not None else 0
                total_tokens = (
                    agent_tokens + extra_tokens
                    if agent_tokens is not None and extra_tokens is not None
                    else None
                )
                row = Trial(
                    case=case.id,
                    app=case.app,
                    arm=arm,
                    status="complete",
                    seconds=elapsed,
                    top_three=case.cause in answer.candidates,
                    fix_pass=fixed,
                    total_tokens=total_tokens,
                    agent=response,
                    gatekeeper=added,
                )
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            row.error = str(exc)
            row.seconds = time.perf_counter() - started
        results = [old for old in results if (old.case, old.arm) != (case.id, arm)] + [row]
        _write_report(
            result_path,
            json.dumps([row.model_dump(mode="json") for row in results], indent=2) + "\n",
        )
        summary = summarize(results, len(cases))
        _write_report(args.out / "summary.json", json.dumps(summary, indent=2) + "\n")
        print(
            f"{case.id} {arm} {row.status} top3={row.top_three} "
            f"fix={row.fix_pass} seconds={row.seconds:.1f}",
            flush=True,
        )
        if row.status == "error":
            break
    print(json.dumps(summarize(results, len(cases)), indent=2))
    return 0 if all(row.status == "complete" for row in results) else 1


def add_command(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    command = commands.add_parser("benchmark", help="compare diagnosis on seeded cases")
    command.add_argument("--suite", type=Path, default=Path("benchmarks/suite.json"))
    command.add_argument("--out", type=Path, required=True)
    command.add_argument("--agent-model", required=True)
    command.add_argument("--effort", default="medium")
    command.add_argument("--timeout", type=int, default=240)
    command.add_argument("--seed", type=int, default=42)
    command.add_argument("--case")
    command.add_argument("--dry-run", action="store_true")
