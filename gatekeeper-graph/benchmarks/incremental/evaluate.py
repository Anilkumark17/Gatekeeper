"""Measure incremental parsing against a warm full rebuild, with no model calls."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import random
import shutil
import time
from dataclasses import asdict
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from gatekeeper_graph.builder import build_graph, discover_files
from gatekeeper_graph.incremental import IncrementalBuilder
from gatekeeper_graph.models import graph_to_json
from gatekeeper_graph.parser.core import read_source


def timed(build):
    wall, cpu = time.perf_counter(), time.process_time()
    result = build()
    return result, time.perf_counter() - wall, time.process_time() - cpu


def pair(root, indexer, rng):
    order = ["full", "incremental"]
    rng.shuffle(order)
    measurements = {}
    results = {}
    for mode in order:
        build = (lambda: build_graph(root)) if mode == "full" else indexer.build
        result, wall, cpu = timed(build)
        results[mode] = result
        measurements[mode] = {"seconds": wall, "cpu_seconds": cpu, "stats": asdict(result.stats)}
    # Serialization and comparison are outside both timed builds.
    serialized = {mode: graph_to_json(result.graph) for mode, result in results.items()}
    assert serialized["full"] == serialized["incremental"]
    return {
        "order": order,
        "graph_equal": True,
        "full_graph_sha256": hashlib.sha256(serialized["full"].encode()).hexdigest(),
        "incremental_graph_sha256": hashlib.sha256(serialized["incremental"].encode()).hexdigest(),
        **measurements,
    }


def measure(source, repeats, rng):
    eligible = []
    digest = hashlib.sha256()
    for path in discover_files(source):
        raw = read_source(path, source)
        if raw is not None:
            relative, data = raw
            eligible.append((relative, data))
            digest.update(relative.encode())
            digest.update(hashlib.sha256(data).digest())
    if not eligible:
        raise ValueError(f"No eligible source files: {source}")
    ordered = sorted(eligible, key=lambda item: (len(item[1]), item[0]))
    targets = {"median_file": ordered[len(ordered) // 2], "largest_file": ordered[-1]}
    with TemporaryDirectory(prefix="gatekeeper-index-measure-") as temporary:
        root = Path(temporary) / "app"
        shutil.copytree(
            source,
            root,
            symlinks=True,
            ignore=shutil.ignore_patterns(".git", "node_modules", ".venv", ".env"),
        )
        indexer = IncrementalBuilder(root)
        cold, wall, cpu = timed(indexer.build)
        cold_stats = {"seconds": wall, "cpu_seconds": cpu, "stats": asdict(cold.stats)}
        no_change = pair(root, indexer, rng)
        assert no_change["incremental"]["stats"]["files_parsed"] == 0
        rows = []
        for workload, (relative, original) in targets.items():
            for repeat in range(repeats):
                comment = f"// GateKeeper update measurement {workload} {repeat}\n".encode()
                if original.startswith(b"#!"):
                    first, separator, rest = original.partition(b"\n")
                    edited = first + separator + comment + rest
                else:
                    edited = comment + original
                (root / relative).write_bytes(edited)
                row = pair(root, indexer, rng)
                assert row["incremental"]["stats"]["files_parsed"] == 1
                assert row["incremental"]["stats"]["files_reused"] == len(eligible) - 1
                row.update(
                    workload=workload,
                    repeat=repeat,
                    edited_file=relative,
                    original_file_bytes=len(original),
                )
                rows.append(row)
                print(
                    f"{source.name} {workload} r{repeat}: "
                    f"full={row['full']['seconds']:.4f}s "
                    f"incremental={row['incremental']['seconds']:.4f}s; "
                    f"parsed=1/{len(eligible)}; graphs equal",
                    flush=True,
                )
    summaries = {}
    for workload in targets:
        selected = [row for row in rows if row["workload"] == workload]
        full = median(row["full"]["seconds"] for row in selected)
        inc = median(row["incremental"]["seconds"] for row in selected)
        summaries[workload] = {
            "pairs": len(selected),
            "full_median_seconds": full,
            "incremental_median_seconds": inc,
            "speedup": full / inc,
            "full_files_parsed": len(eligible),
            "incremental_files_parsed": 1,
            "all_graphs_equal": all(row["graph_equal"] for row in selected),
        }
    return {
        "source": str(source),
        "eligible_files": len(eligible),
        "eligible_source_bytes": sum(len(data) for _, data in eligible),
        "source_sha256": digest.hexdigest(),
        "cold_incremental": cold_stats,
        "no_change": no_change,
        "summary": summaries,
        "trials": rows,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, action="append", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--seed", type=int, default=71)
    args = parser.parse_args()
    if not 1 <= args.repeats <= 10:
        raise ValueError("Use 1-10 small performance repeats")
    logging.getLogger("gatekeeper_graph").setLevel(logging.ERROR)
    args.out.mkdir(parents=True, exist_ok=True)
    if (args.out / "results.json").exists():
        raise ValueError("Choose a new output directory; existing measurements are preserved")
    package = Path(__file__).resolve().parents[2]
    implementation = hashlib.sha256()
    for path in sorted((package / "src").rglob("*.py")):
        implementation.update(path.relative_to(package).as_posix().encode())
        implementation.update(path.read_bytes())
    config = {
        "seed": args.seed,
        "repeats": args.repeats,
        "roots": [str(root.resolve()) for root in args.root],
        "implementation_sha256": implementation.hexdigest(),
        "model_calls": 0,
        "cache": "in memory, warm updates; fresh global resolution each build",
        "timing": "discovery through indexes; excludes copy, edit, serialization, comparison",
        "order": "randomized full/incremental order per pair in one process",
    }
    (args.out / "config.json").write_text(json.dumps(config, indent=2) + "\n")
    results = []
    rng = random.Random(args.seed)
    for source in args.root:
        results.append(measure(source.resolve(), args.repeats, rng))
        (args.out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    print(
        json.dumps(
            [
                {key: item[key] for key in ("source", "eligible_files", "summary")}
                for item in results
            ],
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
