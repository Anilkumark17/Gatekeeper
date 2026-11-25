"""Small deterministic scheduling/freshness study, with equal-information controls.

Run with PYTHONPATH=src .venv/bin/python benchmarks/focused/evaluate.py.
No coding models, private tests, or challenge benchmark execution.
"""

import hashlib
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from gatekeeper_graph.benchmark import Edit
from gatekeeper_graph.reasoning import Item, assess, save_items
from gatekeeper_graph.repair import check_patch
from gatekeeper_graph.verification import run_suite

HERE = Path(__file__).resolve().parent
CASES = json.loads((HERE / "cases.json").read_text())
ARMS = ("docs-default", "docs-scheduled", "persistent")


def setup(root, case, persistent):
    (root / "src").mkdir(parents=True)
    (root / "checks").mkdir()
    (root / "src/component.mjs").write_text(case["good"])
    (root / "public.test.mjs").write_text('import {test} from "node:test";test("smoke",()=>{});')
    (root / "checks/contract.mjs").write_text(
        'import {test} from "node:test";import assert from "node:assert/strict";'
        'import {EventEmitter} from "node:events";'
        f'import {{ {case["symbol"]} }} from "../src/component.mjs";'
        f'test("linked contract",async()=>{{{case["check"]}}});'
    )
    item = Item(
        id=case["id"],
        kind=case["kind"],
        statement=case["statement"],
        rationale=case["rationale"],
        symbols=(f"src/component.mjs#{case['symbol']}",),
        tests=("checks/contract.mjs",),
    )
    # The very same record, code, and executable checks are available to every arm.
    (root / "DESIGN.md").write_text(
        "# Reasoning context\n\n```json\n" + item.model_dump_json(indent=2) + "\n```\n"
    )
    if persistent:
        save_items(root, (item,))
        assert assess(root, True, True)[0].status == "verified"
    return item


def main():
    jobs = [
        (case, repeat, arm, mutation)
        for case in CASES
        for repeat in range(3)
        for arm in ARMS
        for mutation in ("invalid", "benign")
    ]
    random.Random(71).shuffle(jobs)
    rows, lifecycle = [], []
    for case, repeat, arm, mutation in jobs:
        with TemporaryDirectory(prefix="gatekeeper-focused-") as directory:
            root = Path(directory)
            item = setup(root, case, arm == "persistent")
            replacement = case["bad"] if mutation == "invalid" else case["good"] + "\n// comment\n"
            edit = Edit(file="src/component.mjs", old=case["good"], new=replacement)
            started = time.perf_counter()
            accepted = check_patch(root, (edit,))
            diagnostics = []
            gate_seconds = time.perf_counter() - started
            if arm == "docs-scheduled":
                # Fixed scheduler reads ordinary documentation, with no graph traversal.
                record = Item.model_validate_json(
                    (root / "DESIGN.md").read_text().split("```json\n")[1].split("```")[0]
                )
                (root / "src/component.mjs").write_text(replacement)
                evidence = run_suite(root, "node", root / "report.json", record.tests)
                accepted = accepted and evidence.passed and not evidence.skipped
                gate_seconds = time.perf_counter() - started
                if not evidence.passed:
                    diagnostics = [record.id]
            elif arm == "persistent":
                (root / "src/component.mjs").write_text(replacement)
                diagnostics = [f.id for f in assess(root, True) if f.status == "violated"]
            rows.append(
                {
                    "case": case["id"],
                    "repeat": repeat,
                    "arm": arm,
                    "mutation": mutation,
                    "accepted": bool(accepted),
                    "diagnostic_ids": diagnostics,
                    "seconds": gate_seconds,
                    "model_tokens": 0,
                }
            )
    for case in CASES:
        with TemporaryDirectory(prefix="gatekeeper-lifecycle-") as directory:
            root = Path(directory)
            item = setup(root, case, True)
            (root / "src/component.mjs").write_text(case["bad"])
            stale = assess(root)[0].status
            violated = assess(root, True, True)[0].status
            code = (
                "from pathlib import Path;from gatekeeper_graph.reasoning import assess;"
                'print(assess(Path("."))[0].status)'
            )
            reload = subprocess.run(
                [sys.executable, "-c", code],
                cwd=root,
                env={**os.environ, "PYTHONPATH": str(HERE.parents[1] / "src")},
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
            (root / "src/component.mjs").write_text(case["good"])
            restored = assess(root, True, True)[0].status
            lifecycle.append(
                {
                    "case": item.id,
                    "after_edit": stale,
                    "check": violated,
                    "new_session": reload,
                    "restored": restored,
                }
            )
    summary = {}
    for arm in ARMS:
        selected = [r for r in rows if r["arm"] == arm]
        summary[arm] = {
            "invalid_rejected": sum(
                not r["accepted"] for r in selected if r["mutation"] == "invalid"
            ),
            "benign_accepted": sum(r["accepted"] for r in selected if r["mutation"] == "benign"),
            "linked_failure_identified": sum(
                bool(r["diagnostic_ids"]) for r in selected if r["mutation"] == "invalid"
            ),
            "median_seconds": median(r["seconds"] for r in selected),
            "model_tokens": 0,
            "trials": len(selected),
        }
    result = {
        "seed": 71,
        "repeats": 3,
        "cases": len(CASES),
        "cases_sha256": hashlib.sha256((HERE / "cases.json").read_bytes()).hexdigest(),
        "scope": "Reduced incident-derived examples; deterministic scheduling study.",
        "timing": "Acceptance gate only; setup and later diagnostic retrieval excluded.",
        "summary": summary,
        "lifecycle": lifecycle,
        "trials": rows,
    }
    (HERE / "results.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
