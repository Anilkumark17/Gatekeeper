"""Attach a public failure to the SQLite workspace graph and rank its causes."""

from __future__ import annotations

import ast
import hashlib
import json
import re
import sqlite3
from collections import defaultdict, deque
from contextlib import closing
from pathlib import Path
from typing import Any

from gatekeeper_graph.failure.workspace import FileState, Remaining, public_path, source_path
from gatekeeper_graph.memory.graph import Graph, Memory
from gatekeeper_graph.memory.settings import SCHEMA_VERSION, Budget
from gatekeeper_graph.reasoning import load_items

_FRAMES = re.compile(r'File "([^"\n]+)", line (\d+)|(?m:^\s*([^\n:]+\.py):(\d+):)')
_UNEXPECTED_KEYWORD = re.compile(
    r"TypeError:\s+(?:\w+\.)*(\w+)\.(\w+)\(\) got an unexpected keyword argument"
)
VERIFICATION_TRACE = "disposable verification"
UNDEFINED_NAME = re.compile(r"\bNameError: name ['\"](\w+)['\"] is not defined")


def frames(text: str, files: FileState, root: Path, *, provenance: str) -> list[dict[str, Any]]:
    found = []
    for match in _FRAMES.finditer(text):
        raw, line = (match[1], match[2]) if match[1] else (match[3].strip(), match[4])
        path = raw.removeprefix(str(root) + "/").removeprefix("./")
        if path in files:
            item = {"path": path, "line": int(line), "provenance": provenance}
            if item not in found:
                found.append(item)
    return found[:100]


def history(
    graph_path: Path,
    root: Path,
    expected_run: str | None,
    files: FileState,
    remaining: Remaining,
) -> tuple[dict[str, Any], dict[str, list[str]], set[tuple[str, str]]]:
    if not graph_path.is_file():
        raise ValueError(f"workspace graph does not exist: {graph_path}")
    path = graph_path.resolve()
    initial = path.stat()
    wal = path.with_name(path.name + "-wal")
    if wal.is_file() and wal.stat().st_size:
        raise ValueError("checkpoint the workspace graph WAL before diagnosis")
    changes: dict[str, list[str]] = defaultdict(list)
    imports = set()
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=remaining())
    ) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            raise ValueError("unsupported workspace memory database")
        identity = db.execute("SELECT workspace, run FROM identity").fetchone()
        if (
            not identity
            or identity[0] != str(root)
            or (expected_run and expected_run != identity[1])
        ):
            raise ValueError("workspace graph belongs to a different workspace or run")
        matching = set()
        for name, prior in db.execute("SELECT path,hash FROM lookup"):
            remaining()
            if name in files:
                if files[name][0] == prior:
                    matching.add(name)
                else:
                    changes[name].append("source graph lookup hash differs from snapshot")
        for (details,) in db.execute("SELECT details FROM nodes WHERE kind='Change'"):
            remaining()
            for name, hashes in json.loads(details).get("paths", {}).items():
                if (
                    name in matching
                    and isinstance(hashes, list)
                    and len(hashes) == 2
                    and hashes[1] == files[name][0]
                    and hashes[0] != hashes[1]
                ):
                    changes[name].append("source graph observed pre/post content hashes")
        for source, target in db.execute(
            "SELECT source,target FROM edges WHERE kind='depends_on' AND status='verified'"
        ):
            remaining()
            source, target = source.removeprefix("code:"), target.removeprefix("code:")
            if source in matching and target in matching:
                imports.add((source, target))
    with path.open("rb") as handle:
        graph_hash = hashlib.file_digest(handle, "sha256").hexdigest()
    final = path.stat()
    if (final.st_ino, final.st_size, final.st_mtime_ns) != (
        initial.st_ino,
        initial.st_size,
        initial.st_mtime_ns,
    ):
        raise ValueError("workspace graph changed while diagnosis was reading it")
    return (
        {"database": str(path), "run": identity[1], "database_sha256": graph_hash},
        changes,
        imports,
    )


