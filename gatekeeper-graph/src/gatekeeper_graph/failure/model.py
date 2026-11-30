"""A tool-free repair proposer using the configured Ollama endpoint."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from gatekeeper_graph.benchmark import Edit
from gatekeeper_graph.failure.runner import execute
from gatekeeper_graph.llm.config import LLMConfig, load_config
from gatekeeper_graph.memory.opencode import DEFAULT_MODEL, DEFAULT_URL


def tunnel_port(base_url: str) -> int:
    endpoint = urlsplit(base_url)
    port = endpoint.port
    if (
        endpoint.scheme != "http"
        or endpoint.netloc not in {"127.0.0.1:11435", "127.0.0.1:11436"}
        or port is None
        or endpoint.path not in {"", "/", "/v1", "/v1/"}
        or endpoint.query
        or endpoint.fragment
    ):
        raise ValueError("select the Ollama SSH forward at 127.0.0.1:11435 or :11436")
    return port


def _require_ssh_listener(port: int) -> None:
    lsof = shutil.which("lsof", path=os.defpath + ":/usr/sbin")
    if lsof is None:
        raise ValueError("lsof is required to verify the Ollama SSH listener")
    result = subprocess.run(
        [lsof, "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fcn"],
        capture_output=True,
        text=True,
        timeout=4,
        check=False,
    )
    owner = ""
    listeners = []
    for line in result.stdout.splitlines():
        if line.startswith("c"):
            owner = line[1:]
        if line in {f"n127.0.0.1:{port}", f"n*:{port}"}:
            listeners.append(owner)
    if result.returncode or listeners != ["ssh"]:
        raise ValueError(f"port {port} has no dedicated SSH listener")


def propose(
    workspace: Path,
    evidence: dict[str, Any],
    timeout: float,
    tokens: int,
) -> dict[str, Any]:
    config = load_config()
    if config.provider not in {"ollama_http", "langchain_ollama"}:
        raise ValueError("failure repair requires a local Ollama provider")
    defaults = LLMConfig()
    base_url = (
        os.environ.get("GATEKEEPER_LLM_BASE_URL")
        or os.environ.get("GATEKEEPER_PROVIDER_URL")
        or os.environ.get("OLLAMA_HOST")
        or (config.base_url if config.base_url != defaults.base_url else DEFAULT_URL)
    )
    port = tunnel_port(base_url)
    config.base_url = f"http://127.0.0.1:{port}"
    name = (
        os.environ.get("GATEKEEPER_LLM_MODEL")
        or os.environ.get("GATEKEEPER_MODEL")
        or (config.model if config.model != defaults.model else DEFAULT_MODEL)
    )
    config.model = name.removeprefix("ollama/")
    # Reserve generation tokens independently of the input and wall-clock cap.
    output = min(config.num_predict, 512, tokens // 3)
    context = min(config.num_ctx, tokens - output)
    if output < 32 or context < 128:
        raise ValueError("model token budget is too small")
    config = config.model_copy(
        update={
            "num_ctx": context,
            "num_predict": output,
            "timeout_s": timeout,
            "retries": 0,
        }
    )
    paths = list(
        dict.fromkeys(path for candidate in evidence["ranking"] for path in candidate["paths"])
    )
    header = (
        "Repair this public failure in production Python source. Return JSON only with "
        'this shape: {"edits":[{"file":"relative.py","old":"unique exact snippet",'
        '"new":"replacement"}]}. Use the smallest source edit. Keep public tests intact.\n'
    )
    capacity = max(0, context * 2 - len(header.encode()) - 64)
    symptom_bytes = min(capacity // 4, 1500)
    output_text = evidence["failure"]["reproduction"]["output"].encode()
    symptom = output_text[-symptom_bytes:] if symptom_bytes else b""
    prompt = header + symptom.decode(errors="ignore") + "\n"
    for probe in evidence.get("probes", []):
        outcome = {"positive": "passed", "negative": "same failure"}.get(
            probe["outcome"],
            "inconclusive",
        )
        line = f"Public failure check after changing only {probe['path']}: {outcome}.\n"
        if len((prompt + line).encode()) <= context - 64:
            prompt += line
    for path in paths:
        source = (workspace / path).read_text(errors="replace")
        part = f"\nFILE {path}\n{source}\n"
        if len((prompt + part).encode()) <= context * 2 - 64:
            prompt += part
    if "\nFILE " not in prompt:
        raise ValueError("no ranked public source fits the model input budget")
    payload = {"config": config.model_dump(), "prompt": prompt}
    process = execute(
        [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--worker"],
        workspace,
        {"PATH": os.defpath},
        timeout,
        stdin=json.dumps(payload).encode(),
    )
    if process.error or process.returncode:
        return {
            "status": "timeout" if process.error == "timeout" else "transport_error",
            "tokens": None,
            "edits": [],
            "endpoint": config.base_url,
            "model": config.model,
        }
    return {**json.loads(process.output), "endpoint": config.base_url, "model": config.model}


def _worker() -> None:
    from pydantic import BaseModel, ConfigDict, Field, ValidationError

    from gatekeeper_graph.llm.errors import LLMUnavailable
    from gatekeeper_graph.llm.ollama_http import OllamaHttpClient

    class Proposal(BaseModel):
        model_config = ConfigDict(extra="forbid")
        edits: list[Edit] = Field(min_length=1, max_length=8)

    payload = json.load(sys.stdin)
    config = LLMConfig.model_validate(payload["config"])
    try:
        _require_ssh_listener(tunnel_port(config.base_url))
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(
            json.dumps(
                {"status": "transport_error", "detail": str(exc), "tokens": None, "edits": []}
            )
        )
        return
    thinking_model = config.model.partition(":")[0] in {"qwen3", "bonsai-2"}
    try:
        raw, stats = OllamaHttpClient(
            config, think=False if thinking_model else None
        ).generate_text(
            "You repair public application failures. Output one JSON object.",
            payload["prompt"],
            schema=Proposal,
        )
    except (LLMUnavailable, ValueError):
        print(json.dumps({"status": "transport_error", "tokens": None, "edits": []}))
        return
    tokens = (
        stats.prompt_tokens + stats.output_tokens
        if stats.prompt_tokens is not None and stats.output_tokens is not None
        else None
    )
    try:
        edits = Proposal.model_validate_json(
            raw.strip().removeprefix("```json").removesuffix("```")
        )
        result: dict[str, Any] = {"status": "proposed", **edits.model_dump()}
    except ValidationError:
        result = {"status": "invalid_model_output", "edits": []}
    print(json.dumps({**result, "tokens": tokens, "usage": stats.model_dump()}))


if __name__ == "__main__" and sys.argv[1:] == ["--worker"]:
    _worker()
