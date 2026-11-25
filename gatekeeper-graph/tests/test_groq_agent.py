"""Groq proposals receive equal source access and preserve reported usage."""

from argparse import Namespace
from pathlib import Path

import pytest

from gatekeeper_graph.benchmark import Answer, Edit, _agent
from gatekeeper_graph.llm.config import LLMConfig
from gatekeeper_graph.llm.stats import CallStats


@pytest.mark.parametrize("injected", [False, True])
def test_groq_proposer_snapshot_and_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, injected: bool
) -> None:
    root, baseline, work = tmp_path / "app", tmp_path / "healthy", tmp_path / "work"
    (root / "src/nested").mkdir(parents=True)
    (baseline / "src/nested").mkdir(parents=True)
    (root / "src/nested/calc.mjs").write_text("export const value = 2;")
    (baseline / "src/nested/calc.mjs").write_text("export const value = 1;")
    (root / "DESIGN.md").write_text("The value must be one.")
    (root / ".env").write_text("GROQ_API_KEY=not-for-the-prompt")
    calls = []

    class Client:
        def generate_structured(self, system, user, schema):
            assert schema is Answer
            calls.append(user)
            return Answer(
                candidates=("src/nested/calc.mjs#value",),
                explanation="Restore value",
                edits=(Edit(file="src/nested/calc.mjs", old="2", new="1"),),
            ), CallStats(
                backend="langchain_groq",
                model="qwen/example",
                prompt_tokens=13,
                output_tokens=7,
                total_ms=10,
                load_ms=None,
                retries=0,
            )

    def factory(config: LLMConfig):
        assert not injected
        assert config.model == "qwen/example"
        assert config.num_predict == 512 and config.timeout_s == 20 and config.retries == 0
        return Client()

    monkeypatch.setattr("gatekeeper_graph.llm.factory.make_client", factory)
    response = _agent(
        root,
        "Fix value",
        work,
        Namespace(
            agent_provider="groq",
            agent_model="qwen/example",
            max_output_tokens=512,
            timeout=20,
            baseline=baseline,
            api_client=Client() if injected else None,
        ),
    )
    assert response.usage == {"input_tokens": 13, "output_tokens": 7}
    assert "src/nested/calc.mjs" in calls[0]
    assert "export const value = 1;" in calls[0]
    assert "The value must be one." in calls[0]
    assert "not-for-the-prompt" not in calls[0]
    assert (work / "answer.json").is_file() and (work / "usage.json").is_file()
