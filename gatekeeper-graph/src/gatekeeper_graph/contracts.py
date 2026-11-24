"""Declared behavior contracts and the test evidence attached to them."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from gatekeeper_graph.models import (
    Edge,
    EdgeType,
    Evidence,
    Graph,
    Node,
    NodeKind,
    make_file_id,
)

MANIFEST = "gatekeeper.contracts.json"
Status = Literal["declared", "verified", "failing"]


class ContractDeclaration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    statement: str = Field(min_length=1)
    symbols: tuple[str, ...] = Field(min_length=1)
    tests: tuple[str, ...] = Field(min_length=1)

    @field_validator("statement")
    @classmethod
    def _statement(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("contract statement must contain text")
        return value

    @field_validator("tests")
    @classmethod
    def _tests(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(make_file_id(test) for test in value)


class ContractManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1] = 1
    contracts: tuple[ContractDeclaration, ...]


class ContractTrace(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    statement: str
    declaration_file: str
    symbols: tuple[str, ...]
    tests: tuple[str, ...]
    status: Status
    probe_status: Status | None


def attach_contracts(root: Path, nodes: dict[str, Node], edges: list[Edge]) -> None:
    """Attach explicitly declared relationships after the parser resolves source symbols."""
    path = root / MANIFEST
    if not path.is_file():
        return
    manifest = ContractManifest.model_validate_json(path.read_bytes())
    for declaration in manifest.contracts:
        node_id = f"contract:{declaration.id}"
        if node_id in nodes:
            raise ValueError(f"duplicate contract id: {node_id}")
        for symbol in declaration.symbols:
            node = nodes.get(symbol)
            if node is None or "#" not in symbol:
                raise ValueError(f"{node_id} references missing symbol: {symbol}")
        for test in declaration.tests:
            node = nodes.get(test)
            if node is None or node.kind is not NodeKind.FILE:
                raise ValueError(f"{node_id} references missing test file: {test}")
        nodes[node_id] = Node(
            id=node_id,
            kind=NodeKind.CONTRACT,
            file=MANIFEST,
            summary=declaration.statement,
            hash=hashlib.sha256(declaration.model_dump_json().encode()).hexdigest(),
            stale=False,
        )
        evidence = Evidence(file=MANIFEST, line=1)
        edges.extend(
            Edge(source=node_id, target=symbol, type=EdgeType.GOVERNS, evidence=evidence)
            for symbol in sorted(set(declaration.symbols))
        )
        edges.extend(
            Edge(source=node_id, target=test, type=EdgeType.TESTED_BY, evidence=evidence)
            for test in sorted(set(declaration.tests))
        )


def contract_traces(
    graph: Graph,
    relevant_ids: set[str],
    test_file: str,
    before_exit_code: int,
    after_exit_code: int | None,
) -> list[ContractTrace]:
    """Report only fresh evidence from the selected test and the isolated probe."""
    traces = []
    for node in sorted(graph.nodes.values(), key=lambda node: node.id):
        if node.kind is not NodeKind.CONTRACT:
            continue
        symbols = tuple(
            sorted(
                {
                    edge.target
                    for edge in graph.edges
                    if edge.source == node.id and edge.type is EdgeType.GOVERNS
                }
            )
        )
        if node.id not in relevant_ids and not relevant_ids.intersection(symbols):
            continue
        tests = tuple(
            sorted(
                {
                    edge.target
                    for edge in graph.edges
                    if edge.source == node.id and edge.type is EdgeType.TESTED_BY
                }
            )
        )
        before = {test_file: before_exit_code}
        after = {test_file: after_exit_code} if after_exit_code is not None else None
        traces.append(
            ContractTrace(
                id=node.id,
                statement=node.summary or "",
                declaration_file=node.file or MANIFEST,
                symbols=symbols,
                tests=tests,
                status=_status(tests, before),
                probe_status=_status(tests, after) if after is not None else None,
            )
        )
    return traces


def _status(tests: tuple[str, ...], results: dict[str, int]) -> Status:
    if any(results.get(test) == 1 for test in tests):
        return "failing"
    if tests and all(results.get(test) == 0 for test in tests):
        return "verified"
    return "declared"
