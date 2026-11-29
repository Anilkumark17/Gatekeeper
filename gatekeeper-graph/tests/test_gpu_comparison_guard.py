"""A resumed GPU study must reject CPU fallback before another scored trial."""

import importlib
import json
from pathlib import Path

import pytest


def load(monkeypatch):
    directory = Path(__file__).resolve().parents[1] / "benchmarks/focused"
    monkeypatch.syspath_prepend(str(directory))
    module = importlib.import_module("ollama_compare")
    protocol = json.loads((directory / "ollama-protocol.json").read_text())
    placement = json.loads((directory / "ollama-results-2026-11-29/placement.json").read_text())
    return module, protocol, placement


def test_recorded_full_gpu_placement_is_accepted(monkeypatch):
    module, protocol, placement = load(monkeypatch)
    module.require_gpu(placement, protocol)


@pytest.mark.parametrize("change", ["cpu", "partial", "context", "digest", "unloaded"])
def test_changed_execution_conditions_are_rejected(monkeypatch, change):
    module, protocol, placement = load(monkeypatch)
    model = placement["models"][0]
    if change in {"cpu", "partial"}:
        model["size_vram"] = 0 if change == "cpu" else model["size"] // 2
    elif change == "context":
        model["context_length"] = 4096
    elif change == "digest":
        model["digest"] = "different"
    else:
        placement["models"] = []
    with pytest.raises(ValueError):
        module.require_gpu(placement, protocol)
