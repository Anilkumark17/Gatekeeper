"""Run and checkpoint matched A/B/C/D OpenCode journeys."""

import argparse
import csv
import fcntl
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import replace
from multiprocessing import get_context
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from run_opencode_baseline import (
    REPO_ROOT,
    add_options,
    observed_session,
    options,
    run_benchmark_for_mode,
    source_hashes,
)

from benchmarks.resource_sampling import summarize

MODES = {"A": "independent", "B": "continued", "C": "graph-only", "D": "hybrid"}
PAIRS = ("A/B", "A/C", "A/D", "B/C", "B/D", "C/D")
SECOND_BASE_URL = "http://127.0.0.1:11436/v1"


def verify_ssh_listener(url):
    endpoint = urlsplit(url)
    if endpoint.hostname != "127.0.0.1" or endpoint.port is None:
        raise ValueError("An SSH benchmark requires an explicit 127.0.0.1 port")
    port = endpoint.port
    proc = subprocess.run(
        ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fcn"],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    command = ""
    listeners = []
    for line in proc.stdout.splitlines():
        if line.startswith("c"):
            command = line[1:]
        if line in {f"n127.0.0.1:{port}", f"n*:{port}"}:
            listeners.append(command)
    if proc.returncode or listeners != ["ssh"]:
        raise RuntimeError(f"Port {port} is not served by a dedicated SSH listener")


def write_json(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2) + "\n")
    temp.replace(path)


def total_if_complete(rows, key):
    values = [r[key] for r in rows]
    return sum(values) if values and all(v is not None for v in values) else None