def _edges(graph: Graph, scope: set[str]) -> list[dict[str, str]]:
    edges = []
    for source, target, kind, status, provenance in graph.db.execute(
        "SELECT source,target,kind,status,provenance FROM edges "
        "WHERE status NOT IN ('stale','superseded','contradicted') ORDER BY source,target,kind"
    ):
        if source not in scope or target not in scope:
            continue
        evidence = "observed" if status == "verified" and kind != "depends_on" else "inferred"
        if status in {"declared", "reported"}:
            evidence = status
        edges.append(
            {
                "source": source,
                "target": target,
                "kind": kind,
                "status": status,
                "provenance": provenance,
                "evidence": evidence,
            }
        )
    return edges


def _paths(
    edges: list[dict[str, str]],
    start: str,
    maximum: int,
) -> tuple[dict[str, list[dict[str, str]]], bool]:
    links: dict[str, list[tuple[str, dict[str, str]]]] = defaultdict(list)
    for edge in edges:
        if edge["kind"] in {
            "recent_change",
            "affects",
            "contains",
            "has_frame",
            "prompt_match",
            "callable_match",
        }:
            continue
        source, target = edge["source"], edge["target"]
        links[source].append((target, dict(edge, direction="forward")))
        links[target].append((source, dict(edge, direction="reverse")))
    paths: dict[str, list[dict[str, str]]] = {start: []}
    pending = deque([start])
    limited = False
    while pending:
        current = pending.popleft()
        for node, edge in links[current]:
            if node in paths:
                continue
            if len(paths) - 1 >= maximum:
                limited = True
                continue
            paths[node] = [*paths[current], edge]
            pending.append(node)
    return paths, limited


def _callable_sites(
    graph: Graph, output: str, files: FileState, protected: set[str], remaining: Remaining
) -> list[dict[str, Any]]:
    match = _UNEXPECTED_KEYWORD.search(output)
    if match is None:
        return []
    receiver, method = match.groups()
    declarations = re.compile(rb"\bdef\s+" + re.escape(method.encode()) + rb"\s*\(")
    indexed = [
        path
        for path, entry in graph.files.items()
        if method in entry.symbols.split() and source_path(path, files, protected)
    ]
    omitted = [
        path for path in files if path not in graph.files and source_path(path, files, protected)
    ]
    paths = sorted(indexed)[:8] + sorted(omitted)
    paths.sort(key=lambda path: Path(path).stem.replace("_", "").lower() != receiver.lower())
    sites = []
    for path in paths:
        remaining()
        try:
            source = (graph.root / path).read_bytes()
            if declarations.search(source) is None:
                continue
            tree = ast.parse(source)
        except (OSError, SyntaxError, ValueError):
            continue
        for cls in ast.walk(tree):
            if not isinstance(cls, ast.ClassDef):
                continue
            for node in cls.body:
                if (
                    isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == method
                ):
                    signature = f"({ast.unparse(node.args)})"
                    if node.returns is not None:
                        signature += f" -> {ast.unparse(node.returns)}"
                    sites.append(
                        {
                            "path": path,
                            "receiver": cls.name,
                            "method": method,
                            "signature": signature,
                            "start": node.lineno,
                            "end": min(node.end_lineno or node.lineno, node.lineno + 35),
                        }
                    )
        if len(sites) >= 3:
            break
    sites.sort(key=lambda site: site["receiver"] != receiver)
    return sites[:3]


