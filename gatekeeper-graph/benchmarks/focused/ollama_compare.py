"""Bounded cluster-Ollama repair comparison using the existing five-case controls."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import groq_compare as shared
import httpx
from pydantic import BaseModel

from gatekeeper_graph.benchmark import _agent
from gatekeeper_graph.diagnosis import _write_report
from gatekeeper_graph.llm.config import LLMConfig
from gatekeeper_graph.llm.errors import LLMOutputInvalid
from gatekeeper_graph.llm.factory import make_client
from gatekeeper_graph.repair import Outcome, check_patch, conditional_repair, repair_prompt

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parents[1]


class Warmup(BaseModel):
    ok: bool


def require_gpu(placement, protocol):
    """Reject CPU/partial offload before collecting a GPU-labelled observation."""
    model = next(
        (m for m in placement.get("models", []) if m.get("name") == protocol["model"]), None
    )
    if model is None:
        raise ValueError("GPU comparison requires the warmed model to remain loaded")
    size, vram = model.get("size"), model.get("size_vram")
    if not (type(size) is int and type(vram) is int and size > 0 and vram >= size):
        raise ValueError("GPU comparison stopped: model is on CPU or only partly on GPU")
    if model.get("digest") != protocol["expected_model_digest"]:
        raise ValueError("GPU comparison stopped: loaded model digest changed")
    if model.get("context_length") != protocol["num_ctx"]:
        raise ValueError("GPU comparison stopped: loaded model context changed")


class RecordedClient:
    def __init__(self, config, directory, purpose):
        self.client = make_client(config)
        self.directory, self.purpose = directory, purpose
        self.records = []

    def _generate(self, system, user, schema=None):
        record = {
            "purpose": self.purpose,
            "system": system,
            "user": user,
            "schema": schema.model_json_schema() if schema else None,
        }
        started = time.perf_counter()
        try:
            result, stats = (
                self.client.generate_structured(system, user, schema)
                if schema
                else self.client.generate_text(system, user)
            )
            record.update(
                answer=result.model_dump(mode="json") if schema else result,
                stats=stats.model_dump(mode="json"),
            )
            return result, stats
        except Exception as error:
            record.update(error_type=type(error).__name__, error=str(error)[:2000])
            raise
        finally:
            record["wall_seconds"] = time.perf_counter() - started
            self.records.append(record)
            _write_report(
                self.directory / f"request-{len(self.records)}.json",
                json.dumps(record, indent=2) + "\n",
            )

    def generate_structured(self, system, user, schema):
        return self._generate(system, user, schema)

    def generate_text(self, system, user):
        return self._generate(system, user)

    def is_available(self):
        return self.client.is_available()


def summary(rows, protocol):
    previous = shared.ARMS
    try:
        shared.ARMS = tuple(protocol["arms"])
        result = shared.summarize(rows)
    finally:
        shared.ARMS = previous
    for arm in protocol["arms"]:
        selected = [r for r in rows if r["arm"] == arm]
        result[arm]["model_calls"] = sum(r["model_calls"] for r in selected)
        result[arm]["repair_model_calls"] = sum(r["repair_model_calls"] for r in selected)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--resume", action="store_true", help="append unrecorded slots; retain errors"
    )
    args = parser.parse_args()
    protocol = json.loads((HERE / "ollama-protocol.json").read_text())
    assert [c["id"] for c in shared.CASES] == protocol["cases"]
    shared.validate_cases()
    if args.dry_run:
        return 0
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    config_path = args.out / "config.json"
    if config_path.exists() and not args.resume:
        raise ValueError("Choose a new output directory; observations are preserved")
    if args.resume and not config_path.exists():
        raise ValueError("No saved experiment to resume")
    config = LLMConfig(
        provider="ollama_http",
        model=protocol["model"],
        base_url=protocol["base_url"],
        num_ctx=protocol["num_ctx"],
        num_predict=protocol["num_predict"],
        timeout_s=protocol["timeout_seconds"],
        retries=protocol["retries"],
        temperature=protocol["temperature"],
        keep_alive=protocol["keep_alive"],
    )
    with httpx.Client(base_url=protocol["base_url"], timeout=10) as http:
        tags = http.get("/api/tags").raise_for_status().json()
    model = next(m for m in tags["models"] if m["name"] == protocol["model"])
    assert model["digest"] == protocol["expected_model_digest"]
    engine = hashlib.sha256()
    for path in sorted((PACKAGE / "src").rglob("*")):
        if path.is_file() and path.suffix in {".py", ".mjs"}:
            engine.update(path.relative_to(PACKAGE).as_posix().encode())
            engine.update(path.read_bytes())
    setup = {
        "protocol": protocol,
        "model_metadata": model,
        "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "implementation_sha256": engine.hexdigest(),
        "protocol_sha256": hashlib.sha256((HERE / "ollama-protocol.json").read_bytes()).hexdigest(),
        "cases_sha256": hashlib.sha256((HERE / "cases.json").read_bytes()).hexdigest(),
        "audit_sha256": hashlib.sha256(
            json.dumps(shared.AUDITS, sort_keys=True).encode()
        ).hexdigest(),
        "node": subprocess.check_output(["node", "--version"], text=True).strip(),
    }
    rows = json.loads((args.out / "trials.json").read_text()) if args.resume else []
    session = 0
    if args.resume:
        previous = json.loads(config_path.read_text())
        for key in (
            "protocol",
            "implementation_sha256",
            "protocol_sha256",
            "cases_sha256",
            "audit_sha256",
            "node",
        ):
            if previous[key] != setup[key]:
                raise ValueError("Cannot resume a changed experiment: " + key)
        session = len(list(args.out.glob("resume-*.json"))) + 1
        _write_report(
            args.out / f"resume-{session}.json",
            json.dumps(
                {
                    "reason": "Manual continuation after restoring the SSH inference endpoint",
                    "recorded_slots_retained": len(rows),
                    "failed_slots_retried": False,
                    "remaining_slots_only": True,
                    "source_commit": setup["source_commit"],
                    "settings_and_engine_unchanged": True,
                },
                indent=2,
            )
            + "\n",
        )
    else:
        _write_report(config_path, json.dumps(setup, indent=2) + "\n")
    warmup_name = "warmup" if session == 0 else f"warmup-resume-{session}"
    warmup = RecordedClient(config, args.out / warmup_name, "warmup")
    warmup.generate_structured("Return JSON: ok is true.", "Check readiness.", Warmup)
    with httpx.Client(base_url=protocol["base_url"], timeout=10) as http:
        placement = http.get("/api/ps").raise_for_status().json()
    placement_name = "placement.json" if session == 0 else f"placement-resume-{session}.json"
    _write_report(args.out / placement_name, json.dumps(placement, indent=2) + "\n")
    require_gpu(placement, protocol)
    jobs = [
        (c, r, a)
        for c in shared.CASES
        for r in range(protocol["repeats"])
        for a in protocol["arms"]
    ]
    random.Random(protocol["seed"]).shuffle(jobs)
    recorded = {(r["case"], r["repeat"], r["arm"]) for r in rows}
    for case, repeat, arm in jobs:
        if (case["id"], repeat, arm) in recorded:
            continue
        with httpx.Client(base_url=protocol["base_url"], timeout=10) as http:
            placement = http.get("/api/ps").raise_for_status().json()
        require_gpu(placement, protocol)
        work = args.out / "runs" / case["id"] / str(repeat) / arm
        repair_client = RecordedClient(config, work / "repair-requests", "repair")
        intent_client = RecordedClient(config, work / "intent-requests", "intent")
        row = dict(
            case=case["id"],
            repeat=repeat,
            arm=arm,
            status="error",
            correct=False,
            accepted=False,
            false_accept=False,
            localized=False,
            agent_called=False,
            tokens=None,
            seconds=0,
            model_calls=0,
            repair_model_calls=0,
            session=session,
        )
        with TemporaryDirectory(prefix="gatekeeper-ollama-repair-") as temporary:
            root, baseline = shared.prepare(Path(temporary), case)
            agent_args = argparse.Namespace(
                agent_provider="ollama",
                agent_model=protocol["model"],
                agent_base_url=protocol["base_url"],
                agent_context=protocol["num_ctx"],
                timeout=protocol["timeout_seconds"],
                max_output_tokens=protocol["num_predict"],
                baseline=baseline,
                api_client=repair_client,
            )
            question = "This behavior regressed: " + case["statement"]
            started = time.perf_counter()
            try:
                if arm == "ollama-gatekeeper":
                    outcome = conditional_repair(
                        root,
                        question,
                        baseline,
                        "graph",
                        work,
                        agent_args,
                        intent_client=intent_client,
                    )
                else:
                    row["agent_called"] = True
                    response = _agent(root, repair_prompt(root, question, []), work, agent_args)
                    outcome = Outcome(
                        accepted=check_patch(root, response.answer.edits),
                        agent_called=True,
                        candidates=response.answer.candidates,
                        edits=response.answer.edits,
                        route="agent_verified",
                        tokens=sum(response.usage.values()) if response.usage else None,
                    )
                seconds = time.perf_counter() - started
                # Frozen evaluator-only checks: never supplied to either proposer.
                truth = check_patch(root, outcome.edits, oracle=shared.audit(case))
                row.update(
                    status="complete",
                    seconds=seconds,
                    wall_seconds=seconds,
                    accepted=outcome.accepted,
                    correct=outcome.accepted and truth,
                    false_accept=outcome.accepted and not truth,
                    localized=f"src/component.mjs#{case['symbol']}" in outcome.candidates[:3],
                    agent_called=outcome.agent_called,
                    route=outcome.route,
                    candidates=list(outcome.candidates),
                    edits=[e.model_dump() for e in outcome.edits],
                    audit_pass=truth,
                    history=baseline is not None,
                    native_attempts=outcome.attempts,
                )
            except Exception as error:
                row.update(
                    seconds=time.perf_counter() - started,
                    error_type=type(error).__name__,
                    error=str(error)[:2000],
                )
        records = repair_client.records + intent_client.records
        row["model_calls"] = len(records)
        row["repair_model_calls"] = len(repair_client.records)
        known = all(
            "stats" in r
            and r["stats"]["prompt_tokens"] is not None
            and r["stats"]["output_tokens"] is not None
            for r in records
        )
        row["tokens"] = (
            sum(r["stats"]["prompt_tokens"] + r["stats"]["output_tokens"] for r in records)
            if known
            else None
        )
        rows.append(row)
        _write_report(args.out / "trials.json", json.dumps(rows, indent=2) + "\n")
        _write_report(
            args.out / "summary.json", json.dumps(summary(rows, protocol), indent=2) + "\n"
        )
        print(
            f"{len(rows)}/20 {case['id']} r{repeat} {arm}: {row['status']} "
            f"correct={row['correct']} accepted={row['accepted']} tokens={row['tokens']} "
            f"seconds={row['seconds']:.2f}",
            flush=True,
        )
        if row["status"] == "error" and row.get("error_type") != LLMOutputInvalid.__name__:
            print("Stopped on an execution error; observations retained.", flush=True)
            return 1
    print(json.dumps(summary(rows, protocol), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
