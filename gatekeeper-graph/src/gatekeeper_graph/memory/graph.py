"""Versioned, transactional reasoning memory keyed to workspace and run."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gatekeeper_graph.contracts import MANIFEST, ContractDeclaration, ContractManifest
from gatekeeper_graph.memory.index import (
    DOCS,
    Dependencies,
    File,
    architecture_description,
    component,
    digest,
    is_test,
    sync_lookup,
)
from gatekeeper_graph.memory.settings import SCHEMA_VERSION, Budget

SCHEMA = """
CREATE TABLE IF NOT EXISTS identity (workspace TEXT, run TEXT);
CREATE TABLE IF NOT EXISTS nodes (
    id TEXT PRIMARY KEY, kind TEXT, text TEXT, status TEXT, provenance TEXT,
    first_turn INTEGER, last_turn INTEGER, details TEXT
);
CREATE TABLE IF NOT EXISTS edges (
    source TEXT REFERENCES nodes(id), target TEXT REFERENCES nodes(id), kind TEXT,
    status TEXT, provenance TEXT, first_turn INTEGER, last_turn INTEGER,
    PRIMARY KEY (source, target, kind)
);
CREATE INDEX IF NOT EXISTS edge_target ON edges(target, kind);
CREATE TABLE IF NOT EXISTS lookup (
    path TEXT PRIMARY KEY, stamp TEXT, hash TEXT, symbols TEXT, imports TEXT
);
"""
_STOP_WORDS = set(
    [
        "able",
        "add",
        "all",
        "allow",
        "and",
        "any",
        "are",
        "based",
        "before",
        "can",
        "change",
        "could",
        "does",
        "each",
        "either",
        "established",
        "file",
        "for",
        "from",
        "have",
        "help",
        "how",
        "into",
        "must",
        "module",
        "need",
        "new",
        "now",
        "only",
        "order",
        "please",
        "same",
        "service",
        "step",
        "should",
        "support",
        "task",
        "test",
        "tests",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "use",
        "using",
        "want",
        "were",
        "what",
        "when",
        "where",
        "which",
        "will",
        "with",
        "would",
        "your",
    ]
)


def terms(text: str) -> set[str]:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return {
        word.removesuffix("s")
        for word in re.findall(r"[a-z0-9]{3,}", text.lower())
        if word not in _STOP_WORDS
    }


@dataclass
class Graph:
    db: sqlite3.Connection
    root: Path
    turn: int
    files: dict[str, File]
    dependencies: Dependencies
    approximate: dict[str, set[str]]
    consumers: dict[str, set[str]]
    lookup_reads: int
    lookup_bytes: int
    parsed: list[str] = field(default_factory=list)

    def node(
        self, node_id: str, kind: str, text: str, status: str, provenance: str, **details: Any
    ) -> str:
        self.db.execute(
            """INSERT INTO nodes VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET text=excluded.text, status=excluded.status,
               provenance=CASE WHEN nodes.kind IN ('Requirement','Decision','Assumption','Contract')
                               THEN nodes.provenance ELSE excluded.provenance END,
               last_turn=excluded.last_turn, details=excluded.details""",
            (node_id, kind, text, status, provenance, self.turn, self.turn, json.dumps(details)),
        )
        return node_id

    def edge(self, source: str, target: str, kind: str, status: str, provenance: str) -> None:
        if source == target:
            return
        self.db.execute(
            """INSERT INTO edges VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(source,target,kind) DO UPDATE SET status=excluded.status,
               provenance=excluded.provenance, last_turn=excluded.last_turn""",
            (source, target, kind, status, provenance, self.turn, self.turn),
        )

    def architecture(self, limit: int) -> None:
        if self.db.execute("SELECT 1 FROM nodes WHERE id='component:workspace'").fetchone():
            return
        description, source = architecture_description(self.root, self.files)
        self.node(
            "component:workspace",
            "Component",
            description,
            "unknown",
            source or "path layout",
            inference=True,
        )
        counts = Counter(component(p) for p in self.files if Path(p).name.lower() not in DOCS)
        for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
            if (
                count
                and self.db.execute("SELECT count(*) FROM nodes WHERE kind='Component'").fetchone()[
                    0
                ]
                < limit
            ):
                self.add_component(name)
        boundaries = {row[0] for row in self.db.execute("SELECT id FROM nodes")}
        for path, targets in self.approximate.items():
            owner = f"component:{component(path)}"
            for target in targets:
                provider = f"component:{component(target)}"
                if owner in boundaries and provider in boundaries:
                    self.edge(owner, provider, "depends_on", "unknown", "lookup import hint")

    def add_component(self, name: str) -> str:
        node_id = f"component:{name}"
        if not self.db.execute("SELECT 1 FROM nodes WHERE id=?", (node_id,)).fetchone():
            self.node(
                node_id,
                "Component",
                f"{name} subsystem (inferred)",
                "unknown",
                "directory layout",
                inference=True,
            )
            self.edge("component:workspace", node_id, "contains", "unknown", "directory layout")
        return node_id

    def matches(self, query: str) -> list[tuple[str, int]]:
        words = terms(query)
        query = query.lower()
        matches = []
        for path, entry in self.files.items():
            p = Path(path)
            score = (
                16 * (path.lower() in query)
                + 4 * (p.name.lower() in query)
                + 4 * len(words & terms(f"{component(path)} {p.stem}"))
                + len(words & terms(entry.symbols))
            )
            if score:
                matches.append((path, score))
        return sorted(matches, key=lambda item: (-item[1], item[0]))

    def invalidate(self) -> None:
        changed = []
        for node_id, details in self.db.execute(
            "SELECT id,details FROM nodes WHERE kind='Code' AND status!='stale'"
        ):
            entry = self.files.get(node_id.removeprefix("code:"))
            if entry is None or entry.hash != json.loads(details)["hash"]:
                changed.append(node_id)
        for node_id in changed:
            self.db.execute("UPDATE nodes SET status='stale' WHERE id=?", (node_id,))
            # Invalidation reaches materialized consumers and facts using either endpoint.
            affected = {node_id}
            affected.update(
                row[0]
                for row in self.db.execute(
                    "SELECT source FROM edges WHERE target=? AND kind='depends_on' "
                    "AND source LIKE 'code:%' AND status='verified'",
                    (node_id,),
                )
            )
            self.db.execute(
                "UPDATE edges SET status='stale' WHERE kind IN ('depends_on','consumes') "
                "AND (source=? OR target=?)",
                (node_id, node_id),
            )
            self.db.execute(
                "UPDATE edges SET status='stale' WHERE kind='contains' AND target=?",
                (node_id,),
            )
            for endpoint in affected:
                self.db.execute(
                    """UPDATE nodes SET status='stale'
                       WHERE kind IN ('Decision','Contract','Assumption','Evidence','Test')
                         AND status NOT IN ('superseded','contradicted')
                         AND id IN (SELECT source FROM edges WHERE target=?
                                    UNION SELECT target FROM edges WHERE source=?)""",
                    (endpoint, endpoint),
                )

    def expand(self, seeds: list[str], budget: Budget) -> list[str]:
        chosen: list[str] = []
        frontier = list(dict.fromkeys(seeds))
        seed_paths = set(seeds)
        seen: set[str] = set()
        for _ in range(budget.depth + 1):
            following: list[str] = []
            for path in frontier:
                if path not in self.files or path in seen:
                    continue
                if len(chosen) >= budget.files:
                    break
                seen.add(path)
                chosen.append(path)
                self.ensure_code(path)
                providers = self.parse(path)
                if path in seed_paths or not is_test(path):
                    following.extend(sorted(self.approximate.get(path, set())))
                    following.extend(sorted(self.consumers.get(path, set())))
                    following.extend(providers)
            frontier = following
            if not frontier or len(chosen) >= budget.files:
                break
        self.link_expanded(chosen)
        self.attach_contracts(chosen)
        return chosen

    def link_expanded(self, chosen: list[str]) -> None:
        scope = set(chosen)
        for path in chosen:
            scope.update(self.consumers.get(path, set()))
        for path in sorted(scope):
            row = self.db.execute(
                "SELECT details,status FROM nodes WHERE id=? AND status!='stale'", (f"code:{path}",)
            ).fetchone()
            if not row:
                continue
            details, status = row
            for ref, line in json.loads(details).get("imports", []):
                target = self.dependencies.resolve(path, ref)
                if not target or target == path:
                    continue
                if self.db.execute(
                    "SELECT 1 FROM nodes WHERE id=?", (f"code:{target}",)
                ).fetchone():
                    self.link_import(path, target, line, status == "verified")

    def attach_contracts(self, chosen: list[str]) -> None:
        previous = {
            json.loads(details)["declaration_id"]: (node_id, status)
            for node_id, details, status in self.db.execute(
                "SELECT id,details,status FROM nodes WHERE kind='Contract' AND provenance=? "
                "AND status!='superseded'",
                (MANIFEST,),
            )
        }
        declarations: tuple[ContractDeclaration, ...] = ()
        if MANIFEST in self.files:
            declarations = ContractManifest.model_validate_json(
                (self.root / MANIFEST).read_bytes()
            ).contracts
        for declaration in declarations:
            old = previous.pop(declaration.id, None)
            paths = {symbol.split("#", 1)[0] for symbol in declaration.symbols}
            scope = paths.intersection(chosen)
            if not scope and old is None:
                continue
            node_id = f"contract:{digest(declaration.model_dump_json().encode())[:16]}"
            status = old[1] if old and old[0] == node_id else "declared"
            self.node(
                node_id,
                "Contract",
                declaration.statement,
                status,
                MANIFEST,
                declaration_id=declaration.id,
                test_paths=declaration.tests,
            )
            if old and old[0] != node_id:
                self.db.execute("UPDATE nodes SET status='superseded' WHERE id=?", (old[0],))
                self.edge(node_id, old[0], "supersedes", "declared", MANIFEST)
            for path in sorted(scope):
                self.edge(node_id, f"code:{path}", "relies_on", "declared", MANIFEST)
        for node_id, _ in previous.values():
            self.db.execute("UPDATE nodes SET status='stale' WHERE id=?", (node_id,))

    def ensure_code(self, path: str) -> str:
        node_id = f"code:{path}"
        if not self.db.execute("SELECT 1 FROM nodes WHERE id=?", (node_id,)).fetchone():
            self.node(node_id, "Code", path, "unknown", "lookup", hash=self.files[path].hash)
        return node_id

    def parse(self, path: str) -> list[str]:
        node_id = f"code:{path}"
        self.edge(self.add_component(component(path)), node_id, "contains", "verified", path)
        row = self.db.execute(
            "SELECT details FROM nodes WHERE id=? AND status='verified'", (node_id,)
        ).fetchone()
        if row and "imports" in (details := json.loads(row[0])):
            return sorted(
                {
                    target
                    for ref, _ in details["imports"]
                    if (target := self.dependencies.resolve(path, ref)) and target != path
                }
            )
        self.parsed.append(path)
        symbols, refs, parsed = self.dependencies.precise(path, (self.root / path).read_bytes())
        targets = [
            (path_, line)
            for ref, line in refs
            if (path_ := self.dependencies.resolve(path, ref)) and path_ != path
        ]
        unresolved = sorted({ref for ref, _ in refs if not self.dependencies.resolve(path, ref)})
        self.node(
            node_id,
            "Code",
            f"{path}: {symbols}" if symbols else path,
            "verified" if parsed else "unknown",
            "parser" if parsed else "lookup",
            hash=self.files[path].hash,
            unresolved_imports=unresolved[:20],
            imports=refs,
        )
        self.db.execute(
            "UPDATE edges SET status='stale' WHERE source=? AND kind IN ('depends_on','consumes')",
            (node_id,),
        )
        for target, line in sorted(set(targets)):
            # Precise dependencies outside the expansion budget stay as coarse boundaries.
            target_component = self.add_component(component(target))
            self.edge(
                node_id,
                target_component,
                "consumes",
                "verified" if parsed else "unknown",
                f"{path}:{line}",
            )
        return [target for target, _ in targets]

    def link_import(self, path: str, target: str, line: int, parsed: bool) -> None:
        status = "verified" if parsed else "unknown"
        self.edge(f"code:{path}", f"code:{target}", "depends_on", status, f"{path}:{line}")

    def metrics(self) -> dict[str, Any]:
        return {
            "lookup_paths": len(self.files),
            "lookup_reads": self.lookup_reads,
            "lookup_bytes_read": self.lookup_bytes,
            "parsed_paths": self.parsed,
            "materialized_paths": [
                row[0].removeprefix("code:")
                for row in self.db.execute(
                    "SELECT id FROM nodes WHERE kind='Code' AND status!='stale' ORDER BY id"
                )
            ],
            "nodes": dict(self.db.execute("SELECT kind,count(*) FROM nodes GROUP BY kind")),
            "edges": self.db.execute("SELECT count(*) FROM edges").fetchone()[0],
        }


class Memory:
    def __init__(self, path: Path, root: Path, run: str) -> None:
        self.path = path.resolve()
        self.root = root.resolve()
        self.run = run

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, SCHEMA_VERSION):
                raise ValueError(f"Unsupported Gatekeeper memory schema {version}")
            if not version:
                db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            identity = db.execute("SELECT workspace,run FROM identity").fetchone()
            if identity is None:
                db.execute("INSERT INTO identity VALUES (?,?)", (str(self.root), self.run))
                db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            elif identity != (str(self.root), self.run):
                raise ValueError("Gatekeeper memory belongs to a different workspace or run")
            yield db
            db.commit()
        finally:
            db.close()

    @contextmanager
    def graph(self, budget: Budget, *, task: str | None = None) -> Iterator[Graph]:
        if not self.root.is_dir():
            raise ValueError(f"Workspace is not a directory: {self.root}")
        with self.connect() as db:
            files, reads, byte_count = sync_lookup(db, self.root)
            resolver = Dependencies(self.root, files)
            imports = {path: resolver.approximate(path, entry) for path, entry in files.items()}
            consumers: dict[str, set[str]] = defaultdict(set)
            for path, targets in imports.items():
                for target in targets:
                    consumers[target].add(path)
            latest = db.execute("SELECT max(last_turn) FROM nodes WHERE kind='Task'").fetchone()[0]
            turn = latest or 0
            if task:
                row = db.execute("SELECT first_turn FROM nodes WHERE id=?", (task,)).fetchone()
                turn = row[0] if row else turn + 1
            graph = Graph(
                db, self.root, turn, files, resolver, imports, consumers, reads, byte_count
            )
            graph.architecture(budget.components)
            graph.invalidate()
            yield graph

    def export(self) -> dict[str, Any]:
        with self.connect() as db:
            db.row_factory = sqlite3.Row
            nodes = [dict(row) for row in db.execute("SELECT * FROM nodes ORDER BY id")]
            for node in nodes:
                node["details"] = json.loads(node["details"])
            edges = [
                dict(row) for row in db.execute("SELECT * FROM edges ORDER BY source,target,kind")
            ]
        return {
            "schema_version": SCHEMA_VERSION,
            "workspace": str(self.root),
            "run": self.run,
            "nodes": nodes,
            "edges": edges,
        }
