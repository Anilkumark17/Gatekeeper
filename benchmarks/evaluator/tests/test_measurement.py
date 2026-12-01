import subprocess
import sys

import httpx
import pytest

from benchmarks.evaluator.isolation import SANDBOX, sandbox_command
from benchmarks.evaluator.measurement import (
    correctness,
    model_measurement,
    provider_usage,
    synthetic_correctness,
)
from benchmarks.evaluator.run_evaluator import run_evaluation


def test_seed_public_tests_import_the_edited_workspace(tmp_path):
    workspace = tmp_path / "workspace"
    seed = tmp_path / "seed"
    assets = tmp_path / "assets"
    hidden = assets / "fixture" / "hidden_tests"
    for folder in (workspace / "src", seed / "src", seed / "tests", hidden):
        folder.mkdir(parents=True)
    (seed / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\npythonpath = ["src"]\n'
    )
    (seed / "src/widget.py").write_text('VALUE = "seed"\n')
    (workspace / "src/widget.py").write_text('VALUE = "edited"\n')
    test = (
        'from widget import VALUE\n\ndef test_value():\n    assert VALUE == "edited"\n'
    )
    (seed / "tests/test_seed.py").write_text(test)
    (hidden / "test_stage_01.py").write_text(test)
    (hidden.parent / "requirements.json").write_text(
        '{"stages":{"stage_01":{"active_requirements":["value"]}}}'
    )
    report = run_evaluation(
        workspace,
        "fixture",
        "stage_01",
        assets,
        detailed=True,
        baseline_dir=seed / "tests",
        timeout=15,
    )
    assert [suite["passed"] for suite in report.suites] == [True, True]
    assert [suite["cases"][0]["id"] for suite in report.suites] == [
        "test_stage_01.py::test_value",
        "test_seed.py::test_value",
    ]


def test_only_mapped_active_requirements_count():
    evaluation = {
        "stage_id": "stage_02",
        "requirements": {"active": ["prior", "new"], "superseded": ["old"]},
        "suites": [
            {
                "stage": "stage_01",
                "passed": False,
                "cases": [
                    {"id": "a", "status": "FAIL"},
                    {"id": "b", "status": "FAIL"},
                ],
            },
            {
                "stage": "stage_02",
                "passed": True,
                "cases": [{"id": "c", "status": "PASS"}],
            },
            {"stage": "baseline", "passed": True, "cases": []},
        ],
    }
    previous = {"active": ["prior", "old"], "requirement_results": {"prior": True}}
    unavailable = correctness(evaluation, {}, previous)
    assert unavailable["current_suite_pass"] is True
    assert unavailable["retention"] is None
    observed = correctness(
        evaluation, {"tests": {"a": ["prior"], "b": ["old"], "c": ["new"]}}, previous
    )
    assert observed["current_stage_success"] is True
    assert observed["cumulative_success"] is False
    assert observed["retention"] == 0
    assert observed["pass_to_fail_regressions"] == 1


def test_retrieval_and_effective_context_are_separate():
    turn = {
        "graph": {
            "rendered_context": "compute tax after the discount",
            "retrieval": {"context_tokens_estimated": 8},
            "context_request_count": 1,
        },
        "totals": {},
        "model_telemetry": {
            "hook_observed": True,
            "events": [
                {
                    "type": "request",
                    "kind": "primary",
                    "id": 1,
                    "messages": [
                        {
                            "text": "compute tax after the discount, then stock visibility"
                        }
                    ],
                },
                {"type": "request", "kind": "compaction", "id": 2},
                {
                    "type": "usage",
                    "id": 1,
                    "usage": {
                        "prompt_tokens": 14,
                        "completion_tokens": 3,
                        "total_tokens": 17,
                    },
                },
            ],
        },
    }
    labels = {
        "required": ["tax", "cents"],
        "catalog": {
            "tax": ["tax after the discount"],
            "cents": ["integer cents"],
            "stock": ["stock visibility"],
        },
    }
    measure = model_measurement(turn, labels)
    assert measure["graph_fact_retrieval"]["precision"] == 1
    assert measure["effective_context_first_request"]["precision"] == 0.5
    assert measure["effective_context_first_request"]["recall"] == 0.5
    assert measure["compactions_observed"] == 1
    assert measure["usage_by_request_kind"]["compaction"]["total_tokens"] is None
    assert not measure["all_request_usage_complete"]


