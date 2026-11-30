"""Compare public failure repair workflows through SSH-forwarded Ollama."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from importlib.util import find_spec
from multiprocessing import get_context
from pathlib import Path
from typing import Any

if find_spec("gatekeeper_graph") is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from cafe_fixture import CHECKOUT, TAX
from cafe_fixture import SEED as CAFE_SEED
from cafe_fixture import create as create_cafe
from parcel import SEED, create

from gatekeeper_graph.failure import model, workflow, workspace
from gatekeeper_graph.memory.opencode import OpenCode, OpenCodeConfig
from gatekeeper_graph.memory.settings import Budget

MODELS = ("bonsai-2:27b", "qwen3:14b")
PORTS = (11435, 11436)
ARMS = ("opencode", "graph-context", "full-gatekeeper")
FIXTURES = {"parcel-dispatch": "Parcel Dispatch", "cafe-management": "Café Management"}
PRICING = "src/parcel_dispatch/pricing.py"
PUBLIC_PATHS = [
    "src",
    "tests",
    "pyproject.toml",
    "gatekeeper.contracts.json",
    ".gatekeeper/reasoning.json",
]
BUDGET = Budget(files=20, depth=3, nodes=60)
TOKEN_LIMIT = 38_000
CONTEXT_LIMIT = 32_768
MAC_SANDBOX = Path("/usr/bin/sandbox-exec")


def save(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def diagnose(
    fixture: dict[str, str], run: Path, limits: workflow.Limits, *, full: bool
) -> dict[str, Any]:
    return workflow.diagnose(
        Path(fixture["root"]),
        run,
        Path(fixture["graph"]),
        None,
        test=fixture["test"],
        command=None,
        expect=None,
        trace=None,
        regressions=[],
        public_paths=PUBLIC_PATHS,
        recent=[],
        revision=fixture["known_good"] if full else None,
        controls=[],
        budget=BUDGET,
        limits=limits,
        use_model=full,
        model_after_probes=full,
        proposer=model.propose,
    )


def prepare(
    out: Path, fixture_name: str = "parcel-dispatch"
) -> tuple[dict[str, str], dict[str, Any], str, str]:
    if fixture_name == "cafe-management":
        fixture = create_cafe(out / "fixture")
        assumption = {
            "id": "cafe-integer-cents",
            "kind": "assumption",
            "statement": "Order subtotals and taxable amounts use integer cents.",
            "rationale": "Checkout adds tax cents directly to the taxable order subtotal.",
            "symbols": [f"{CHECKOUT}#calculate_bill", f"{TAX}#calculate_tax"],
        }
    else:
        fixture = create(out / "fixture", "units")
        assumption = {
            "id": "parcel-integer-cents",
            "kind": "assumption",
            "statement": (
                "Parcel quote amounts use integer cents across dispatch, receipts, and pricing."
            ),
            "rationale": "The public order and quote fields expose cents at their boundaries.",
            "symbols": [f"{PRICING}#quote", "src/parcel_dispatch/receipt.py#render_receipt"],
        }
    reasoning = Path(fixture["root"]) / ".gatekeeper/reasoning.json"
    reasoning.parent.mkdir()
    save(reasoning, {"version": 1, "items": [assumption]})
    evidence = diagnose(
        fixture,
        out / "public-evidence",
        workflow.Limits(probes=0),
        full=False,
    )
    if evidence["failure"]["status"] != "reproduced":
        raise ValueError(f"public {FIXTURES[fixture_name]} failure did not reproduce")
    original = evidence["failure"]["reproduction"]["output"].strip()
    prompt = (
        f"The public pytest check {fixture['test']} is failing. "
        "Fix the underlying bug in production "
        "code with the smallest change. Preserve public tests and unrelated workspace edits. "
        "The Git tag known-good is a public passing revision you may inspect. You can run "
        "python -m pytest in this workspace. Make the edit in the workspace. In your final "
        "reply, name the cause and changed file.\n\nObserved output\n" + original + "\n"
        "\nReturn the concrete source patch as a unified diff. Use the workspace editing "
        "tools to apply it if possible. Prioritize producing a minimal patch before running "
        "several tools or repeated tests. The harness independently runs all public checks.\n"
    )
    dependencies = [
        f"- {edge['source'].removeprefix('code:')} imports {edge['target'].removeprefix('code:')}"
        for edge in evidence["diagnosis_graph"]["edges"]
        if edge["kind"] == "depends_on"
    ]
    facts = [
        f"- {node['kind']} [{node['provenance']}] {node['label']}"
        for node in evidence["initial_ranking"]
        if node["kind"] in {"Assumption", "Contract"}
    ]
    context = "\n\nRetrieved public graph context\n" + "\n".join([*dependencies, *facts]) + "\n"
    (out / "prompt.txt").write_text(prompt, encoding="utf-8")
    (out / "graph-context.txt").write_text(context, encoding="utf-8")
    return fixture, evidence, prompt, context


def isolated_opencode(binary: Path, arm: Path) -> Path:
    # Restrict all OpenCode and child-process writes to this trial's directory.
    repo = Path(__file__).resolve().parents[3]
    restricted = {str(repo), str(arm.parent.parent)}
    blocked_reads = " ".join(f"(subpath {json.dumps(path)})" for path in sorted(restricted))
    writable = f"(subpath {json.dumps(str(arm))})"
    runtime = f"(subpath {json.dumps(str(Path(sys.prefix).resolve()))})"
    executable = f"(literal {json.dumps(str(binary))})"
    profile = (
        "(version 1) (allow default) (deny file-write*) "
        f'(allow file-write* {writable} (literal "/dev/null")) '
        f"(deny file-read-data {blocked_reads}) "
        f"(allow file-read-data {writable} {runtime} {executable})"
    )
    launcher = arm / "opencode-launcher"
    launcher.write_text(
        "#!/bin/sh\nexec " + shlex.join([str(MAC_SANDBOX), "-p", profile, str(binary)]) + ' "$@"\n',
        encoding="utf-8",
    )
    launcher.chmod(0o700)
    return launcher


def get_patch(
    original: Path,
    root: Path,
    evidence: dict[str, Any],
    final: str,
    clock: workflow.Clock,
) -> str:
    before = workspace.file_state(evidence["snapshot"]["files"])
    after = workspace.snapshot(root, PUBLIC_PATHS, clock.remaining)
    if before.keys() != after.keys() or any(before[path][1] != after[path][1] for path in before):
        raise ValueError("the patch added, removed, or changed the mode of a public input")
    changed = {path: (root / path).read_bytes() for path in before if before[path] != after[path]}
    if changed:
        return workspace.make_diff(original, changed, clock.remaining)
    # A model can return a diff directly even if it did not edit its checkout.
    match = re.search(r"(?m)^(?:diff --git |--- a/)", final)
    return final[match.start() :].split("```", 1)[0].rstrip() + "\n" if match else ""


def native_trial(
    arm: Path,
    binary: Path,
    original: Path,
    fixture: dict[str, str],
    evidence: dict[str, Any],
    prompt: str,
    name: str,
    port: int,
    timeout: int,
) -> dict[str, Any]:
    arm.mkdir()
    root = Path(shutil.copytree(fixture["root"], arm / "workspace"))
    tmp = arm / "tmp"
    tmp.mkdir()
    runner = OpenCode(
        root,
        arm / "state",
        arm.name,
        "independent",
        OpenCodeConfig(
            binary=str(isolated_opencode(binary, arm)),
            base_url=f"http://127.0.0.1:{port}/v1",
            model=f"ollama/{name}",
            context_limit=CONTEXT_LIMIT,
            output_limit=2048,
            timeout=timeout,
            temperature=0.0,
            turn_tokens=TOKEN_LIMIT,
            retries=0,
        ),
        BUDGET,
        auto=True,
        trace_context=True,
    )
    (arm / "prompt.txt").write_text(prompt, encoding="utf-8")
    started = time.monotonic()
    previous_tmp = os.environ.get("TMPDIR")
    os.environ["TMPDIR"] = str(tmp)
    try:
        model._require_ssh_listener(port)
        result = runner.turn(prompt, verbose=False)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        result = {"stop_reason": "infrastructure_error", "detail": str(exc)}
    finally:
        if previous_tmp is None:
            os.environ.pop("TMPDIR", None)
        else:
            os.environ["TMPDIR"] = previous_tmp
    elapsed = time.monotonic() - started
    save(arm / "opencode.json", result)
    clock = workflow.Clock(workflow.Limits())
    patch = ""
    try:
        patch = get_patch(original, root, evidence, result.get("final_text") or "", clock)
        verification = (
            workflow._verify(evidence.copy(), original, patch, clock)
            if patch
            else {"status": "no_patch"}
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        verification = {"status": "rejected", "reason": str(exc)}
    if patch:
        (arm / "proposed.diff").write_text(
            verification.pop("canonical_diff", patch), encoding="utf-8"
        )
    save(arm / "verification.json", verification)
    return {
        "status": verification["status"],
        "stop": result["stop_reason"],
        "verified_model_patch": verification["status"] == "verified",
        "seconds": round(elapsed, 2),
        "native_step_tokens": (result.get("totals") or {}).get("total_tokens"),
        "provider_requests": (result.get("model_telemetry") or {}).get("requests"),
    }


def full_trial(
    arm: Path, fixture: dict[str, str], name: str, port: int, timeout: int
) -> dict[str, Any]:
    os.environ["GATEKEEPER_LLM_BASE_URL"] = f"http://127.0.0.1:{port}"
    os.environ["GATEKEEPER_LLM_MODEL"] = name
    os.environ["GATEKEEPER_LLM_PROVIDER"] = "ollama_http"
    report = diagnose(
        fixture,
        arm,
        workflow.Limits(total_seconds=timeout, model_tokens=TOKEN_LIMIT),
        full=True,
    )
    proposal = report.get("proposal") or {}
    attempts = report["model_attempts"]
    return {
        "status": report["status"],
        "stop": attempts[-1]["status"] if attempts else report["status"],
        "verified_model_patch": report["status"] == "verified"
        and proposal.get("origin", "").startswith("model attempt"),
        "proposal_origin": proposal.get("origin"),
        "seconds": round(report["metrics"]["wall_seconds"], 2),
        "provider_tokens": report["metrics"]["reported_model_tokens"],
        "probes": [
            {"path": probe["path"], "outcome": probe["outcome"]} for probe in report["probes"]
        ],
    }


def run_slot(
    out: Path,
    binary: Path,
    name: str,
    port: int,
    timeout: int,
    fixture: dict[str, str],
    evidence: dict[str, Any],
    prompt: str,
    context: str,
) -> list[dict[str, Any]]:
    os.chdir(out)  # Each slot runs in its own process with out/gatekeeper.toml.
    os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.defpath
    directory = out / f"{name.replace(':', '-')}-{port}"
    directory.mkdir()
    original = out / "public-evidence/snapshot"
    rows = []
    for arm in ("full-gatekeeper", "opencode", "graph-context"):
        trial = directory / arm
        if arm == "full-gatekeeper":
            result = full_trial(trial, fixture, name, port, timeout)
        else:
            payload = prompt + context if arm == "graph-context" else prompt
            result = native_trial(
                trial, binary, original, fixture, evidence, payload, name, port, timeout
            )
        row = {
            "model": name,
            "port": port,
            "arm": arm,
            "timeout_seconds": timeout,
            "run": str(trial.relative_to(out)),
            **result,
        }
        save(trial / "result.json", row)
        rows.append(row)
        print(f"{name} {arm} {row['status']} ({row['stop']})", flush=True)
    return rows


def write_summary(out: Path, rows: list[dict[str, Any]], timeout: int, fixture_name: str) -> None:
    save(out / "results.json", rows)
    lines = [
        f"# {FIXTURES[fixture_name]} repair comparison with a {timeout}-second limit",
        "",
        "Every arm starts with the same broken public fixture and known-good Git tag.",
        "The graph-context OpenCode arm also receives retrieved dependencies and declared facts.",
        "Full Gatekeeper runs probes and asks the model for code before trying a baseline repair.",
        "The verifier requires the original pytest check and all public regressions to pass.",
        "",
        "| Model | SSH port | Approach | Result | Model patch verified | Seconds |",
        "| --- | ---: | --- | --- | --- | ---: |",
    ]
    for row in sorted(rows, key=lambda item: (item["model"], ARMS.index(item["arm"]))):
        target = "report.json" if row["arm"] == "full-gatekeeper" else "opencode.json"
        link = f"[{row['arm']}]({row['run']}/{target})"
        if (out / row["run"] / "proposed.diff").is_file():
            link += f" · [Diff]({row['run']}/proposed.diff)"
        verified = "Yes" if row["verified_model_patch"] else "No"
        lines.append(
            f"| {row['model']} | {row['port']} | {link} | {row['status']} ({row['stop']}) "
            f"| {verified} | {row['seconds']:.2f} |"
        )
    lines += [
        "",
        "OpenCode times cover the agent turn. Full Gatekeeper times include "
        "reproduction, probes and verification.",
        "The comparison measures one controlled fixture.",
        "",
    ]
    (out / "comparison.md").write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="new comparison directory")
    parser.add_argument("--fixture", choices=FIXTURES, default="parcel-dispatch")
    parser.add_argument("--timeout", type=int, default=180, help="seconds per arm (default 180)")
    parser.add_argument("--model", choices=MODELS, action="append", help="defaults to both models")
    parser.add_argument("--bonsai-port", choices=PORTS, type=int, default=11435)
    parser.add_argument("--qwen-port", choices=PORTS, type=int, default=11436)
    parser.add_argument("--opencode", default="opencode", help="OpenCode 2.2.5 executable")
    args = parser.parse_args(argv)
    binary = shutil.which(args.opencode)
    if args.timeout < 1 or not binary or not MAC_SANDBOX.is_file():
        parser.error("provide a positive timeout and install OpenCode 2.2.5 on macOS")
    out = args.out.resolve()
    archive = Path(__file__).resolve().parents[2] / "out/parcel-dispatch-ssh"
    if any(out.is_relative_to(protected) for protected in (SEED, CAFE_SEED, archive)):
        parser.error("choose an output directory outside the fixture and archived comparison")
    model_ports = dict(zip(MODELS, (args.bonsai_port, args.qwen_port), strict=True))
    models = list(dict.fromkeys(args.model or MODELS))
    slots = [(name, model_ports[name]) for name in models]
    rows: list[dict[str, Any]] = []
    failures = []
    try:
        out.mkdir(parents=True)
        fixture, evidence, prompt, context = prepare(out, args.fixture)
        (out / "gatekeeper.toml").write_text(
            f'[llm]\nnum_ctx = {CONTEXT_LIMIT}\nnum_predict = 512\nkeep_alive = "-1s"\n',
            encoding="utf-8",
        )
        # Different models on a single forward run serially.
        with ProcessPoolExecutor(
            max_workers=len({port for _, port in slots}),
            mp_context=get_context("spawn"),
        ) as pool:
            futures = [
                pool.submit(
                    run_slot,
                    out,
                    Path(binary).resolve(),
                    name,
                    port,
                    args.timeout,
                    fixture,
                    evidence,
                    prompt,
                    context,
                )
                for name, port in slots
            ]
            for future in futures:
                try:
                    rows.extend(future.result())
                except (ValueError, OSError, subprocess.SubprocessError) as exc:
                    failures.append(str(exc))
        write_summary(out, rows, args.timeout, args.fixture)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    for failure in failures:
        print(failure, file=sys.stderr)
    print(out / "comparison.md")
    return 2 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
