"""Prepare a bounded context and record observed development evidence."""

from __future__ import annotations

import json
import re
import shlex
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gatekeeper_graph.context.budget import estimate_tokens
from gatekeeper_graph.memory.graph import Graph, Memory, terms
from gatekeeper_graph.memory.index import digest, is_test
from gatekeeper_graph.memory.settings import Budget

_FACTS = {"Requirement", "Contract", "Decision", "Assumption"}
_RETRIEVABLE = _FACTS | {"Component", "Code", "Test"}
_STATES = {"declared": 4, "verified": 5, "contradicted": 2, "unknown": 0}
_LABEL = re.compile(r"^(requirement|contract|decision|assumption)\s*:\s*(.+)", re.I)
_REPLACES = re.compile(r"\b(supersedes?|replaces?|contradicts?)\s+`?([\w]+:[a-f0-9]{16})", re.I)
_TEST = re.compile(r"\b(?:pytest|unittest|vitest|jest|node\s+--test|npm\s+test|cargo\s+test)\b")
_WRITE_TOOLS = {"write", "edit", "apply_patch", "multiedit"}


@dataclass(frozen=True)
class TestOutcome:
    index: int
    command: str
    status: str
    exit_code: int | None
    paths: frozenset[str]


@dataclass
class Prepared:
    task: str
    context: str
    paths: list[str]
    seeds: list[str]
    hashes: dict[str, str]
    metrics: dict[str, Any]


