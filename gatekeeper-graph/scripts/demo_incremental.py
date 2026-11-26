"""Demonstrate full-graph parity while parsing only one edited file; no models."""

import argparse
import shutil
import sys
from pathlib import Path
from tempfile import mkdtemp

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / "src"))

from gatekeeper_graph.builder import build_graph  # noqa: E402
from gatekeeper_graph.incremental import IncrementalBuilder  # noqa: E402
from gatekeeper_graph.models import graph_to_json  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=PACKAGE.parent / "sample-js")
    parser.add_argument("--file", default="src/main.js", help="existing source file to edit")
    args = parser.parse_args()
    source = args.root.resolve()
    target = (source / args.file).resolve()
    target.relative_to(source)
    if not source.is_dir() or not target.is_file():
        parser.error("--root must be a repository and --file an existing source inside it")
    directory = Path(mkdtemp(prefix="gatekeeper-incremental-demo-"))
    root = directory / "app"
    shutil.copytree(
        source,
        root,
        ignore=shutil.ignore_patterns(".git", "node_modules", ".venv", ".env", ".gatekeeper"),
    )
    indexer = IncrementalBuilder(root)
    cold = indexer.build()
    print(f"Initial build: parsed {cold.stats.files_parsed} files.")
    unchanged = indexer.build()
    assert unchanged.stats.files_parsed == 0
    print(f"No edit: parsed 0; reused {unchanged.stats.files_reused}.")
    edited = root / target.relative_to(source)
    edited.write_text("// Demo: one source file edited.\n" + edited.read_text())
    update = indexer.build()
    full = build_graph(root)
    assert update.stats.files_parsed == 1
    actual, expected = graph_to_json(update.graph), graph_to_json(full.graph)
    assert actual == expected
    (directory / "incremental.graph.json").write_text(actual)
    (directory / "full.graph.json").write_text(expected)
    print(f"One edit: parsed {update.stats.files_parsed}; reused {update.stats.files_reused}.")
    print(f"Full rebuild parsed {full.stats.files_parsed}; both graph files are byte-identical.")
    print(f"Model calls: 0. Temporary demo files: {directory}")


if __name__ == "__main__":
    main()
