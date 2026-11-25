"""Repository-local reasoning records and hash-bound verification evidence."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from gatekeeper_graph.models import (
    Edge,
    EdgeType,
    Evidence,
    Node,
    NodeKind,
    make_file_id,
    parse_node_id,
)
from gatekeeper_graph.verification import run_suite

MANIFEST = Path(".gatekeeper/reasoning.json")
EVIDENCE = Path(".gatekeeper/evidence.json")


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    kind: Literal["requirement", "assumption", "decision"]
    statement: str = Field(min_length=1)
    rationale: str = Field(min_length=1)
    symbols: tuple[str, ...] = Field(min_length=1)
    tests: tuple[str, ...] = ()
    runner: Literal["node", "vitest"] = "node"

    @field_validator("symbols")
    @classmethod
    def _symbols(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(parse_node_id(symbol)[0] != "symbol" for symbol in value):
            raise ValueError("reasoning links require source symbol ids")
        return value

    @field_validator("statement", "rationale")
    @classmethod
    def _text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("reasoning text must not be blank")
        return value

    @field_validator("tests")
    @classmethod
    def _paths(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(make_file_id(path) for path in value)


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1] = 1
    items: tuple[Item, ...]


Status = Literal["declared", "stale", "verified", "violated", "unmapped", "needs_review"]


class Finding(BaseModel):
    id: str
    status: Status
    fingerprint: str
    detail: str
    files: tuple[str, ...] = ()


def load_items(root: Path) -> tuple[Item, ...]:
    path = root / MANIFEST
    if not path.exists():
        return ()
    manifest = Manifest.model_validate_json(path.read_bytes())
    ids = [item.id for item in manifest.items]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate reasoning ids")
    return manifest.items


def save_items(root: Path, items: tuple[Item, ...]) -> None:
    from gatekeeper_graph.diagnosis import _write_report

    manifest = Manifest(items=items)
    if len({item.id for item in items}) != len(items):
        raise ValueError("duplicate reasoning ids")
    _write_report(root / MANIFEST, manifest.model_dump_json(indent=2) + "\n")


def attach_reasoning(root: Path, nodes: dict[str, Node], edges: list[Edge]) -> None:
    for item in load_items(root):
        identity = f"reasoning:{item.id}"
        nodes[identity] = Node(
            id=identity,
            kind=NodeKind(item.kind),
            file=MANIFEST.as_posix(),
            summary=item.statement + " " + item.rationale,
            hash=hashlib.sha256(item.model_dump_json().encode()).hexdigest(),
            stale=False,
        )
        evidence = Evidence(file=MANIFEST.as_posix(), line=1)
        for symbol in item.symbols:
            if symbol in nodes:
                edges.append(
                    Edge(source=identity, target=symbol, type=EdgeType.GOVERNS, evidence=evidence)
                )
        for test in item.tests:
            if test in nodes:
                edges.append(
                    Edge(source=identity, target=test, type=EdgeType.TESTED_BY, evidence=evidence)
                )


def assess(root: Path, run_checks: bool = False, persist: bool = False) -> list[Finding]:
    from gatekeeper_graph.builder import build_graph
    from gatekeeper_graph.context.graph_index import GraphIndex
    from gatekeeper_graph.diagnosis import _write_report
    from gatekeeper_graph.reverse_index import DEPENDENCY_TYPES

    items = load_items(root)
    if not items:
        return []
    graph = build_graph(root).graph
    index = GraphIndex(graph)
    path = root / EVIDENCE
    previous = json.loads(path.read_text()) if path.exists() else {}
    if not isinstance(previous, dict):
        raise ValueError("reasoning evidence must be an object")
    previous = {key: Finding.model_validate(value).model_dump() for key, value in previous.items()}
    findings = []
    for item in items:
        missing = [symbol for symbol in item.symbols if symbol not in graph.nodes]
        files = set(item.tests)
        files.update(symbol.split("#", 1)[0] for symbol in item.symbols)
        pending = [*item.symbols, *item.tests]
        seen = set()
        while pending:
            symbol = pending.pop()
            if symbol in seen:
                continue
            seen.add(symbol)
            node = graph.nodes.get(symbol)
            if node and node.file:
                files.add(node.file)
            if node and node.kind is NodeKind.FILE:
                pending.extend(edge.target for edge in index.outgoing(symbol, [EdgeType.CONTAINS]))
            pending.extend(edge.target for edge in index.dependencies(symbol, DEPENDENCY_TYPES))
        digest = hashlib.sha256(item.model_dump_json().encode())
        snapshots = {}
        absent = []
        for file in sorted(files):
            source = (root / file).resolve()
            source.relative_to(root.resolve())
            digest.update(file.encode())
            if source.is_file():
                snapshots[file] = source.read_bytes()
                digest.update(hashlib.sha256(snapshots[file]).digest())
            else:
                digest.update(b"<missing>")
                absent.append(file)
        fingerprint = digest.hexdigest()
        old = previous.get(item.id, {})
        status: Status = "declared"
        detail = "No executable checks declared."
        if missing:
            status, detail = "unmapped", "Missing symbols: " + ", ".join(missing)
        elif absent:
            status, detail = "needs_review", "Missing files: " + ", ".join(absent)
        elif run_checks and item.tests:
            try:
                with TemporaryDirectory(prefix="gatekeeper-evidence-") as temporary:
                    evidence = run_suite(root, item.runner, Path(temporary) / "report", item.tests)
                if evidence.passed and not evidence.skipped:
                    status, detail = "verified", "Declared checks passed."
                else:
                    status, detail = "violated", "Declared checks failed or did not execute."
                if any((root / file).read_bytes() != data for file, data in snapshots.items()):
                    status, detail = "stale", "Inputs changed during verification."
            except (OSError, subprocess.TimeoutExpired):
                status, detail = "needs_review", "Checks could not complete."
        elif old.get("fingerprint") == fingerprint:
            cached = Finding.model_validate(old)
            status, detail = cached.status, cached.detail
        elif old:
            status, detail = "stale", "Definition, code, dependency, or tests changed."
        if (
            run_checks
            and not item.tests
            and old
            and not missing
            and not absent
            and old.get("fingerprint") != fingerprint
        ):
            status, detail = "needs_review", "Changed reasoning has no executable check."
        findings.append(
            Finding(
                id=item.id,
                status=status,
                fingerprint=fingerprint,
                detail=detail,
                files=tuple(sorted(files)),
            )
        )
    if persist:
        _write_report(
            path, json.dumps({f.id: f.model_dump(mode="json") for f in findings}, indent=2) + "\n"
        )
    return findings