def retrieve(
    graph: Graph, prompt: str, paths: list[str], budget: Budget
) -> tuple[str, dict[str, Any]]:
    started = time.monotonic()
    words = terms(prompt)
    nodes = {
        row[0]: row[1:]
        for row in graph.db.execute(
            "SELECT id,kind,text,status,provenance,first_turn,last_turn FROM nodes "
            "WHERE status NOT IN ('stale','superseded')"
        )
        if row[1] in _RETRIEVABLE and row[0] != "component:workspace"
    }
    adjacent: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    edges = list(
        graph.db.execute(
            "SELECT source,target,kind,status FROM edges "
            "WHERE status IN ('verified','declared','unknown')"
            " ORDER BY source,target,kind"
        )
    )
    for source, target, kind, status in edges:
        if source not in nodes or target not in nodes:
            continue
        test_origin = source.startswith("code:") and is_test(source.removeprefix("code:"))
        if not (test_origin and kind in {"consumes", "depends_on"}):
            adjacent[source].append((target, kind, status))
        if kind != "contains":
            adjacent[target].append((source, kind, status))

    best: dict[str, tuple[int, str]] = {}
    queue: deque[tuple[str, int, int]] = deque()
    for node_id, (_, text, _, _, _, _) in nodes.items():
        overlap = len(words & terms(text))
        direct = node_id.removeprefix("code:") in paths
        score = min(overlap, 6) * 4 + (10 if direct else 0)
        if score:
            reason = "file scope" if direct and not overlap else "lexical overlap"
            best[node_id] = (score, reason)
            queue.append((node_id, score, 0))
    while queue:
        source, score, depth = queue.popleft()
        if depth == budget.depth:
            continue
        for target, kind, status in adjacent[source]:
            candidate = score - (7 if status == "unknown" else 4)
            if candidate > best.get(target, (0, ""))[0]:
                best[target] = (candidate, f"{kind} via {source}")
                queue.append((target, candidate, depth + 1))

    def rank(node_id: str) -> tuple[int, int, str]:
        kind, _, status, _, _, last = nodes[node_id]
        priority = 16 if kind in _FACTS else 4 if kind == "Test" else 0
        recency = 0 if kind == "Requirement" and status in {"declared", "verified"} else -last
        return -(best[node_id][0] + priority + _STATES.get(status, 0)), recency, node_id

    ranked = sorted(best, key=rank)
    render_started = time.monotonic()
    rendered: list[str] = []
    selected: dict[str, str] = {}
    mentions: set[str] = set()
    header = "Gatekeeper workspace memory. Entries carry evidence status.\n"
    for node_id in ranked:
        if len(selected) >= budget.nodes:
            break
        kind, statement, status, source, first, _ = nodes[node_id]
        if kind == "Code" and len(selected) >= max(1, budget.nodes // 2):
            continue
        normalized = " ".join(statement.split())
        if normalized.casefold() in mentions:
            continue
        source = " ".join(source.split())[:100]
        line = f"- {node_id} [{status}, turn {first}, {source}] {normalized[:360]}\n"
        if estimate_tokens(header + "".join(rendered) + line) > budget.tokens:
            continue
        rendered.append(line)
        mentions.add(normalized.casefold())
        selected[node_id] = best[node_id][1]
    included_edges = []
    for source, target, kind, status in edges:
        if source in selected and target in selected:
            line = f"- {source} {kind} {target} [{status}]\n"
            if estimate_tokens(header + "".join(rendered) + line) <= budget.tokens:
                rendered.append(line)
                included_edges.append([source, target, kind, status])
    context = header + "".join(rendered) if rendered else ""
    return context, {
        "selected_nodes": selected,
        "selected_edges": included_edges,
        "context_tokens_estimated": estimate_tokens(context),
        "retrieval_seconds": render_started - started,
        "rendering_seconds": time.monotonic() - render_started,
    }


def prepare(memory: Memory, prompt: str, budget: Budget) -> Prepared:
    started = time.monotonic()
    task = f"task:{uuid.uuid4().hex}"
    with memory.graph(budget, task=task) as graph:
        opened = time.monotonic()
        matches = graph.matches(prompt)
        seeds = [path for path, _ in matches[: max(1, budget.files // 3)]]
        paths = graph.expand(seeds, budget)
        expanded = time.monotonic()
        context, metrics = retrieve(graph, prompt, paths, budget)
        graph.node(
            task,
            "Task",
            " ".join(prompt.split())[:160],
            "declared",
            "user prompt",
            prompt_hash=digest(prompt.encode()),
        )
        hashes = {path: entry.hash for path, entry in graph.files.items()}
        metrics.update(graph.metrics())
        metrics["lookup_refresh_seconds"] = opened - started
        metrics["expansion_seconds"] = expanded - opened
    metrics["seconds"] = time.monotonic() - started
    return Prepared(task, context, paths, seeds, hashes, metrics)


def _facts(prompt: str, summary: str) -> list[tuple[str, str, str]]:
    facts = []
    for source, text in (("user prompt", prompt), ("visible assistant summary", summary)):
        in_code = False
        for raw in text.splitlines():
            line = raw.strip().lstrip("-* ").strip()
            if line.startswith(("```", "~~~")):
                in_code = not in_code
                continue
            if in_code or not line or line.startswith("#") or line.endswith(":"):
                continue
            label = _LABEL.match(line)
            if label:
                kind, statement = label[1].title(), label[2]
            elif source == "user prompt" and len(line.split()) >= 4:
                kind, statement = "Requirement", line
            elif re.search(r"\b(?:I chose|I used|I kept|I moved|I implemented)\b", line):
                kind, statement = "Decision", line
            else:
                continue
            facts.append((kind, " ".join(statement.split())[:400], source))
            if len(facts) >= (24 if source == "user prompt" else 32):
                break
    return facts


def _record_facts(
    graph: Graph, prepared: Prepared, prompt: str, summary: str, scope: list[str]
) -> None:
    for kind, statement, source in _facts(prompt, summary):
        node_id = f"{kind.lower()}:{digest(statement.casefold().encode())[:16]}"
        existing = graph.db.execute("SELECT status FROM nodes WHERE id=?", (node_id,)).fetchone()
        status = (
            existing[0]
            if existing and existing[0] in {"superseded", "contradicted"}
            else ("declared" if source == "user prompt" else "unknown")
        )
        graph.node(node_id, kind, statement, status, source)
        graph.edge(
            prepared.task,
            node_id,
            "requires" if kind == "Requirement" else "relies_on",
            status,
            source,
        )
        matched = [p for p, _ in graph.matches(statement) if p in scope]
        for path in (matched or scope)[:4]:
            graph.edge(
                f"code:{path}",
                node_id,
                "implements" if kind == "Requirement" else "relies_on",
                "unknown",
                source,
            )
        if source != "user prompt":
            continue
        for match in _REPLACES.finditer(statement):
            verb, old = match.groups()
            if (
                old == node_id
                or not graph.db.execute(
                    "SELECT 1 FROM nodes WHERE id=? AND kind IN ('Requirement','Contract',"
                    "'Decision','Assumption')",
                    (old,),
                ).fetchone()
            ):
                continue
            contradiction = verb.lower().startswith("contradict")
            graph.db.execute(
                "UPDATE nodes SET status=?,last_turn=? WHERE id=?",
                ("contradicted" if contradiction else "superseded", graph.turn, old),
            )
            graph.edge(
                node_id, old, "violates" if contradiction else "supersedes", "declared", source
            )


def _observations(
    root: Path, files: set[str], tools: list[dict[str, Any]]
) -> tuple[dict[str, str], list[TestOutcome], int]:
    accessed: dict[str, str] = {}
    tests = []
    for idx, event in enumerate(tools):
        tool = event.get("tool", "unknown")
        args = event.get("input") or {}
        metadata = event.get("metadata") or {}
        for key in ("path", "filePath", "file_path", "file"):
            value = args.get(key)
            if isinstance(value, str):
                candidate = Path(value)
                if candidate.is_absolute():
                    candidate = (
                        candidate.relative_to(root) if candidate.is_relative_to(root) else candidate
                    )
                normalized = candidate.as_posix()
                if normalized in files:
                    accessed[normalized] = tool
        command = args.get("command", "")
        if isinstance(command, str) and _TEST.search(command):
            details = metadata.get("metadata") or {}
            exit_code = details.get("exit", details.get("exitCode"))
            if exit_code is None:
                exit_code = metadata.get("exit", metadata.get("exitCode"))
            try:
                words = shlex.split(command)
            except ValueError:
                words = []
            filtered = any(
                word.startswith(("-k", "-m"))
                for word in words[1:]
                if word not in {"-m"} or "pytest" not in words[:3]
            )
            selected = set() if filtered else {word.removeprefix("./") for word in words}
            status = "unknown"
            output = event.get("output")
            actual_result = isinstance(output, str) and re.search(
                r"(?im)(?:\b[1-9]\d*\s+(?:passed|failed)\b|^# tests [1-9]\d*|Ran [1-9]\d* tests)",
                output,
            )
            if type(exit_code) is int and actual_result and not re.search(r"[|;&\n]", command):
                status = "verified" if exit_code == 0 else "contradicted"
            tests.append(
                TestOutcome(idx, command[:240], status, exit_code, frozenset(selected & files))
            )
    last_write = max(
        (idx for idx, event in enumerate(tools) if event.get("tool") in _WRITE_TOOLS), default=-1
    )
    return accessed, tests, last_write


def _link_test(
    graph: Graph, task: str, test: TestOutcome, related: set[str], after_writes: bool
) -> None:
    turn_key = task.split(":")[1]
    test_id = graph.node(
        f"test:{turn_key}:{test.index}",
        "Test",
        test.command,
        test.status,
        "OpenCode shell",
        exit_code=test.exit_code,
    )
    observed = "verified" if type(test.exit_code) is int else "unknown"
    evidence = graph.node(
        f"evidence:{turn_key}:{test.index}",
        "Evidence",
        f"Shell exit {test.exit_code}",
        observed,
        "OpenCode tool event",
        tool_index=test.index,
    )
    graph.edge(test_id, evidence, "evidenced_by", observed, "tool completion")
    graph.edge(task, test_id, "evidenced_by", test.status, "turn observation")
    if not after_writes:
        return
    for path in sorted(related):
        graph.edge(test_id, f"code:{path}", "relies_on", "unknown", "turn scope")
    if test.status == "unknown" or not test.paths:
        return
    for contract_id, details in graph.db.execute(
        "SELECT id,details FROM nodes WHERE kind='Contract' AND status!='superseded'"
    ):
        paths = set(json.loads(details).get("test_paths", []))
        if paths and paths.issubset(test.paths):
            relation = "verifies" if test.status == "verified" else "violates"
            graph.edge(test_id, contract_id, relation, "verified", "declared contract test")
            graph.db.execute(
                "UPDATE nodes SET status=?,last_turn=? WHERE id=?",
                (test.status, graph.turn, contract_id),
            )


def record(
    memory: Memory, prepared: Prepared, prompt: str, result: dict[str, Any], budget: Budget
) -> dict[str, Any]:
    started = time.monotonic()
    with memory.graph(budget, task=prepared.task) as graph:
        hashes = {p: f.hash for p, f in graph.files.items()}
        changed = {
            p: [prepared.hashes.get(p), hashes.get(p)]
            for p in sorted(hashes.keys() | prepared.hashes.keys())
            if prepared.hashes.get(p) != hashes.get(p)
        }
        tools = result.get("tools", [])
        accessed, tests, last_write = _observations(graph.root, set(hashes), tools)
        seeds = [*changed, *accessed, *prepared.seeds]
        expand_started = time.monotonic()
        scope = graph.expand(seeds, budget)
        expanded = time.monotonic()
        # Preserve the complete observed change set even when parsing is budgeted.
        if changed:
            change_id = graph.node(
                f"change:{prepared.task.split(':')[1]}",
                "Change",
                f"{len(changed)} indexed paths changed",
                "verified",
                "pre/post content hashes",
                paths=changed,
                diff_ref=digest(json.dumps(changed, sort_keys=True).encode()),
            )
            graph.edge(change_id, prepared.task, "evidenced_by", "verified", "turn observation")
            for path in changed:
                code = f"code:{path}"
                if graph.db.execute("SELECT 1 FROM nodes WHERE id=?", (code,)).fetchone():
                    graph.edge(code, change_id, "changed_by", "verified", path)
        success = result.get("returncode") == 0 and result.get("stop_reason") == "stop"
        extract_started = time.monotonic()
        _record_facts(
            graph, prepared, prompt, result.get("final_text", "") if success else "", scope
        )
        extracted = time.monotonic()
        activity = dict(sorted(accessed.items())[: budget.files])
        graph.node(
            prepared.task,
            "Task",
            " ".join(prompt.split())[:160],
            "verified" if success else "unknown",
            "user prompt",
            prompt_hash=digest(prompt.encode()),
            tools=result.get("tool_counts", {}),
            accessed=activity,
            stop_reason=result.get("stop_reason"),
        )
        for test in tests[: budget.nodes]:
            related = set(scope).intersection(changed.keys() | test.paths)
            _link_test(graph, prepared.task, test, related, test.index > last_write)
        metrics = graph.metrics()
    metrics.update(
        seconds=time.monotonic() - started,
        changed_paths=sorted(changed),
        test_observations=len(tests),
        expansion_seconds=expanded - expand_started,
        extraction_seconds=extracted - extract_started,
    )
    return metrics
