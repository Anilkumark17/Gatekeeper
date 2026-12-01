import json

from benchmarks import run_realisticeditbench_parallel_audited as audited
from benchmarks.run_synthetic_pipeline import stage_usage, write_json


def test_campaign_reuses_finished_stages_and_schedules_only_eligible_prefixes(
    tmp_path, monkeypatch
):
    key = "example__project-pull-1"
    name = "fixture:latest"
    first, second = audited.endpoint(11435), audited.endpoint(11436)
    manifest = {
        "models": [name],
        "thinking_modes": [False],
        "arms": ["opencode"],
        "trials": 1,
        "inputs": {key: {"sha256": "pinned"}},
        "ports": [11435, 11436],
        "model_identity": {
            name: {
                "no-thinking": {
                    "11435": {"endpoint": first},
                    "11436": {"endpoint": second},
                }
            }
        },
    }
    audits = {
        key: {
            "status": "checked",
            "stages": [
                {"prior_edits": 0, "status": "eligible"},
                {"prior_edits": 1, "status": "baseline_passes"},
                {"prior_edits": 2, "status": "invalid_python"},
                {"prior_edits": 3, "status": "eligible"},
            ],
        }
    }
    jobs = audited.stage_jobs(tmp_path, manifest, audits, name, False)
    assert [stage.name for stage in jobs] == ["stage_01", "stage_04"]
    finished, outstanding = jobs

    def save(stage, job, url):
        stage.mkdir(parents=True)
        write_json(
            stage / "result.json",
            {
                **job,
                "model": name,
                "stage": stage.name,
                "thinking": False,
                "endpoint": url,
                "input_sha256": "pinned",
                "reproducer_kind": "target",
                "benchmark_verdict": "resolved",
                "all_suites_passed": True,
                "public_passed": True,
                "stage_hidden_passed": True,
                "repair_seconds": 1,
                "termination_reason": "verified",
                "usage": stage_usage(stage, {}, "opencode"),
            },
        )

    save(finished, jobs[finished], first)

    def run_configuration(
        ctx, probes, out, config, model, thinking, pending, plan, worker, complete, lock
    ):
        assert pending == {outstanding: jobs[outstanding]}
        save(outstanding, jobs[outstanding], second)
        complete(outstanding, jobs[outstanding] | {"port": 11436})

    monkeypatch.setattr(audited, "run_configuration", run_configuration)
    audited.run_campaign(tmp_path, manifest, audits, worker=None, lock=None)
    rows = json.loads((tmp_path / "results.json").read_text())
    assert [(row["prior_edits"], row["endpoint"]) for row in rows] == [
        (0, first),
        (3, second),
    ]
    assert f"| {key} | 2 | 1 | 1 | — |" in (tmp_path / "comparison.md").read_text()
