from __future__ import annotations

import json
import os
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from gatekeeper_graph.memory.graph import Memory
from gatekeeper_graph.memory.opencode import OpenCode, OpenCodeConfig
from gatekeeper_graph.memory.settings import Budget, memory_path
from gatekeeper_graph.memory.turn import prepare, record


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for name in ("checkout", "billing", "stock", "tests", "evaluator_assets"):
        (root / name).mkdir(parents=True)
    (root / "checkout/service.py").write_text(
        "from billing.tax import tax\n\ndef pay(cents):\n    return cents + tax(cents)\n"
    )
    (root / "billing/tax.py").write_text("def tax(cents):\n    return cents // 10\n")
    (root / "stock/items.py").write_text("def unrelated_inventory():\n    return 0\n")
    (root / "tests/test_checkout.py").write_text(
        "from checkout.service import pay\n\ndef test_pay():\n    assert pay(100) == 110\n"
    )
    (root / "evaluator_assets/oracle.py").write_text("def secret_future_checkout(): pass\n")
    (root / "README.md").write_text("# Café billing\n")
    return root


def _memory(root: Path, tmp_path: Path, run: str = "one") -> Memory:
    return Memory(memory_path(tmp_path / "store", root, run), root, run)


def _nodes(memory: Memory) -> dict:
    return {node["id"]: node for node in memory.export()["nodes"]}


def test_coarse_seed_and_lazy_dependency_expansion(tmp_path: Path, workspace: Path) -> None:
    memory = _memory(workspace, tmp_path)
    with memory.graph(Budget(components=3)) as graph:
        assert graph.metrics()["nodes"] == {"Component": 3}
        assert graph.metrics()["parsed_paths"] == []
        assert graph.metrics()["lookup_paths"] == 5
    turn = prepare(memory, "Update checkout/service.py.", Budget(depth=1))
    assert "billing/tax.py" in turn.paths
    assert "stock/items.py" not in turn.paths
    assert "code:stock/items.py" not in _nodes(memory)
    assert any(
        edge["source"] == "code:checkout/service.py"
        and edge["target"] == "code:billing/tax.py"
        and edge["kind"] == "depends_on"
        and edge["status"] == "verified"
        for edge in memory.export()["edges"]
    )
    reopened = _memory(workspace, tmp_path)
    assert prepare(reopened, "Change checkout/service.py", Budget()).metrics["parsed_paths"] == []


def test_retains_facts_and_tracks_replacements_and_stale_evidence(
    tmp_path: Path,
    workspace: Path,
) -> None:
    manifest = {
        "version": 1,
        "contracts": [
            {
                "id": "sum",
                "statement": "Tax contributes to checkout total.",
                "symbols": ["checkout/service.py#pay"],
                "tests": ["tests/test_checkout.py"],
            }
        ],
    }
    (workspace / "gatekeeper.contracts.json").write_text(json.dumps(manifest))
    memory = _memory(workspace, tmp_path)
    prompt = "Requirement: Checkout amounts must be integer minor units."
    first = prepare(memory, prompt, Budget())
    tools = [
        {
            "tool": "bash",
            "input": {"command": "pytest tests/test_checkout.py"},
            "output": "1 passed in 0.1s",
            "metadata": {"exit": 0},
        }
    ]
    record(
        memory,
        first,
        prompt,
        {
            "tools": tools,
            "returncode": 0,
            "stop_reason": "stop",
            "final_text": "Decision: I kept the checkout calculation in service.py.",
        },
        Budget(),
    )
    nodes = _nodes(memory)
    req = next(key for key, value in nodes.items() if value["kind"] == "Requirement")
    contract = next(key for key, value in nodes.items() if value["kind"] == "Contract")
    decision = next(key for key, value in nodes.items() if value["kind"] == "Decision")
    assert nodes[req]["status"] == "declared"
    assert nodes[contract]["status"] == "verified"
    assert nodes[decision]["status"] == "unknown"
    assert any(edge["kind"] == "verifies" for edge in memory.export()["edges"])
    reopened = _memory(workspace, tmp_path)
    follow_up = prepare(reopened, "Adjust checkout/service.py", Budget())
    assert "integer minor units" in follow_up.context
    assert prepare(reopened, "Adjust checkout/service.py", Budget(tokens=12)).context == ""
    assert (
        prepare(reopened, "Adjust checkout/service.py", Budget(nodes=1)).context.count("\n- ") == 1
    )
    assert not prepare(_memory(workspace, tmp_path, "two"), "checkout", Budget()).context.count(req)
    (workspace / "billing/tax.py").write_text("def tax(cents):\n    return cents // 9\n")
    prompt = f"Requirement: Checkout uses a new currency policy, supersedes {req}."
    second = prepare(reopened, prompt, Budget())
    record(reopened, second, prompt, {"returncode": 0, "stop_reason": "stop"}, Budget())
    nodes = _nodes(memory)
    assert nodes[contract]["status"] == "stale"
    assert nodes[decision]["status"] == "stale"
    assert nodes[req]["status"] == "superseded"
    assert nodes[req]["first_turn"] == 1
    assert any(edge["kind"] == "supersedes" for edge in memory.export()["edges"])


