from benchmarks.evaluator.measurement import correctness, model_measurement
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
