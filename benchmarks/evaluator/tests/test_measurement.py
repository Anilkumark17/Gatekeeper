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


def test_ollama_preflight_only_fetches_metadata(monkeypatch):
    from benchmarks import run_synthetic_parallel as runner

    client = httpx.Client
    name = "bonsai-2:27b"
    seen = []
    responses = {
        ("GET", "/api/tags"): {"models": [{"name": name, "digest": "test-digest"}]},
        ("GET", "/api/version"): {"version": "test-version"},
        ("POST", "/api/show"): {
            "parameters": "num_ctx 32768",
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
    identity = runner.model_identity(name, "http://127.0.0.1:11435", False)
    assert identity["digest"] == "test-digest"
    assert identity["native_think"] is False
    assert seen == list(responses)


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
