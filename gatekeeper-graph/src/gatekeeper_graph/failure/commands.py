"""Opt-in CLI for public failure diagnosis and repair."""

from __future__ import annotations

import argparse
import fcntl
import json
import sys
from pathlib import Path
from typing import Any

from gatekeeper_graph.failure import workflow
from gatekeeper_graph.memory.opencode import default_store
from gatekeeper_graph.memory.settings import Budget, memory_path

_ARCHIVE = Path(__file__).resolve().parents[3] / "out" / "parcel-dispatch-ssh"


def add_command(commands: Any) -> None:
    failure = commands.add_parser("failure", help="diagnose and repair public application failures")
    actions = failure.add_subparsers(dest="action", required=True)
    diagnose = actions.add_parser("diagnose", help="reproduce, rank, probe, and verify a repair")
    diagnose.add_argument("--root", type=Path, required=True)
    diagnose.add_argument(
        "--out", type=Path, required=True, help="new directory outside the target"
    )
    diagnose.add_argument("--graph", type=Path, help="existing workspace SQLite memory database")
    diagnose.add_argument("--graph-run", help="workspace run ID, including its mode prefix")
    diagnose.add_argument("--store", type=Path, default=default_store())
    reproduce = diagnose.add_mutually_exclusive_group(required=True)
    reproduce.add_argument("--test", help="public pytest node ID")
    reproduce.add_argument(
        "--command",
        dest="repro_command",
        help="explicit Python application command, parsed as argv",
    )
    diagnose.add_argument("--expect", help="literal substring of the reported error")
    diagnose.add_argument(
        "--trace", type=Path, help="public stack trace or OpenCode runner outcome"
    )
    diagnose.add_argument("--recent", action="append", default=[], help="public changed path")
    diagnose.add_argument(
        "--known-good", help="Git revision previously passing the public failure check"
    )
    diagnose.add_argument(
        "--regression", action="append", default=[], help="public pytest selector"
    )
    diagnose.add_argument(
        "--public-path", action="append", default=[], help="public input allowlist"
    )
    diagnose.add_argument(
        "--probe-patch",
        action="append",
        type=Path,
        default=[],
        help="controlled replacement of one public dependency",
    )
    diagnose.add_argument("--model", action="store_true", help="enable configured Ollama proposals")
    diagnose.add_argument("--top-k", type=int, default=8)
    diagnose.add_argument("--probes", type=int, default=6)
    diagnose.add_argument("--expand-files", type=int, default=20)
    diagnose.add_argument("--expand-depth", type=int, default=2)
    diagnose.add_argument("--expand-nodes", type=int, default=60)
    diagnose.add_argument("--test-seconds", type=float, default=30)
    diagnose.add_argument("--total-seconds", type=float, default=180)
    diagnose.add_argument("--model-retries", type=int, default=1)
    diagnose.add_argument("--model-tokens", type=int, default=4096)
    preview = actions.add_parser("preview", help="show evidence, diff, and current verification")
    verify = actions.add_parser("verify", help="verify a candidate diff in a fresh snapshot copy")
    apply = actions.add_parser("apply", help="apply the verified diff to the live workspace")
    for parser in (preview, verify, apply):
        parser.add_argument("--run", type=Path, required=True)
    verify.add_argument(
        "--patch", type=Path, help="unified diff to verify instead of the saved one"
    )
    apply.add_argument(
        "--yes", action="store_true", help="affirm application to the live workspace"
    )


def dispatch(args: argparse.Namespace) -> int:
    try:
        if args.action == "diagnose":
            graph = args.graph
            if graph is None:
                if not args.graph_run:
                    raise ValueError("provide --graph or --graph-run")
                graph = memory_path(args.store, args.root, args.graph_run)
            if args.out.resolve().is_relative_to(_ARCHIVE):
                raise ValueError("use a diagnosis run directory outside the archived comparison")
            report = workflow.diagnose(
                args.root,
                args.out,
                graph,
                args.graph_run,
                test=args.test,
                command=args.repro_command,
                expect=args.expect,
                trace=args.trace,
                regressions=args.regression,
                public_paths=args.public_path,
                recent=args.recent,
                revision=args.known_good,
                controls=args.probe_patch,
                use_model=args.model,
                budget=Budget(
                    files=args.expand_files, depth=args.expand_depth, nodes=args.expand_nodes
                ),
                limits=workflow.Limits(
                    args.top_k,
                    args.probes,
                    args.test_seconds,
                    args.total_seconds,
                    args.model_retries,
                    args.model_tokens,
                ),
            )
            print(workflow.summary(report), end="")
            return 0 if report["status"] == "verified" else 1
        run = args.run.resolve()
        if not (run / "report.json").is_file():
            raise ValueError("run report was not found")
        if args.action == "preview":
            print(workflow.summary(json.loads((run / "report.json").read_bytes())), end="")
            return 0
        if run.is_relative_to(_ARCHIVE):
            raise ValueError("archived comparison is read-only")
        with (run / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            report = json.loads((run / "report.json").read_bytes())
            if args.action == "apply":
                if not args.yes:
                    raise ValueError(
                        "review the preview and pass --yes to approve live application"
                    )
                if Path(report["root"]).resolve().is_relative_to(_ARCHIVE):
                    raise ValueError("archived comparison is read-only")
                workflow.apply(run, report)
                print(f"Applied verified diff to {report['root']}")
                return 0
            if args.action == "verify":
                patch = args.patch.read_text() if args.patch is not None else None
                workflow.verify(run, report, patch)
            print(workflow.summary(report), end="")
            return int(args.action == "verify" and report["status"] != "verified")
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
