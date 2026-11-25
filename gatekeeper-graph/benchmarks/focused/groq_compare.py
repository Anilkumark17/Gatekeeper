"""Small matched Groq repair comparison; never reruns the frozen challenge corpus."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shlex
import shutil
import time
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from gatekeeper_graph.benchmark import Edit, _agent
from gatekeeper_graph.diagnosis import _write_report
from gatekeeper_graph.llm.config import LLMConfig
from gatekeeper_graph.llm.factory import make_client
from gatekeeper_graph.reasoning import Item, save_items
from gatekeeper_graph.repair import Outcome, check_patch, conditional_repair, repair_prompt

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parents[1]
CASES = json.loads((HERE / "cases.json").read_text())
ARMS = ("groq-docs", "groq-gatekeeper")
HISTORY = {"optional-base", "flow-direction"}
# Extra evaluator assertions are outside the target repo, never sent to either model.
AUDITS = {
    "optional-base": 'assert.equal(fullPath("","https://other.test",false),"https://other.test");'
    'assert.equal(fullPath("https://base.test","https://other.test",true),"https://other.test");',
    "event-order": "const e2=new EventEmitter(); const w2=waitBoth(e2);"
    'setImmediate(()=>{e2.emit("b");e2.emit("a");});'
    "assert.equal(await Promise.race([w2,new Promise(r=>setTimeout(()=>r(false),80))]),true);",
    "queue-settlement": "for(let i=0;i<3;i++){const next=queued();"
    "const done=next.promise.then(()=>true,()=>true);next.clear();next.clear();"
    "assert.equal(await Promise.race([done,"
    "new Promise(r=>setTimeout(()=>r(false),80))]),true);}",
    "flow-direction": 'assert.deepEqual(impact([{kind:"call",from:"caller",to:"rate"},'
    '{kind:"flow",from:"rate",to:"consumer"},{kind:"flow",from:"other",to:"rate"}],"rate").sort(),["caller","consumer"]);',
    "receiver-reference": 'assert.equal(edgeType("constant","items"),"calls");'
    'assert.equal(edgeType("function","api.transform"),"calls");'
    'assert.equal(edgeType("constant","data.filter"),"references");',
}


class Pacer:
    def __init__(self, interval: float = 20) -> None:
        self.interval = interval
        self.last = 0.0
        self.waited = 0.0

    def pause(self) -> None:
        delay = max(0.0, self.interval - (time.perf_counter() - self.last))
        if delay:
            started = time.perf_counter()
            time.sleep(delay)
            self.waited += time.perf_counter() - started
        self.last = time.perf_counter()


class PacedClient:
    def __init__(self, config: LLMConfig, pacer: Pacer) -> None:
        self.config, self.pacer = config, pacer
        self.client = None

    def generate_structured(self, system, user, schema):
        self.pacer.pause()
        if self.client is None:
            self.client = make_client(self.config)
        return self.client.generate_structured(system, user, schema)

    def generate_text(self, system, user):
        self.pacer.pause()
        if self.client is None:
            self.client = make_client(self.config)
        return self.client.generate_text(system, user)

    def is_available(self):
        return True


def load_key() -> None:
    """Load only the API credential, without executing shell configuration or printing it."""
    path = PACKAGE / ".env"
    if path.is_file() and not os.environ.get("GROQ_API_KEY"):
        for line in path.read_text().splitlines():
            key, separator, value = line.removeprefix("export ").partition("=")
            if separator and key.strip() == "GROQ_API_KEY":
                parts = shlex.split(value, comments=True)
                if parts:
                    os.environ["GROQ_API_KEY"] = " ".join(parts)
    if not os.environ.get("GROQ_API_KEY"):
        raise ValueError("GROQ_API_KEY is unavailable")


def prepare(directory: Path, case: dict) -> tuple[Path, Path | None]:
    root = directory / "app"
    (root / "src").mkdir(parents=True)
    (root / "checks").mkdir()
    (root / "src/component.mjs").write_text(case["good"])
    (root / "public.test.mjs").write_text('import {test} from "node:test";test("loads",()=>{});')
    (root / "checks/contract.test.mjs").write_text(
        'import {test} from "node:test";import assert from "node:assert/strict";'
        'import {EventEmitter} from "node:events";'
        f'import {{ {case["symbol"]} }} from "../src/component.mjs";'
        f'test("stated behavior",async()=>{{{case["check"]}}});'
    )
    record = Item(
        id=case["id"],
        kind=case["kind"],
        statement=case["statement"],
        rationale=case["rationale"],
        symbols=(f"src/component.mjs#{case['symbol']}",),
        tests=("checks/contract.test.mjs",),
    )
    save_items(root, (record,))
    (root / "DESIGN.md").write_text(
        "# Behavior and design\n\n" + record.model_dump_json(indent=2) + "\n"
    )
    baseline = directory / "healthy" if case["id"] in HISTORY else None
    if baseline is not None:
        shutil.copytree(root, baseline)
    (root / "src/component.mjs").write_text(case["bad"])
    return root, baseline


def audit(case: dict) -> str:
    return (
        'import {test} from "node:test";import assert from "node:assert/strict";'
        'import {EventEmitter} from "node:events";'
        f'import {{ {case["symbol"]} }} from "./src/component.mjs";'
        f'test("independent behavior checks",async()=>{{{case["check"]}{AUDITS[case["id"]]}}});'
    )


def validate_cases() -> None:
    for case in CASES:
        with TemporaryDirectory(prefix="gatekeeper-groq-preflight-") as temporary:
            root, _ = prepare(Path(temporary), case)
            good = (Edit(file="src/component.mjs", old=case["bad"], new=case["good"]),)
            bad = (Edit(file="src/component.mjs", old=case["bad"], new=case["bad"] + "\n"),)
            assert check_patch(root, good)
            assert check_patch(root, good, oracle=audit(case))
            assert not check_patch(root, bad)
            assert not check_patch(root, bad, oracle=audit(case))
    print("Five-case preflight: healthy repairs pass; original defects fail.", flush=True)


def summarize(rows: list[dict]) -> dict:
    result = {}
    for arm in ARMS:
        selected = [row for row in rows if row["arm"] == arm]
        complete = [row for row in selected if row["status"] == "complete"]
        result[arm] = {
            "trials": len(selected),
            "complete": len(complete),
            "correct": sum(row["correct"] for row in selected),
            "accepted": sum(row["accepted"] for row in selected),
            "false_accepts": sum(row["false_accept"] for row in selected),
            "top_three": sum(row["localized"] for row in selected),
            "agent_calls": sum(row["agent_called"] for row in selected),
            "median_seconds": median(row["seconds"] for row in complete) if complete else None,
            "median_wall_seconds": median(
                row.get("wall_seconds", row["seconds"]) for row in complete
            )
            if complete
            else None,
            "throttle_wait_seconds": sum(row.get("throttle_wait_seconds", 0) for row in selected),
            "median_tokens": median(row["tokens"] for row in complete if row["tokens"] is not None)
            if any(row["tokens"] is not None for row in complete)
            else None,
            "total_known_tokens": sum(
                row["tokens"] for row in selected if row["tokens"] is not None
            ),
            "unknown_token_trials": sum(row["tokens"] is None for row in selected),
        }
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", default="qwen/qwen3.8-27b")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--seed", type=int, default=83)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume-rate-limit", action="store_true")
    args = parser.parse_args()
    if args.repeats not in (1, 2):
        raise ValueError("The small-study budget allows only one or two repeats")
    validate_cases()
    if args.dry_run:
        return 0
    load_key()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    implementation = hashlib.sha256()
    for path in sorted((PACKAGE / "src").rglob("*.py")):
        implementation.update(path.relative_to(PACKAGE).as_posix().encode())
        implementation.update(path.read_bytes())
    config = {
        "provider": "groq",
        "model": args.model,
        "temperature": 0,
        "max_output_tokens": 2048,
        "timeout_seconds": 45,
        "automatic_retries": 0,
        "seed": args.seed,
        "repeats": args.repeats,
        "arms": ARMS,
        "cases_sha256": hashlib.sha256((HERE / "cases.json").read_bytes()).hexdigest(),
        "audit_sha256": hashlib.sha256(json.dumps(AUDITS, sort_keys=True).encode()).hexdigest(),
        "implementation_sha256": implementation.hexdigest(),
        "cases": [case["id"] for case in CASES],
        "healthy_history": sorted(HISTORY),
        "comparison": "Same Groq proposer and information; common public acceptance gate.",
        "limits": "Five development reductions; no shell tools, production, or holdout study.",
    }
    config_path = args.out / "config.json"
    if config_path.exists():
        previous = json.loads(config_path.read_text())
        changed = {
            key for key in config if json.loads(json.dumps(config))[key] != previous.get(key)
        }
        if changed:
            if not args.resume_rate_limit or changed != {"implementation_sha256"}:
                raise ValueError("Output directory contains a different experiment configuration")
            _write_report(
                args.out / "pacing-amendment.json",
                json.dumps(
                    {
                        "original_config": previous,
                        "resumed_config": config,
                        "reason": "OTPM=1000 caused a 429; generation settings stay fixed.",
                        "min_request_interval_seconds": 20,
                        "timing": "seconds excludes throttle waits; wall_seconds includes them.",
                        "completed_observations_reused": sum(
                            row["status"] == "complete"
                            for row in json.loads((args.out / "trials.json").read_text())
                        ),
                    },
                    indent=2,
                )
                + "\n",
            )
    _write_report(config_path, json.dumps(config, indent=2) + "\n")
    result_path = args.out / "trials.json"
    rows = json.loads(result_path.read_text()) if result_path.exists() else []
    limited = [row for row in rows if row.get("error_type") == "RateLimitError"]
    if limited and args.resume_rate_limit:
        path = args.out / "interruptions.json"
        interruptions = json.loads(path.read_text()) if path.exists() else []
        for row in limited:
            row["error"] = re.sub(r"org_[A-Za-z0-9]+", "[organization]", row["error"])
        _write_report(path, json.dumps([*interruptions, *limited], indent=2) + "\n")
        rows = [row for row in rows if row.get("error_type") != "RateLimitError"]
    recorded = {(row["case"], row["repeat"], row["arm"]) for row in rows}
    pacer = Pacer()
    api_config = LLMConfig(
        provider="langchain_groq", model=args.model, num_predict=2048, timeout_s=45, retries=0
    )
    jobs = [(case, repeat, arm) for case in CASES for repeat in range(args.repeats) for arm in ARMS]
    random.Random(args.seed).shuffle(jobs)
    for case, repeat, arm in jobs:
        if (case["id"], repeat, arm) in recorded:
            continue
        work = args.out / "runs" / case["id"] / str(repeat) / arm
        work.mkdir(parents=True, exist_ok=True)
        row = {
            "case": case["id"],
            "repeat": repeat,
            "arm": arm,
            "status": "error",
            "correct": False,
            "accepted": False,
            "false_accept": False,
            "localized": False,
            "agent_called": False,
            "tokens": None,
            "seconds": 0,
        }
        with TemporaryDirectory(prefix="gatekeeper-groq-trial-") as temporary:
            root, baseline = prepare(Path(temporary), case)
            agent_args = argparse.Namespace(
                agent_provider="groq",
                agent_model=args.model,
                timeout=45,
                max_output_tokens=2048,
                baseline=baseline,
                api_client=PacedClient(api_config, pacer),
            )
            question = "This behavior regressed: " + case["statement"]
            started = time.perf_counter()
            waited_before = pacer.waited
            try:
                if arm == "groq-gatekeeper":
                    intent = PacedClient(api_config, pacer)
                    outcome = conditional_repair(
                        root, question, baseline, "graph", work, agent_args, intent_client=intent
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
                wall = time.perf_counter() - started
                waiting = pacer.waited - waited_before
                seconds = wall - waiting
                # Evaluator checks remain outside the measured loop and model snapshots.
                truth = check_patch(root, outcome.edits, oracle=audit(case))
                row.update(
                    status="complete",
                    seconds=seconds,
                    wall_seconds=wall,
                    throttle_wait_seconds=waiting,
                    accepted=outcome.accepted,
                    correct=outcome.accepted and truth,
                    false_accept=outcome.accepted and not truth,
                    localized=f"src/component.mjs#{case['symbol']}" in outcome.candidates[:3],
                    agent_called=outcome.agent_called,
                    tokens=outcome.tokens,
                    route=outcome.route,
                    candidates=list(outcome.candidates),
                    edits=[edit.model_dump() for edit in outcome.edits],
                    history=baseline is not None,
                    audit_pass=truth,
                )
            except Exception as error:
                message = str(error).replace(os.environ["GROQ_API_KEY"], "[redacted]")
                message = re.sub(r"org_[A-Za-z0-9]+", "[organization]", message)
                row.update(
                    seconds=time.perf_counter() - started,
                    error_type=type(error).__name__,
                    error=message[:2000],
                )
        rows.append(row)
        _write_report(result_path, json.dumps(rows, indent=2) + "\n")
        _write_report(args.out / "summary.json", json.dumps(summarize(rows), indent=2) + "\n")
        print(
            f"{len(rows)}/{len(jobs)} {case['id']} r{repeat} {arm}: "
            f"{row['status']} correct={row['correct']} tokens={row['tokens']} "
            f"seconds={row['seconds']:.2f}",
            flush=True,
        )
        if row["status"] == "error":
            print(
                "Stopped after an error; saved results retain the unsuccessful trial.", flush=True
            )
            return 1
    print(json.dumps(summarize(rows), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
