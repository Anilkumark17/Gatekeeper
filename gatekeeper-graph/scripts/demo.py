"""Run a local six-step GateKeeper demonstration without coding-model calls."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import mkdtemp

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gatekeeper_graph.cli import main  # noqa: E402


def command(arguments: list[str], expected: int = 0) -> str:
    output, errors = io.StringIO(), io.StringIO()
    with redirect_stdout(output), redirect_stderr(errors):
        status = main(arguments)
    if status != expected:
        raise RuntimeError(
            f"Unexpected status {status}: {arguments}\n{output.getvalue()}\n{errors.getvalue()}"
        )
    return output.getvalue()


def demo() -> None:
    # Keep any optional intent/selection fallback local and immediately unavailable.
    # The explicit checkout identifier supplies the deterministic retrieval route.
    os.environ["GATEKEEPER_LLM_PROVIDER"] = "ollama_http"
    os.environ["GATEKEEPER_LLM_BASE_URL"] = "http://127.0.0.1:1"
    directory = Path(mkdtemp(prefix="gatekeeper-demo-"))
    baseline, app = directory / "healthy", directory / "app"
    fixture = ROOT / "tests/fixtures/shop"
    shutil.copytree(fixture, baseline)
    shutil.copytree(fixture, app)
    print(f"Demo files: {directory}\nOnly temporary copies are changed.\n")

    item = directory / "requirement.json"
    item.write_text(
        json.dumps(
            {
                "id": "checkout-price",
                "kind": "requirement",
                "statement": "Apply the advertised 10% discount before 8% tax; 100 totals 97.20.",
                "rationale": "Checkout must preserve the advertised pricing policy.",
                "symbols": ["src/main.js#checkout", "src/constants.js#DISCOUNT_RATE"],
                "tests": ["tests/discount.test.mjs"],
                "runner": "node",
            }
        )
    )
    command(["reasoning", "add", "--root", str(app), "--item", str(item)])
    checked = json.loads(command(["reasoning", "check", "--root", str(app)]))
    assert checked[0]["status"] == "verified"
    print("1/6 Record a pricing requirement: VERIFIED; the healthy test passes.")

    constants = app / "src/constants.js"
    healthy_source = constants.read_text()
    assert healthy_source.count("DISCOUNT_RATE = 0.1;") == 1
    constants.write_text(healthy_source.replace("DISCOUNT_RATE = 0.1;", "DISCOUNT_RATE = 0.01;"))
    broken_source = constants.read_text()
    stale = json.loads(command(["reasoning", "inspect", "--root", str(app)], expected=1))
    assert stale[0]["status"] == "stale"
    failed = subprocess.run(
        ["node", "--test", "tests/discount.test.mjs"],
        cwd=app,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert failed.returncode == 1
    (directory / "failing-test.txt").write_text(failed.stdout + failed.stderr)
    violated = json.loads(command(["reasoning", "check", "--root", str(app)], expected=1))
    assert violated[0]["status"] == "violated"
    print(
        "2/6 Plant a discount bug: evidence becomes STALE; the test fails; checks report VIOLATED."
    )

    graph, pack = directory / "graph.json", directory / "context.json"
    question = "The discount is too small in `checkout`."
    command(["build", str(app), "--out", str(graph)])
    context = json.loads(
        command(["context", str(graph), question, "--root", str(app), "--out", str(pack), "--json"])
    )
    assert context["analysis"]["route"] == "rules"
    print("3/6 Build the graph and retrieve context: deterministic rules; no model required.")

    diagnosis_path = directory / "diagnosis.json"
    diagnosis = json.loads(
        command(
            [
                "diagnose",
                str(pack),
                "--root",
                str(app),
                "--baseline",
                str(baseline),
                "--test",
                "tests/discount.test.mjs",
                "--out",
                str(diagnosis_path),
            ]
        )
    )
    assert diagnosis["suggested_fix"]["id"] == "src/constants.js#DISCOUNT_RATE"
    print("4/6 Diagnose: DISCOUNT_RATE is the top cause; its repair passes the isolated probe.")

    repair_path = directory / "repair.json"
    repair = json.loads(
        command(
            [
                "repair",
                "--root",
                str(app),
                "--question",
                question,
                "--baseline",
                str(baseline),
                "--strategy",
                "graph",
                "--out",
                str(repair_path),
            ]
        )
    )
    assert repair["accepted"] and not repair["agent_called"] and repair["route"] == "verified"
    assert constants.read_text() == broken_source
    print("5/6 Return a VERIFIED repair directly: coding agent not called; source still unchanged.")

    for edit in repair["edits"]:
        source = app / edit["file"]
        text = source.read_text()
        assert text.count(edit["old"]) == 1
        source.write_text(text.replace(edit["old"], edit["new"]))
    checked = json.loads(command(["reasoning", "check", "--root", str(app)]))
    assert checked[0]["status"] == "verified"
    reloaded = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys;from gatekeeper_graph.cli import main;sys.exit(main())",
            "reasoning",
            "inspect",
            "--root",
            str(app),
        ],
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert json.loads(reloaded.stdout)[0]["status"] == "verified"
    print("6/6 Apply only in the demo copy: checks pass; a fresh process still reads VERIFIED.")
    print(
        "\nInspect graph.json, context.json, diagnosis.json, repair.json, and failing-test.txt in:"
        f"\n{directory}"
    )
    print("This is a seeded shop demonstration with a supplied healthy baseline, not a benchmark.")


if __name__ == "__main__":
    demo()
