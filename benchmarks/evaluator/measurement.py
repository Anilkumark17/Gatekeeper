"""Evaluation-only labels and measurements for the context comparison."""

import re

TOKEN_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cached_input_tokens",
    "reasoning_tokens",
    "total_tokens",
)


def _count(value):
    return value if type(value) is int and value >= 0 else None


def token_counts(usage):
    """Normalize provider counts. Cached input and reasoning are component counts."""
    inputs = _count(usage.get("prompt_eval_count", usage.get("prompt_tokens")))
    outputs = _count(usage.get("eval_count", usage.get("completion_tokens")))
    cached = _count(usage.get(
        "prompt_eval_cached_count",
        (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
    ))
    reasoning = _count(usage.get(
        "reasoning_eval_count",
        usage.get("reasoning_tokens", (usage.get("completion_tokens_details") or {}).get(
            "reasoning_tokens"
        )),
    ))
    reported_total = _count(usage.get("total_tokens"))
    return dict(zip(TOKEN_FIELDS, (
        inputs, outputs, cached, reasoning,
        reported_total if reported_total is not None
        else inputs + outputs if inputs is not None and outputs is not None else None,
    ), strict=True))


def _request_usage(events):
    requests = {e["id"]: e for e in events if e["type"] == "request"}
    usage = {}
    for event in events:
        if event["type"] == "usage" and event.get("id") in requests and event.get("usage"):
            # Streaming usage snapshots are cumulative. Retain newly reported fields
            # and preserve earlier details if the final snapshot omits them.
            row = usage.setdefault(event["id"], {})
            for key, value in event["usage"].items():
                if isinstance(value, dict):
                    row[key] = {**row.get(key, {}), **{
                        k: v for k, v in value.items() if v is not None
                    }}
                elif value is not None:
                    row[key] = value
    return requests, usage


def _usage_summary(usage, request_count, coverage_known):
    counts = [token_counts(row) for row in usage]
    reported = {field: sum(row[field] is not None for row in counts) for field in TOKEN_FIELDS}
    observed = {
        field: sum(row[field] for row in counts if row[field] is not None)
        if reported[field] else None
        for field in TOKEN_FIELDS
    }
    return {
        "requests": request_count if coverage_known else None,
        "observed_requests": request_count,
        "usage_reports": sum(any(value is not None for value in row.values()) for row in counts),
        "complete_input_output_requests": sum(
            row["input_tokens"] is not None and row["output_tokens"] is not None for row in counts
        ),
        "field_reports": reported,
        "observed_tokens": observed,
        "tokens": {
            field: (observed[field] if request_count else 0)
            if coverage_known and reported[field] == request_count else None
            for field in TOKEN_FIELDS
        },
    }


def provider_usage(event_streams, *, coverage_known=True):
    """Count requests from multiple turns, where request IDs are local to each turn."""
    attempts = [_request_usage(events) for events in event_streams]
    return _usage_summary(
        [record for _, usage in attempts for record in usage.values()],
        sum(len(requests) for requests, _ in attempts),
        coverage_known,
    )


def synthetic_correctness(evaluation, stage, public_passed):
    suites = {suite["stage"]: suite for suite in evaluation["suites"]}

    def passed(name):
        suite = suites.get(name)
        if suite is None or suite.get("timed_out") or suite.get("infrastructure_error"):
            return None
        return suite["passed"]

    def combined(results):
        return False if False in results else None if None in results else True

    current = passed(stage)
    cumulative = combined([
        passed(f"stage_{number:02d}") for number in range(1, int(stage.split("_")[-1]) + 1)
    ])
    baseline = passed("baseline")
    return {
        "stage_hidden_passed": current,
        "cumulative_hidden_passed": cumulative,
        "baseline_passed": baseline,
        "all_suites_passed": combined([cumulative, baseline]),
        "false_acceptance": public_passed and not current if current is not None else None,
        "cumulative_false_acceptance": (
            public_passed and not cumulative if cumulative is not None else None
        ),
    }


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
    requests, usage = _request_usage(events)
    groups = {}
    for kind in sorted({request["kind"] for request in requests.values()}):
        ids = [id_ for id_, req in requests.items() if req["kind"] == kind]
        reported = [usage[id_] for id_ in ids if id_ in usage]
        metrics = _usage_summary(reported, len(ids), True)
        tokens = metrics["tokens"]
        groups[kind] = {
            **metrics,
            "prompt_tokens": tokens["input_tokens"],
            "completion_tokens": tokens["output_tokens"],
            "total_tokens": tokens["total_tokens"],
            "cached_prompt_tokens": tokens["cached_input_tokens"],
            "reasoning_tokens": tokens["reasoning_tokens"],
        }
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
        "all_request_usage_complete": bool(requests) and all(
            group["complete_input_output_requests"] == group["requests"]
            for group in groups.values()
        ),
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