def rows_from(output, arms):
    rows, journeys = [], []
    folders = {p.name: p for p in output.iterdir() if p.is_dir()}
    workers = output / "parallel-workers.json"
    if workers.is_file():
        root = output.resolve()
        for worker in json.loads(workers.read_text())["workers"]:
            shard = Path(worker["output"]).resolve()
            if shard.parent not in {root, root.parent}:
                raise ValueError(
                    "Parallel worker output must be a child or sibling directory"
                )
            for p in shard.glob(f"*-{worker['arm']}"):
                if p.is_dir():
                    folders.setdefault(p.name, p)
    for folder in sorted(folders.values()):
        if (
            not (folder / "manifest.json").is_file()
            or not (folder / "stages.jsonl").is_file()
        ):
            continue
        metadata = json.loads((folder / "manifest.json").read_text())
        arm = metadata["arm"]
        stages = [
            json.loads(line)
            for line in (folder / "stages.jsonl").read_text().splitlines()
        ]
        local = []
        reference_scope = metadata.get("reference_source_paths")
        sessions = []
        for step in stages:
            turn, result, use = step["opencode"], step["correctness"], step["model"]
            sid = observed_session(turn)
            verified = bool(sid) and (
                sid == sessions[0]
                if sessions and arm in {"B", "D"}
                else sid not in sessions
            )
            if sid:
                sessions.append(sid)
            graph = turn["graph"]
            update, retrieve = graph.get("update", {}), graph.get("retrieval", {})
            calls = list(use["usage_by_request_kind"].values())
            trace_ready = use["effective_context_requests_captured"] > 0
            retrieval = use["graph_fact_retrieval"] or {}
            context = use["effective_context_first_request"] or {}
            case_counts = {}
            for scope in ("current", "hidden", "public"):
                suites = [
                    suite
                    for suite in step["evaluation"]["suites"]
                    if (scope == "current" and suite["stage"] == step["stage_id"])
                    or (scope == "hidden" and suite["stage"] != "baseline")
                    or (scope == "public" and suite["stage"] == "baseline")
                ]
                cases = [case for suite in suites for case in suite["cases"]]
                case_counts[f"{scope}_cases_passed"] = (
                    sum(case["status"] == "PASS" for case in cases) if cases else None
                )
                case_counts[f"{scope}_cases_total"] = len(cases) if cases else None
            errors = [e for e in turn["errors"] if isinstance(e, dict)]
            row = {
                "repo": metadata["repo"],
                "arm": arm,
                "stage": step["stage_id"],
                "scored_stage": verified
                and turn["stop_reason"] not in {"error", "unknown", "timeout"},
                "session_verified": verified,
                "stop": turn["stop_reason"],
                "assistant_output": turn["final_text"],
                "error_type": errors[-1].get("type") if errors else None,
                "error_status": errors[-1].get("status") if errors else None,
                **case_counts,
                "current_suite_pass": result["current_suite_pass"],
                "cumulative_suites_pass": result["cumulative_suites_pass"],
                "baseline_suite_pass": result["baseline_suite_pass"],
                "current_stage_success": result["current_stage_success"],
                "cumulative_success": result["cumulative_success"],
                "retention": result["retention"],
                "pass_to_fail_regressions": result["pass_to_fail_regressions"],
                "steps": turn["iterations_count"],
                "model_requests": use["requests"],
                "compaction_requests": use["compactions_observed"],
                "effective_request_trace_captured": trace_ready,
                "effective_context_recall": context.get("recall"),
                "effective_context_precision": context.get("precision"),
                "graph_retrieval_recall": retrieval.get("recall"),
                "graph_retrieval_precision": retrieval.get("precision"),
                "coding_input_tokens": turn["totals"]["input_tokens"],
                "coding_output_tokens": turn["totals"]["output_tokens"],
                "coding_reasoning_tokens": turn["totals"]["reasoning_tokens"],
                "coding_cache_read_tokens": turn["totals"]["cache_read_tokens"],
                "coding_cache_write_tokens": turn["totals"]["cache_write_tokens"],
                "all_request_input_tokens": total_if_complete(calls, "prompt_tokens"),
                "all_request_output_tokens": total_if_complete(
                    calls, "completion_tokens"
                ),
                "all_request_total_tokens": total_if_complete(calls, "total_tokens"),
                "graph_context_tokens_estimated": use["graph_context_tokens_estimated"],
                "graph_tokens_in_requests_estimated": use[
                    "graph_tokens_in_requests_estimated"
                ],
                "model_seconds": turn["wall_time_seconds"],
                "end_to_end_seconds": step["experiment_wall_seconds"],
                "test_seconds": step["evaluation"]["summary"]["duration_seconds"],
                "test_timeouts": sum(
                    s["timed_out"] for s in step["evaluation"]["suites"]
                ),
                "local_cpu_seconds": sum(
                    step["resources"][k]
                    for k in ("process_cpu_seconds", "child_cpu_seconds")
                ),
                "graph_seconds": retrieve.get("seconds", 0) + update.get("seconds", 0)
                if retrieve or update
                else None,
                "graph_expansion_seconds": retrieve.get("expansion_seconds", 0)
                + update.get("expansion_seconds", 0)
                if retrieve or update
                else None,
                "graph_retrieval_seconds": retrieve.get("retrieval_seconds"),
                "graph_render_seconds": retrieve.get("rendering_seconds"),
                "graph_update_seconds": update.get("seconds"),
                "graph_extraction_seconds": update.get("extraction_seconds"),
                "graph_extraction_model_calls": len(graph["extra_model_calls"]),
                "graph_extraction_model_tokens": 0
                if not graph["extra_model_calls"]
                else None,
                "graph_local_cpu_seconds": sum(
                    graph.get(phase, {}).get("process_cpu_seconds", 0)
                    for phase in ("retrieval_resources", "update_resources")
                )
                if retrieve or update
                else None,
                "graph_process_rss_high_water_bytes": max(
                    graph.get(phase, {}).get("process_peak_rss_bytes", 0)
                    for phase in ("retrieval_resources", "update_resources")
                )
                if retrieve or update
                else None,
                "graph_nodes": sum(update.get("nodes", {}).values())
                if update
                else None,
                "graph_components": update.get("nodes", {}).get("Component")
                if update
                else None,
                "graph_edges": update.get("edges"),
                "graph_disk_bytes": step["graph_store_bytes"],
                "graph_parsed_files": len(
                    set(update.get("parsed_paths", []))
                    | set(retrieve.get("parsed_paths", []))
                )
                if retrieve or update
                else None,
                "graph_materialized_production_files": step[
                    "materialized_production_files"
                ],
                "graph_production_coverage": step["production_coverage"],
                "production_files": step["production_files"],
                "production_files_explicitly_read": len(step["source_files_read"]),
                "production_files_changed": len(step["source_files_changed"]),
                "production_files_changed_outside_reference_scope": (
                    len(set(step["source_files_changed"]) - set(reference_scope))
                    if reference_scope is not None
                    else None
                ),
                "local_tree_ram_peak": (
                    step["sampled_resources"]["tree_rss_bytes"] or {}
                ).get("peak"),
                "local_tree_ram_mean": (
                    step["sampled_resources"]["tree_rss_bytes"] or {}
                ).get("mean"),
                "local_vram_peak": (
                    step["sampled_resources"]["local_device_vram_bytes"] or {}
                ).get("peak"),
                "local_vram_mean": (
                    step["sampled_resources"]["local_device_vram_bytes"] or {}
                ).get("mean"),
            }
            local.append(row)
        rows.extend(local)
        completed = len(local) == len(metadata["planned_stages"]) and all(
            r["session_verified"] and r["stop"] not in {"error", "unknown"}
            for r in local
        )
        initial = metadata["initial_graph"] or {}
        changed = {path for step in stages for path in step["source_files_changed"]}
        coverage = [
            r["graph_production_coverage"]
            for r in local
            if r["graph_production_coverage"] is not None
        ]
        rolls = {
            "repo": metadata["repo"],
            "arm": arm,
            "match_inputs": metadata["match_inputs"],
            "attempted": len(local),
            "scored": sum(r["scored_stage"] for r in local),
            "planned": len(metadata["planned_stages"]),
            "complete": completed,
            "full_journey_success": local[-1]["cumulative_success"]
            if completed
            else None,
            "every_stage_passed": all(r["cumulative_success"] for r in local)
            if completed and all(r["cumulative_success"] is not None for r in local)
            else None,
            "every_observed_current_suite_passed": all(
                r["current_suite_pass"] for r in local
            )
            if completed and all(r["current_suite_pass"] is not None for r in local)
            else None,
            "initial_graph": metadata["initial_graph"],
            "production_files_in_seed": metadata["production_files_in_seed"],
            "reference_production_paths": len(reference_scope)
            if reference_scope is not None
            else None,
            "unique_production_files_changed": len(changed),
            "outside_reference_scope": sorted(changed - set(reference_scope))
            if reference_scope is not None
            else None,
            "peak_graph_production_coverage": max(coverage, default=None),
            "resources": summarize(
                initial.get("samples", [])
                + [s for step in stages for s in step["resource_samples"]]
            ),
        }
        for key in (
            "end_to_end_seconds",
            "coding_input_tokens",
            "coding_output_tokens",
            "coding_cache_read_tokens",
            "all_request_total_tokens",
            "steps",
            "model_requests",
            "local_cpu_seconds",
            "test_seconds",
            "compaction_requests",
        ):
            rolls[key] = total_if_complete(local, key)
        if rolls["end_to_end_seconds"] is not None:
            rolls["end_to_end_seconds"] += initial.get("seconds", 0)
        if rolls["local_cpu_seconds"] is not None:
            rolls["local_cpu_seconds"] += sum(
                initial.get("resources", {}).get(key, 0)
                for key in ("process_cpu_seconds", "child_cpu_seconds")
            )
        journeys.append(rolls)
    return rows, journeys