def test_usage_counts_subsets_once_and_keeps_same_total_updates():
    events = [
        {"type": "request", "id": 1, "kind": "primary"},
        {"type": "usage", "id": 1, "usage": {
            "prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140,
        }},
        {"type": "usage", "id": 1, "usage": {
            "total_tokens": 140, "prompt_tokens_details": {"cached_tokens": 75},
            "completion_tokens_details": {"reasoning_tokens": 25},
        }},
    ]
    native = [
        {"type": "request", "id": 1, "kind": "primary"},
        {"type": "usage", "id": 1, "usage": {
            "prompt_eval_count": 50, "eval_count": 10, "prompt_eval_cached_count": 0,
            "reasoning_tokens": 2,
        }},
    ]
    metrics = provider_usage([events, native])
    assert metrics["requests"] == metrics["complete_input_output_requests"] == 2
    assert metrics["tokens"] == {
        "input_tokens": 150, "output_tokens": 50, "cached_input_tokens": 75,
        "reasoning_tokens": 27, "total_tokens": 200,
    }


def test_usage_marks_partial_aborted_and_unobserved_requests():
    events = [
        {"type": "request", "id": 1, "kind": "primary"},
        {"type": "request", "id": 2, "kind": "compaction"},
        {"type": "usage", "id": 1, "usage": {"prompt_eval_count": 10}},
    ]
    metrics = provider_usage([events])
    assert metrics["requests"] == 2
    assert metrics["usage_reports"] == 1
    assert metrics["complete_input_output_requests"] == 0
    assert all(value is None for value in metrics["tokens"].values())
    assert metrics["observed_tokens"]["input_tokens"] == 10
    assert metrics["field_reports"]["input_tokens"] == 1
    assert provider_usage([events], coverage_known=False)["requests"] is None
    assert provider_usage([])["tokens"]["total_tokens"] == 0


def test_current_and_cumulative_false_acceptance_use_known_hidden_results():
    evaluation = {"suites": [
        {"stage": "stage_01", "passed": False},
        {"stage": "stage_02", "passed": True},
        {"stage": "baseline", "passed": True},
    ]}
    result = synthetic_correctness(evaluation, "stage_02", True)
    assert result["stage_hidden_passed"] is True
    assert result["cumulative_hidden_passed"] is False
    assert result["false_acceptance"] is False
    assert result["cumulative_false_acceptance"] is True
    evaluation["suites"][1].update(passed=False, timed_out=True)
    assert synthetic_correctness(evaluation, "stage_02", True)["false_acceptance"] is None
    assert synthetic_correctness(evaluation, "stage_01", False)["false_acceptance"] is False


def test_named_and_boolean_thinking_controls_and_counterbalanced_assignments():
    from benchmarks.run_synthetic_parallel import assignments, thinking_controls

    boolean = {"thinking": {"values": [False, True], "default": True}}
    named = {"thinking": {"values": ["low", "medium", "high"], "default": "high"}}
    assert thinking_controls(boolean, True)["native_think"] is True
    assert thinking_controls(boolean, False)["reasoning_effort"] == "none"
    assert thinking_controls(named, True)["native_think"] == "medium"
    assert thinking_controls(named, True)["native_true_matches_medium"] is False

    ports = (11435, 11436, 11437)
    jobs = assignments(ports, len(ports))
    pairs = {(job["dataset"], job["arm"]) for job in jobs}
    assert len(pairs) == 6
    for repo, arm in pairs:
        assert {job["port"] for job in jobs if (job["dataset"], job["arm"]) == (repo, arm)} == set(ports)

    filtered = assignments(ports, len(ports), ("gatekeeper-opencode",))
    assert len(filtered) == 2 * len(ports)
    assert {job["arm"] for job in filtered} == {"gatekeeper-opencode"}
    for repo in ("clinic-billing", "parcel-dispatch"):
        assert {job["port"] for job in filtered if job["dataset"] == repo} == set(ports)

    larger_pool = tuple(range(11435, 11445))
    assert {job["port"] for job in assignments(larger_pool, 2)} == set(larger_pool)


