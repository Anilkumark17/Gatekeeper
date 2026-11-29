"""Workspace identity and graph budgets shared by the CLI and runner."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

SCHEMA_VERSION = 1


def memory_path(store: Path, root: Path, run: str) -> Path:
    key = hashlib.sha256(json.dumps([str(root.resolve()), run]).encode()).hexdigest()[:32]
    return store / key / "memory.sqlite3"


@dataclass(frozen=True)
class Budget:
    components: int = 24
    files: int = 20
    depth: int = 2
    nodes: int = 24
    tokens: int = 650

    def __post_init__(self) -> None:
        if self.components < 1 or min(self.files, self.depth, self.nodes, self.tokens) < 0:
            raise ValueError("component budget must be positive and other budgets nonnegative")