def expand(
    memory: Memory,
    failure: dict[str, Any],
    trace: list[dict[str, Any]],
    changes: dict[str, list[str]],
    imports: set[tuple[str, str]],
    files: FileState,
    budget: Budget,
    top_k: int,
    remaining: Remaining,
    *,
    prompt: str = "",
) -> dict[str, Any]:
    target = (failure["test"] or "").split("::")[0]
    recent = sorted(changes)
    failure_id = "failure:" + memory.run
    check_id = "check:" + memory.run
    command_paths = failure.get("command_paths", [])
    protected = {target}
    retry_paths = [
        frame["path"]
        for frame in trace
        if frame["provenance"] == VERIFICATION_TRACE
        and source_path(frame["path"], files, protected)
    ]
    direct = list(
        dict.fromkeys([target, *retry_paths, *command_paths, *(item["path"] for item in trace)])
    )
    seeds = [p for p in [*direct, *recent] if p]
    with memory.graph(budget) as graph:
        remaining()
        sites = _callable_sites(
            graph, failure["reproduction"]["output"], files, protected, remaining
        )
        seeds.extend(dict.fromkeys(site["path"] for site in sites))
        matches = graph.matches(prompt) if prompt and budget.files else []
        prompt_scores = dict(
            [
                (path, score)
                for path, score in matches
                if path not in seeds and source_path(path, files, protected)
            ][: max(1, budget.files // 3)]
        )
        seeds.extend(prompt_scores)
        chosen = graph.expand(seeds, budget)
        scope = {"code:" + name for name in chosen}
        scope.update((failure_id, check_id))
        graph.node(
            failure_id,
            "Failure",
            failure["identity"],
            "failing",
            "disposable reproduction",
            exit_code=failure["reproduction"]["exit_code"],
            signature=failure["reproduction"]["signature"],
        )
        graph.node(
            check_id,
            "Test" if target else "ApplicationCheck",
            failure["identity"],
            "failing",
            "public reproducer",
        )
        graph.edge(failure_id, check_id, "reproduced_by", "verified", "disposable reproduction")
        if target in chosen:
            graph.edge(check_id, f"code:{target}", "executes", "verified", "pytest node ID")
        for path in command_paths:
            if path in chosen:
                graph.edge(check_id, f"code:{path}", "executes", "verified", "public command")
        prompt_seeds = [path for path in chosen if path in prompt_scores]
        for path in prompt_seeds:
            graph.edge(failure_id, f"code:{path}", "prompt_match", "unknown", "task prompt")
        callable_sites = [
            site for site in sites if site["path"] in chosen or site["path"] not in graph.files
        ]
        for site in callable_sites:
            label = f"{site['receiver']}.{site['method']}"
            path = site["path"]
            node = graph.node(
                f"callable:{path}:{site['start']}",
                "Callable",
                label,
                "verified",
                "public source definition",
                **site,
            )
            scope.add(node)
            graph.edge(failure_id, node, "callable_match", "unknown", "method name match")
        for index, item in enumerate(trace):
            path = item["path"]
            observed = (
                "verified"
                if item["provenance"] in {"disposable reproduction", VERIFICATION_TRACE}
                else "reported"
            )
            frame = graph.node(
                f"frame:{index}",
                "TraceFrame",
                f"{path}:{item['line']}",
                observed,
                item["provenance"],
                path=path,
                line=item["line"],
            )
            graph.edge(failure_id, frame, "has_frame", observed, item["provenance"])
            scope.add(frame)
            if path in chosen:
                graph.edge(failure_id, f"code:{path}", "traced_to", observed, item["provenance"])
                graph.edge(frame, f"code:{path}", "located_at", observed, item["provenance"])
        for index, path in enumerate(recent):
            change = graph.node(
                f"change:public:{index}",
                "Change",
                path,
                "verified",
                ", ".join(dict.fromkeys(changes[path])),
            )
            graph.edge(failure_id, change, "recent_change", "unknown", "candidate evidence")
            scope.add(change)
            if path in chosen:
                graph.edge(change, f"code:{path}", "affects", "verified", "public change paths")
        # Existing memory facts may contain arbitrary prompt or tool text. Use the public
        # declarations from the snapshot, and only corroborate cached imports by path and hash.
        for declaration in load_items(graph.root):
            if declaration.kind != "assumption":
                continue
            declared_paths = {symbol.split("#", 1)[0] for symbol in declaration.symbols}
            if declared_paths and all(
                path in files and public_path(path) for path in declared_paths
            ):
                node = graph.node(
                    f"assumption:{declaration.id}",
                    "Assumption",
                    declaration.statement,
                    "declared",
                    ".gatekeeper/reasoning.json",
                )
                for path in sorted(declared_paths.intersection(chosen)):
                    graph.edge(
                        node, f"code:{path}", "relies_on", "declared", ".gatekeeper/reasoning.json"
                    )
        facts: dict[str, dict[str, Any]] = {}
        unmapped_imports = {}
        unparsed_paths = []
        for name in chosen:
            remaining()
            node = f"code:{name}"
            code_status, code_details = graph.db.execute(
                "SELECT status,details FROM nodes WHERE id=?", (node,)
            ).fetchone()
            if code_status != "verified":
                unparsed_paths.append(name)
            if unresolved := json.loads(code_details).get("unresolved_imports"):
                unmapped_imports[name] = unresolved
            for ident, kind, text, status, provenance in graph.db.execute(
                "SELECT n.id,n.kind,n.text,n.status,n.provenance FROM nodes n JOIN edges e "
                "ON n.id=e.source AND e.target=? WHERE e.kind='relies_on' "
                "AND n.kind IN ('Contract','Assumption') AND n.status='declared'",
                (node,),
            ):
                fact = facts.setdefault(
                    ident,
                    {
                        "id": ident,
                        "kind": kind,
                        "label": text,
                        "status": status,
                        "provenance": provenance,
                        "paths": [],
                    },
                )
                fact["paths"].append(name)
                scope.add(ident)
        edges = _edges(graph, scope)
        for edge in edges:
            endpoints = tuple(edge[key].removeprefix("code:") for key in ("source", "target"))
            if edge["kind"] == "depends_on" and endpoints in imports:
                edge["corroborated_by"] = "hash-matched source workspace graph"
        paths, limited = _paths(edges, failure_id, budget.nodes)
        candidates = []
        for name in chosen:
            if not source_path(name, files, protected):
                continue
            node = f"code:{name}"
            if node in paths or name in changes or name in prompt_scores:
                flags = list(dict.fromkeys(changes.get(name, [])))
                route = paths.get(node, [])
                score = (30 if flags else 0) + (max(1, 25 - 4 * len(route)) if route else 0)
                if name in prompt_scores:
                    flags.append("task prompt matched this source")
                    if not route and name not in changes:
                        score = min(8, max(1, prompt_scores[name] // 4))
                candidates.append(
                    {
                        "id": node,
                        "kind": "Component",
                        "label": name,
                        "paths": [name],
                        "provenance": "public workspace source",
                        "dependency_paths": [route] if route else [],
                        "ranking_evidence": flags,
                        "score": score,
                    }
                )
        for fact in facts.values():
            routes = [paths[f"code:{name}"] for name in fact["paths"] if f"code:{name}" in paths]
            if fact["id"] not in paths and not routes:
                continue
            changed_paths = [p for p in fact["paths"] if p in changes]
            candidates.append(
                {
                    **fact,
                    "dependency_paths": [paths[fact["id"]]] if fact["id"] in paths else routes,
                    "ranking_evidence": [
                        "public declaration crosses multiple mapped sources"
                        if len(fact["paths"]) > 1
                        else "public declaration links to a mapped source",
                        *(f"changed declaration participant: {p}" for p in changed_paths),
                    ],
                    "score": (30 if changed_paths else 0)
                    + max(1, 24 - 4 * min(map(len, routes), default=5)),
                }
            )
        inspected = {p for fact in facts.values() for p in fact["paths"]}
        return {
            "expanded_paths": chosen,
            "prompt_seeds": prompt_seeds,
            "callable_sites": callable_sites,
            "edges": edges,
            "mapping_gaps": {
                "unmapped_seeds": [p for p in seeds if p not in chosen],
                "unmapped_public_sources": sorted(
                    name
                    for name in files
                    if source_path(name, files, protected) and name not in chosen
                ),
                "unmapped_imports": unmapped_imports,
                "unparsed_paths": unparsed_paths,
                "unlinked_expanded_paths": sorted(
                    name for name in chosen if f"code:{name}" not in paths
                ),
                "inspected_without_assumption_or_contract": sorted(
                    set(chosen) - inspected - set(unparsed_paths)
                ),
                "dependency_node_limit_reached": limited,
            },
            "ranking": rerank(candidates, [])[:top_k],
        }


def rerank(
    candidates: list[dict[str, Any]],
    probes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    ranked = []
    for candidate in candidates:
        relevant = [p for p in probes if p.get("path") in candidate["paths"]]
        positive = any(p["outcome"] == "positive" for p in relevant)
        deduction = 20 if any(p["outcome"] == "negative" for p in relevant) else 0
        ranked.append(
            {
                **candidate,
                "adjusted_score": candidate["score"] + (100 if positive else 0) - deduction,
                "uncertainty": "supported under probe conditions" if positive else "unconfirmed",
                "probe_evidence": [p["id"] for p in relevant],
            }
        )
    return sorted(ranked, key=lambda c: (-c["adjusted_score"], c["id"]))