def test_synthetic_comparison_keeps_stage_slots_and_partial_token_counts(tmp_path):
    from benchmarks.run_synthetic_pipeline import summarize

    first = {
        "model": "test-model", "dataset": "clinic-billing", "arm": "gatekeeper-opencode",
        "trial": 1, "stage": "stage_01", "public_passed": True, "stage_hidden_passed": True,
        "all_suites_passed": False, "repair_seconds": 1.2, "termination_reason": "verified",
        "usage": provider_usage([]),
    }
    third = {
        **first, "stage": "stage_03", "public_passed": False, "stage_hidden_passed": None,
        "repair_seconds": 6.5, "termination_reason": "stage_deadline",
        "usage": provider_usage([[
            {"type": "request", "id": 1},
            {"type": "request", "id": 2},
            {"type": "usage", "id": 1, "usage": {"prompt_tokens": 10, "completion_tokens": 2}},
        ]]),
    }
    summarize(tmp_path, [third, first], models=("test-model",), stages=4)

    report = (tmp_path / "comparison.md").read_text(encoding="utf-8")
    assert report.count("| Workflow / trial |") == 2
    assert "## clinic-billing" in report and "## parcel-dispatch" in report
    assert (
        "| gatekeeper-opencode / 1 | PASS / — / FAIL / — | PASS / — / — / — | "
        "FAIL / — / FAIL / — | 1.20 / — / 6.50 / — | 0 / — / 10† / — | "
        "0 / — / 2† / — | 0 / — / — / — | 0 / — / 12† / — | "
        "verified / — / stage_deadline / — |"
    ) in report


@pytest.mark.parametrize(
    ("name", "context", "thinking", "expected_error"),
    [
        ("bonsai-2:27b", 32_768, False, None),
        ("qwen3:14b-8k", 8192, True, None),
        ("qwen3:14b-8k", 32_768, True, "must declare num_ctx 8192"),
    ],
)
def test_ollama_preflight_only_fetches_metadata(monkeypatch, name, context, thinking, expected_error):
    from benchmarks import run_synthetic_parallel as runner

    client = httpx.Client
    seen = []
    responses = {
        ("GET", "/api/tags"): {"models": [{"name": name, "digest": "test-digest"}]},
        ("GET", "/api/version"): {"version": "test-version"},
        ("POST", "/api/show"): {
            "parameters": f"num_ctx {context}",
            "thinking": {"values": [False, True], "default": True},
        },
    }

    def respond(request):
        key = request.method, request.url.path
        seen.append(key)
        return httpx.Response(200, json=responses[key])

    monkeypatch.setattr(runner, "_require_ssh_listener", lambda port: None)
    monkeypatch.setattr(
        runner.httpx, "Client", lambda **kwargs: client(
            **kwargs, transport=httpx.MockTransport(respond),
        ),
    )
    endpoint = "http://127.0.0.1:11435"
    if expected_error:
        with pytest.raises(ValueError, match=expected_error):
            runner.model_identity(name, endpoint, thinking)
    else:
        identity = runner.model_identity(name, endpoint, thinking)
        assert identity["digest"] == "test-digest"
        assert identity["model_context"] == context
        assert identity["native_think"] is thinking
    assert seen == list(responses)


def test_synthetic_output_collision_preserves_previous_campaign(tmp_path):
    from benchmarks.run_synthetic_parallel import campaign_directory

    requested = tmp_path / "campaign"
    previous = campaign_directory(requested)
    assert previous == requested
    (previous / "results.json").write_text("previous results")

    current = campaign_directory(requested)
    assert current.parent == requested.parent
    assert current.name.startswith("campaign-")
    assert current.is_dir() and not list(current.iterdir())
    assert (previous / "results.json").read_text() == "previous results"