def markdown_table(headers, rows):
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for row in rows:
        lines.append(
            "| "
            + " | ".join(
                "Unavailable" if value is None else str(value) for value in row
            )
            + " |"
        )
    return "\n".join(lines)


def report(output, arms, inventories):
    rows, journeys = rows_from(output, arms)
    mode_totals = {}
    for arm in arms:
        runs = [journey for journey in journeys if journey["arm"] == arm]
        cases = {
            f"{scope}_cases_{metric}": sum(
                row[f"{scope}_cases_{metric}"] or 0 for row in rows if row["arm"] == arm
            )
            for scope in ("current", "hidden", "public")
            for metric in ("passed", "total")
        }
        mode_totals[arm] = {
            "scored": sum(j["scored"] for j in runs),
            "attempted": sum(j["attempted"] for j in runs),
            "planned": sum(inventories.values()),
            **cases,
            **{
                key: total_if_complete(runs, key)
                for key in (
                    "end_to_end_seconds",
                    "coding_input_tokens",
                    "coding_output_tokens",
                    "coding_cache_read_tokens",
                    "all_request_total_tokens",
                    "model_requests",
                    "compaction_requests",
                    "local_cpu_seconds",
                    "test_seconds",
                    "steps",
                )
            },
        }
    identities = output / "endpoint-identities.json"
    endpoints = json.loads(identities.read_text()) if identities.is_file() else {}
    comparisons = []
    for repo in inventories:
        modes = {j["arm"]: j for j in journeys if j["repo"] == repo}
        for pair in PAIRS:
            left, right = pair.split("/")
            a, b = modes.get(left), modes.get(right)
            matched = bool(a and b and a["match_inputs"] == b["match_inputs"])
            across_nodes = False
            if a and b and not matched and endpoints:
                comparable = []
                observed = []
                for journey in (a, b):
                    identity = dict(journey["match_inputs"])
                    model = dict(identity["model"])
                    observed.append(endpoints.get(model.pop("base_url")))
                    identity["model"] = model
                    identity["runner_revision"] = {
                        path: digest
                        for path, digest in identity["runner_revision"].items()
                        if path != "benchmarks/run_opencode_baseline.py"
                    }
                    comparable.append(identity)
                across_nodes = bool(
                    observed[0]
                    and observed[0] == observed[1]
                    and comparable[0] == comparable[1]
                )
            available = (matched or across_nodes) and a["complete"] and b["complete"]
            deltas = {}
            if available:
                for key in (
                    "steps",
                    "end_to_end_seconds",
                    "coding_input_tokens",
                    "coding_output_tokens",
                    "all_request_total_tokens",
                ):
                    if across_nodes and key == "end_to_end_seconds":
                        continue
                    x, y = a[key], b[key]
                    if x is not None and y is not None:
                        deltas[key] = {
                            "absolute": round(y - x, 4),
                            "relative_percent": round((y - x) / x * 100, 3)
                            if x
                            else None,
                        }
            comparisons.append(
                {
                    "repo": repo,
                    "pair": pair,
                    "status": (
                        "model-matched across Ollama endpoints"
                        if across_nodes
                        else "configuration-matched"
                    )
                    if available
                    else "incomplete"
                    if matched or across_nodes
                    else "not matched",
                    "deltas": deltas,
                }
            )
    scorer = sum(row["scored_stage"] for row in rows)
    target = sum(inventories.values()) * len(arms)
    payload = {
        "attempted": len(rows),
        "scored": scorer,
        "planned": target,
        "steps": rows,
        "journeys": journeys,
        "mode_totals": mode_totals,
        "comparisons": comparisons,
    }
    write_json(output / "summary.json", payload)
    if rows:
        csv_path = output / "steps.csv"
        temp = csv_path.with_suffix(".tmp")
        with temp.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        temp.replace(csv_path)

    def trajectory(j):
        return [r for r in rows if r["repo"] == j["repo"] and r["arm"] == j["arm"]]

    intro = (
        f"# OpenCode context comparison\n\n"
        f"Attempted **{len(rows)}/{target}** turns. **{scorer}** had a verified session and a "
        "completed model turn or token-cap stop. Each journey is one dependent trajectory.\n\n"
        "A uses independent sessions, B reuses a native session, C uses graph memory with "
        "independent sessions, and D uses both. Diagnosis was disabled. Hosted model hardware, "
        "provider RAM, and provider VRAM are unavailable.\n\n"
        "Strict requirement outcomes and semantic recall require evaluator-only mappings. "
        "The existing evaluator suites remain visible even when strict outcomes are unavailable. "
        "Context traces contain outgoing textual message parts when observed. "
        "File overlap is excluded from semantic recall.\n\n"
    )
    for row in rows:
        if row["stop"] == "error" and row["error_type"]:
            intro += (
                f"**Interrupted at {row['repo']} / {row['arm']} / {row['stage']}.** "
                f"The model reported `{row['error_type']}` "
                f"with HTTP status {row['error_status'] or 'unavailable'}.\n\n"
            )
    intro += "## Journeys\n\n"
    intro += markdown_table(
        [
            "Repository",
            "Mode",
            "Scored / planned",
            "Full success",
            "Every stage passed",
            "Current-suite trajectory",
            "Wall time",
            "Steps",
        ],
        [
            [
                j["repo"],
                j["arm"],
                f"{j['scored']}/{j['planned']}",
                j["full_journey_success"],
                j["every_stage_passed"],
                " ".join(
                    "P"
                    if r["current_suite_pass"] is True
                    else "F"
                    if r["current_suite_pass"] is False
                    else "–"
                    for r in trajectory(j)
                ),
                round(j["end_to_end_seconds"], 3)
                if j["end_to_end_seconds"] is not None
                else None,
                j["steps"],
            ]
            for j in journeys
        ],
    )
    intro += "\n\n## Stage results\n\n"
    intro += markdown_table(
        [
            "Repository",
            "Mode",
            "Stage",
            "Current tests passed / total",
            "Prior retention",
            "Context recall",
            "Input",
            "Output",
            "Steps",
            "Seconds",
            "Stop",
        ],
        [
            [
                r["repo"],
                r["arm"],
                r["stage"],
                f"{r['current_cases_passed']}/{r['current_cases_total']}"
                if r["current_cases_total"] is not None
                else None,
                r["retention"],
                r["effective_context_recall"],
                r["coding_input_tokens"],
                r["coding_output_tokens"],
                r["steps"],
                round(r["end_to_end_seconds"], 3),
                r["stop"],
            ]
            for r in rows
        ],
    )
    intro += (
        "\n\n## Comparisons\n\nDifferences are right arm minus left arm. Percentages use the "
        "left arm as denominator. Deltas require complete matching trajectories.\n\n"
    )
    intro += "\n\n## Locality\n\n"
    intro += markdown_table(
        [
            "Repository",
            "Mode",
            "Seed files",
            "Reference paths",
            "Changed",
            "Outside reference",
            "Peak graph coverage",
        ],
        [
            [
                j["repo"],
                j["arm"],
                j["production_files_in_seed"],
                j["reference_production_paths"],
                j["unique_production_files_changed"],
                len(j["outside_reference_scope"])
                if j["outside_reference_scope"] is not None
                else None,
                f"{j['peak_graph_production_coverage']:.1%}"
                if j["peak_graph_production_coverage"] is not None
                else None,
            ]
            for j in journeys
        ],
    )
    intro += "\n\n## Mode totals for observed turns\n\n"
    intro += markdown_table(
        [
            "Mode",
            "Scored / planned",
            "Current tests",
            "Public regression tests",
            "Coding input",
            "Coding output",
            "All-call tokens",
            "Requests",
            "Compactions",
            "Steps",
        ],
        [
            [
                arm,
                f"{totals['scored']}/{totals['planned']}",
                f"{totals['current_cases_passed']}/{totals['current_cases_total']}"
                if totals["current_cases_total"]
                else None,
                f"{totals['public_cases_passed']}/{totals['public_cases_total']}"
                if totals["public_cases_total"]
                else None,
                totals["coding_input_tokens"],
                totals["coding_output_tokens"],
                totals["all_request_total_tokens"],
                totals["model_requests"],
                totals["compaction_requests"],
                totals["steps"],
            ]
            for arm, totals in mode_totals.items()
        ],
    )

    def change(pair, key):
        delta = pair["deltas"].get(key)
        return (
            f"{delta['absolute']:+g} ({delta['relative_percent']:+g}%)"
            if delta and delta["relative_percent"] is not None
            else (delta["absolute"] if delta else None)
        )

    intro += markdown_table(
        [
            "Repository",
            "Pair",
            "Status",
            "Steps Δ",
            "Seconds Δ",
            "Coding input Δ",
            "Coding output Δ",
        ],
        [
            [
                p["repo"],
                p["pair"],
                p["status"],
                change(p, "steps"),
                change(p, "end_to_end_seconds"),
                change(p, "coding_input_tokens"),
                change(p, "coding_output_tokens"),
            ]
            for p in comparisons
        ],
    )
    intro += (
        "\n\nProcess-tree RAM uses sampled RSS and can count shared pages more than once. "
        "Local device VRAM covers visible NVIDIA devices. Coding token columns come from "
        "OpenCode step events. All-call usage is available only with complete provider reports. "
        "Each trajectory used one seed. Domain and length vary together in this suite.\n"
    )
    observed_endpoints = list(endpoints.values())
    if len(observed_endpoints) == 2 and observed_endpoints[0] == observed_endpoints[1]:
        intro += (
            "\nThe two Ollama endpoints reported the same model digest and version. "
            "Runtime deltas require verified provider hardware.\n"
        )
    report_file = output / "report.md"
    temp = report_file.with_suffix(".tmp")
    temp.write_text(intro)
    temp.replace(report_file)
    return payload


