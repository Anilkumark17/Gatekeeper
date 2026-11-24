"""Repeated evaluation of frozen challenges with private correctness checks."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
import statistics
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from gatekeeper_graph.benchmark import _git
from gatekeeper_graph.diagnosis import _write_report
from gatekeeper_graph.llm.config import load_config
from gatekeeper_graph.repair import check_patch, conditional_repair

STRATEGIES = ("git", "retrieval", "graph")


def prepare(case: dict[str, Any], root: Path) -> Path | None:
    root.mkdir()
    for file, source in case["sources"].items():
        target = root / file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source)
    (root / "public.test.mjs").write_text(case["initial_public"])
    _git(root, "init", "-q")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "Initial application")
    baseline = root.parent / "baseline"
    shutil.copytree(root, baseline, ignore=shutil.ignore_patterns(".git"))
    for change in case["mutations"]:
        path = root / change["file"]
        text = path.read_text()
        assert text.count(change["old"]) == 1
        path.write_text(text.replace(change["old"], change["new"]))
    path = root / "src/settings.mjs"
    path.write_text(
        path.read_text()
        .replace('"v1"', '"v2"')
        .replace('"old"', '"current"')
        .replace("PRECISION = 2", "PRECISION = 3")
    )
    (root / "public.test.mjs").write_text(case["public"])
    (root / "regression.test.mjs").write_text(case["regression"])
    if case["mode"] == "no-history":
        shutil.rmtree(root / ".git")
        _git(root, "init", "-q")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "Current application")
    if case["mode"] == "no-history":
        shutil.rmtree(baseline)
    return None if case["mode"] == "no-history" else baseline


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for strategy in STRATEGIES:
        group = [row for row in rows if row["strategy"] == strategy]
        if not group:
            continue
        accepted = sum(row["accepted"] for row in group)
        false = sum(row["false_accept"] for row in group)
        tokens = [row["tokens"] for row in group if row["tokens"] is not None]
        latency = [row["seconds"] for row in group]
        modes = {}
        for mode in sorted({row["mode"] for row in group}):
            selected = [row for row in group if row["mode"] == mode]
            modes[mode] = {
                "trials": len(selected),
                "correct": sum(row["correct"] for row in selected),
                "false_accepts": sum(row["false_accept"] for row in selected),
                "agent_calls": sum(row["agent_called"] for row in selected),
            }
        result[strategy] = {
            "trials": len(group),
            "correct": sum(row["correct"] for row in group),
            "accepted": accepted,
            "false_accepts": false,
            "false_acceptance_rate": false / accepted if accepted else None,
            "median_seconds": statistics.median(latency),
            "latency_quartiles": statistics.quantiles(latency, n=4, method="inclusive")
            if len(latency) > 1
            else latency * 3,
            "median_reported_tokens": statistics.median(tokens) if tokens else None,
            "total_known_tokens": sum(tokens),
            "unknown_token_trials": len(group) - len(tokens),
            "agent_calls": sum(row["agent_called"] for row in group),
            "fully_localized": sum(row["localization"] == 1 for row in group),
            "localization_recall": statistics.mean(row["localization"] for row in group),
            "modes": modes,
        }
    return result


def run(args: argparse.Namespace) -> int:
    data = args.suite.read_bytes()
    fingerprint = hashlib.sha256(data).hexdigest()
    assert fingerprint == args.suite.with_suffix(".sha256").read_text().strip()
    cases = json.loads(data)["cases"]
    args.out.mkdir(parents=True, exist_ok=True)
    config = dict(
        suite_sha256=fingerprint,
        repeats=args.repeats,
        seed=args.seed,
        model=args.agent_model,
        effort=args.effort,
        context=load_config().model_dump(),
    )
    manifest = args.out / "config.json"
    if manifest.exists() and json.loads(manifest.read_text()) != config:
        raise ValueError("run configuration differs")
    _write_report(manifest, json.dumps(config, indent=2))
    path = args.out / "trials.json"
    rows = json.loads(path.read_text()) if path.exists() else []
    done = {(r["case"], r["strategy"], r["repeat"]) for r in rows}
    jobs = [
        (case, strategy, repeat)
        for case in cases
        for strategy in STRATEGIES
        for repeat in range(args.repeats)
    ]
    random.Random(args.seed).shuffle(jobs)
    for case, strategy, repeat in jobs:
        key = (case["id"], strategy, repeat)
        if key in done:
            continue
        with TemporaryDirectory(prefix="gk-challenge-") as temporary:
            root = Path(temporary) / "app"
            baseline = prepare(case, root)
            work = args.out / "runs" / case["id"] / strategy / str(repeat)
            outcome = conditional_repair(root, case["question"], baseline, strategy, work, args)
            correct = outcome.accepted and check_patch(root, outcome.edits, case["oracle"])
            gold = {m["cause"] for m in case["mutations"]}
            row = dict(
                case=case["id"],
                mode=case["mode"],
                strategy=strategy,
                repeat=repeat,
                correct=correct,
                false_accept=outcome.accepted and not correct,
                localization=len(gold.intersection(outcome.candidates[:3])) / len(gold),
                **outcome.model_dump(mode="json"),
            )
            rows.append(row)
            _write_report(path, json.dumps(rows, indent=2))
            print(
                f"{len(rows)}/{len(jobs)} {key} correct={correct} "
                f"accepted={outcome.accepted} agent={outcome.agent_called}",
                flush=True,
            )
    _write_report(args.out / "summary.json", json.dumps(summarize(rows), indent=2))
    return 0