@pytest.mark.parametrize("resume_ports", [(11437, 11438), (11438,), (11437, 11438, 11439), (11439,)])
def test_synthetic_campaign_resumes_and_reports_every_model_and_setting(tmp_path, monkeypatch, resume_ports):
    import json

    from benchmarks import run_synthetic_parallel as runner

    out = runner.campaign_directory(tmp_path / "campaign", resume=True)
    ports = (11437, 11438)
    plan = {
        "models": ["first-model", "second-model"],
        "thinking_modes": [True, False],
        "ports": list(ports),
        "arms": ["gatekeeper-opencode"],
        "stages": 1,
        "trials": None,
    }
    calls = []
    assigned = {}

    def run_config(
        _ctx, _probes, _out, _config_dir, name, thinking, pending, _manifest,
        _binary, _ripgrep, _limits, _save_manifest, complete,
    ):
        calls.append((name, thinking, len(pending)))
        assigned[name, thinking] = {job["port"] for job in pending.values()}
        for index, (folder, job) in enumerate(pending.items()):
            stage = folder / "stage_01"
            stage.mkdir(parents=True, exist_ok=True)
            runner.write_json(stage / "result.json", {
                **job, "stage": stage.name, "model": name, "thinking": thinking,
                "endpoint": runner.endpoint(job["port"]), "usage": {
                    **provider_usage([]), "request_settings_verified": None,
                },
                "public_passed": thinking, "stage_hidden_passed": thinking,
                "all_suites_passed": thinking, "repair_seconds": 3.5,
                "termination_reason": "verified" if thinking else "no_patch",
            })
            if len(calls) == 2 and index == 1:
                raise KeyboardInterrupt
            complete(folder, job)

    monkeypatch.setattr(runner, "run_configuration", run_config)
    with pytest.raises(KeyboardInterrupt):
        runner.run_campaign(out, plan, tmp_path, tmp_path, runner.Limits())
    assert calls == [("first-model", True, 4), ("first-model", False, 4)]
    initial_rows = json.loads((out / "results.json").read_text())
    assert len(initial_rows) == 5
    legacy_marker = (
        out / "thinking" / "trial-001" / "first-model" / "clinic-billing" / "gatekeeper-opencode" / runner.COMPLETE
    )
    runner.write_json(legacy_marker, {"stages": 1})

    plan["ports"] = list(resume_ports)
    runner.run_campaign(out, plan, tmp_path, tmp_path, runner.Limits())
    assert calls[2:] == [
        ("first-model", False, 3), ("second-model", True, 4), ("second-model", False, 4),
    ]
    assert assigned["first-model", False] == set(resume_ports)
    assert assigned["second-model", True] == set(resume_ports)
    assert assigned["second-model", False] == set(resume_ports)
    rows = json.loads((out / "results.json").read_text())
    assert len(rows) == 16
    assert all(row in rows for row in initial_rows)
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["ports"] == list(resume_ports)
    assert manifest["trials"] == 2
    report = (out / "comparison.md").read_text()
    assert report.count("| Workflow / trial |") == 4
    assert report.count("| gatekeeper-opencode / 1 (thinking) | PASS |") == 4
    assert report.count("| gatekeeper-opencode / 1 (no thinking) | FAIL |") == 4

    runner.run_campaign(out, plan, tmp_path, tmp_path, runner.Limits())
    assert len(calls) == 5
    with pytest.raises(ValueError, match="campaign settings differ for stages"):
        runner.run_campaign(out, {**plan, "stages": 2}, tmp_path, tmp_path, runner.Limits())


@pytest.mark.parametrize("worker_detects_failure", [False, True])
def test_synthetic_scheduler_stops_all_workers_on_port_failure(monkeypatch, worker_detects_failure):
    from benchmarks import run_synthetic_parallel as runner

    ports = (11437, 11438, 11439)
    pending = {"first": {"port": ports[0]}, "second": {"port": ports[1]}, "third": {"port": ports[0]}}
    started = []
    stopped = []
    checks = []

    class Worker:
        pid = None
        sentinel = 0
        exitcode = None

        def __init__(self, folder):
            self.folder = folder

        def start(self):
            self.pid = 1
            started.append(self.folder)

        def is_alive(self):
            return self.exitcode is None

        def terminate(self):
            self.exitcode = 130
            stopped.append(self.folder)

        def join(self, timeout):
            pass

        def close(self):
            pass

    def check_ports():
        checks.append(True)
        if len(checks) == 2:
            raise runner.PortUnavailable("idle Ollama port 11439")

    failed_worker = Worker("first")

    def wait_for_workers(_sentinels, **_kwargs):
        if worker_detects_failure:
            failed_worker.exitcode = runner.PORT_UNAVAILABLE

    monkeypatch.setattr(runner, "wait", wait_for_workers)
    with pytest.raises(runner.PortUnavailable):
        runner.run_jobs(
            pending, ports, check_ports,
            lambda folder, _job: failed_worker if folder == "first" else Worker(folder),
            lambda *_args: pytest.fail("An interrupted journey was committed"),
        )
    assert started == ["first", "second"]
    assert stopped == (["second"] if worker_detects_failure else ["first", "second"])
    assert set(pending) == {"first", "second", "third"}


