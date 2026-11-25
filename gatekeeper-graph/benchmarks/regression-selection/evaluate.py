"""Five predeclared upstream regression cases; no models, rewritten tests, or sleeps."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
import subprocess
import time
from collections import Counter
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from gatekeeper_graph.diagnosis import _write_report
from gatekeeper_graph.reasoning import Item, save_items
from gatekeeper_graph.regression import CACHE, Report, State, Verifier, execute

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parents[1]


def prepare(source: Path, root: Path, case: dict) -> Verifier:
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
                id=case["id"],
                kind="requirement",
                statement=case["statement"],
                rationale="Preserve the behavior checked by the unmodified upstream tests.",
                symbols=(f"{case.get('symbol_file', case['file'])}#{case['symbol']}",),
                tests=(case["test"],),
                runner="vitest",
            ),
        ),
    )
    return Verifier(root, "vitest")


def full_reference(root: Path, previous: State) -> Report:
    started = time.perf_counter()
    result = execute(root, runner="vitest")
    preserved = all(
        file in result.tests and Counter(names) <= Counter(result.tests[file])
        for file, names in previous.tests.items()
    )
    return Report(
        mode="full",
        route="full",
        passed=result.passed and preserved and not result.skipped,
        changed=(),
        selected=tuple(sorted(result.tests)),
        reused=(),
        reasons=() if preserved else ("Original test-case inventory was not preserved",),
        requirements={},
        executed_test_files=len(result.tests),
        executed_tests=sum(sum(names.values()) for names in result.tests.values()),
        seconds=time.perf_counter() - started,
        test_seconds=result.seconds,
    )


def summary(rows: list[dict], protocol: dict) -> dict:
    result = {}
    for mode in protocol["modes"]:
        regression = [r for r in rows if r["mode"] == mode and r["variant"] == "regression"]
        benign = [r for r in rows if r["mode"] == mode and r["variant"] == "benign"]
        result[mode] = {
            "regression_trials": len(regression),
            "detected": sum(not r["report"]["passed"] for r in regression),
            "benign_trials": len(benign),
            "unnecessary_rejections": sum(not r["report"]["passed"] for r in benign),
            "median_seconds": median(r["report"]["seconds"] for r in regression)
            if regression
            else None,
            "test_file_executions": sum(r["report"]["executed_test_files"] for r in regression),
            "test_case_executions": sum(r["report"]["executed_tests"] for r in regression),
            "full_fallbacks": sum(r["report"]["route"] == "full" for r in regression),
        }
    per_case = {}
    for case in protocol["cases"]:
        item = {}
        for mode in protocol["modes"]:
            selected = [
                r
                for r in rows
                if r["case"] == case["id"] and r["mode"] == mode and r["variant"] == "regression"
            ]
            if selected:
                item[mode] = {
                    "median_seconds": median(r["report"]["seconds"] for r in selected),
                    "detected": sum(not r["report"]["passed"] for r in selected),
                    "test_files": median(r["report"]["executed_test_files"] for r in selected),
                    "test_cases": median(r["report"]["executed_tests"] for r in selected),
                }
        if len(item) == 3:
            item["impact_time_reduction"] = (
                1 - item["impact"]["median_seconds"] / item["full"]["median_seconds"]
            )
        per_case[case["id"]] = item
    result["per_case"] = per_case
    if all("impact_time_reduction" in c for c in per_case.values()):
        qualifying = sum(
            c["impact_time_reduction"] >= protocol["criterion"]["minimum_median_time_reduction"]
            for c in per_case.values()
        )
        result["criterion"] = {
            "qualifying_cases": qualifying,
            "met": qualifying >= protocol["criterion"]["cases_meeting_time_reduction"]
            and result["impact"]["detected"] == result["impact"]["regression_trials"]
            and result["impact"]["unnecessary_rejections"] == 0,
        }
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    protocol = json.loads((HERE / "protocol.json").read_text())
    sources = {name: (args.sources / name).resolve() for name in protocol["repositories"]}
    for name, meta in protocol["repositories"].items():
        commit = subprocess.run(
            ["git", "-C", str(sources[name]), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        assert commit == meta["commit"], name
    if args.preflight:
        for case in protocol["cases"]:
            with TemporaryDirectory(prefix="gatekeeper-selection-preflight-") as temporary:
                root = Path(temporary) / "app"
                v = prepare(sources[case["repository"]], root, case)
                baseline = v.verify(prime=True)
                assert baseline.passed, baseline
                file = root / case["file"]
                text = file.read_text()
                assert text.count(case["old"]) == 1
                file.write_text(text.replace(case["old"], case["new"]))
                assert not execute(root, runner="vitest").passed, case["id"]
                file.write_text(text.replace(case["old"], case["benign"]))
                assert execute(root, runner="vitest").passed, case["id"]
                print(
                    case["id"],
                    "passing baseline, failing regression, passing benign control",
                    flush=True,
                )
        return
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    if (args.out / "trials.json").exists():
        raise ValueError("Choose a new output directory; existing observations are preserved")
    engine = hashlib.sha256()
    for path in sorted((PACKAGE / "src").rglob("*")):
        if path.is_file() and path.suffix in {".py", ".mjs"}:
            engine.update(path.relative_to(PACKAGE).as_posix().encode())
            engine.update(path.read_bytes())
    config = {
        "protocol": protocol,
        "protocol_sha256": hashlib.sha256((HERE / "protocol.json").read_bytes()).hexdigest(),
        "implementation_sha256": engine.hexdigest(),
        "model_calls": 0,
        "timing": "Full: tests+census. Selectors: plan+run+evidence. Excludes prime/copy/edit.",
        "cache": "Warm index and a passing full-suite checkpoint for every fresh trial",
        "runner_package": json.loads(
            (next(iter(sources.values())) / "node_modules/vitest/package.json").read_text()
        )["version"],
    }
    _write_report(args.out / "config.json", json.dumps(config, indent=2) + "\n")
    jobs = [
        (case, "regression", repeat, mode)
        for case in protocol["cases"]
        for repeat in range(protocol["repeats"])
        for mode in protocol["modes"]
    ]
    jobs += [
        (case, "benign", repeat, mode)
        for case in protocol["cases"]
        for repeat in range(protocol["benign_repeats"])
        for mode in protocol["modes"]
    ]
    random.Random(protocol["seed"]).shuffle(jobs)
    rows = []
    for case, variant, repeat, mode in jobs:
        with TemporaryDirectory(prefix="gatekeeper-selection-trial-") as temporary:
            root = Path(temporary) / "app"
            v = prepare(sources[case["repository"]], root, case)
            baseline = v.verify(prime=True)
            assert baseline.passed, baseline
            previous = State.model_validate_json((root / CACHE).read_bytes())
            file = root / case["file"]
            text = file.read_text()
            assert text.count(case["old"]) == 1
            file.write_text(
                text.replace(
                    case["old"], case["new"] if variant == "regression" else case["benign"]
                )
            )
            report = full_reference(root, previous) if mode == "full" else v.verify(mode)
            row = {
                "case": case["id"],
                "repository": case["repository"],
                "variant": variant,
                "repeat": repeat,
                "mode": mode,
                "prime_seconds": baseline.seconds,
                "baseline_files": baseline.executed_test_files,
                "baseline_tests": baseline.executed_tests,
                "report": report.model_dump(mode="json"),
            }
            rows.append(row)
        _write_report(args.out / "trials.json", json.dumps(rows, indent=2) + "\n")
        _write_report(
            args.out / "summary.json", json.dumps(summary(rows, protocol), indent=2) + "\n"
        )
        print(
            f"{len(rows)}/{len(jobs)} {case['id']} {variant} r{repeat} {mode}: "
            f"passed={report.passed}, files={report.executed_test_files}, "
            f"tests={report.executed_tests}, seconds={report.seconds:.3f}, route={report.route}",
            flush=True,
        )
    print(json.dumps(summary(rows, protocol), indent=2))


if __name__ == "__main__":
    main()
