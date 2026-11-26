"""Frozen-engine lifecycle comparison in fresh, isolated full/incremental workers."""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import logging
import platform
import random
import resource
import shutil
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from gatekeeper_graph.builder import build_graph, discover_files
from gatekeeper_graph.incremental import IncrementalBuilder
from gatekeeper_graph.models import EdgeType, graph_to_json
from gatekeeper_graph.parser.core import read_source
from gatekeeper_graph.reasoning import MANIFEST, Item, save_items

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parents[2]
ALIAS = "@gatekeeper/lifecycle"
ADDED = "src/__gk_added.ts"
RENAMED = "src/__gk_renamed.ts"
IDENTITY = "reasoning:maintenance-contract"


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n")


def engine_hash():
    digest = hashlib.sha256()
    for path in sorted((PACKAGE / "src").rglob("*")):
        if path.is_file() and path.suffix in {".py", ".mjs"}:
            digest.update(path.relative_to(PACKAGE).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def peak_rss():
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(value if sys.platform == "darwin" else value * 1024)


def declaration(root, case, changed=False):
    statement = "Preserve the documented behavior of the linked component."
    if changed:
        statement = "Preserve the documented behavior and boundary cases of the linked component."
    save_items(
        root,
        (
            Item(
                id="maintenance-contract",
                kind="requirement",
                statement=statement,
                rationale="Controlled declaration; no behavioral checks run.",
                symbols=(f"{case['edit_file']}#{case['symbol']}",),
            ),
        ),
    )


def mutate(root, case, phase):
    if phase == "body_edit":
        path = root / case["edit_file"]
        text = path.read_text()
        assert text.count(case["old"]) == 1
        path.write_text(text.replace(case["old"], case["new"]))
    elif phase == "addition":
        shutil.copyfile(root / case["helper"], root / ADDED)
    elif phase == "rename":
        (root / ADDED).rename(root / RENAMED)
    elif phase in {"alias_setup", "config_remap"}:
        if phase == "alias_setup":
            path = root / case["importer"]
            text = path.read_text()
            assert text.count(case["import_old"]) == 1
            path.write_text(text.replace(case["import_old"], case["quote"] + ALIAS + case["quote"]))
        path = root / "tsconfig.json"
        config = json.loads(path.read_text())
        options = config.setdefault("compilerOptions", {})
        options.setdefault("paths", {})[ALIAS] = [
            case["helper"] if phase == "alias_setup" else RENAMED
        ]
        write(path, config)
    elif phase == "deletion":
        (root / RENAMED).unlink()
    elif phase == "requirement_edit":
        declaration(root, case, changed=True)
    elif phase == "invalid_manifest":
        path = root / case["edit_file"]
        path.write_text(path.read_text() + "\n// Pending edit during manifest failure.\n")
        (root / MANIFEST).write_text("invalid JSON")
    elif phase == "recovery":
        declaration(root, case, changed=True)


def semantics(result, case, phase, mode, previous, declaration_hash):
    graph = result.graph
    checks = {
        "declaration_attached": IDENTITY in graph.nodes,
        "governed_symbol_attached": any(
            edge.source == IDENTITY
            and edge.target == f"{case['edit_file']}#{case['symbol']}"
            and edge.type is EdgeType.GOVERNS
            for edge in graph.edges
        ),
    }
    if phase == "addition":
        checks["added_file_present"] = ADDED in graph.nodes
    if phase in {
        "rename",
        "alias_setup",
        "config_remap",
        "deletion",
        "requirement_edit",
        "recovery",
    }:
        checks["old_filename_removed"] = ADDED not in graph.nodes and not any(
            edge.source.startswith(ADDED) or edge.target.startswith(ADDED) for edge in graph.edges
        )
    if phase in {"rename", "alias_setup", "config_remap"}:
        checks["renamed_file_present"] = RENAMED in graph.nodes
    if phase in {"alias_setup", "config_remap"}:
        target = case["helper"] if phase == "alias_setup" else RENAMED
        checks["alias_relinked"] = any(
            e.source == case["importer"] and e.target == target and e.type is EdgeType.IMPORTS
            for e in graph.edges
        )
        checks["symbol_relinked"] = any(
            e.evidence.file == case["importer"]
            and e.target == f"{target}#{case['helper_symbol']}"
            and e.type in {EdgeType.REFERENCES, EdgeType.CALLS}
            for e in graph.edges
        )
    if phase in {"deletion", "requirement_edit", "recovery"}:
        checks["deleted_file_removed"] = RENAMED not in graph.nodes and not any(
            e.source.startswith(RENAMED) or e.target.startswith(RENAMED) for e in graph.edges
        )
        checks["deleted_alias_is_unresolved"] = any(
            e.source == case["importer"]
            and e.target == "unresolved:" + ALIAS
            and e.type is EdgeType.UNRESOLVED
            for e in graph.edges
        )
    if phase == "requirement_edit":
        checks["declaration_hash_refreshed"] = graph.nodes[IDENTITY].hash != declaration_hash
    if mode == "incremental":
        expected = {
            "no_change": 0,
            "body_edit": 1,
            "addition": 1,
            "rename": 1,
            "alias_setup": 1,
            "config_remap": 0,
            "deletion": 0,
            "requirement_edit": 0,
            "recovery": 1,
        }
        if phase in expected:
            checks["expected_parse_count"] = result.stats.files_parsed == expected[phase]
        if phase in {"rename", "deletion"}:
            checks["removed_count"] = result.stats.files_removed == 1
    if phase == "no_change":
        checks["unchanged_graph"] = previous is not None
    return checks


def worker(args, protocol):
    root = args.root.resolve()
    case = protocol["repositories"][args.repository]
    declaration(root, case)
    startup = time.perf_counter() - args.launch_tick
    indexer = IncrementalBuilder(root) if args.mode == "incremental" else None
    rows, previous, declaration_hash = [], None, None
    for phase in protocol["phases"]:
        mutate(root, case, phase)
        gc.collect()
        before_peak = peak_rss()
        wall, cpu = time.perf_counter(), time.process_time()
        result, error = None, None
        try:
            result = indexer.build() if indexer else build_graph(root)
        except Exception as caught:
            error = {"type": type(caught).__name__, "detail": str(caught)[:2000]}
        elapsed, used_cpu = time.perf_counter() - wall, time.process_time() - cpu
        row = {
            "phase": phase,
            "seconds": elapsed,
            "cpu_seconds": used_cpu,
            "peak_rss_before_bytes": before_peak,
            "peak_rss_after_build_bytes": peak_rss(),
            "error": error,
            "stats": asdict(result.stats) if result else None,
        }
        if result:
            row["checks"] = semantics(result, case, phase, args.mode, previous, declaration_hash)
            serial_started = time.perf_counter()
            encoded = graph_to_json(result.graph).encode()
            row["serialization_seconds"] = time.perf_counter() - serial_started
            row["graph_sha256"] = hashlib.sha256(encoded).hexdigest()
            row["graph_bytes"] = len(encoded)
            if phase == "no_change":
                row["checks"]["unchanged_graph"] = row["graph_sha256"] == previous
            if phase not in {"cold", "no_change"}:
                row["checks"]["graph_changed"] = row["graph_sha256"] != previous
            (args.artifacts / f"{phase}.graph.json").write_bytes(encoded)
            previous = row["graph_sha256"]
            declaration_hash = result.graph.nodes[IDENTITY].hash
            del encoded
        else:
            row["checks"] = {"expected_failure": phase == "invalid_manifest" and bool(error)}
        rows.append(row)
        del result
    write(
        args.artifacts / "worker.json",
        {
            "mode": args.mode,
            "repository": args.repository,
            "rows": rows,
            "startup_seconds": startup,
            "peak_rss_bytes": peak_rss(),
        },
    )


def summarize(pairs, sessions, protocol):
    answer = {}
    for name in protocol["repositories"]:
        groups = {}
        for phase in protocol["phases"]:
            selected = [p for p in pairs if p["repository"] == name and p["phase"] == phase]
            if len(selected) != protocol["repeats"]:
                continue
            entry = {"pairs": len(selected), "all_correct": all(p["correct"] for p in selected)}
            for mode in protocol["modes"]:
                entry[mode] = {
                    "median_seconds": median(p[mode]["seconds"] for p in selected),
                    "median_cpu_seconds": median(p[mode]["cpu_seconds"] for p in selected),
                    "median_parsed": median(p[mode]["stats"]["files_parsed"] for p in selected)
                    if all(p[mode]["stats"] for p in selected)
                    else None,
                }
            if phase != "invalid_manifest":
                entry["time_reduction"] = 1 - (
                    entry["incremental"]["median_seconds"] / entry["full"]["median_seconds"]
                )
                entry["speedup"] = (
                    entry["full"]["median_seconds"] / entry["incremental"]["median_seconds"]
                )
            groups[phase] = entry
        memory = {}
        for mode in protocol["modes"]:
            runs = [s[mode] for s in sessions if s["repository"] == name]
            if runs:
                memory[mode] = {
                    "median_lifetime_peak_rss_bytes": median(r["peak_rss_bytes"] for r in runs),
                    "median_startup_seconds": median(r["startup_seconds"] for r in runs),
                }
        qualifying = sum(
            p not in {"cold", "invalid_manifest"}
            and item["all_correct"]
            and item.get("time_reduction", -1)
            >= protocol["criterion"]["minimum_warm_time_reduction"]
            for p, item in groups.items()
        )
        answer[name] = {"phases": groups, "memory": memory, "qualifying_warm_phases": qualifying}
    if len(pairs) == 66:
        answer["criterion_met"] = all(p["correct"] for p in pairs) and all(
            answer[n]["qualifying_warm_phases"]
            >= protocol["criterion"]["minimum_qualifying_warm_phases_per_repo"]
            for n in protocol["repositories"]
        )
    return answer


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sources", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--repository")
    parser.add_argument("--mode", choices=["full", "incremental"])
    parser.add_argument("--artifacts", type=Path)
    parser.add_argument("--launch-tick", type=float)
    args = parser.parse_args()
    logging.getLogger("gatekeeper_graph").setLevel(logging.ERROR)
    protocol = json.loads((HERE / "protocol.json").read_text())
    original = json.loads((PACKAGE / protocol["original_hash_file"]).read_text())
    assert engine_hash() == original["implementation_sha256"], "Frozen engine changed"
    if args.worker:
        worker(args, protocol)
        return
    if args.sources is None or args.out is None:
        parser.error("--sources and --out required")
    args.out.mkdir(parents=True, exist_ok=True)
    if (args.out / "trials.json").exists():
        raise ValueError("Existing observations are preserved; choose a new output directory")
    inventory = {}
    for name, case in protocol["repositories"].items():
        source = (args.sources / name).resolve()
        commit = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True)
        assert commit.strip() == case["commit"]
        assert not subprocess.check_output(
            ["git", "-C", str(source), "status", "--porcelain", "--untracked-files=no"], text=True
        ).strip(), "Tracked upstream files changed"
        files = {}
        for path in discover_files(source):
            data = read_source(path, source)
            if data:
                files[data[0]] = {
                    "bytes": len(data[1]),
                    "sha256": hashlib.sha256(data[1]).hexdigest(),
                }
        inventory[name] = {"commit": commit.strip(), "eligible_files": len(files), "files": files}
    write(
        args.out / "config.json",
        {
            "protocol": protocol,
            "engine_sha256": engine_hash(),
            "protocol_sha256": hashlib.sha256((HERE / "protocol.json").read_bytes()).hexdigest(),
            "python": platform.python_version(),
            "system": platform.platform(),
            "inventory": inventory,
            "model_calls": 0,
        },
    )
    rng, pairs, sessions = random.Random(protocol["seed"]), [], []
    jobs = [(n, r) for n in protocol["repositories"] for r in range(protocol["repeats"])]
    rng.shuffle(jobs)
    for name, repeat in jobs:
        with TemporaryDirectory(prefix="gatekeeper-lifecycle-") as temporary:
            directory = Path(temporary)
            root = directory / "app"
            workers = {}
            order = list(protocol["modes"])
            rng.shuffle(order)
            for mode in order:
                if root.exists():
                    shutil.rmtree(root)
                shutil.copytree(
                    args.sources / name,
                    root,
                    symlinks=True,
                    ignore=shutil.ignore_patterns(
                        ".git", "node_modules", ".venv", ".env", ".gatekeeper"
                    ),
                )
                artifacts = directory / mode
                artifacts.mkdir()
                launch = time.perf_counter()
                process = subprocess.run(
                    [
                        sys.executable,
                        str(Path(__file__).resolve()),
                        "--worker",
                        "--root",
                        str(root),
                        "--repository",
                        name,
                        "--mode",
                        mode,
                        "--artifacts",
                        str(artifacts),
                        "--launch-tick",
                        str(launch),
                    ],
                    cwd=PACKAGE,
                    capture_output=True,
                    text=True,
                    timeout=180,
                    check=False,
                )
                if process.returncode:
                    write(
                        args.out / f"worker-error-{name}-{repeat}-{mode}.json",
                        {
                            "returncode": process.returncode,
                            "stderr": process.stderr[-5000:],
                        },
                    )
                    raise RuntimeError("Evaluation worker failed; diagnostic retained")
                workers[mode] = json.loads((artifacts / "worker.json").read_text())
            sessions.append(
                {
                    "repository": name,
                    "repeat": repeat,
                    "order": order,
                    **{m: {k: v for k, v in w.items() if k != "rows"} for m, w in workers.items()},
                }
            )
            for full, inc in zip(
                workers["full"]["rows"], workers["incremental"]["rows"], strict=True
            ):
                phase = full["phase"]
                expected_failure = phase == "invalid_manifest"
                equal = None
                if not full["error"] and not inc["error"]:
                    full_path = directory / "full" / f"{phase}.graph.json"
                    inc_path = directory / "incremental" / f"{phase}.graph.json"
                    equal = full_path.read_bytes() == inc_path.read_bytes()
                    if not equal:
                        diagnostic = args.out / "mismatches" / f"{name}-{repeat}-{phase}"
                        diagnostic.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(full_path, diagnostic / "full.json")
                        shutil.copyfile(inc_path, diagnostic / "incremental.json")
                same_failure = bool(full["error"] and inc["error"]) and (
                    full["error"]["type"] == inc["error"]["type"]
                )
                checks = all(full["checks"].values()) and all(inc["checks"].values())
                correct = checks and (same_failure if expected_failure else equal is True)
                pairs.append(
                    {
                        "repository": name,
                        "repeat": repeat,
                        "phase": phase,
                        "order": order,
                        "byte_equal": equal,
                        "correct": correct,
                        "full": full,
                        "incremental": inc,
                    }
                )
                print(
                    f"{name} r{repeat} {phase}: correct={correct}, "
                    f"full={full['seconds']:.4f}s incremental={inc['seconds']:.4f}s",
                    flush=True,
                )
        write(args.out / "trials.json", pairs)
        write(args.out / "sessions.json", sessions)
        write(args.out / "summary.json", summarize(pairs, sessions, protocol))
    print(json.dumps(summarize(pairs, sessions, protocol), indent=2))


if __name__ == "__main__":
    main()