@pytest.mark.parametrize("mismatch", [None, "thinking", "no-thinking"])
def test_synthetic_configuration_waits_and_rechecks_ports(tmp_path, monkeypatch, mismatch):
    from concurrent.futures import ThreadPoolExecutor

    from benchmarks import run_synthetic_parallel as runner

    ports = (11437, 11438)
    settings = {"digest": "digest", "ollama_version": "version", "model_context": 8192}
    saved = {
        "thinking": {"test-model": {"11435": {**settings, "native_think": True, "reasoning_effort": "medium"}}},
        "no-thinking": {"test-model": {"11436": {**settings, "native_think": False, "reasoning_effort": "none"}}},
    }
    if mismatch:
        next(iter(saved[mismatch]["test-model"].values()))["digest"] = "old digest"
    manifest = {
        "ports": ports, "thinking_modes": [True, False], "model_identity": saved,
        "models": ["test-model"], "stages": 1,
    }
    pending = {tmp_path / "journey": {"port": ports[0]}}
    health_checks = []
    sleeps = []
    attempts = []

    def identify(_name, url, *, thinking):
        health_checks.append(url)
        return {**settings, "native_think": thinking, "reasoning_effort": "medium"}

    def run_jobs(jobs, *_args):
        attempts.append(tuple(jobs))
        if len(attempts) == 1:
            raise runner.PortUnavailable("Port disconnected mid-journey")
        jobs.clear()

    monkeypatch.setattr(runner, "model_identity", identify)
    monkeypatch.setattr(runner, "run_jobs", run_jobs)
    monkeypatch.setattr(runner.time, "sleep", sleeps.append)
    def run():
        with ThreadPoolExecutor(max_workers=len(ports)) as probes:
            runner.run_configuration(
                None, probes, tmp_path, tmp_path, "test-model", True, pending, manifest,
                tmp_path, tmp_path, runner.Limits(), lambda: None, lambda *_args: None,
            )

    if mismatch:
        message = "saved campaign" if mismatch == "thinking" else "between thinking settings"
        with pytest.raises(ValueError, match=message):
            run()
        assert not attempts
        return

    run()
    assert attempts == [(tmp_path / "journey",)] * 2
    assert sleeps == [runner.RETRY_INTERVAL]
    assert sorted(health_checks) == sorted([runner.endpoint(port) for port in ports] * 2)
    assert set(saved["thinking"]["test-model"]) == {"11435", "11437", "11438"}


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS sandbox profile")
def test_benchmark_sandbox_blocks_files_outside_public_workspace(tmp_path):
    probe = subprocess.run(
        [str(SANDBOX), "-p", "(version 1) (allow default)", "/usr/bin/true"],
        capture_output=True, timeout=5,
    )
    if probe.returncode:
        pytest.skip("sandbox-exec cannot start inside this environment")
    public = tmp_path / "public"
    public.mkdir()
    python = subprocess.run(
        sandbox_command(
            [sys.executable, "-I", "-B", "-c", "import pytest"],
            readable=(public,), writable=(public,), loopback=True,
        ),
        cwd=public, capture_output=True, text=True, timeout=5,
    )
    assert python.returncode == 0, python.stderr
    permitted = public / "test_public.py"
    private = tmp_path / "hidden_tests"
    permitted.write_text("public")
    private.write_text("private")
    for path, expected in ((permitted, 0), (private, 1)):
        run = subprocess.run(
            sandbox_command(["/bin/cat", str(path)], readable=(public,)),
            capture_output=True, timeout=5,
        )
        assert run.returncode == expected
