"""Read the frozen 144 observations; never run a repair, model, or oracle."""

import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "challenge/results/2026-11-25/trials.json"


def main():
    raw = SOURCE.read_bytes()
    rows = json.loads(raw)
    assert len(rows) == 144
    summaries = {}
    for strategy in ("git", "retrieval", "graph"):
        selected = [r for r in rows if r["strategy"] == strategy]
        summaries[strategy] = {
            "trials": len(selected),
            "correct": sum(r["correct"] for r in selected),
            "false_accepts": sum(r["false_accept"] for r in selected),
            "median_seconds": median(r["seconds"] for r in selected),
            "median_tokens": median(r["tokens"] for r in selected),
            "total_tokens": sum(r["tokens"] for r in selected),
            "fully_localized": sum(r["localization"] == 1 for r in selected),
            "agent_calls": sum(r["agent_called"] for r in selected),
            "by_mode": {
                mode: {
                    "trials": sum(r["mode"] == mode for r in selected),
                    "correct": sum(r["correct"] for r in selected if r["mode"] == mode),
                    "median_seconds": median(r["seconds"] for r in selected if r["mode"] == mode),
                    "tokens": sum(r["tokens"] for r in selected if r["mode"] == mode),
                }
                for mode in ("assumption", "interacting", "no-history")
            },
        }
    paired = {}
    lookup = {(r["case"], r["repeat"], r["strategy"]): r for r in rows}
    for baseline in ("git", "retrieval"):
        counts = Counter()
        for graph in (r for r in rows if r["strategy"] == "graph"):
            other = lookup[(graph["case"], graph["repeat"], baseline)]
            if graph["correct"] == other["correct"]:
                counts["same_correctness"] += 1
            else:
                counts["graph_only_correct" if graph["correct"] else "baseline_only_correct"] += 1
            counts[
                "graph_faster" if graph["seconds"] < other["seconds"] else "baseline_faster"
            ] += 1
        paired[baseline] = dict(counts)
    failures = []
    for row in rows:
        if not row["false_accept"]:
            continue
        # Human classifications of the already-saved patches, not acceptance rules.
        category = (
            "partial-interacting"
            if row["case"] == "challenge-20"
            else "unsupported-branch"
            if row["case"] == "challenge-21"
            else "boundary-drift"
        )
        failures.append(
            {key: row[key] for key in ("case", "strategy", "repeat", "route", "edits")}
            | {"category": category}
        )
    assert len(failures) == 10
    result = {
        "source": str(SOURCE.relative_to(HERE.parent)),
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "reruns": 0,
        "summary": summaries,
        "paired": paired,
        "failure_categories": dict(Counter(r["category"] for r in failures)),
        "false_accepts": failures,
    }
    (HERE / "saved-analysis.json").write_text(json.dumps(result, indent=2) + "\n")
    assert SOURCE.read_bytes() == raw
    print(json.dumps({"paired": paired, "failure_categories": result["failure_categories"]}))


if __name__ == "__main__":
    main()
