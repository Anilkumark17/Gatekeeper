"""Run the three repair workflows with RealisticEditBench's repository checks."""

from __future__ import annotations

import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from benchmarks.run_synthetic_pipeline import (
    BUDGET,
    OUTPUT,
    TEMPERATURE,
    launcher,
    opencode_turn,
    write_json,
)

# isort: split
from gatekeeper_graph.failure import model, workflow, workspace
from gatekeeper_graph.failure.runner import all_passed
from gatekeeper_graph.memory.graph import Memory
from gatekeeper_graph.memory.opencode import OpenCode, OpenCodeConfig


def setup_opencode(folder: Path, key: str, identity: dict, binary: Path, ripgrep: Path, limits):
    sandbox = folder / "agent"
    candidate = sandbox / "workspace"
    candidate.mkdir(parents=True)
    (sandbox / "tmp").mkdir()
    tools = folder / "bin"
    tools.mkdir()
    shutil.copy2(ripgrep, tools / "rg")
    config = OpenCodeConfig(
        binary=str(launcher(binary, sandbox)),
        base_url=identity["endpoint"] + "/v1",
        model=f"ollama/{identity['name']}",
        context_limit=identity["model_context"],
        output_limit=OUTPUT,
        timeout=limits.total_seconds,
        temperature=TEMPERATURE,
        retries=0,
        thinking=identity["native_think"] is not False,
        enforce_ollama_request=True,
    )
    adapter = OpenCode(candidate, sandbox / "state", key, "independent", config, BUDGET, auto=True)
    write_json(folder / "opencode-config.json", adapter.metadata())
    return adapter


def source_changes(candidate, initial, scope, package, remaining) -> dict[str, bytes]:
    if candidate.resolve() != candidate:
        raise ValueError("The agent workspace moved")
    after = workspace.snapshot(candidate, scope, remaining)
    if initial.keys() != after.keys():
        raise ValueError("The proposal must edit existing production files")
    changed = [name for name in initial if initial[name] != after[name]]
    if any(
        not name.startswith(package + "/")
        or not workspace.source_path(name, initial, set())
        or initial[name][1] != after[name][1]
        for name in changed
    ):
        raise ValueError("The proposal modified protected files or file permissions")
    return {name: (candidate / name).read_bytes() for name in changed}


def plain_opencode(root, stage, prompt, selectors, adapter, clock, *, scope, check, before):
    request = (
        f"{prompt}\n\nApply the smallest production edit that fixes this observed failure. "
        f"Preserve existing tests.\n\n{before['output'][-2500:]}"
    )
    turn = opencode_turn(root, stage, request, adapter, "opencode.json", clock)
    stop = turn["stop_reason"]
    result = {"public_passed": False, "stop": stop, "termination_reason": "no_patch"}
    with TemporaryDirectory(prefix="verify-opencode-", dir=stage) as temporary:
        copy = Path(temporary) / "checkout"
        initial = workspace.snapshot(root, scope, clock.remaining, copy)
        edits = source_changes(adapter.root, initial, scope, scope[0], clock.remaining)
        if not edits:
            if stop in {"timeout", "error", "unknown"}:
                result["termination_reason"] = stop
            return result
        diff = workspace.make_diff(root, edits, clock.remaining)
        (stage / "proposed.diff").write_text(diff, encoding="utf-8")
        workspace.apply_diff(copy, diff, clock.remaining)
        public = check(copy, clock.remaining, clock.limits.test_seconds, selectors_=selectors)
        write_json(stage / "public-after.json", public)
        if all_passed(public) and set(public["collected"]) == set(selectors):
            workspace.apply_diff(root, diff, clock.remaining)
            return {**result, "public_passed": True, "termination_reason": "verified"}
        reason = (
            "public_check_timeout" if public["status"] == "timeout" else "public_rejected_patch"
        )
        return {**result, "termination_reason": reason}


def wrapped_proposal(root, stage, adapter, clock, scope, source, report, _seconds, _tokens):
    attempt = len(report["model_attempts"]) + 1
    paths = dict.fromkeys(path for item in report["ranking"] for path in item["paths"])
    ranked = "\n".join(list(paths)[:12])
    failure = report["failure"]["reproduction"]["output"][-2500:]
    probes = "\n".join(f"{probe['path']} {probe['outcome']}" for probe in report["probes"])
    request = (
        f"{report['task_prompt']}\n\nApply the repair to production source. "
        f"Preserve tests.\n\nObserved failure\n{failure}\n\nGraph-ranked files\n{ranked}"
    )
    if probes:
        request += f"\n\nProbe outcomes\n{probes}"
    if attempt > 1:
        request += "\n\n" + model._retry_feedback(report)
    turn = opencode_turn(
        root, stage, request, adapter, f"opencode-attempt-{attempt:02d}.json", clock
    )
    stop = turn["stop_reason"]
    result = {
        "status": stop if stop in {"timeout", "error", "unknown"} else "no_patch",
        "tokens": (turn.get("totals") or {}).get("total_tokens"),
        "opencode_stop": stop,
    }
    initial = workspace.file_state(report["snapshot"]["files"])
    try:
        changes = source_changes(adapter.root, initial, scope, scope[0], clock.remaining)
        if changes:
            result.update(
                status="proposed",
                edits=[
                    {
                        "file": name,
                        "old": (source / name).read_bytes().decode(),
                        "new": content.decode(),
                    }
                    for name, content in changes.items()
                ],
            )
    except workflow.Exhausted:
        raise
    except (OSError, ValueError) as exc:
        result.update(status="invalid_model_edit", detail=str(exc))
    return result


def gatekeeper_stage(
    root, stage, prompt, selectors, memory: Memory, clock, *, proposer, scope, check
):
    with memory.graph(BUDGET):
        pass
    with patch.object(workflow, "check", check):
        report = workflow.diagnose(
            root,
            stage / "diagnosis",
            memory.path,
            memory.run,
            test=selectors[-1],
            command=None,
            expect=None,
            trace=None,
            regressions=selectors,
            public_paths=scope,
            recent=[],
            revision=None,
            controls=[],
            budget=BUDGET,
            limits=clock.limits,
            deadline=clock.deadline,
            use_model=True,
            proposer=proposer,
            model_after_probes=True,
            prompt=prompt,
        )
    if report["status"] == "verified":
        workflow.apply(stage / "diagnosis", report, deadline=clock.deadline)
    attempts = report["model_attempts"]
    stop = attempts[-1]["status"] if attempts else None
    reason = report["status"]
    if reason == "unresolved" and attempts:
        reason = (
            "public_rejected_patch"
            if attempts[-1].get("verification_status") == "rejected"
            else stop
        )
    if reason != "verified" and any(
        item["status"] == "timeout" for item in report["infrastructure"]
    ):
        reason = "public_check_timeout"
    return {
        "public_passed": report["status"] == "verified",
        "termination_reason": reason,
        "probes": len(report["probes"]),
        "stop": stop,
    }
