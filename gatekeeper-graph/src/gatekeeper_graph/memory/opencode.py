"""OpenCode 2.2.5 session adapter for graph-only, hybrid, and native turns."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import ipaddress
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from gatekeeper_graph.memory.runner import cost, run_native, sample
from gatekeeper_graph.memory.settings import SCHEMA_VERSION, Budget, memory_path

if TYPE_CHECKING:
    from gatekeeper_graph.memory.graph import Memory

OPENCODE_VERSION = "2.2.5"
DEFAULT_MODEL = "ollama/qwen3:14b-8k"
DEFAULT_URL = "http://127.0.0.1:11435/v1"
_PLUGIN = files(__package__).joinpath("opencode.mjs")


@dataclass(frozen=True)
class OpenCodeConfig:
    binary: str = "opencode"
    base_url: str = DEFAULT_URL
    model: str = DEFAULT_MODEL
    context_limit: int = 8192
    output_limit: int = 2048
    timeout: float = 360
    temperature: float | None = None
    seed: int | None = None
    turn_tokens: int = 0
    retries: int = 2
    free_model: bool = False
    normalize_text_tools: bool = False
    thinking: bool | None = None
    omit_request_token_limit: bool = False
    enforce_ollama_request: bool = False

    def __post_init__(self) -> None:
        url = urlsplit(self.base_url)
        host = url.hostname
        if self.free_model:
            provider, _, model = self.model.partition("/")
            if (
                self.base_url != "https://opencode.ai"
                or provider != "opencode"
                or not (model.endswith("-free") or model == "big-pickle")
            ):
                raise ValueError("Choose a free OpenCode catalog model at https://opencode.ai")
        elif host != "localhost":
            try:
                ip = ipaddress.ip_address(host or "")
            except ValueError as exc:
                raise ValueError("use a loopback or private provider IP or SSH forward") from exc
            if not ((ip.is_loopback or ip.is_private) and not ip.is_unspecified):
                raise ValueError("the OpenCode provider must be a loopback or private address")
        if (
            url.scheme not in {"http", "https"}
            or url.username
            or url.query
            or url.fragment
            or not all(self.model.partition("/")[::2])
            or "#" in self.model
            or self.model.count("/") != 1
        ):
            raise ValueError("invalid local provider URL or provider/model ID")
        if not 0 < self.output_limit < self.context_limit or not self.timeout > 0:
            raise ValueError("set positive timeout and model output smaller than its context")
        if min(self.retries, self.turn_tokens) < 0:
            raise ValueError("retry and turn-token limits must be nonnegative")
        if self.temperature is not None and not 0 <= self.temperature <= 2:
            raise ValueError("temperature must be in [0, 2]")

    def native_config(self, plugin: Path) -> dict[str, Any]:
        provider, model = self.model.split("/", 1)
        config: dict[str, Any] = {
            "model": self.model,
            "small_model": self.model,
            "update": "disable",
            "plugins": [str(plugin)],
            "policies": [
                {"action": "provider.use", "resource": "*", "effect": "deny"},
                {"action": "provider.use", "resource": provider, "effect": "allow"},
            ],
            "providers": {
                provider: {
                    "package": "@opencode/ai/providers/openai-compatible",
                    "name": "Local model",
                    "settings": {"baseURL": self.base_url},
                    "models": {
                        model: {
                            "name": model,
                            "limit": {
                                "context": self.context_limit,
                                "output": self.output_limit,
                            },
                        }
                    },
                },
            },
        }
        if self.free_model:
            del config["providers"]
            config["policies"].extend(
                {"action": "tool.use", "resource": resource, "effect": "deny"}
                for resource in ("external_directory:*", "webfetch:*", "websearch:*", "subagent:*")
            )
        return config


def default_store() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "gatekeeper"


def add_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--opencode-bin", default=shutil.which("opencode") or "opencode")
    parser.add_argument(
        "--base-url", default=os.environ.get("GATEKEEPER_PROVIDER_URL", DEFAULT_URL)
    )
    parser.add_argument("--model", default=os.environ.get("GATEKEEPER_MODEL", DEFAULT_MODEL))
    parser.add_argument("--free-model", action="store_true", help="use a signed-out OpenCode model")
    parser.add_argument("--context-limit", type=int, default=8192)
    parser.add_argument("--output-limit", type=int, default=2048)
    parser.add_argument("--timeout", type=float, default=360)
    parser.add_argument("--temperature", type=float)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--turn-tokens", type=int, default=0)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--components", type=int, default=24)
    parser.add_argument("--expand-files", type=int, default=20)
    parser.add_argument("--retrieval-depth", type=int, default=2)
    parser.add_argument("--retrieval-nodes", type=int, default=24)
    parser.add_argument("--memory-tokens", type=int, default=650)


def options(args: argparse.Namespace) -> tuple[OpenCodeConfig, Budget]:
    config = OpenCodeConfig(
        args.opencode_bin,
        "https://opencode.ai"
        if args.free_model and args.base_url == DEFAULT_URL
        else args.base_url,
        args.model,
        args.context_limit,
        args.output_limit,
        args.timeout,
        args.temperature,
        args.seed,
        args.turn_tokens,
        args.retries,
        args.free_model,
    )
    token_limit = min(args.memory_tokens, config.context_limit - config.output_limit)
    return config, Budget(
        args.components, args.expand_files, args.retrieval_depth, args.retrieval_nodes, token_limit
    )


class OpenCode:
    def __init__(
        self,
        workspace: Path,
        store: Path,
        run: str,
        mode: str,
        config: OpenCodeConfig,
        budget: Budget,
        *,
        auto: bool = False,
        trace_context: bool = False,
    ) -> None:
        if mode not in {"independent", "continued", "graph-only", "hybrid"}:
            raise ValueError(f"unknown OpenCode mode {mode}")
        self.root = workspace.resolve(strict=True)
        self.mode = mode
        self.config = config
        self.budget = budget
        self.auto = auto
        self.trace_context = trace_context
        self.run = f"{mode}:{run}"
        self.store_path = memory_path(store.resolve(), self.root, self.run)
        self.directory = self.store_path.parent
        self.memory: Memory | None = None
        if mode in {"graph-only", "hybrid"}:
            from gatekeeper_graph.memory.graph import Memory

            self.memory = Memory(self.store_path, self.root, self.run)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.session_file = self.directory / "session"
        self.verified = False

    def _environment(self, folder: Path, context: str) -> dict[str, str]:
        plugin = folder / "plugin"
        plugin.mkdir()
        (plugin / "index.js").write_bytes(_PLUGIN.read_bytes())
        provider, model = self.config.model.split("/", 1)
        context_settings = {
            "context": context,
            "traceContext": self.trace_context,
            "normalizeTextTools": self.config.normalize_text_tools,
            "logPath": str(folder / "hooks.ndjson"),
            "provider": provider,
            "model": model,
            "endpoint": self.config.base_url,
            "temperature": self.config.temperature,
            "seed": self.config.seed,
            "retries": self.config.retries,
            "turnTokens": self.config.turn_tokens,
            "thinking": self.config.thinking,
            "omitRequestTokenLimit": self.config.omit_request_token_limit,
            "ollamaOutputLimit": self.config.output_limit if self.config.enforce_ollama_request else None,
        }
        env = os.environ.copy()
        for name in (
            "OPENCODE_CONFIG",
            "OPENCODE_CONFIG_DIR",
            "OPENCODE_SERVER",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "http_proxy",
            "https_proxy",
            "all_proxy",
        ):
            env.pop(name, None)
        env.update(
            PWD=str(self.root),
            XDG_CONFIG_HOME=str(self.directory / "config"),
            XDG_DATA_HOME=str(self.directory / "data"),
            XDG_CACHE_HOME=str(self.directory / "cache"),
            XDG_STATE_HOME=str(self.directory / "state"),
            OPENCODE_DISABLE_MODELS_FETCH="1",
            OPENCODE_DISABLE_PROJECT_CONFIG="1",
            OPENCODE_CONFIG_CONTENT=json.dumps(self.config.native_config(plugin)),
            GATEKEEPER_TURN_CONFIG=json.dumps(context_settings),
        )
        if self.trace_context and not self.config.free_model:
            native = json.loads(env["OPENCODE_CONFIG_CONTENT"])
            native["policies"].extend(
                {"action": "tool.use", "resource": resource, "effect": "deny"}
                for resource in ("external_directory:*", "webfetch:*", "websearch:*", "subagent:*")
            )
            env["OPENCODE_CONFIG_CONTENT"] = json.dumps(native)
        if self.config.free_model:
            for name in (
                "OPENCODE_API_KEY",
                "OPENCODE_ZEN_API_KEY",
                "OPENCODE_DISABLE_FREE_MODELS",
                "OPENCODE_DISABLE_MODELS_FETCH",
            ):
                env.pop(name, None)
        return env

    def metadata(self) -> dict[str, Any]:
        revision = hashlib.sha256()
        source = files(__package__)
        for item in sorted(source.iterdir(), key=lambda item: item.name):
            if item.name.endswith((".py", ".mjs")):
                revision.update(item.name.encode())
                revision.update(item.read_bytes())
        config = {"model": asdict(self.config), "budget": asdict(self.budget), "mode": self.mode}
        return {
            **config,
            "revision": revision.hexdigest(),
            "schema_version": SCHEMA_VERSION,
            "config_revision": hashlib.sha256(
                json.dumps(config, sort_keys=True).encode()
            ).hexdigest(),
            "opencode_version": OPENCODE_VERSION,
            "run": self.run,
            "store": str(self.store_path) if self.memory is not None else None,
        }

    def turn(
        self, prompt: str, *, verbose: bool = True, deadline: float | None = None
    ) -> dict[str, Any]:
        if not prompt.strip():
            raise ValueError("OpenCode requires a nonempty prompt")
        with (self.directory / "turn.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return self._turn(prompt, verbose=verbose, deadline=deadline)

    def _turn(self, prompt: str, *, verbose: bool, deadline: float | None = None) -> dict[str, Any]:
        def remaining() -> float:
            available = self.config.timeout
            if deadline is not None:
                available = min(available, deadline - time.monotonic())
            if available <= 0:
                raise subprocess.TimeoutExpired(self.config.binary, self.config.timeout)
            return available

        graph: dict[str, Any] = {"status": "disabled", "extra_model_calls": []}
        with tempfile.TemporaryDirectory(prefix="turn-", dir=self.directory) as scratch:
            folder = Path(scratch)
            # Probe before opening a turn so a version failure leaves no pending task.
            env = self._environment(folder, "")
            if not self.verified:
                version = subprocess.check_output(
                    [self.config.binary, "--version"],
                    cwd=self.root,
                    env=env,
                    text=True,
                    timeout=min(15, remaining()),
                ).strip()
                if version not in {OPENCODE_VERSION, f"opencode v{OPENCODE_VERSION}"}:
                    raise ValueError(f"OpenCode {OPENCODE_VERSION} required (found {version})")
                self.verified = True
            prepared = None
            if self.memory is not None:
                from gatekeeper_graph.memory.turn import prepare

                before = sample()
                try:
                    prepared = prepare(self.memory, prompt, self.budget)
                    graph.update(status="prepared", retrieval=prepared.metrics)
                except (OSError, sqlite3.Error, ValueError) as exc:
                    graph.update(status="retrieval_failed", retrieval_error=str(exc))
                graph["retrieval_resources"] = cost(before)
            if prepared and prepared.context:
                settings = json.loads(env["GATEKEEPER_TURN_CONFIG"])
                settings["context"] = prepared.context
                env["GATEKEEPER_TURN_CONFIG"] = json.dumps(settings)

            cmd = [
                self.config.binary,
                "run",
                "--standalone",
                "--model",
                self.config.model,
                "--format",
                "json",
            ]
            if self.auto:
                cmd.append("--auto")
            continued = self.mode in {"continued", "hybrid"}
            if continued and self.session_file.exists():
                cmd.extend(["--session", self.session_file.read_text().strip()])
            start = time.monotonic()
            result = run_native(
                self.root,
                prompt,
                cmd,
                env,
                timeout=remaining(),
                turn_tokens=self.config.turn_tokens,
                verbose=verbose,
                **({"cleanup_process_group": True} if deadline is not None else {}),
            )
            if continued and result["session_id"]:
                new_session = folder / "session"
                new_session.write_text(result["session_id"])
                new_session.replace(self.session_file)
            events = []
            log = folder / "hooks.ndjson"
            if log.exists():
                for line in log.read_text().splitlines():
                    try:
                        events.append(json.loads(line))
                    except ValueError:
                        continue
            calls = [event for event in events if event.get("type") == "request"]
            observed = [event for event in calls if event.get("context_present")]
            hook_ran = any(event.get("type") == "context" for event in events)
            if any(event.get("reason") == "turn_token_budget" for event in events):
                result["stop_reason"] = "turn_token_budget"
            result["model_telemetry"] = {
                "events": events,
                "requests": len(calls),
                "hook_observed": hook_ran,
                "http_hook_loaded": any(event.get("type") == "setup" for event in events),
                "usage_events": sum(
                    event.get("type") == "usage" and event.get("usage") is not None
                    for event in events
                ),
            }
            if prepared and self.memory is not None:
                from gatekeeper_graph.memory.turn import record

                if observed:
                    graph["status"] = "injected"
                elif prepared.context:
                    graph["status"] = "injection_unverified" if hook_ran else "hook_unavailable"
                else:
                    graph["status"] = "empty_context"
                graph.update(context_request_count=len(observed), context_hook_observed=hook_ran)
                if self.trace_context:
                    graph["rendered_context"] = prepared.context
                before = sample()
                try:
                    graph["update"] = record(self.memory, prepared, prompt, result, self.budget)
                except (OSError, sqlite3.Error, ValueError) as exc:
                    graph["update_error"] = str(exc)
                graph["update_resources"] = cost(before)
            result.update(
                graph=graph,
                turn_wall_time_seconds=round(
                    time.monotonic() - start + graph.get("retrieval", {}).get("seconds", 0), 3
                ),
            )
        return result
