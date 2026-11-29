"""CLI for inspecting memory and running interactive or single OpenCode turns."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from gatekeeper_graph.memory.graph import Memory
from gatekeeper_graph.memory.opencode import OpenCode, add_options, default_store, options
from gatekeeper_graph.memory.settings import Budget, memory_path

_MODES = ("graph-only", "hybrid", "independent", "continued")


def add_commands(commands: Any) -> None:
    opencode = commands.add_parser("opencode", help="run OpenCode with persistent workspace memory")
    memory = commands.add_parser("memory", help="initialize, inspect, or export workspace memory")
    for parser in (opencode, memory):
        parser.add_argument("--workspace", type=Path, default=Path.cwd())
        parser.add_argument("--store", type=Path, default=default_store())
        parser.add_argument("--run", default="development")
        parser.add_argument(
            "--mode", choices=_MODES if parser is opencode else _MODES[:2], default="hybrid"
        )
    add_options(opencode)
    opencode.add_argument("--prompt", help="execute one prompt and emit its metrics as JSON")
    opencode.add_argument("--auto", action="store_true", help="pass OpenCode's --auto flag")
    memory.add_argument("action", choices=("init", "stats", "export"))
    memory.add_argument("--components", type=int, default=24)


def dispatch(args: argparse.Namespace) -> int:
    try:
        if args.command == "memory":
            run = f"{args.mode}:{args.run}"
            memory = Memory(memory_path(args.store, args.workspace, run), args.workspace, run)
            if args.action == "export":
                if not memory.path.is_file():
                    raise ValueError("initialize workspace memory or run an OpenCode turn first")
                data = memory.export()
            else:
                with memory.graph(Budget(components=args.components)) as graph:
                    data = graph.metrics()
                    data["store"] = str(memory.path)
            print(json.dumps(data, indent=2))
            return 0
        config, budget = options(args)
        adapter = OpenCode(
            args.workspace, args.store, args.run, args.mode, config, budget, auto=args.auto
        )
        if args.prompt is not None:
            result = adapter.turn(args.prompt, verbose=False)
            print(json.dumps(result, indent=2))
            return int(result["stop_reason"] != "stop")
        while True:
            try:
                prompt = input("gatekeeper> ")
            except (EOFError, KeyboardInterrupt):
                return 0
            if prompt.strip() in {"/quit", "/exit"}:
                return 0
            if prompt.strip():
                result = adapter.turn(prompt)
                if result["final_text"]:
                    print(result["final_text"])
                if result["stop_reason"] != "stop":
                    print(result["stderr"] or result["stop_reason"], file=sys.stderr)
                if result["graph"]["status"] in {
                    "retrieval_failed",
                    "hook_unavailable",
                    "injection_unverified",
                }:
                    print(f"Memory {result['graph']['status']}", file=sys.stderr)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