def test_graph_failure_falls_back_to_original_prompt(
    tmp_path: Path,
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = OpenCode(workspace, tmp_path / "store", "run", "hybrid", OpenCodeConfig(), Budget())
    adapter.verified = True
    adapter.memory.path.write_bytes(b"broken sqlite database")

    def native(root: Path, prompt: str, cmd: list[str], env: dict, **_: Any) -> dict:
        assert root == workspace
        assert prompt == "Update checkout"
        assert json.loads(env["GATEKEEPER_TURN_CONFIG"])["context"] == ""
        assert "--session" not in cmd
        return {"session_id": "native-session", "stop_reason": "stop"}

    monkeypatch.setattr("gatekeeper_graph.memory.opencode.run_native", native)
    result = adapter.turn("Update checkout")
    assert result["graph"]["status"] == "retrieval_failed"
    assert result["session_id"] == "native-session"
    assert adapter.session_file.read_text() == "native-session"


@pytest.mark.skipif(
    os.environ.get("GATEKEEPER_TEST_NATIVE") != "1",
    reason="requires OpenCode and a loopback listener",
)
@pytest.mark.parametrize(
    ("mode", "reuse", "text_tools", "thinking", "effort"),
    [
        ("independent", False, False, False, "none"),
        ("continued", True, False, True, "medium"),
        ("graph-only", False, False, None, None),
        ("hybrid", True, False, None, None),
        ("graph-only", False, True, None, None),
    ],
)
def test_native_sessions_and_context(
    tmp_path: Path,
    workspace: Path,
    mode: str,
    reuse: bool,
    text_tools: bool,
    thinking: bool | None,
    effort: str | None,
) -> None:
    """A scripted SSE endpoint exercises the installed CLI and triggers a real tool edit."""
    seen: list[dict] = []
    artifact = workspace / "checkout" / "observed.py"

    class Scripted(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(request)
            messages = request["messages"]
            write = next(
                (
                    tool["function"]
                    for tool in request.get("tools", [])
                    if tool["function"]["name"] in {"write", "functions.write"}
                ),
                None,
            )
            if (
                write
                and not artifact.exists()
                and not any(message["role"] == "tool" for message in messages)
            ):
                properties = write["parameters"]["properties"]
                path_key = next(key for key in properties if "path" in key.lower())
                args = json.dumps(
                    {
                        path_key: artifact.relative_to(workspace).as_posix(),
                        "content": "OBSERVED = True\n",
                    }
                )
                delta = {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_edit",
                            "type": "function",
                            "function": {"name": write["name"], "arguments": args},
                        }
                    ]
                }
                reason = "tool_calls"
                if text_tools:
                    delta = {
                        "content": json.dumps(
                            {
                                "name": write["name"],
                                "arguments": json.loads(args),
                            }
                        )
                    }
                    reason = "stop"
            else:
                delta, reason = {"content": "Recorded."}, "stop"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for data in (
                {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                {"choices": [{"index": 0, "delta": {}, "finish_reason": reason}]},
                {
                    "choices": [],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110},
                },
            ):
                body = {
                    "id": "chatcmpl-scripted",
                    "object": "chat.completion.chunk",
                    "model": "qwen3:14b-8k",
                    **data,
                }
                self.wfile.write(f"data: {json.dumps(body)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, format: str, *args: Any) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Scripted) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            binary = shutil.which("opencode") or str(Path.home() / ".opencode/bin/opencode")
            config = OpenCodeConfig(
                binary=binary,
                base_url=f"http://127.0.0.1:{server.server_port}/v1",
                timeout=18,
                temperature=0.2,
                seed=7,
                normalize_text_tools=text_tools,
                thinking=thinking,
            )
            settings = (workspace, tmp_path / "store", "demo", mode, config, Budget())
            prompt = "Requirement: Apply the historical checkout rule called mango discount."
            first = OpenCode(*settings, auto=True).turn(prompt, verbose=False)
            diagnostics = {
                name: first.get(name)
                for name in ("stop_reason", "stderr", "errors", "tools", "model_telemetry")
            }
            names = [
                [tool["function"]["name"] for tool in request.get("tools", [])] for request in seen
            ]
            assert artifact.is_file(), json.dumps([diagnostics, names])
            assert artifact.read_text() == "OBSERVED = True\n"
            if effort is not None:
                assert seen and all(request.get("reasoning_effort") == effort for request in seen)
            seen.clear()
            later = OpenCode(*settings, auto=True, trace_context=True).turn(
                "Review checkout/service.py.", verbose=False
            )
            assert later["stop_reason"] == "stop", later
            assert (later["session_id"] == first["session_id"]) is reuse
            primary = [req for req in seen if req.get("tools")]
            assert primary
            if effort is not None:
                assert all(request.get("reasoning_effort") == effort for request in seen)
            assert primary[-1]["temperature"] == 0.2
            assert primary[-1]["seed"] == 7
            previous_in_user = any(
                prompt in json.dumps(msg.get("content"))
                for req in primary
                for msg in req["messages"]
                if msg["role"] == "user"
            )
            assert previous_in_user is reuse
            enabled = mode in {"graph-only", "hybrid"}
            assert later["graph"]["status"] == ("injected" if enabled else "disabled")
            if enabled:
                assert first["graph"]["update"]["changed_paths"] == ["checkout/observed.py"]
                assert any(
                    "mango discount" in json.dumps(msg)
                    for req in primary
                    for msg in req["messages"]
                    if msg["role"] == "system"
                )
            assert later["model_telemetry"]["usage_events"] >= 1
            requests = [e for e in later["model_telemetry"]["events"] if e["type"] == "request"]
            assert requests and all(e.get("reasoning_effort") == effort for e in requests)
            recorded = [
                event["messages"]
                for event in later["model_telemetry"]["events"]
                if event["type"] == "request" and event["kind"] == "primary"
            ]
            assert recorded and any(
                "Review checkout/service.py." in message["text"]
                for message in recorded[0]
                if message["role"] == "user"
            )
            if enabled:
                assert "mango discount" in later["graph"]["rendered_context"]
        finally:
            server.shutdown()
            thread.join()
