"""Tool-free repair proposals using ranked source and observed failures."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from gatekeeper_graph.benchmark import Edit
from gatekeeper_graph.context.budget import source_snippet
from gatekeeper_graph.failure.evidence import UNDEFINED_NAME
from gatekeeper_graph.failure.runner import OUTPUT_BYTES, execute
from gatekeeper_graph.llm.config import LLMConfig, load_config
from gatekeeper_graph.memory.opencode import DEFAULT_MODEL, DEFAULT_URL

_TRACE_PROMPT_BYTES = 12_000
_FULL_SOURCE_BYTES = 4_096
_REPAIR_INSTRUCTIONS = "You repair public application failures. Output one JSON object."
_ISSUE_METADATA = {
    "environment",
    "environment details",
    "environment information",
    "installed versions",
    "relevant environment information",
    "system information",
    "version information",
    "versions",
}
_ISSUE_LOGS = {"log output", "relevant log output", "stack trace", "traceback"}
_MARKDOWN_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_MARKDOWN_HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edits: list[Edit] = Field(min_length=1, max_length=8)


def tunnel_port(base_url: str, *, allowed_port: int | None = None) -> int:
    endpoint = urlsplit(base_url)
    port = endpoint.port
    allowed = (11435, 11436) if allowed_port is None else (allowed_port,)
    if (
        endpoint.scheme != "http"
        or port is None
        or port == 0
        or port not in allowed
        or endpoint.netloc != f"127.0.0.1:{port}"
        or endpoint.path not in {"", "/", "/v1", "/v1/"}
        or endpoint.query
        or endpoint.fragment
    ):
        endpoints = " or ".join(f"127.0.0.1:{item}" for item in allowed)
        raise ValueError(f"select the Ollama SSH forward at {endpoints}")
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


def task_context(text: str, *, max_bytes: int | None = None, local_trace: bool = False) -> str:
    """Keep issue sections intact and give local traces priority over reported logs."""
    sections: list[tuple[str, list[str]]] = [("", [])]
    skipped_level = None
    fence = ""
    for line in text.splitlines():
        if marker := _MARKDOWN_FENCE.match(line):
            delimiter, suffix = marker.groups()
            if not fence:
                fence = delimiter
            elif delimiter.startswith(fence) and not suffix.strip():
                fence = ""
        elif not fence and (heading := _MARKDOWN_HEADING.match(line)):
            level = len(heading[1])
            if skipped_level is not None and level <= skipped_level:
                skipped_level = None
            if skipped_level is None:
                name = heading[2].strip(" ?:").casefold()
                if name in _ISSUE_METADATA:
                    skipped_level = level
                else:
                    sections.append((name, []))
        if skipped_level is None and (fence or line.strip() != "_No response_"):
            sections[-1][1].append(line)
    if max_bytes is None:
        return "\n".join(line for _, lines in sections for line in lines).strip()

    if local_trace:
        sections.sort(key=lambda section: section[0] in _ISSUE_LOGS)
    selected = []
    for name, lines in sections:
        section = "\n".join(lines).strip()
        if not name and len(section.encode()) > max_bytes:
            # Free-form prompts often put the request before a multi-paragraph explanation.
            opening = section.split("\n\n", 1)[0]
            if not any(_MARKDOWN_FENCE.match(line) for line in opening.splitlines()):
                section = opening
        cost = len(section.encode()) + (2 if selected else 0)
        if section and cost <= max_bytes:
            selected.append(section)
            max_bytes -= cost
    return "\n\n".join(selected)


def _retry_feedback(evidence: dict[str, Any]) -> str:
    attempts = evidence.get("model_attempts") or []
    if not attempts:
        return ""
    last = attempts[-1]
    if last.get("status") == "invalid_model_output":
        return (
            "The previous response failed JSON validation. Return one complete JSON object "
            "with short, unique source snippets and their replacements.\n"
        )
    if last.get("status") == "invalid_model_edit":
        return (
            "The previous edit did not apply. Copy each old snippet exactly from the "
            "original source and make sure it occurs only once in the file.\n"
        )
    verification = evidence.get("verification") or {}
    if last.get("verification_status") == "rejected":
        failure = (verification.get("original") or {}).get("status")
        checks = "regressions" if failure == "passed" else "original"
        output = (verification.get(checks) or {}).get("output", "")
        missing = UNDEFINED_NAME.search(output)
        guidance = (
            f"{missing[0]} in the prior patch. Preserve the working parts "
            "of the prior edit and return the complete repair, including a valid import or "
            "binding in scope for any new name. Follow the file's runtime import patterns.\n"
            if missing
            else ""
        )
        diff = (evidence.get("proposal") or {}).get("diff", "")
        changed_lines = "\n".join(
            line
            for line in diff.splitlines()
            if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
        )
        return (
            f"The previous proposal failed verification at {checks}. "
            "Use the original FILE excerpts for every old snippet. Preserve unaffected behavior.\n"
            f"{guidance}"
            f"Verification output\n{output[-950:]}\n"
            f"Rejected changes\n{changed_lines[:360]}\n"
        )
    return ""


def _runtime_imports(path: str, source: str) -> str:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return ""
    lines = source.splitlines()
    imports = []
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            statement = "\n".join(lines[node.lineno - 1 : node.end_lineno])
            if len(("\n".join(imports) + statement).encode()) > 1_200:
                break
            imports.append(statement)
    return f"\nFILE {path} (module imports)\n" + "\n".join(imports) + "\n" if imports else ""


def _add_ranked_source(
    workspace: Path, paths: list[str], evidence: dict[str, Any], prompt: str, limit: int
) -> str:
    locations: dict[str, list[int]] = defaultdict(list)
    for frame in [*evidence["failure"].get("frames", []), *evidence.get("retry_frames", [])]:
        if frame["line"] > 0 and frame["line"] not in locations[frame["path"]]:
            locations[frame["path"]].append(frame["line"])
    sites: dict[str, list[dict[str, Any]]] = defaultdict(list)
    graph = evidence.get("diagnosis_graph") or {}
    if paths:
        for site in graph.get("callable_sites", []):
            sites[site["path"]].append(site)
    traced = [path for path in paths if path in locations]
    if traced:
        limit = min(limit, _TRACE_PROMPT_BYTES)

    focused = {*traced, *sites, *graph.get("prompt_seeds", [])}
    focused.update(
        probe["path"] for probe in evidence.get("probes", []) if probe["outcome"] == "positive"
    )
    has_source = False
    retry_paths = {frame["path"] for frame in evidence.get("retry_frames", [])}
    include_imports = bool(UNDEFINED_NAME.search(prompt))
    for path in dict.fromkeys([*traced, *sites, *paths]):
        if traced and sites and has_source and path not in focused:
            continue
        source = (workspace / path).read_text(errors="replace")
        parts = [f"\nFILE {path}\n{source}\n"]
        if (path in locations or path in sites) and len(source.encode()) > _FULL_SOURCE_BYTES:
            excerpts = []
            ranges = [(max(1, line - 24), line + 15) for line in reversed(locations[path][-3:])]
            ranges.extend((site["start"], site["end"]) for site in sites[path])
            for start, end in dict.fromkeys(ranges):
                span = source_snippet(workspace, path, start, end)
                if span is not None:
                    excerpts.append(f"\nFILE {path} (lines {span.start}-{span.end})\n{span.text}\n")
            parts = excerpts or parts
            if (
                include_imports
                and path in retry_paths
                and (imports := _runtime_imports(path, source))
            ):
                parts.append(imports)
        for part in parts:
            if len((prompt + part).encode()) <= limit:
                prompt += part
                has_source = True
    return prompt


def proposal_prompt(workspace: Path, evidence: dict[str, Any], context: int) -> str:
    paths = list(
        dict.fromkeys(path for candidate in evidence["ranking"] for path in candidate["paths"])
    )
    header = (
        "Repair this public failure in production Python source. Return JSON only with "
        'this shape: {"edits":[{"file":"relative.py","old":"unique exact snippet",'
        '"new":"replacement"}]}. Keep public tests intact. '
        "Check that every newly referenced name is bound where it is used. Include any required "
        "runtime imports in the same edit set.\n"
    )
    limit = context * 2 - 64
    frames = evidence["failure"].get("frames", [])
    if frames or evidence.get("retry_frames"):
        limit = min(limit, _TRACE_PROMPT_BYTES)
    capacity = max(0, limit - len(header.encode()))
    detail_bytes = min(1800, capacity // 5)
    symptom_bytes = min(capacity // 4, 1500)
    output_text = evidence["failure"]["reproduction"]["output"].encode()
    symptom = output_text[-symptom_bytes:] if symptom_bytes else b""
    prompt = header + symptom.decode(errors="ignore") + "\n"
    issue = task_context(
        evidence.get("task_prompt", ""), max_bytes=detail_bytes, local_trace=bool(frames)
    )
    if issue:
        prompt += f"\nTask description\n{issue}\n"
    for probe in evidence.get("probes", []):
        outcome = {"positive": "passed", "negative": "same failure"}.get(
            probe["outcome"],
            "inconclusive",
        )
        line = f"Public failure check after changing only {probe['path']}: {outcome}.\n"
        if len((prompt + line).encode()) <= context - 64:
            prompt += line
    feedback = _retry_feedback(evidence)
    # Leave space for source even when a retry carries verification output.
    prompt += feedback[: min(1500, capacity // 5)]
    signatures = ""
    for site in (evidence.get("diagnosis_graph") or {}).get("callable_sites", []):
        if signature := site.get("signature"):
            label = f"{site['receiver']}.{site['method']}"
            line = f"{label}{signature} [{site['path']}:{site['start']}]\n"
            if len((signatures + line).encode()) <= detail_bytes:
                signatures += line
    if signatures:
        prompt += f"\nRelevant callable signatures\n{signatures}"
    prompt = _add_ranked_source(workspace, paths, evidence, prompt, limit)
    if "\nFILE " not in prompt:
        raise ValueError("no ranked public source fits the model input budget")
    return prompt


def propose(
    workspace: Path,
    evidence: dict[str, Any],
    timeout: float,
    tokens: int,
    *,
    thinking: bool | str | None = None,
    ssh_port: int | None = None,
    request_log: Path | None = None,
    remaining: Callable[[], float] | None = None,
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
    port = tunnel_port(base_url, allowed_port=ssh_port)
    config.base_url = f"http://127.0.0.1:{port}"
    name = (
        os.environ.get("GATEKEEPER_LLM_MODEL")
        or os.environ.get("GATEKEEPER_MODEL")
        or (config.model if config.model != defaults.model else DEFAULT_MODEL)
    )
    config.model = name.removeprefix("ollama/")
    # Reserve generation tokens independently of the input and wall-clock cap.
    output = min(config.num_predict, tokens // 3) if tokens else config.num_predict
    context = min(config.num_ctx, tokens - output) if tokens else config.num_ctx
    if (output < 32 and (tokens or output != -1)) or context < 128:
        raise ValueError("model token budget is too small")
    config = config.model_copy(
        update={
            "num_ctx": context,
            "num_predict": output,
            "timeout_s": timeout,
            "retries": 0,
        }
    )
    payload = {
        "config": config.model_dump(),
        "prompt": proposal_prompt(workspace, evidence, context),
        "thinking": thinking,
        "ssh_port": ssh_port,
    }
    if request_log is not None:
        payload["request_log"] = str(request_log)
        payload["request_id"] = len(evidence["model_attempts"]) + 1
    if remaining is not None:
        timeout = min(timeout, remaining())
    process = execute(
        [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--worker"],
        workspace,
        {"PATH": os.defpath},
        timeout,
        stdin=json.dumps(payload).encode(),
        output_limit=max(OUTPUT_BYTES, (context if output == -1 else output) * 32),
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


def propose_openai(
    workspace: Path,
    evidence: dict[str, Any],
    timeout: float,
    tokens: int,
    *,
    model: str,
    effort: str,
    context: int,
    prompt_log: Path,
) -> dict[str, Any]:
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise ValueError("Set OPENAI_API_KEY for standalone OpenAI repair proposals")
    output = tokens // 3 if tokens else None
    if output is not None:
        context = min(context, tokens - output)
        if output < 32 or context < 128:
            raise ValueError("model token budget is too small")
    prompt = proposal_prompt(workspace, evidence, context)
    prompt_log.write_text(prompt, encoding="utf-8")
    payload: dict[str, Any] = {
        "model": model,
        "reasoning": {"effort": effort},
        "instructions": _REPAIR_INSTRUCTIONS,
        "input": prompt,
        "store": False,
        "text": {
            "format": {
                "type": "json_schema",
                "name": "repair_proposal",
                "strict": True,
                "schema": Proposal.model_json_schema(),
            }
        },
    }
    if output is not None:
        payload["max_output_tokens"] = output
    process = execute(
        [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--openai-worker"],
        workspace,
        {"PATH": os.defpath, "OPENAI_API_KEY": key},
        timeout,
        stdin=json.dumps(payload).encode(),
        output_limit=max(OUTPUT_BYTES, context * 32),
    )
    metadata = {"endpoint": OPENAI_RESPONSES_URL, "model": model, "reasoning_effort": effort}
    if process.error or process.returncode:
        status = "timeout" if process.error == "timeout" else "transport_error"
        return {**metadata, "status": status, "tokens": None, "edits": []}
    return {**json.loads(process.output), **metadata}


def _parse_proposal(raw: str, output_limit: int | None) -> dict[str, Any]:
    try:
        edits = Proposal.model_validate_json(
            raw.strip().removeprefix("```json").removesuffix("```")
        )
        return {"status": "proposed", **edits.model_dump()}
    except ValidationError as exc:
        return {
            "status": "invalid_model_output",
            "edits": [],
            "raw_output": raw,
            "validation_errors": exc.errors(
                include_input=False, include_context=False, include_url=False
            ),
            "output_token_limit": output_limit,
        }


def _openai_worker() -> None:
    payload = json.load(sys.stdin)
    try:
        with httpx.Client(trust_env=False) as client:
            response = client.post(
                OPENAI_RESPONSES_URL,
                headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
                json=payload,
                timeout=None,
            )
            response.raise_for_status()
            data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        detail = (
            f"OpenAI API returned HTTP {exc.response.status_code}"
            if isinstance(exc, httpx.HTTPStatusError)
            else type(exc).__name__
        )
        print(
            json.dumps({"status": "transport_error", "detail": detail, "tokens": None, "edits": []})
        )
        return

    usage = data.get("usage") or {}
    stats = {
        "prompt_tokens": usage.get("input_tokens"),
        "cached_input_tokens": (usage.get("input_tokens_details") or {}).get("cached_tokens"),
        "output_tokens": usage.get("output_tokens"),
    }
    raw = "".join(
        part["text"]
        for item in data.get("output", [])
        if item["type"] == "message"
        for part in item.get("content", [])
        if part["type"] == "output_text"
    )
    result = _parse_proposal(raw, payload.get("max_output_tokens"))
    if data.get("status") != "completed":
        result = {
            "status": "invalid_model_output",
            "edits": [],
            "raw_output": raw,
            "detail": (data.get("incomplete_details") or {}).get("reason") or data.get("status"),
        }
    print(json.dumps({**result, "tokens": usage.get("total_tokens"), "usage": stats}))


def _worker() -> None:
    from gatekeeper_graph.llm.errors import LLMUnavailable
    from gatekeeper_graph.llm.ollama_http import OllamaHttpClient

    payload = json.load(sys.stdin)
    config = LLMConfig.model_validate(payload["config"])
    try:
        port = tunnel_port(config.base_url, allowed_port=payload.get("ssh_port"))
        _require_ssh_listener(port)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(
            json.dumps(
                {"status": "transport_error", "detail": str(exc), "tokens": None, "edits": []}
            )
        )
        return
    thinking = payload.get("thinking")
    if thinking is None and config.model.partition(":")[0] in {"qwen3", "bonsai-2"}:
        thinking = False

    def observe(kind: str, data: dict[str, Any]) -> None:
        with Path(payload["request_log"]).open("a", encoding="utf-8") as log:
            log.write(
                json.dumps(
                    {
                        "type": kind,
                        "id": payload["request_id"],
                        "kind": "primary",
                        **data,
                    }
                )
                + "\n"
            )

    try:
        raw, stats = OllamaHttpClient(
            config, think=thinking, observe=observe if "request_log" in payload else None
        ).generate_text(
            _REPAIR_INSTRUCTIONS,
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
    result = _parse_proposal(raw, config.num_predict)
    print(json.dumps({**result, "tokens": tokens, "usage": stats.model_dump()}))


if __name__ == "__main__" and sys.argv[1:] == ["--worker"]:
    _worker()
elif __name__ == "__main__" and sys.argv[1:] == ["--openai-worker"]:
    _openai_worker()