def endpoint_identities(configs, require_ssh):
    identities = {}
    for config in configs:
        tag = config.model.split("/", 1)[1]
        if ":" not in tag:
            tag += ":latest"
        base_url = config.base_url.rstrip("/").removesuffix("/v1")
        try:
            with httpx.Client(base_url=base_url, timeout=5, trust_env=False) as http:
                version = http.get("/api/version").raise_for_status().json()["version"]
                models = http.get("/api/tags").raise_for_status().json()["models"]
            digest = next(
                (
                    model.get("digest")
                    for model in models
                    if tag in (model.get("name"), model.get("model"))
                ),
                None,
            )
            if not digest or not version:
                raise ValueError(f"Missing model identity for {tag}")
        except (
            httpx.HTTPError,
            AttributeError,
            KeyError,
            TypeError,
            ValueError,
        ) as exc:
            print(
                f"Could not verify {tag} at {config.base_url} ({exc})", file=sys.stderr
            )
            continue
        identities[config.base_url] = {
            "model": config.model,
            "digest": digest,
            "ollama_version": version,
            "ssh_listener_verified": require_ssh,
        }
    return identities


def run_parallel(args, items, config, budget, settings):
    configs = (config, replace(config, base_url=args.parallel))
    if args.require_ssh_tunnel:
        for worker_config in configs:
            verify_ssh_listener(worker_config.base_url)

    output = args.output.resolve()
    if not args.resume:
        output.mkdir(parents=True, exist_ok=False)

    with (output / ".parallel.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return run_parallel_workers(args, items, configs, budget, settings, output)


def run_parallel_workers(args, items, configs, budget, settings, output):
    plan = dict(settings, parallel_endpoints=[item.base_url for item in configs])
    elapsed = 0
    if args.resume:
        if json.loads((output / "experiment.json").read_text()) != plan:
            raise ValueError(
                "Resumption must use the original parallel campaign settings"
            )
        progress = output / "progress.json"
        if progress.is_file():
            elapsed = json.loads(progress.read_text())["campaign_wall_seconds"]
    else:
        write_json(output / "experiment.json", plan)

    workers = []
    for index, config in enumerate(configs):
        worker = argparse.Namespace(**vars(args))
        worker.output = output / f"ollama-{index + 1}"
        worker.arms = args.arms[index :: len(configs)]
        worker.resume = args.resume and worker.output.is_dir()
        workers.append((worker, config))
    write_json(
        output / "parallel-workers.json",
        {
            "workers": [
                {"arm": arm, "output": str(worker.output), "base_url": config.base_url}
                for worker, config in workers
                for arm in worker.arms
            ]
        },
    )
    identities = endpoint_identities(configs, args.require_ssh_tunnel)
    identity_path = output / "endpoint-identities.json"
    if args.resume and identity_path.is_file():
        previous = json.loads(identity_path.read_text())
        identities = {
            url: value
            for url, value in identities.items()
            if previous.get(url) == value
        }
    write_json(identity_path, identities)

    started = time.monotonic()
    statuses = {}
    try:
        with ProcessPoolExecutor(
            max_workers=len(workers), mp_context=get_context("spawn")
        ) as pool:
            pending = {}
            for worker, config in workers:
                print(f"Starting arms {worker.arms} on {config.base_url}", flush=True)
                future = pool.submit(
                    run_campaign,
                    worker,
                    items,
                    config,
                    budget,
                    dict(settings, arms=list(worker.arms)),
                )
                pending[future] = worker.arms
            for future in as_completed(pending):
                arms = pending[future]
                if (exc := future.exception()) is not None:
                    print(f"Arms {arms} failed ({exc})", file=sys.stderr)
                    statuses[arms] = 2
                else:
                    statuses[arms] = future.result()
    finally:
        result = report(output, args.arms, settings["repositories"])
        write_json(
            output / "progress.json",
            {
                "planned": result["planned"],
                "attempted": result["attempted"],
                "scored": result["scored"],
                "campaign_wall_seconds": elapsed + time.monotonic() - started,
                "worker_exit_codes": statuses,
            },
        )
        print(f"Comparison report {output / 'report.md'}", flush=True)
    return max(statuses.values(), default=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report-existing", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--require-ssh-tunnel", action="store_true")
    parser.add_argument(
        "--parallel",
        nargs="?",
        const=SECOND_BASE_URL,
        metavar="SECOND_URL",
        help=f"Run arms on two Ollama endpoints. The second defaults to {SECOND_BASE_URL}.",
    )
    parser.add_argument("--arms", default="CDAB", help="A/B/C/D in execution order")
    parser.add_argument("--repo", action="append")
    parser.add_argument(
        "--max-stages",
        type=int,
        metavar="N",
        help="Run at most the first N stages per arm",
    )
    parser.add_argument(
        "--smoke", action="store_true", help="run the first stage in each selected arm"
    )
    parser.add_argument("--sample-interval", type=float, default=1)
    parser.add_argument("--test-timeout", type=float, default=60)
    add_options(parser)
    args = parser.parse_args()
    if args.report_existing:
        plan = json.loads((args.output / "experiment.json").read_text())
        report(args.output, plan["arms"], plan["repositories"])
        return 0
    if (
        not args.arms
        or set(args.arms) - MODES.keys()
        or len(set(args.arms)) != len(args.arms)
    ):
        parser.error("specify unique arms using A, B, C, and D")
    manifest_path = REPO_ROOT / "benchmarks/manifest.json"
    items = json.loads(manifest_path.read_text())["repositories"]
    repos = args.repo or list(items)
    if len(set(repos)) != len(repos) or set(repos) - items.keys():
        parser.error("use unique benchmark repositories from the manifest")
    if min(args.sample_interval, args.test_timeout) <= 0:
        parser.error("sampling interval and test timeout must be positive")
    if args.max_stages is not None and args.max_stages < 1:
        parser.error("--max-stages must be positive")
    config, budget = options(args)
    if args.resume and args.parallel is None:
        plan = json.loads((args.output / "experiment.json").read_text())
        if "parallel_endpoints" in plan:
            args.parallel = plan["parallel_endpoints"][1]
    if args.parallel is not None:
        if len(args.arms) < 2 or config.free_model:
            parser.error("parallel mode requires at least two arms and a local model")
        primary, secondary = map(urlsplit, (config.base_url, args.parallel))
        if (primary.hostname, primary.port) == (secondary.hostname, secondary.port):
            parser.error("parallel mode requires two distinct Ollama endpoints")
    inventories = {repo: len(items[repo]["stages"]) for repo in repos}
    stage_limit = 1 if args.smoke else args.max_stages
    if stage_limit is not None:
        inventories = {
            repo: min(total, stage_limit) for repo, total in inventories.items()
        }
    settings = {
        "arms": list(args.arms),
        "repositories": inventories,
        "model": config.model,
        "free_model": config.free_model,
        "ssh_tunnel_required": args.require_ssh_tunnel,
        "platform": platform.platform(),
        "sample_interval": args.sample_interval,
        "test_timeout": args.test_timeout,
        "smoke": args.smoke,
        "diagnosis_enabled": False,
    }
    if args.parallel is not None:
        return run_parallel(args, items, config, budget, settings)
    return run_campaign(args, items, config, budget, settings)


def run_campaign(args, items, config, budget, settings):
    before_turn = None
    if args.require_ssh_tunnel:

        def check_tunnel():
            verify_ssh_listener(config.base_url)

        check_tunnel()
        before_turn = check_tunnel
    output = args.output.resolve()
    assets = REPO_ROOT / "benchmarks/evaluator_assets"
    seeds = REPO_ROOT / "benchmarks/seed_repos"
    inventories = settings["repositories"]
    previous = {}
    if args.resume:
        plan = json.loads((output / "experiment.json").read_text())
        if any(plan.get(key) != value for key, value in settings.items()):
            raise ValueError("Resumption must use the original campaign settings")
        scratch = Path(plan["scratch"]).resolve(strict=True)
        previous = json.loads((output / "progress.json").read_text())
        if "campaign_wall_seconds" not in previous:
            raise ValueError("The campaign has not checkpointed a stop")
        with (output / "resume-events.jsonl").open("a") as log:
            log.write(
                json.dumps(
                    {
                        "prior_progress": previous,
                        "resumed_epoch": time.time(),
                        "runner_revision": hashlib.sha256(
                            (
                                REPO_ROOT / "benchmarks/run_opencode_baseline.py"
                            ).read_bytes()
                        ).hexdigest(),
                    }
                )
                + "\n"
            )
    else:
        output.mkdir(parents=True, exist_ok=False)
        scratch = Path(tempfile.mkdtemp(prefix="gatekeeper-context-comparison-"))
        write_json(output / "experiment.json", dict(settings, scratch=str(scratch)))
    started = time.monotonic()
    attempted, scored = previous.get("attempted", 0), previous.get("scored", 0)
    assigned_arms = set()
    assignments = output / "parallel-workers.json"
    if args.resume and assignments.is_file():
        assigned_arms = {
            w["arm"] for w in json.loads(assignments.read_text())["workers"]
        }
    if args.resume:
        write_json(
            output / "progress.json",
            {
                "attempted": attempted,
                "scored": scored,
                "planned": previous["planned"],
            },
        )
    try:
        for repo in inventories:
            # These inputs are part of the comparison identity. The evaluator data stays local.
            paths = [
                *sorted((assets / repo / "prompts").glob("*.md")),
                *sorted((assets / repo / "hidden_tests").glob("test_*.py")),
                assets / repo / "requirements.json",
                *sorted((seeds / repo / "tests").glob("**/*.py")),
            ]
            labels = assets / repo / "measurement_labels.json"
            if labels.is_file():
                paths.append(labels)
            signature = {
                "assets": {
                    str(p.relative_to(REPO_ROOT)): hashlib.sha256(
                        p.read_bytes()
                    ).hexdigest()
                    for p in paths
                },
                "seed_sources": source_hashes(seeds / repo),
                "sample_interval": args.sample_interval,
                "test_timeout": args.test_timeout,
                "runner_platform": platform.platform(),
            }
            signature["runner_revision"] = {
                path: hashlib.sha256((REPO_ROOT / path).read_bytes()).hexdigest()
                for path in (
                    "benchmarks/run_opencode_baseline.py",
                    "benchmarks/evaluator/run_evaluator.py",
                    "benchmarks/evaluator/measurement.py",
                    "benchmarks/resource_sampling.py",
                )
            }
            if args.resume:
                saved_manifests = list(output.glob(f"{repo}-*/manifest.json"))
                if saved_manifests:
                    original = json.loads(saved_manifests[0].read_text())[
                        "match_inputs"
                    ]
                    for key in (
                        "assets",
                        "seed_sources",
                        "sample_interval",
                        "test_timeout",
                        "runner_platform",
                    ):
                        if signature[key] != original[key]:
                            raise ValueError(f"Saved journey has a different {key}")
                    for path, revision in signature["runner_revision"].items():
                        if (
                            path != "benchmarks/run_opencode_baseline.py"
                            and revision != original["runner_revision"][path]
                        ):
                            raise ValueError(f"Saved journey has a different {path}")
                    signature["runner_revision"] = original["runner_revision"]
            for arm in args.arms:
                if arm in assigned_arms:
                    continue
                folder = output / f"{repo}-{arm}"
                trace = folder / "stages.jsonl"
                remaining = list(range(1, inventories[repo] + 1))
                resume = None
                if args.resume and folder.exists():
                    saved = json.loads((folder / "manifest.json").read_text())
                    earlier = [
                        json.loads(line) for line in trace.read_text().splitlines()
                    ]
                    if [stage["stage_num"] for stage in earlier] != remaining[
                        : len(earlier)
                    ]:
                        raise ValueError(
                            "Saved trajectory is not a prefix of the manifest"
                        )
                    remaining = remaining[len(earlier) :]
                    if not remaining:
                        continue
                    resume = (saved, earlier)
                else:
                    folder.mkdir()

                def initialize(
                    metadata,
                    *,
                    signature=signature,
                    folder=folder,
                    arm=arm,
                    trace=trace,
                    repo=repo,
                ):
                    topology = metadata["run_metadata"]
                    identity = {
                        **signature,
                        "opencode": topology["opencode_version"],
                        "adapter": topology["revision"],
                        "model": topology["model"],
                        "budget": topology["budget"],
                    }
                    write_json(
                        folder / "manifest.json",
                        dict(
                            metadata,
                            arm=arm,
                            match_inputs=identity,
                            reference_source_paths=sorted(
                                {
                                    path
                                    for number in metadata["planned_stages"]
                                    for path in items[repo]["stages"][
                                        f"stage_{number:02d}"
                                    ]["touched_source_files"]
                                }
                            ),
                        ),
                    )
                    trace.touch(exist_ok=False)

                def checkpoint(step, *, trace=trace, repo=repo, arm=arm):
                    nonlocal attempted, scored
                    with trace.open("a") as stream:
                        stream.write(json.dumps(step) + "\n")
                        stream.flush()
                        os.fsync(stream.fileno())
                    attempted += 1
                    scored += step["session_verified"] and step["opencode"][
                        "stop_reason"
                    ] not in {
                        "error",
                        "unknown",
                        "timeout",
                    }
                    write_json(
                        output / "progress.json",
                        {
                            "planned": sum(inventories.values()) * len(args.arms),
                            "attempted": attempted,
                            "scored": scored,
                            "last_repo": repo,
                            "last_arm": arm,
                            "last_stage": step["stage_id"],
                        },
                    )

                run = run_benchmark_for_mode(
                    repo,
                    MODES[arm],
                    remaining,
                    assets,
                    seeds,
                    scratch,
                    config=config,
                    budget=budget,
                    record_metrics=True,
                    sample_interval=args.sample_interval,
                    test_timeout=args.test_timeout,
                    on_start=initialize,
                    on_stage=checkpoint,
                    before_turn=before_turn,
                    resume=resume,
                )
                stages = run["stages"]
                report(output, args.arms, inventories)
                if stages and stages[-1]["opencode"]["stop_reason"] in {
                    "error",
                    "unknown",
                }:
                    return 2
                if (
                    stages
                    and not stages[-1]["session_verified"]
                    and stages[-1]["opencode"]["stop_reason"] != "timeout"
                ):
                    return 2
    finally:
        result = report(output, args.arms, inventories)
        write_json(
            output / "progress.json",
            {
                "planned": result["planned"],
                "attempted": result["attempted"],
                "scored": result["scored"],
                "campaign_wall_seconds": time.monotonic()
                - started
                + previous.get("campaign_wall_seconds", 0),
            },
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
