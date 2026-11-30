"""Run the native OpenCode CLI and collect the same step data in every mode."""

from __future__ import annotations

import json
import os
import queue
import resource
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from contextlib import suppress
from pathlib import Path
from typing import Any


def sample() -> dict[str, float | int]:
    own = resource.getrusage(resource.RUSAGE_SELF)
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    units = 1 if sys.platform == "darwin" else 1024
    return {
        "process_cpu_seconds": own.ru_utime + own.ru_stime,
        "child_cpu_seconds": children.ru_utime + children.ru_stime,
        "process_peak_rss_bytes": own.ru_maxrss * units,
        "child_peak_rss_bytes": children.ru_maxrss * units,
    }


def cost(before: dict[str, Any]) -> dict[str, Any]:
    after = sample()
    return {
        key: value - before[key] if key.endswith("_seconds") else value
        for key, value in after.items()
    }


EventQueue = queue.Queue[tuple[float, dict[str, Any]] | None]


def _events(proc: subprocess.Popen[str], output: EventQueue) -> None:
    assert proc.stdout is not None
    with proc.stdout:
        for line in proc.stdout:
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict):
                output.put((time.time(), value))
    output.put(None)


def _kill(proc: subprocess.Popen[str]) -> None:
    with suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()


def run_native(
    workspace: Path,
    prompt: str,
    cmd: list[str],
    env: dict[str, str],
    *,
    timeout: float,
    turn_tokens: int = 0,
    verbose: bool = True,
    cleanup_process_group: bool = False,
) -> dict[str, Any]:
    initial = sample()
    started = time.monotonic()
    wall_started = time.time()
    deadline = started + timeout
    output: EventQueue = queue.Queue()
    steps: list[dict[str, Any]] = []
    tools: list[dict[str, Any]] = []
    final: list[str] = []
    current: dict[str, Any] = {}
    session = stopped = None
    errors = []
    accounted = 0
    with tempfile.TemporaryFile(mode="w+t") as stderr:
        proc = subprocess.Popen(
            [*cmd, "--", prompt],
            cwd=workspace,
            env=env,
            stdout=subprocess.PIPE,
            stderr=stderr,
            text=True,
            errors="replace",
            start_new_session=True,
        )
        reader = threading.Thread(target=_events, args=(proc, output), daemon=True)
        reader.start()
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise queue.Empty
                item = output.get(timeout=remaining)
                if item is None:
                    proc.wait(timeout=max(0.01, deadline - time.monotonic()))
                    break
                wall, event = item
                kind = event.get("type")
                part = event.get("part") or {}
                session = session or event.get("sessionID")
                if session and event.get("sessionID") not in (None, session):
                    continue
                if kind == "step_start":
                    current = {
                        "start_time_epoch_ms": event.get("timestamp"),
                        "start_wall_time": wall,
                        "tools": [],
                        "texts": [],
                    }
                elif kind == "tool_use":
                    state = part.get("state") or {}
                    tool = {
                        "tool": part.get("tool", "unknown"),
                        "input": state.get("input"),
                        "output": state.get("output"),
                        "status": state.get("status"),
                        "metadata": state.get("metadata"),
                        "error": state.get("error"),
                    }
                    tools.append(tool)
                    if current:
                        current["tools"].append(tool)
                    if verbose:
                        print(f"      Tool {tool['tool']} ({tool['status']})", flush=True)
                elif kind == "text" and part.get("text"):
                    final.append(part["text"])
                    if current:
                        current["texts"].append(part["text"])
                elif kind == "error":
                    errors.append(event.get("error"))
                elif kind == "step_finish":
                    tokens = part.get("tokens") or {}
                    cache = tokens.get("cache") or {}
                    values = {key: tokens.get(key) or 0 for key in ("input", "output", "reasoning")}
                    values.update(
                        cache_read=cache.get("read") or 0,
                        cache_write=cache.get("write") or 0,
                        total_step_tokens=sum(values.values()),
                    )
                    accounted += sum(
                        values[k] for k in ("total_step_tokens", "cache_read", "cache_write")
                    )
                    current.setdefault("tools", [])
                    current.setdefault("texts", [])
                    current.setdefault("start_wall_time", wall_started)
                    duration = wall - current["start_wall_time"]
                    if current.get("start_time_epoch_ms") and event.get("timestamp"):
                        duration = (event["timestamp"] - current["start_time_epoch_ms"]) / 1000
                    current.update(
                        step_index=len(steps) + 1,
                        finish_wall_time=wall,
                        finish_time_epoch_ms=event.get("timestamp"),
                        duration_seconds=round(max(0, duration), 3),
                        tokens=values,
                        reason=part.get("reason", "unknown"),
                    )
                    steps.append(current)
                    if verbose:
                        print(
                            f"      Step {len(steps)} {current['reason']} ({duration:.2f}s)",
                            flush=True,
                        )
                    current = {}
                    if turn_tokens and accounted >= turn_tokens and steps[-1]["reason"] != "stop":
                        stopped = "turn_token_budget"
                        break
        except (queue.Empty, subprocess.TimeoutExpired):
            stopped = "timeout"
        finally:
            if proc.poll() is None or stopped or cleanup_process_group:
                _kill(proc)
            reader.join(timeout=1)
        stderr.seek(0)
        stderr_text = stderr.read()
    totals = {
        f"{k}_tokens": sum(step["tokens"][k] for step in steps)
        for k in ("input", "output", "reasoning", "cache_read", "cache_write")
    }
    totals["total_tokens"] = sum(totals[f"{k}_tokens"] for k in ("input", "output", "reasoning"))
    return {
        "session_id": session,
        "returncode": proc.returncode,
        "wall_time_seconds": round(time.monotonic() - started, 3),
        "iterations_count": len(steps),
        "steps": steps,
        "totals": totals,
        "stop_reason": stopped
        or ("error" if errors or proc.returncode else steps[-1]["reason"] if steps else "unknown"),
        "tools": tools,
        "tool_counts": dict(Counter(t["tool"] for t in tools)),
        "final_text": "\n".join(final),
        "stderr": stderr_text,
        "errors": errors,
        "resources": cost(initial),
    }
