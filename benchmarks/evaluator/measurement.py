"""Evaluation-only labels and measurements for the context comparison."""

import re


def _facts(texts, labels):
    catalog = labels.get("catalog", {})
    required = set(labels.get("required", []))
    if not required or not required <= catalog.keys() or texts is None:
        return None
    found = {
        fact
        for fact, patterns in catalog.items()
        if any(
            re.search(pattern, text, re.IGNORECASE)
            for text in texts
            for pattern in patterns
        )
    }
    return {
        "required": sorted(required),
        "present": sorted(found),
        "recall": len(found & required) / len(required),
        "precision": len(found & required) / len(found) if found else None,
    }


def correctness(evaluation, labels, previous):
    suites = evaluation["suites"]
    stage = evaluation["stage_id"]
    current = next((s for s in suites if s["stage"] == stage), None)
    baseline = next((s for s in suites if s["stage"] == "baseline"), None)
    all_hidden = [s for s in suites if s["stage"] != "baseline"]
    observed = {
        "current_suite_pass": current["passed"] if current else None,
        "cumulative_suites_pass": all(s["passed"] for s in all_hidden)
        if all_hidden
        else None,
        "baseline_suite_pass": baseline["passed"] if baseline else None,
    }
    active = set(evaluation["requirements"]["active"])
    earlier = active.intersection(previous.get("active", []))
    mapped = labels.get("tests", {})
    statuses = {}
    for suite in all_hidden:
        for case in suite["cases"]:
            for req in mapped.get(case["id"], []):
                if req in active:
                    statuses.setdefault(req, []).append(case["status"] == "PASS")
    # All mapped cases must be present before their requirement can be scored.
    cases = {c["id"]: c["status"] for suite in all_hidden for c in suite["cases"]}
    verified = {
        req: all(results)
        for req, results in statuses.items()
        if all(case in cases for case, reqs in mapped.items() if req in reqs)
    }
    new = active - earlier
    previous_results = previous.get("requirement_results", {})
    return {
        **observed,
        "active": sorted(active),
        "requirement_results": verified,
        "current_stage_success": all(verified[req] for req in new)
        if new and new <= verified.keys()
        else None,
        "cumulative_success": (all(verified.values()) and baseline["passed"])
        if active and active <= verified.keys() and baseline
        else None,
        "retention": sum(verified[req] for req in earlier) / len(earlier)
        if earlier and earlier <= verified.keys()
        else None,
        "pass_to_fail_regressions": sum(
            previous_results[req] and not verified[req] for req in earlier
        )
        if earlier and earlier <= verified.keys() and earlier <= previous_results.keys()
        else None,
        "earlier_requirements": len(earlier),
    }


def model_measurement(turn, annotations):
    graph = turn["graph"]
    events = turn["model_telemetry"]["events"]
    requests = {e["id"]: e for e in events if e["type"] == "request"}
    usage = {
        e["id"]: e["usage"]
        for e in events
        if e["type"] == "usage" and e.get("id") in requests
    }
    groups = {}
    for kind in sorted({request["kind"] for request in requests.values()}):
        ids = [id_ for id_, req in requests.items() if req["kind"] == kind]
        reported = [usage[id_] for id_ in ids if id_ in usage]
        groups[kind] = {"requests": len(ids), "usage_reports": len(reported)}
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            groups[kind][key] = (
                sum(row[key] for row in reported)
                if len(ids) == len(reported)
                and all(isinstance(row.get(key), int) for row in reported)
                else None
            )
        cached = [
            (row.get("prompt_tokens_details") or {}).get("cached_tokens")
            for row in reported
        ]
        groups[kind]["cached_prompt_tokens"] = (
            sum(cached)
            if len(ids) == len(reported)
            and all(isinstance(value, int) for value in cached)
            else None
        )
    primary = [r for r in requests.values() if r["kind"] == "primary"]
    contexts = [
        _facts([message["text"] for message in r["messages"]], annotations)
        if r.get("messages") is not None
        else None
        for r in primary
    ]
    retrieval = graph.get("retrieval", {})
    rendered = graph.get("rendered_context")
    return {
        "requests": len(requests) if turn["model_telemetry"]["hook_observed"] else None,
        "compactions_observed": groups.get("compaction", {}).get("requests", 0)
        if turn["model_telemetry"]["hook_observed"]
        else None,
        "usage_by_request_kind": groups,
        "all_request_usage_complete": bool(requests)
        and requests.keys() <= usage.keys(),
        "native_step_tokens": turn["totals"],
        "graph_context_tokens_estimated": retrieval.get("context_tokens_estimated"),
        "graph_tokens_in_requests_estimated": (
            retrieval["context_tokens_estimated"] * graph["context_request_count"]
        )
        if "context_tokens_estimated" in retrieval and "context_request_count" in graph
        else None,
        "graph_fact_retrieval": _facts(
            [rendered] if rendered is not None else None, annotations
        ),
        "effective_context_first_request": contexts[0] if contexts else None,
        "effective_context_each_primary_request": contexts,
        "effective_context_requests_captured": sum(
            r.get("messages") is not None for r in primary
        ),
    }
