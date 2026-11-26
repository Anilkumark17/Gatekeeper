"""One historical regression in a held-out project; frozen GateKeeper implementation."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import random
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from gatekeeper_graph.diagnosis import _write_report
from gatekeeper_graph.reasoning import Item, save_items
from gatekeeper_graph.regression import CACHE, Report, State, Verifier, execute

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parents[2]


def implementation_hash():
    engine = hashlib.sha256()
    for path in sorted((PACKAGE / "src").rglob("*")):
        if path.is_file() and path.suffix in {".py", ".mjs"}:
            engine.update(path.relative_to(PACKAGE).as_posix().encode())
            engine.update(path.read_bytes())
    return engine.hexdigest()


def prepare(source, root, protocol):
    shutil.copytree(
        source,
        root,
        symlinks=True,
        ignore=shutil.ignore_patterns(".git", ".gatekeeper", "node_modules"),
    )
    (root / "node_modules").symlink_to(source / "node_modules", target_is_directory=True)
    save_items(
        root,
        (
            Item(
                id="without-base-slashes",
                kind="requirement",
                statement=protocol["statement"],
                rationale="Historical upstream behavior; same declaration in all arms.",
                symbols=(f"{protocol['file']}#{protocol['symbol']}",),
                tests=(protocol["test"],),
                runner="vitest",
            ),
        ),
    )
    return Verifier(root, "vitest")


def full_reference(root, previous):
    started = time.perf_counter()
    execution = execute(root, runner="vitest")
    preserved = all(
        file in execution.tests and Counter(names) <= Counter(execution.tests[file])
        for file, names in previous.tests.items()
    )
    return Report(
        mode="full",
        route="full",
        passed=execution.passed and not execution.skipped and preserved,
        changed=(),
        selected=tuple(sorted(execution.tests)),
        reused=(),
        reasons=() if preserved else ("Original test-case census was not preserved",),
        requirements={},
        executed_test_files=len(execution.tests),
        executed_tests=sum(sum(names.values()) for names in execution.tests.values()),
        seconds=time.perf_counter() - started,
        test_seconds=execution.seconds,
    )


def summarize(rows, protocol):
    result = {}
    for cache in protocol["cache_states"]:
        result[cache] = {}
        for mode in protocol["modes"]:
            group = [r for r in rows if r["cache"] == cache and r["mode"] == mode]
            bad = [r for r in group if r["variant"] == "regression"]
            good = [r for r in group if r["variant"] == "benign"]
            result[cache][mode] = {
                "regression_trials": len(bad),
                "detected": sum(not r["report"]["passed"] for r in bad),
                "benign_trials": len(good),
                "benign_accepted": sum(r["report"]["passed"] for r in good),
                "regression_median_seconds": median(r["wall_seconds"] for r in bad)
                if bad
                else None,
                "benign_median_seconds": median(r["wall_seconds"] for r in good) if good else None,
                "regression_test_files": sum(r["report"]["executed_test_files"] for r in bad),
                "regression_test_cases": sum(r["report"]["executed_tests"] for r in bad),
                "full_fallbacks": sum(r["report"]["route"] == "full" for r in bad),
            }
        full = result[cache]["full"]["regression_median_seconds"]
        impact = result[cache]["impact"]["regression_median_seconds"]
        result[cache]["impact_time_reduction"] = 1 - impact / full if full and impact else None
    if len(rows) == 36:
        result["criterion_met"] = all(
            result[c]["impact_time_reduction"]
            >= protocol["criterion"]["minimum_time_reduction_vs_full"]
            and result[c]["impact"]["detected"] == protocol["repeats"]
            and result[c]["impact"]["benign_accepted"] == protocol["repeats"]
            for c in protocol["cache_states"]
        )
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    protocol = json.loads((HERE / "protocol.json").read_text())
    original = json.loads((HERE / protocol["frozen_hash_from"]).read_text())
    assert implementation_hash() == original["implementation_sha256"], "Engine changed"
    source = args.source.resolve()
    commit = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True)
    assert commit.strip() == protocol["commit"]
    assert (
        json.loads((source / "node_modules/vitest/package.json").read_text())["version"]
        == (protocol["runner_version"])
    )
    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out / ("preflight.json" if args.preflight else "trials.json")
    if target.exists():
        raise ValueError("Choose a new output directory; observations are never overwritten")
    if args.preflight:
        with TemporaryDirectory(prefix="gatekeeper-heldout-preflight-") as temporary:
            root = Path(temporary) / "app"
            prepare(source, root, protocol)
            file = root / protocol["file"]
            text = file.read_text()
            assert text.count(protocol["old"]) == 1
            results = {}
            for variant in ("old", "regression", "benign"):
                file.write_text(text.replace(protocol["old"], protocol[variant]))
                execution = execute(root, runner="vitest")
                results[variant] = execution.model_dump(mode="json")
                assert execution.passed == (variant != "regression"), execution
            _write_report(target, json.dumps(results, indent=2) + "\n")
            print("Native full-suite preflight: healthy pass, regression fail, benign pass.")
        return
    config = {
        "protocol": protocol,
        "implementation_sha256": implementation_hash(),
        "protocol_sha256": hashlib.sha256((HERE / "protocol.json").read_bytes()).hexdigest(),
        "python": platform.python_version(),
        "system": platform.platform(),
        "node": subprocess.check_output(["node", "--version"], text=True).strip(),
        "runner_version": protocol["runner_version"],
        "model_calls": 0,
        "source_tests_sha256": {
            p.relative_to(source).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((source / "test").rglob("*"))
            if p.is_file()
        },
    }
    _write_report(args.out / "config.json", json.dumps(config, indent=2) + "\n")
    jobs = [
        (cache, mode, variant, repeat)
        for cache in protocol["cache_states"]
        for mode in protocol["modes"]
        for variant in protocol["variants"]
        for repeat in range(protocol["repeats"])
    ]
    random.Random(protocol["seed"]).shuffle(jobs)
    rows = []
    for cache, mode, variant, repeat in jobs:
        with TemporaryDirectory(prefix="gatekeeper-heldout-trial-") as temporary:
            root = Path(temporary) / "app"
            verifier = prepare(source, root, protocol)
            baseline = verifier.verify(prime=True)
            assert baseline.passed, baseline
            previous = State.model_validate_json((root / CACHE).read_bytes())
            file = root / protocol["file"]
            text = file.read_text()
            assert text.count(protocol["old"]) == 1
            file.write_text(text.replace(protocol["old"], protocol[variant]))
            started = time.perf_counter()
            if mode == "full":
                report = full_reference(root, previous)
            elif cache == "warm":
                report = verifier.verify(mode)
            else:
                process = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        "from gatekeeper_graph.cli import main; raise SystemExit(main())",
                        "verify",
                        "--root",
                        str(root),
                        "--runner",
                        "vitest",
                        "--mode",
                        mode,
                    ],
                    cwd=PACKAGE,
                    capture_output=True,
                    text=True,
                    timeout=120,
                    check=False,
                )
                assert process.returncode in (0, 1), process.stderr
                report = Report.model_validate_json(process.stdout)
                assert (process.returncode == 0) == report.passed
            wall = time.perf_counter() - started
            rows.append(
                {
                    "cache": cache,
                    "mode": mode,
                    "variant": variant,
                    "repeat": repeat,
                    "wall_seconds": wall,
                    "prime_seconds": baseline.seconds,
                    "baseline_files": baseline.executed_test_files,
                    "baseline_tests": baseline.executed_tests,
                    "report": report.model_dump(mode="json"),
                }
            )
        _write_report(target, json.dumps(rows, indent=2) + "\n")
        _write_report(
            args.out / "summary.json", json.dumps(summarize(rows, protocol), indent=2) + "\n"
        )
        print(
            f"{len(rows)}/36 {cache} {mode} {variant} r{repeat}: "
            f"passed={report.passed}, files={report.executed_test_files}, wall={wall:.3f}s",
            flush=True,
        )
    print(json.dumps(summarize(rows, protocol), indent=2))


if __name__ == "__main__":
    main()
