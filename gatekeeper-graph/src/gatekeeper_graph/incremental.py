"""Reuse content-addressed per-file facts; resolve every relationship on each update."""

from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass
from pathlib import Path

from gatekeeper_graph.builder import BuildResult, assemble_graph, discover_files
from gatekeeper_graph.extractor import FileExtraction, extract_file
from gatekeeper_graph.parser.core import parse_source, read_source


@dataclass(frozen=True)
class _Entry:
    digest: bytes
    extraction: FileExtraction


class IncrementalBuilder:
    """A repository-scoped in-memory cache, cold at each watch-session start."""

    def __init__(self, root: Path, *, verification: bool = False) -> None:
        self.root = root.resolve()
        self._entries: dict[str, _Entry] = {}
        self._lock = threading.Lock()
        self._verification = verification

    def build(self) -> BuildResult:
        with self._lock:
            return self._build()

    def _build(self) -> BuildResult:
        paths = discover_files(self.root)
        entries: dict[str, _Entry] = {}
        extractions: dict[str, FileExtraction] = {}
        present = {path.resolve().relative_to(self.root).as_posix() for path in paths}
        parsed_count = reused = skipped = 0
        for path in paths:
            source = read_source(path, self.root)
            if source is None:
                skipped += 1
                continue
            relative, raw = source
            digest = hashlib.sha256(raw).digest()
            entry = self._entries.get(relative)
            if entry is not None and entry.digest == digest:
                reused += 1
            else:
                parsed = parse_source(raw, relative)
                if parsed is None:
                    skipped += 1
                    continue
                entry = _Entry(digest, extract_file(parsed, verification=self._verification))
                parsed_count += 1
            entries[relative] = entry
            # Summaries and graph consumers mutate nodes; never expose cached nodes.
            extractions[relative] = entry.extraction.model_copy(
                update={"nodes": tuple(node.model_copy() for node in entry.extraction.nodes)}
            )
        result = assemble_graph(
            self.root,
            extractions,
            len(paths),
            parsed_count,
            skipped,
            reused,
            len(self._entries.keys() - present),
        )
        # A failed resolver/manifest update must not commit a partial cache generation.
        self._entries = entries
        return result
