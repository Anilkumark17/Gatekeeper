r"""Compare Gatekeeper, OpenCode, and Codex on ChainSWE.

From the Gatekeeper repository root, with the model installed on each Ollama
endpoint, run the following command.

    uv run --project gatekeeper-graph python -u gatekeeper-graph/benchmarks/chainswe/compare.py \
      --out out/chainswe_eval --ports 11437 11438

The defaults are xarray, bonsai-2:27b, thinking enabled, and 500 seconds per
task. Repeat --repo to select nox, kinto, openmdao, xarray, wtforms, or any
exact chain ID in the dataset. Use one port per worker, with up to four workers.
Use --trials to repeat the comparison from fresh checkouts. Each trial gets
its own run directory, and the order of the ports rotates between trials.
Full Gatekeeper and OpenCode are eligible immediately. The wrapped arm waits
for both arms for its chain, while free workers can start other chains.

There is no aggregate model token cap. The 32K context window still applies.
Cached and uncached input counts are reported when supplied by the provider.

Append --control codex to run a Codex CLI control before the other arms,
using gpt-5.6-luna at low reasoning effort. Use --control-only to run just
the Codex control. Completed controls are reused from the same --out directory.

To compare Codex with and without Gatekeeper using fresh controls and no Ollama:

    gatekeeper-graph/.venv/bin/python -u gatekeeper-graph/benchmarks/chainswe/compare.py \
      --out out/chainswe_eval --repo xarray --arm gatekeeper-codex --control codex

The standalone arm can call the OpenAI Responses API with OPENAI_API_KEY.

    gatekeeper-graph/.venv/bin/python -u gatekeeper-graph/benchmarks/chainswe/compare.py \
      --out out/chainswe_eval --repo xarray --arm full-gatekeeper \
      --full-gatekeeper-provider openai --openai-model gpt-5.6-luna
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Sequence
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, as_completed, wait
from contextlib import suppress
from dataclasses import replace
from functools import partial
from hashlib import sha256
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from typing import Any
from unittest.mock import patch

if find_spec("gatekeeper_graph") is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import httpx
from pyarrow.parquet import read_table
from unidiff import PatchSet

from gatekeeper_graph.failure import model, workflow, workspace
from gatekeeper_graph.failure import runner as checks
from gatekeeper_graph.memory.graph import Memory
from gatekeeper_graph.memory.index import is_test
from gatekeeper_graph.memory.opencode import OpenCode, OpenCodeConfig
from gatekeeper_graph.memory.settings import Budget

ARMS = {
    "opencode": "OpenCode",
    "opencode-diagnosis": "OpenCode with diagnosis",
    "graph-context": "OpenCode with graph",
    "full-gatekeeper": "Complete Gatekeeper",
    "gatekeeper-opencode": "Gatekeeper with OpenCode",
    "codex": "Codex control",
    "gatekeeper-codex": "Gatekeeper with Codex",
}
WRAPPED_ARM = "gatekeeper-opencode"
WRAPPED_CODEX_ARM = "gatekeeper-codex"
DIAGNOSIS_ARMS = {"full-gatekeeper", WRAPPED_ARM, WRAPPED_CODEX_ARM}
DEFAULT_ARMS = ("full-gatekeeper", "opencode", WRAPPED_ARM)
OPENCODE_ARMS = {"opencode", "opencode-diagnosis", "graph-context", WRAPPED_ARM}
CODEX_ARMS = {"codex", WRAPPED_CODEX_ARM}
CODEX_MODEL = "gpt-5.6-luna"
CODEX_EFFORT = "low"
SELECTION = (
    (3, "OpenMDAO_OpenMDAO_20221112_b3f338e351df5ce6"),
    (3, "pydata_xarray_20220318_6e680102a1f51403"),
    (4, "theacodes_nox_20210917_19ca61c14bf238d3"),
    (4, "Kinto_kinto_20190812_94eec05a4c083b02"),
    (5, "wtforms_wtforms_20201005_bcac9d28b981c360"),
)
BUDGET = Budget(files=32, depth=3, nodes=60, tokens=1100)
MODEL = "bonsai-2:27b"
OLLAMA_PORTS = (11437, 11438)
CONTEXT_LIMIT = 32_768
TOKEN_LIMIT = 0
TEST_LIMIT = 240
BOOTSTRAP = Path(checks.__file__).with_name("_check.py")
SANDBOX = "/usr/bin/sandbox-exec"
ANOMALOUS_TASK = "openmdao__openmdao-2718"
PYTEST_SCRIPT = """
import json
import os
import runpy
import sys
from pathlib import Path

import pytest

bootstrap, receipt, *nodes = sys.argv[1:]
results = runpy.run_path(bootstrap)["PublicResults"]()
sys.path[:0] = [os.getcwd(), str(Path.cwd() / "src")]
config = next(
    (name for name in ("pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg")
     if Path(name).is_file()),
    os.devnull,
)
status = pytest.main(
    ["-c", config, "--rootdir", ".", "-o", "addopts=", "-p", "no:cacheprovider",
     "--tb=short", "--disable-warnings", "-q", *nodes],
    plugins=[results],
)
Path(receipt).write_text(json.dumps(vars(results)))
raise SystemExit(status)
"""


def save(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(f".tmp.{os.getpid()}")
    temp.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    try:
        temp.replace(path)
    except OSError:
        path.write_text(temp.read_text(encoding="utf-8"), encoding="utf-8")
        temp.unlink(missing_ok=True)


def git(root: Path, *args: str, diff: str | None = None) -> str:
    return workspace.git(
        root, lambda: 45, *args, stdin=diff.encode() if diff is not None else None
    ).decode()


def apply(root: Path, diff: str) -> None:
    if diff.strip():
        git(root, "apply", "--whitespace=nowarn", "-", diff=diff)


def resolve_dataset_dir(dataset: Path | None) -> Path:
    if dataset and dataset.is_dir():
        return dataset
    hf_cache = Path.home() / ".cache/huggingface/hub/datasets--C-lister--ChainSWE"
    snapshot = next(hf_cache.glob("snapshots/*/data"), None)
    if snapshot and snapshot.is_dir():
        return snapshot
    raise FileNotFoundError("Could not find ChainSWE dataset parquet directory. Specify --dataset.")


def load_selection(
    dataset: Path | None, out: Path, repos: list[str] | None = None
) -> list[dict[str, Any]]:
    requested = {repo.casefold() for repo in repos or ()}
    chosen = {}
    explicit = {}
    inventory = {}
    dataset_dir = resolve_dataset_dir(dataset)
    splits = sorted(dataset_dir.glob("len_*.parquet")) + list(dataset_dir.glob("unique.parquet"))
    if not splits:
        raise ValueError(f"No ChainSWE parquet splits found in {dataset_dir}")
    for split in splits:
        eligible = []
        rows = read_table(split).to_pylist()
        for row in rows:
            chain_id = row["continuous_id"]
            exact_match = chain_id.casefold() in requested
            fixes = row["bug_fixes"]
            length = len(fixes)
            key = (length, chain_id)
            curated_split = split.stem == f"len_{length}" and (length in (3, 4) or key in SELECTION)
            if not (curated_split or exact_match):
                continue
            sizes = []
            for task in fixes:
                diff = PatchSet(task["patch"])
                sizes.append(diff.added + diff.removed)
            meta = {
                "split": split.stem,
                "chain_id": chain_id,
                "repo": row["repo"],
                "base_commit": row["base_commit"],
                "tasks": [
                    {"id": task["swebench_instance_id"], "changed_lines": count}
                    for task, count in zip(fixes, sizes, strict=True)
                ],
            }
            chain = {**row, "summary": meta}
            if exact_match:
                explicit.setdefault(chain_id, chain)
            limit = 50 if length == 3 else 100
            if curated_split and (length == 5 or (max(sizes) < limit and max(sizes[:2]) < 7)):
                eligible.append(meta)
                if key in SELECTION:
                    chosen[key] = chain
        inventory[split.stem] = {"scanned": len(rows), "eligible": eligible}
    selected = [chosen[key] for key in SELECTION if key in chosen]
    if repos:
        aliases = {
            alias.casefold(): chain["continuous_id"]
            for chain in selected
            for alias in (name(chain), chain["repo"], chain["continuous_id"])
        }
        aliases.update({chain_id.casefold(): chain_id for chain_id in explicit})
        unknown = [repo for repo in repos if repo.casefold() not in aliases]
        if unknown:
            raise ValueError(f"unknown --repo value(s): {', '.join(unknown)}")
        wanted = {aliases[repo.casefold()] for repo in repos}
        candidates = {chain["continuous_id"]: chain for chain in selected}
        for chain_id, chain in explicit.items():
            candidates.setdefault(chain_id, chain)
        selected = [chain for chain_id, chain in candidates.items() if chain_id in wanted]
    save(
        out / "selection.json",
        {
            "revision": dataset_dir.parent.name,
            "limits": [7, 7, 50],
            "splits": inventory,
            "selected": [row["summary"] for row in selected],
        },
    )
    return selected


def name(chain: dict[str, Any]) -> str:
    return chain["repo"].rsplit("/", 1)[1].lower()


def chain_output_name(chain: dict[str, Any]) -> str:
    chain_id = chain["continuous_id"]
    if (len(chain["bug_fixes"]), chain_id) in SELECTION:
        return name(chain)
    if re.fullmatch(r"[a-zA-Z0-9_.-]{1,200}", chain_id) and chain_id not in {".", ".."}:
        return chain_id
    return f"chain-{sha256(chain_id.encode()).hexdigest()}"


def pristine(seed: Path, root: Path, commit: str) -> None:
    # Clone the local snapshot and keep a private object store for the agent.
    checked = subprocess.run(
        [
            "/usr/bin/git",
            "-c",
            "advice.detachedHead=false",
            "clone",
            "-q",
            "--no-hardlinks",
            str(seed),
            str(root),
        ],
        capture_output=True,
        text=True,
        timeout=45,
    )
    if checked.returncode:
        raise ValueError(checked.stderr.strip())
    if git(root, "rev-parse", "HEAD").strip() != commit:
        raise ValueError(f"{root} is at the wrong ChainSWE base")


def accept(root: Path, message: str) -> None:
    git(root, "add", "-A")
    git(
        root,
        "-c",
        "user.name=ChainSWE",
        "-c",
        "user.email=chainswe@localhost",
        "-c",
        "core.hooksPath=/dev/null",
        "commit",
        "-qm",
        message,
    )


def test_diff(task: dict[str, Any]) -> str:
    return "".join(str(file) for file in PatchSet(task["test_patch"]) if is_test(file.path))


def test_check(
    python: Path,
    repo: str,
    original: Path,
    remaining: Any,
    timeout: float,
    *,
    selectors_: list[str] | None = None,
    argv: list[str] | None = None,
    expect: str | None = None,
) -> dict[str, Any]:
    selectors = selectors_ or []
    with TemporaryDirectory(prefix="test-", dir=original.parent) as scratch:
        runtime = Path(scratch)
        root = runtime / "checkout"
        shutil.copytree(
            original, root, ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache")
        )
        home = root / ".failure-runtime"
        home.mkdir()
        state = home / "pytest.json"
        env = {
            "PATH": os.defpath,
            "HOME": str(home),
            "TMPDIR": str(home),
            "XDG_CACHE_HOME": str(home),
            "MPLCONFIGDIR": str(home),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "NO_COLOR": "1",
            "OPENBLAS_NUM_THREADS": "1",
        }
        if repo == "nox":
            env["PYTEST_PLUGINS"] = "pytest_mock"
        profile = (
            "(version 1) (allow default) (deny network*) (deny file-write*) "
            f"(allow file-write* (subpath {json.dumps(str(root))}) "
            f'(subpath {json.dumps(str(home))}) (literal "/dev/null"))'
        )
        cmd = [
            SANDBOX,
            "-p",
            profile,
            str(python),
            "-I",
            "-B",
            "-c",
            PYTEST_SCRIPT,
            str(BOOTSTRAP),
            str(state),
            *selectors,
        ]
        result = checks.execute(cmd, root, env, min(remaining(), timeout))
        output = result.output.replace(str(root) + "/", "").replace(str(root), ".")
        receipt = {}
        if state.is_file() and not state.is_symlink() and not home.is_symlink():
            with suppress(ValueError, OSError):
                receipt = json.loads(state.read_bytes())
    collected = receipt.get("collected", [])
    outcomes = receipt.get("results", {})
    signature = checks._ERROR.search(output)
    status = "execution_error"
    if result.error == "timeout":
        status = "timeout"
    elif collected and outcomes and result.returncode in (0, 1):
        status = "passed" if result.returncode == 0 else "failed"
    return {
        "status": status,
        "command": selectors,
        "exit_code": result.returncode,
        "output": output,
        "signature": (expect if expect in output else None)
        if expect
        else signature[1]
        if signature
        else None,
        "tests": outcomes,
        "collected": collected,
        "seconds": result.seconds,
        "error": result.error,
    }


def passed(run: dict[str, Any], node: str) -> bool:
    return run["tests"].get(node) == {"setup": "passed", "call": "passed", "teardown": "passed"}


def failed(run: dict[str, Any], node: str) -> bool:
    return "failed" in run["tests"].get(node, {}).values()


def evaluate(check: Any, root: Path, task: dict[str, Any], timeout: float) -> dict[str, Any]:
    nodes = list(dict.fromkeys(task["FAIL_TO_PASS"] + task["PASS_TO_PASS"]))
    run = check(root, lambda: timeout, timeout, selectors_=nodes)
    run["target_failures"] = [node for node in task["FAIL_TO_PASS"] if failed(run, node)]
    run["unpassed"] = [node for node in nodes if not passed(run, node)]
    run["missing"] = sorted(set(nodes).difference(run["collected"]))
    return run


def preflight(chain: dict[str, Any], out: Path, timeout: float) -> None:
    repo = name(chain)
    base = out / "reference" / chain_output_name(chain)
    base.mkdir(parents=True, exist_ok=True)
    root = base / "checkout"
    if root.exists():
        shutil.rmtree(root)
    pristine(out / "seeds" / repo, root, chain["base_commit"])
    check = partial(test_check, out / "env" / repo / "bin/python", repo)
    for task in chain["bug_fixes"]:
        key = task["swebench_instance_id"]
        apply(root, test_diff(task))
        before = evaluate(check, root, task, timeout)
        apply(root, task["patch"])
        after = evaluate(check, root, task, timeout)
        save(base / f"{key}.json", {"before": before, "after": after})
        print(
            f"reference {key}: {len(before['target_failures'])}/{len(task['FAIL_TO_PASS'])} "
            f"targets reproduced, {len(after['unpassed'])} listed checks unpassed",
            flush=True,
        )


def isolated_launcher(binary: Path, trial: Path, *, diagnose_only: bool = False) -> Path:
    repo = Path(__file__).resolve().parents[3]
    restricted = {str(repo), str(trial.parents[3]), str(Path.home() / ".cache/huggingface")}
    blocked_reads = " ".join(f"(subpath {json.dumps(path)})" for path in sorted(restricted))
    checkout = f"(subpath {json.dumps(str(trial / 'checkout'))})"
    runtime = " ".join(f"(subpath {json.dumps(str(trial / f))})" for f in ("state", "tmp"))
    writable = runtime if diagnose_only else f"{checkout} {runtime}"
    profile = (
        "(version 1) (allow default) (deny network*) "
        '(allow network-bind network-inbound (local tcp "localhost:*")) '
        '(allow network-outbound (remote tcp "localhost:*")) '
        f"(deny file-read-data {blocked_reads}) "
        f"(allow file-read-data {checkout} {runtime} (literal {json.dumps(str(binary))}) "
        f"(subpath {json.dumps(str(trial / 'bin'))})) "
        "(deny file-write*) "
        f'(allow file-write* {writable} (literal "/dev/null")) '
        f"(deny file-write* (subpath {json.dumps(str(trial / 'checkout/.git'))}))"
    )
    launcher = trial / ("launch-opencode-diagnosis" if diagnose_only else "launch-opencode")
    launcher.write_text(
        "#!/bin/sh\nexec " + shlex.join([SANDBOX, "-p", profile, str(binary)]) + ' "$@"\n'
    )
    launcher.chmod(0o700)
    return launcher


def find_ripgrep(explicit: Path | None) -> Path:
    default_cache = Path.home() / ".cache"
    cache = Path(os.environ.get("XDG_CACHE_HOME") or default_cache).expanduser()
    candidates = (
        [str(explicit.expanduser().resolve())]
        if explicit is not None
        else ["rg", str(cache / "opencode/bin/rg"), str(default_cache / "opencode/bin/rg")]
    )
    for candidate in candidates:
        if executable := shutil.which(candidate):
            return Path(executable).resolve()
    raise FileNotFoundError("Could not find executable ripgrep. Set --rg-bin or install rg.")


def issue_for(task: dict[str, Any]) -> str:
    issue = task["problem_statement"]
    if task["swebench_instance_id"] == "kinto__kinto-2229":
        issue = issue.split("Proof:", 1)[0].strip() + (
            "\nAn authenticated PATCH that only changes account metadata should preserve "
            "its password."
        )
    return model.task_context(issue)


def prompt_for(
    task: dict[str, Any], reproduction: dict[str, Any], *, diagnose_only: bool = False
) -> str:
    issue = issue_for(task)
    instructions = (
        "Implement the requested repository change with a minimal patch. Preserve working behavior "
        "and existing tests. Work entirely in this checkout. Apply the patch to the workspace."
    )
    if diagnose_only:
        instructions = (
            "Diagnose the issue in this read-only checkout. Inspect the relevant code and report "
            "the likely cause, relevant lines, a minimal repair, and behavior to preserve. "
            "Keep the diagnosis concise and leave the source untouched."
        )
    observed = reproduction["output"][-2500:]
    return f"{instructions}\n\nIssue\n{issue}\n\nObserved local check\n{observed}\n"


def diagnose(
    root: Path,
    run: Path,
    check: Any,
    target: str,
    regressions: list[str],
    issue: str,
    timeout: float,
    revision: str | None,
    *,
    port: int | None = None,
    thinking: bool = True,
    wrapped: workflow.Proposer | None = None,
    openai_model: str | None = None,
) -> dict[str, Any]:
    memory = Memory(run.parent / "workspace.sqlite3", root, "chainswe")
    with memory.graph(BUDGET):
        pass
    save_graph(memory, run.parent / "graph-before.json")
    responses = []

    def propose(copy: Path, report: dict[str, Any], seconds: float, tokens: int) -> dict[str, Any]:
        attempt = len(responses) + 1
        execute = model.execute

        def capture(*args: Any, **kwargs: Any) -> Any:
            request = json.loads(kwargs["stdin"])
            (run.parent / f"model-input-{attempt}.txt").write_text(
                request["prompt"], encoding="utf-8"
            )
            return execute(*args, **kwargs)

        if wrapped is not None:
            response = wrapped(copy, report, seconds, attempt)
        elif openai_model is not None:
            response = model.propose_openai(
                copy,
                report,
                seconds,
                tokens,
                model=openai_model,
                effort=CODEX_EFFORT,
                context=CONTEXT_LIMIT,
                prompt_log=run.parent / f"model-input-{attempt}.txt",
            )
        else:
            with patch.object(model, "execute", capture):
                response = model.propose(
                    copy, report, seconds, tokens, ssh_port=port, thinking=thinking
                )
        responses.append(response)
        save(run.parent / "model-outputs.json", responses)
        return response

    with patch.object(workflow, "check", check):
        report = workflow.diagnose(
            root,
            run,
            memory.path,
            memory.run,
            test=target,
            command=None,
            expect=None,
            trace=None,
            regressions=regressions,
            public_paths=[],
            recent=[],
            revision=revision,
            controls=[],
            budget=BUDGET,
            limits=workflow.Limits(
                top_k=16,
                probes=4,
                total_seconds=timeout,
                test_seconds=min(timeout, TEST_LIMIT),
                model_tokens=TOKEN_LIMIT,
            ),
            use_model=True,
            model_after_probes=True,
            proposer=propose,
            prompt=issue,
        )
    return report


def opencode_environment(root: Path) -> dict[str, str]:
    runtime = str(root.parent / "tmp")
    return {
        "PATH": f"{root.parent / 'bin'}:/opt/homebrew/bin:{os.defpath}",
        "HOME": runtime,
        "TMPDIR": runtime,
    }


def token_counts(prompt, cached, output) -> dict:
    return {
        "input_tokens": prompt,
        "cached_input_tokens": cached,
        "uncached_input_tokens": prompt - cached
        if type(prompt) is int and type(cached) is int and 0 <= cached <= prompt
        else None,
        "output_tokens": output,
    }


def sum_counts(rows: list[dict]) -> dict:
    return {
        key: sum(row[key] for row in rows)
        if rows and all(type(row.get(key)) is int for row in rows)
        else None
        for key in token_counts(None, None, None)
    }


def native_usage(turn: dict) -> dict:
    events = turn["model_telemetry"]["events"]
    requests = {event["id"] for event in events if event["type"] == "request"}
    usage = {
        event["id"]: event["usage"]
        for event in events
        if event["type"] == "usage" and event.get("usage")
    }
    return sum_counts(
        [
            token_counts(
                item.get("prompt_tokens"),
                (item.get("prompt_tokens_details") or {}).get("cached_tokens"),
                item.get("completion_tokens"),
            )
            for item in usage.values()
        ]
        if requests == usage.keys()
        else []
    )


def wrapped_proposal(
    root: Path,
    directory: Path,
    source: Path,
    report: dict,
    seconds: float,
    attempt: int,
    *,
    editor: OpenCode | None,
    codex: Path | None,
) -> dict:
    clock = workflow.Clock(workflow.Limits(total_seconds=seconds))
    scope = report["snapshot"]["scope"]
    before = workspace.snapshot(root, scope, clock.remaining)
    ranked = dict.fromkeys(path for item in report["ranking"] for path in item["paths"])
    paths = "\n".join(list(ranked)[:12])
    observed = report["failure"]["reproduction"]["output"][-2500:]
    prompt = (
        f"{report['task_prompt']}\n\nEdit production Python files and preserve tests. "
        f"Gatekeeper will verify the edit.\n\nObserved failure\n{observed}\n\nRanked files\n{paths}"
    )
    if attempt > 1:
        prompt += "\nThe previous edit was discarded.\n" + model._retry_feedback(report)
    (directory / f"model-input-{attempt}.txt").write_text(prompt, encoding="utf-8")
    try:
        remaining = clock.remaining()
        turn_timeout = remaining - min(30, remaining / 2)
        if codex is not None:
            turn = codex_turn(
                codex, root, directory, prompt, turn_timeout, trace=f"codex-attempt-{attempt:02d}"
            )
            stop = turn["stop"]
            result = {
                "status": {"error": "transport_error", "timeout": "timeout"}.get(stop, "no_patch"),
                "codex_stop": stop,
                "tokens": turn["tokens"],
                "token_usage": {key: turn[key] for key in token_counts(None, None, None)},
            }
            if stop == "error":
                return result
        elif editor is not None:
            config = replace(editor.config, timeout=turn_timeout, turn_tokens=0)
            with (
                patch.object(editor, "config", config),
                patch.dict(os.environ, opencode_environment(root), clear=True),
            ):
                turn = editor.turn(prompt, verbose=False)
            save(directory / f"opencode-attempt-{attempt:02d}.json", turn)
            counts = native_usage(turn)
            total = (
                counts["input_tokens"] + counts["output_tokens"]
                if counts["input_tokens"] is not None and counts["output_tokens"] is not None
                else None
            )
            stop = turn["stop_reason"]
            result = {
                "status": stop if stop in {"timeout", "error"} else "no_patch",
                "opencode_stop": stop,
                "tokens": total,
                "token_usage": counts,
            }
        else:
            raise ValueError("A coding agent is required for wrapped proposals")
        after = workspace.snapshot(root, scope, clock.remaining)
        changed = [path for path in before if before[path] != after.get(path)]
        if before.keys() != after.keys() or any(
            not workspace.source_path(path, before, set()) or before[path][1] != after[path][1]
            for path in changed
        ):
            return {**result, "status": "invalid_model_edit", "detail": "unsupported file change"}
        edits = [
            {
                "file": path,
                "old": (source / path).read_bytes().decode(),
                "new": (root / path).read_bytes().decode(),
            }
            for path in changed
        ]
        return {**result, "status": "proposed", "edits": edits} if edits else result
    finally:
        git(root, "reset", "--hard", "HEAD")
        git(root, "clean", "-fdx")


def save_graph(memory: Memory, path: Path) -> tuple[set[str], set[tuple[str, str, str]]]:
    snapshot = memory.export()
    save(path, snapshot)
    return graph_members(snapshot)


def graph_members(snapshot: dict[str, Any]) -> tuple[set[str], set[tuple[str, str, str]]]:
    return (
        {node["id"] for node in snapshot["nodes"]},
        {(edge["source"], edge["target"], edge["kind"]) for edge in snapshot["edges"]},
    )


def codex_turn(
    binary: Path, root: Path, directory: Path, prompt: str, timeout: float, *, trace: str = "codex"
) -> dict:
    answer = directory / f"{trace}-final.txt"
    filesystem = (
        '{ ":minimal" = "read", '
        f'{json.dumps(str(root))} = "write", '
        f'{json.dumps(str(root / ".git"))} = "read" }}'
    )
    command = [
        str(binary),
        "-a",
        "never",
        "exec",
        "--ignore-user-config",
        "--ephemeral",
        "--model",
        CODEX_MODEL,
        "-c",
        f'model_reasoning_effort="{CODEX_EFFORT}"',
        "-c",
        'default_permissions="chainswe"',
        "-c",
        f"permissions.chainswe.filesystem={filesystem}",
        "-c",
        "permissions.chainswe.network.enabled=false",
        "-c",
        'web_search="disabled"',
        "-c",
        'shell_environment_policy.inherit="core"',
        "--json",
        "--output-last-message",
        str(answer),
        "-C",
        str(root),
        "-",
    ]
    run = checks.execute(
        command, root, os.environ.copy(), timeout, stdin=prompt.encode(), output_limit=2_000_000
    )
    usage = {}
    for line in run.output.splitlines():
        with suppress(ValueError):
            event = json.loads(line)
            if isinstance(event, dict) and event.get("type") == "turn.completed":
                usage = event.get("usage") or {}
    status = (
        "timeout" if run.error == "timeout" else "completed" if run.returncode == 0 else "error"
    )
    save(
        directory / f"{trace}.json",
        {
            "model": CODEX_MODEL,
            "reasoning_effort": CODEX_EFFORT,
            "usage": usage,
            "stop_reason": status,
            "exit_code": run.returncode,
            "error": run.error,
            "final_text": answer.read_text() if answer.is_file() else "",
            "events": run.output,
        },
    )
    tokens = usage.get("input_tokens", 0) + usage.get("output_tokens", 0) if usage else None
    return {
        "stop": status,
        "seconds": round(run.seconds, 3),
        "tokens": tokens,
        **token_counts(
            (usage or {}).get("input_tokens"),
            (usage or {}).get("cached_input_tokens"),
            (usage or {}).get("output_tokens"),
        ),
    }


def saved_control(out: Path, chain: dict[str, Any]) -> list[Path]:
    """Find the longest completed prefix from one earlier run of this chain."""
    revision = json.loads((out / "selection.json").read_text())["revision"]
    output_name = chain_output_name(chain)
    best: list[Path] = []
    keys = [task["swebench_instance_id"] for task in chain["bug_fixes"]]
    for previous in [*sorted(out.parent.glob("run-*")), out.parent]:
        if previous == out:
            continue
        trial = previous / "runs" / output_name / "codex"
        if not trial.is_dir():
            continue
        prefix = []
        with suppress(OSError, ValueError, KeyError, AttributeError, TypeError):
            selection = json.loads((previous / "selection.json").read_text())
            if selection["revision"] != revision or chain["summary"] not in selection["selected"]:
                continue
            for key in keys:
                task = trial / key
                row = json.loads((task / "result.json").read_text())
                trace = json.loads((task / "codex.json").read_text())
                if (
                    row["chain"] != chain["continuous_id"]
                    or row["task"] != key
                    or row["arm"] != "codex"
                    or row["status"] == "infrastructure_error"
                    or row["stop"] not in {"completed", "timeout"}
                    or trace["stop_reason"] != row["stop"]
                    or trace["model"] != CODEX_MODEL
                    or trace["reasoning_effort"] != CODEX_EFFORT
                    or (row["status"] == "resolved" and not (task / "proposed.diff").is_file())
                ):
                    break
                prefix.append(task.resolve())
        if len(prefix) > len(best):
            best = prefix
            if len(best) == len(keys):
                break
    return best


def link_control(trial: Path, tasks: list[Path]) -> None:
    trial.mkdir(parents=True, exist_ok=True)
    for task in tasks:
        (trial / task.name).symlink_to(task, target_is_directory=True)
        print_artifact("Reusing Codex control", task)


def run_control(chain: dict[str, Any], out: Path, binary: Path, timeout: float) -> None:
    locks = out.parent / ".control-locks"
    locks.mkdir(exist_ok=True)
    output_name = chain_output_name(chain)
    with (locks / f"{output_name}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        reused = saved_control(out, chain)
        trial = out / "runs" / output_name / "codex"
        if len(reused) == len(chain["bug_fixes"]):
            link_control(trial, reused)
        else:
            run_arm(chain, out, "codex", 0, binary, None, timeout, reused=reused)


def run_arm(
    chain: dict[str, Any],
    out: Path,
    arm: str,
    port: int,
    binary: Path | None,
    ripgrep: Path | None,
    timeout: float,
    *,
    reused: Sequence[Path] = (),
    thinking: bool = True,
    model_name: str = MODEL,
    openai_model: str | None = None,
) -> None:
    repo = name(chain)
    if arm in CODEX_ARMS and binary is None:
        raise ValueError("The Codex CLI is required for this arm")
    trial = out / "runs" / chain_output_name(chain) / arm
    trial.mkdir(parents=True)
    root = trial / "checkout"
    pristine(out / "seeds" / repo, root, chain["base_commit"])
    check = partial(test_check, out / "env" / repo / "bin/python", repo)
    os.chdir(out)
    if arm not in CODEX_ARMS and openai_model is None:
        model._require_ssh_listener(port)
        os.environ.update(
            {
                "GATEKEEPER_LLM_BASE_URL": f"http://127.0.0.1:{port}",
                "GATEKEEPER_LLM_MODEL": model_name,
                "GATEKEEPER_LLM_PROVIDER": "ollama_http",
            }
        )
    native = None
    diagnostician = None
    if arm in OPENCODE_ARMS:
        if binary is None or ripgrep is None:
            raise ValueError("OpenCode and ripgrep are required for this arm")
        runtime = trial / "tmp"
        runtime.mkdir()
        tools = trial / "bin"
        tools.mkdir()
        shutil.copy2(ripgrep, tools / "rg")
        os.environ["TMPDIR"] = str(runtime)
        config = OpenCodeConfig(
            binary=str(isolated_launcher(binary, trial)),
            base_url=f"http://127.0.0.1:{port}/v1",
            model=f"ollama/{model_name}",
            context_limit=CONTEXT_LIMIT,
            omit_request_token_limit=True,
            timeout=timeout,
            temperature=0.0,
            turn_tokens=TOKEN_LIMIT,
            retries=0,
            thinking=thinking,
        )
        if arm == "opencode-diagnosis":
            diagnosis_config = replace(
                config,
                binary=str(isolated_launcher(binary, trial, diagnose_only=True)),
                timeout=timeout / 3,
                turn_tokens=TOKEN_LIMIT // 3,
            )
            diagnostician = OpenCode(
                root,
                trial / "state",
                f"{repo}-diagnosis",
                "independent",
                diagnosis_config,
                BUDGET,
                auto=True,
                trace_context=True,
            )
            config = replace(
                config,
                timeout=timeout - diagnosis_config.timeout,
                turn_tokens=TOKEN_LIMIT - diagnosis_config.turn_tokens,
            )
        native = OpenCode(
            root,
            trial / "state",
            repo,
            "graph-only" if arm == "graph-context" else "independent",
            config,
            BUDGET,
            auto=True,
            trace_context=True,
        )
    memory = native.memory if native is not None else None
    if arm in DIAGNOSIS_ARMS:
        memory = Memory(trial / "initial.sqlite3", root, "chainswe-initial")
    codex = binary if arm in CODEX_ARMS else None
    previous = None
    if memory is not None:
        with memory.graph(BUDGET):
            pass
        previous = save_graph(memory, trial / "initial-graph.json")
    tests = []
    for index, task in enumerate(chain["bug_fixes"]):
        key = task["swebench_instance_id"]
        directory = trial / key
        tests.append(test_diff(task))
        if index < len(reused):
            prior = reused[index]
            if json.loads((prior / "result.json").read_text())["status"] == "resolved":
                apply(root, (prior / "proposed.diff").read_text())
                accept(root, f"Resolve {key}")
            link_control(trial, [prior])
            continue
        directory.mkdir(parents=True, exist_ok=True)
        base = git(root, "rev-parse", "HEAD").strip()
        row = {
            "chain": chain["continuous_id"],
            "repo": repo,
            "task": key,
            "arm": arm,
            "port": port if arm not in CODEX_ARMS and openai_model is None else None,
        }
        if arm in CODEX_ARMS:
            row.update(model=CODEX_MODEL, reasoning_effort=CODEX_EFFORT)
        elif openai_model is not None:
            row.update(model=openai_model, reasoning_effort=CODEX_EFFORT, provider="openai")
        try:
            row.update(
                run_task(
                    root,
                    directory,
                    task,
                    tests,
                    base,
                    check,
                    None if arm == WRAPPED_ARM else native,
                    timeout,
                    editor=native if arm == WRAPPED_ARM else None,
                    port=port,
                    thinking=thinking,
                    codex=codex if arm == "codex" else None,
                    wrapped_codex=codex if arm == WRAPPED_CODEX_ARM else None,
                    diagnostician=diagnostician,
                    openai_model=openai_model,
                ),
            )
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            row.update(status="infrastructure_error", detail=str(exc))
        finally:
            git(root, "reset", "--hard", "HEAD")
            git(root, "clean", "-fdx")
        task_memory = native.memory if native is not None else None
        if arm in DIAGNOSIS_ARMS:
            diagnosis = directory / "diagnosis"
            graph_path = diagnosis / "diagnosis.sqlite3"
            if graph_path.is_file():
                task_memory = Memory(graph_path, diagnosis / "snapshot", diagnosis.name)
        if previous is not None:
            try:
                before = previous
                before_path = directory / "graph-before.json"
                if arm in DIAGNOSIS_ARMS:
                    before = (
                        graph_members(json.loads(before_path.read_text()))
                        if before_path.is_file()
                        else None
                    )
                if before is not None:
                    row["graph_before"] = {"nodes": len(before[0]), "edges": len(before[1])}
                if task_memory is not None:
                    nodes, edges = save_graph(task_memory, directory / "graph.json")
                    row["graph_after"] = {"nodes": len(nodes), "edges": len(edges)}
                    if before is not None:
                        row.update(
                            nodes_added=len(nodes - before[0]), edges_added=len(edges - before[1])
                        )
                    previous = nodes, edges
            except (OSError, ValueError, sqlite3.Error) as exc:
                row["graph_error"] = str(exc)
        save(directory / "result.json", row)
        print(f"{repo} {arm} {key}: {row['status']} ({row.get('stop', '')})", flush=True)


def run_task(
    root: Path,
    directory: Path,
    task: dict[str, Any],
    tests: list[str],
    base: str,
    check: Any,
    native: OpenCode | None,
    timeout: float,
    *,
    codex: Path | None = None,
    wrapped_codex: Path | None = None,
    diagnostician: OpenCode | None = None,
    editor: OpenCode | None = None,
    port: int | None = None,
    thinking: bool = True,
    openai_model: str | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {}
    scored = directory / "verification-checkout"
    shutil.copytree(root, scored)
    try:
        for diff in tests:
            apply(scored, diff)
        key = task["swebench_instance_id"]
        anomalous = key == ANOMALOUS_TASK
        targets = task["FAIL_TO_PASS"]
        before = check(scored, lambda: TEST_LIMIT, TEST_LIMIT, selectors_=targets)
        save(directory / "before.json", before)
        target = next((node for node in targets if failed(before, node)), targets[0])
        observed = (
            before
            if len(targets) == 1
            else check(scored, lambda: TEST_LIMIT, TEST_LIMIT, selectors_=[target])
        )
        prompt = prompt_for(task, observed)
        (directory / "prompt.txt").write_text(prompt)
        if codex is not None:
            row.update(codex_turn(codex, root, directory, prompt, timeout))
        elif native is not None:
            runtime = str(root.parent / "tmp")
            env = {
                "PATH": f"{root.parent / 'bin'}:/opt/homebrew/bin:{os.defpath}",
                "HOME": runtime,
                "TMPDIR": runtime,
            }
            with patch.dict(os.environ, env, clear=True):
                turns = []
                if diagnostician is not None:
                    diagnosis_prompt = prompt_for(task, observed, diagnose_only=True)
                    (directory / "diagnosis-prompt.txt").write_text(diagnosis_prompt)
                    diagnosis = diagnostician.turn(diagnosis_prompt, verbose=False)
                    save(directory / "opencode-diagnosis.json", diagnosis)
                    turns.append(diagnosis)
                    notes = (diagnosis.get("final_text") or "").strip()
                    row.update(diagnosis_stop=diagnosis["stop_reason"], diagnosis_used=bool(notes))
                    if notes:
                        prompt += (
                            "\nOpenCode diagnosis to verify against the source\n"
                            + notes[:4000]
                            + "\n"
                        )
                        (directory / "prompt.txt").write_text(prompt)
                result = native.turn(prompt, verbose=False)
                turns.append(result)
            stop = result["stop_reason"]
            context = result["graph"].get("rendered_context")
            if context:
                (directory / "graph-context.txt").write_text(context, encoding="utf-8")
            save(directory / "opencode.json", result)
            tokens = [(turn.get("totals") or {}).get("total_tokens") for turn in turns]
            row.update(
                stop=stop,
                seconds=round(sum(turn["turn_wall_time_seconds"] for turn in turns), 3),
                tokens=sum(tokens) if all(count is not None for count in tokens) else None,
                graph_status=result["graph"]["status"],
                **sum_counts([native_usage(turn) for turn in turns]),
            )
        else:
            nearby = task["PASS_TO_PASS"][:8]
            regression_before = check(scored, lambda: 30, 30, selectors_=nearby)
            regressions = [node for node in nearby if passed(regression_before, node)]
            if not regressions:
                regressions = [target]
            with suppress(ValueError):
                row["prior_revision"] = git(scored, "rev-parse", "HEAD^").strip()
            wrapped = (
                partial(wrapped_proposal, root, directory, editor=editor, codex=wrapped_codex)
                if editor is not None or wrapped_codex is not None
                else None
            )
            report = diagnose(
                scored,
                directory / "diagnosis",
                check,
                target,
                regressions,
                issue_for(task),
                timeout,
                row.get("prior_revision"),
                port=port,
                thinking=thinking,
                wrapped=wrapped,
                openai_model=openai_model,
            )
            proposal = report.get("proposal") or {}
            diff = proposal.get("diff", "")
            attempts = report["model_attempts"]
            row.update(
                stop=attempts[-1]["status"] if attempts else report["status"],
                seconds=round(report["metrics"]["wall_seconds"], 3),
                probes=len(report["probes"]),
                tokens=report["metrics"]["reported_model_tokens"],
                origin=proposal.get("origin"),
                **sum_counts(
                    [
                        a.get("token_usage")
                        or token_counts(
                            a.get("usage", {}).get("prompt_tokens"),
                            a.get("usage", {}).get("cached_input_tokens"),
                            a.get("usage", {}).get("output_tokens"),
                        )
                        for a in attempts
                    ]
                ),
            )
            if report["status"] != "verified":
                if diff and (report.get("verification") or {}).get("status") == "rejected":
                    (directory / "rejected.diff").write_text(diff, encoding="utf-8")
                    return {**row, "status": "invalid_fixture" if anomalous else "rejected_patch"}
                diff = ""
        if native is not None or codex is not None:
            if git(root, "rev-parse", "HEAD").strip() != base:
                raise ValueError("The coding agent modified the chain's Git history")
            git(root, "add", "-AN", "--", ".")
            diff = git(root, "diff", "HEAD", "--no-ext-diff", "--binary")
        if not diff.strip():
            if (codex is not None and row["stop"] == "error") or (
                (wrapped_codex is not None or openai_model is not None)
                and row["stop"] == "transport_error"
            ):
                return {**row, "status": "infrastructure_error"}
            return {**row, "status": "invalid_fixture" if anomalous else "no_patch"}
        (directory / "proposed.diff").write_text(diff)
        if any(
            is_test(file.path) or file.is_binary_file or "\n" in file.path
            for file in PatchSet(diff)
        ):
            return {**row, "status": "rejected_test_or_binary_edit"}
        apply(scored, diff)
        after = evaluate(check, scored, task, TEST_LIMIT)
        save(directory / "after.json", after)
        if anomalous:
            return {
                **row,
                "status": "invalid_fixture",
                "listed_checks_passed": not after["unpassed"],
            }
        if after["unpassed"]:
            return {**row, "status": "unresolved", "unpassed": after["unpassed"]}
        if native is None and codex is None:
            apply(root, diff)
        accept(root, f"Resolve {key}")
        return {**row, "status": "resolved"}
    finally:
        shutil.rmtree(scored)


def summarize(out: Path) -> None:
    trials = out / "runs"
    results = [
        (path.relative_to(out), json.loads(path.read_text()))
        for path in trials.glob("*/*/*/result.json")
    ]
    errors = sorted(trials.glob("*/*/error.json"))
    results.sort(
        key=lambda item: (item[0].parts[1], list(ARMS).index(item[1]["arm"]), item[1]["task"])
    )
    save(out / "results.json", [row for _, row in results])
    lines = [
        "# ChainSWE comparison",
        "",
        "[Detailed report](report.md) · [Model outputs](model-outputs.md)",
        "",
        f"Model {configured_model(out)}. Reference changed lines are additions plus deletions.",
        "",
        "Each arm carries forward its accepted edits. Model requests use the issue and observed "
        "local test output. Reference patches are used in a separate validation checkout.",
        "",
        "The tests run on macOS in separate Python environments with the ChainSWE test patches "
        "and listed pytest node IDs. The OpenMDAO 2718 tests reward reversing the prior fix. "
        "The issue asks for a Windows CI change, so 2718 has no scored verdict.",
        "",
        "| Repository or chain | Task | Configuration | Result | Stop | Seconds | "
        "Cached input | Uncached input | Output |",
        "| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for detail, row in results:
        output_name = detail.parts[1]
        lines.append(
            f"| {output_name} | {row['task']} | {ARMS[row['arm']]} | "
            f"[{row['status']}]({detail}) | {row.get('stop', '')} | {row.get('seconds') or ''} | "
            + " | ".join(
                str(row.get(k)) if row.get(k) is not None else "—"
                for k in ("cached_input_tokens", "uncached_input_tokens", "output_tokens")
            )
            + " |"
        )
    if errors:
        lines.extend(["", "## Run errors", ""])
        for path in errors:
            error = json.loads(path.read_text())
            lines.append(
                f"- {error['repo']} · {ARMS[error['arm']]} [error details]({path.relative_to(out)})"
            )
    (out / "comparison.md").write_text("\n".join(lines) + "\n")


def write_output_index(out: Path, chains: list[dict[str, Any]], arms: list[str]) -> Path:
    lines = [
        "# ChainSWE model outputs",
        "",
        "Links appear as model outputs are saved for this run.",
        "",
        "| Repository or chain | Task | Configuration | Input text | Model outputs | Diagnosis |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for chain in chains:
        output_name = chain_output_name(chain)
        for task in chain["bug_fixes"]:
            key = task["swebench_instance_id"]
            for arm in arms:
                directory = Path("runs") / output_name / arm / key
                full = arm in DIAGNOSIS_ARMS
                file = (
                    "model-outputs.json"
                    if full
                    else "codex.json"
                    if arm == "codex"
                    else "opencode.json"
                )
                output_path = directory / file
                diagnosis_path = directory / (
                    "diagnosis/report.json" if full else "opencode-diagnosis.json"
                )
                output = f"[Model output]({output_path})" if (out / output_path).is_file() else ""
                diagnosis = (
                    f"[Diagnosis output]({diagnosis_path})"
                    if (out / diagnosis_path).is_file()
                    else ""
                )
                if arm in {WRAPPED_ARM, WRAPPED_CODEX_ARM}:
                    backend = "codex" if arm == WRAPPED_CODEX_ARM else "opencode"
                    links = [
                        f"[{trace.stem}]({trace.relative_to(out)})"
                        for trace in sorted((out / directory).glob(f"{backend}-attempt-*.json"))
                    ]
                    output = " · ".join(filter(None, [output, *links]))
                if not output and not diagnosis:
                    continue
                inputs = " · ".join(input_links(out, directory))
                lines.append(
                    f"| {output_name} | {key} | {ARMS[arm]} | {inputs} | {output} | {diagnosis} |"
                )
    return write_markdown(out / "model-outputs.md", lines)


def input_links(out: Path, directory: Path) -> list[str]:
    inputs = [(directory / "prompt.txt", "Task prompt")]
    inputs.append((directory / "diagnosis-prompt.txt", "Diagnosis prompt"))
    inputs.append((directory / "graph-context.txt", "Injected graph context"))
    inputs.extend(
        (file.relative_to(out), f"Model input {i}")
        for i, file in enumerate(sorted((out / directory).glob("model-input-*.txt")), 1)
    )
    return [f"[{label}]({path})" for path, label in inputs if (out / path).is_file()]


def write_markdown(path: Path, lines: list[str]) -> Path:
    content = "\n".join(lines) + "\n"
    if not path.exists() or path.read_text(encoding="utf-8") != content:
        temp = path.with_suffix(".tmp")
        temp.write_text(content, encoding="utf-8")
        temp.replace(path)
    return path


def report_block(text: str, language: str = "") -> list[str]:
    fence = "`" * max(3, max((len(ticks) + 1 for ticks in re.findall(r"`+", text)), default=0))
    return [f"{fence}{language}", text.rstrip(), fence, ""]


def saved_graph_size(path: Path) -> dict[str, int] | None:
    if not path.is_file():
        return None
    snapshot = json.loads(path.read_text())
    return {"nodes": len(snapshot["nodes"]), "edges": len(snapshot["edges"])}


def write_report(out: Path, chains: list[dict[str, Any]], arms: list[str]) -> Path:
    lines = [
        "# ChainSWE evaluation report",
        "",
        "[Comparison](comparison.md) · [Model outputs](model-outputs.md)",
        "",
        f"Model `{configured_model(out)}`. Graph additions count node IDs and edge triples "
        "present after the turn that were absent before it. Complete Gatekeeper compares the "
        "turn's workspace graph with its diagnosis graph. Older turns use the previous snapshot.",
        "",
    ]
    for chain in chains:
        lines += [
            f"## {chain['repo']}",
            "",
            f"**Chain ID** `{chain['continuous_id']}`",
            "",
            f"**Base commit** `{chain['base_commit']}`",
            "",
        ]
        for arm in arms:
            trial = Path("runs") / chain_output_name(chain) / arm
            initial = trial / "initial-graph.json"
            previous_size = saved_graph_size(out / initial)
            lines += [f"### {ARMS[arm]}", ""]
            if previous_size is not None:
                lines += [
                    f"Initial graph size **{previous_size['nodes']} nodes** · "
                    f"**{previous_size['edges']} edges**. [Initial graph]({initial})",
                    "",
                ]
            elif arm in {"opencode", "opencode-diagnosis", "codex"}:
                lines += ["Graph disabled.", ""]
            else:
                lines += ["Initial graph pending.", ""]
            for task in chain["bug_fixes"]:
                key = task["swebench_instance_id"]
                directory = trial / key
                root = out / directory
                lines += [f"#### {task['order']}. {key}", "", "**Input**", ""]
                prompt = root / "prompt.txt"
                planned = prompt_for(task, {"output": ""}).split("\n\nObserved local check\n", 1)[0]
                lines += report_block(prompt.read_text() if prompt.is_file() else planned)
                links = input_links(out, directory)
                if links:
                    lines += [" · ".join(links), ""]
                lines += ["**Expected output**", "", "Reference patch", ""]
                lines += report_block(task["patch"], "diff")
                lines += ["Tests expected to pass after the fix", ""]
                lines += [f"- `{node}`" for node in task["FAIL_TO_PASS"]]
                lines += ["", "**Observed output**", ""]
                result = root / "result.json"
                if result.is_file():
                    row = json.loads(result.read_text())
                    stop = row.get("stop")
                    lines += [f"Result `{row['status']}`" + (f" · `{stop}`" if stop else ""), ""]
                    if row.get("detail"):
                        lines += report_block(row["detail"])
                else:
                    row = {}
                    lines += ["Result pending.", ""]
                trace_file = "codex.json" if arm == "codex" else "opencode.json"
                native, full = root / trace_file, root / "model-outputs.json"
                diagnosis = root / "opencode-diagnosis.json"
                if diagnosis.is_file():
                    lines += [f"[OpenCode diagnosis]({directory}/opencode-diagnosis.json)", ""]
                    diagnosis_result = json.loads(diagnosis.read_text())
                    lines += [f"Diagnosis stop `{diagnosis_result['stop_reason']}`", ""]
                    if notes := diagnosis_result.get("final_text"):
                        lines += report_block(notes)
                if native.is_file():
                    lines += [f"[{ARMS[arm]} trace]({directory}/{trace_file})", ""]
                    final = json.loads(native.read_text()).get("final_text")
                    if final:
                        lines += report_block(final)
                if full.is_file():
                    lines += [f"[Gatekeeper model responses]({directory}/model-outputs.json)", ""]
                    lines += report_block(full.read_text(), "json")
                if arm == WRAPPED_CODEX_ARM:
                    for trace in sorted(root.glob("codex-attempt-*.json")):
                        lines += [f"[{trace.stem}]({directory}/{trace.name})", ""]
                for file, label in (
                    ("proposed.diff", "Proposed patch"),
                    ("rejected.diff", "Rejected patch"),
                    ("before.json", "Before checks"),
                    ("after.json", "After checks"),
                    ("graph-before.json", "Graph before turn"),
                    ("diagnosis/report.json", "Diagnosis report"),
                ):
                    if (root / file).is_file():
                        lines += [f"[{label}]({directory}/{file})", ""]
                before_size = row.get("graph_before") or saved_graph_size(
                    root / "graph-before.json"
                )
                after_size = row.get("graph_after") or saved_graph_size(root / "graph.json")
                if after_size is not None:
                    lines += [f"[Graph after turn]({directory}/graph.json)", ""]
                    before_size = before_size or previous_size
                    lines += [
                        "| Graph size | Nodes | Edges |",
                        "| --- | ---: | ---: |",
                    ]
                    if before_size is not None:
                        lines.append(
                            f"| Before turn | {before_size['nodes']} | {before_size['edges']} |"
                        )
                    lines.append(f"| After turn | {after_size['nodes']} | {after_size['edges']} |")
                    if "nodes_added" in row:
                        lines.append(
                            f"| Added this turn | {row['nodes_added']} | {row['edges_added']} |"
                        )
                    lines.append("")
                    previous_size = after_size
                elif before_size is not None:
                    lines += [
                        f"Graph before turn **{before_size['nodes']} nodes** · "
                        f"**{before_size['edges']} edges**.",
                        "",
                    ]
                if row.get("graph_error"):
                    lines += report_block(row["graph_error"])
    return write_markdown(out / "report.md", lines)


def print_artifact(label: str, path: Path) -> None:
    target = str(path)
    if sys.stdout.isatty():
        target = f"\x1b]8;;{path.as_uri()}\x1b\\{target}\x1b]8;;\x1b\\"
    print(f"{label} {target}", flush=True)


def resolve_sub_dir(explicit: Path | None, out: Path, subname: str) -> Path:
    if explicit and explicit.is_dir():
        return explicit.resolve()
    target = out / subname
    if target.is_dir():
        return target.resolve()
    repo_root = Path(__file__).resolve().parents[3]
    candidates = sorted(repo_root.glob(f"gatekeeper-graph/out/*/{subname}"), reverse=True)
    for cand in candidates:
        if cand.is_dir():
            return cand.resolve()
    candidates = sorted(out.parent.glob(f"*/{subname}"), reverse=True)
    for cand in candidates:
        if cand.is_dir():
            return cand.resolve()
    raise FileNotFoundError(
        f"Could not find '{subname}' directory in {out} or existing benchmark outputs. "
        f"Specify --{subname}-dir."
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=None,
        help="Path to parquet snapshot data directory (auto-discovered if omitted)",
    )
    parser.add_argument("--out", type=Path, required=True, help="Parent directory for new runs")
    parser.add_argument(
        "--seeds-dir",
        type=Path,
        default=None,
        help="Path to seed git repositories (auto-discovered if omitted)",
    )
    parser.add_argument(
        "--env-dir",
        type=Path,
        default=None,
        help="Path to repo virtualenvs (auto-discovered if omitted)",
    )
    parser.add_argument(
        "--opencode-bin",
        type=Path,
        default=None,
        help="Path to opencode binary (auto-discovered if omitted)",
    )
    parser.add_argument("--rg-bin", type=Path, help="Path to ripgrep for the OpenCode arms")
    parser.add_argument("--timeout", type=float, default=500)
    parser.add_argument("--ports", nargs="+", type=int, default=OLLAMA_PORTS, metavar="PORT")
    parser.add_argument(
        "--trials", type=int, default=1, help="Number of independent comparison runs"
    )
    parser.add_argument(
        "--model", default=MODEL, help="installed Ollama tag (default: %(default)s)"
    )
    parser.add_argument(
        "--full-gatekeeper-provider",
        choices=("ollama", "openai"),
        default="ollama",
        help="Model provider for the standalone full-gatekeeper arm",
    )
    parser.add_argument(
        "--openai-model",
        default=CODEX_MODEL,
        help="OpenAI API model for full-gatekeeper at low effort (default: %(default)s)",
    )
    parser.add_argument("--thinking", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--configs", dest="arm", action="extend", nargs="+", choices=ARMS)
    parser.add_argument(
        "--workers", type=int, choices=range(1, 5), help="one worker per selected port by default"
    )
    parser.add_argument(
        "--repo",
        action="append",
        metavar="REPO_OR_CHAIN_ID",
        help="Select a curated repository or any chain ID in the dataset (repeatable)",
    )
    parser.add_argument("--arm", action="append", choices=ARMS)
    parser.add_argument("-control", "--control", choices=("codex",), help="Add a control arm")
    parser.add_argument("--control-only", action="store_true", help="Run only the Codex control")
    parser.add_argument("--phase", choices=("selection", "reference", "run"), default="run")
    args = parser.parse_args()
    if (
        not 1 <= len(args.ports) <= 4
        or len(set(args.ports)) != len(args.ports)
        or any(not 1 <= port <= 65535 for port in args.ports)
    ):
        parser.error("--ports requires one to four distinct port numbers from 1 to 65535")
    args.workers = len(args.ports) if args.workers is None else args.workers
    if args.workers != len(args.ports):
        parser.error("--workers must equal the number of --ports")
    if not 0 < args.timeout < float("inf"):
        parser.error("--timeout must be finite and positive")
    if args.trials < 1:
        parser.error("--trials must be positive")
    if args.trials > 1 and args.phase != "run":
        parser.error("--trials applies to the run phase")
    args.repo = args.repo or ["xarray"]
    if args.control_only:
        if args.phase != "run" or any(arm != "codex" for arm in (args.arm or ())):
            parser.error("--control-only requires run phase and accepts only the codex arm")
        args.control, args.arm = "codex", ["codex"]
    if "codex" in (args.arm or ()) and args.control != "codex":
        parser.error("--arm codex requires --control codex")
    parent = args.out.resolve()
    parent.mkdir(parents=True, exist_ok=True)
    out = Path(mkdtemp(prefix=f"{args.phase}-", dir=parent))

    try:
        chains = load_selection(args.dataset.resolve() if args.dataset else None, out, args.repo)
    except ValueError as exc:
        parser.error(str(exc))
    if args.phase == "selection":
        return 0

    if args.phase == "reference":
        link_run_inputs(out, args)
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            for future in as_completed(
                [pool.submit(preflight, chain, out, args.timeout) for chain in chains]
            ):
                future.result()
        return 0
    selection = out / "selection.json"
    exit_code = 0
    for trial in range(1, args.trials + 1):
        if trial > 1:
            out = Path(mkdtemp(prefix="run-", dir=parent))
            shutil.copyfile(selection, out / selection.name)
        print_artifact(f"Trial {trial}/{args.trials}", out)
        exit_code |= run_comparison(out, chains, args, trial_number=trial)
    return exit_code


def link_run_inputs(out: Path, args: argparse.Namespace) -> None:
    for name, explicit in (("seeds", args.seeds_dir), ("env", args.env_dir)):
        (out / name).symlink_to(resolve_sub_dir(explicit, out.parent, name))


def configured_model(out: Path) -> str:
    config = out / "run-config.json"
    if not config.is_file():
        return MODEL
    settings = json.loads(config.read_text())
    model = settings["model"]
    codex = settings.get("codex_model")
    openai = settings.get("openai_model")
    models = [model] if settings.get("ports") or not (codex or openai) else []
    if codex:
        models.append(f"{codex} (Codex CLI, {settings['codex_reasoning_effort']} effort)")
    if openai:
        models.append(f"{openai} (OpenAI API, {settings['openai_reasoning_effort']} effort)")
    return ", ".join(models)


def preflight_model(name: str, ports: Sequence[int]) -> None:
    digests = set()
    with httpx.Client(timeout=10, trust_env=False) as client:
        for port in ports:
            model._require_ssh_listener(port)
            entries = (
                client.get(f"http://127.0.0.1:{port}/api/tags").raise_for_status().json()["models"]
            )
            available = {entry["name"]: entry.get("digest") for entry in entries}
            if not available.get(name):
                raise ValueError(
                    f"port {port} does not serve {name!r}; "
                    f"installed tags: {', '.join(sorted(available))}"
                )
            digests.add(available[name])
    if len(digests) != 1:
        raise ValueError(f"selected ports serve different digests for {name!r}")


def run_comparison(
    out: Path, chains: list[dict[str, Any]], args: argparse.Namespace, *, trial_number: int
) -> int:
    arms = list(dict.fromkeys(args.arm or DEFAULT_ARMS))
    if args.control == "codex" and "codex" not in arms:
        arms.append("codex")
    priority = {"codex": 0, "full-gatekeeper": 1}
    arms.sort(key=lambda arm: priority.get(arm, 2))
    openai_model = (
        args.openai_model
        if "full-gatekeeper" in arms and args.full_gatekeeper_provider == "openai"
        else None
    )
    use_ollama = any(
        arm not in CODEX_ARMS and not (arm == "full-gatekeeper" and openai_model is not None)
        for arm in arms
    )
    use_codex = any(arm in CODEX_ARMS for arm in arms)
    reuse_control = "codex" in arms and WRAPPED_CODEX_ARM not in arms
    offset = (trial_number - 1) % len(args.ports)
    ports = args.ports[offset:] + args.ports[:offset]
    save(
        out / "run-config.json",
        {
            "model": args.model if use_ollama else openai_model or CODEX_MODEL,
            "thinking": args.thinking if use_ollama else None,
            "ports": ports if use_ollama else [],
            "codex_model": CODEX_MODEL if use_codex else None,
            "codex_reasoning_effort": CODEX_EFFORT if use_codex else None,
            "openai_model": openai_model,
            "openai_reasoning_effort": CODEX_EFFORT if openai_model is not None else None,
            "reuse_codex_control": reuse_control,
            "workers": args.workers,
            "trial": trial_number,
            "trials": args.trials,
            "timeout": args.timeout,
            "arms": arms,
            "model_token_budget": None,
        },
    )
    if openai_model is not None and not os.environ.get("OPENAI_API_KEY"):
        detail = "Set OPENAI_API_KEY for the full-gatekeeper OpenAI backend."
        save(out / "setup-error.json", {"model": openai_model, "detail": detail})
        print(detail, file=sys.stderr, flush=True)
        return 1
    if use_ollama:
        try:
            preflight_model(args.model, ports)
        except (OSError, ValueError, httpx.HTTPError, subprocess.SubprocessError) as exc:
            save(out / "setup-error.json", {"model": args.model, "detail": str(exc)})
            print(f"Model setup failed: {exc}", file=sys.stderr, flush=True)
            return 1
    output_index = write_output_index(out, chains, arms)
    report = write_report(out, chains, arms)
    summarize(out)
    print_artifact("Comparison report", out / "comparison.md")
    print_artifact("Model outputs", output_index)
    print_artifact("Detailed report", report)

    if use_ollama:
        (out / "gatekeeper.toml").write_text(
            f'[llm]\nnum_ctx = {CONTEXT_LIMIT}\nnum_predict = -1\nkeep_alive = "-1s"\n'
        )
    jobs = []
    for chain in chains:
        for arm in arms:
            trial = out / "runs" / chain_output_name(chain) / arm
            if arm == "codex" and reuse_control:
                reused = saved_control(out, chain)
                if len(reused) == len(chain["bug_fixes"]):
                    link_control(trial, reused)
                    continue
            jobs.append((chain, arm, trial))

    binary = ripgrep = None
    native_error = None
    if any(arm in OPENCODE_ARMS for _, arm, _ in jobs):
        try:
            binary_path = (
                args.opencode_bin.expanduser().resolve()
                if args.opencode_bin
                else shutil.which("opencode")
            )
            binary_path = binary_path or (Path.home() / ".opencode/bin/opencode")
            executable = shutil.which(str(Path(binary_path).expanduser()))
            if executable is None:
                raise FileNotFoundError("Could not find executable OpenCode. Set --opencode-bin.")
            binary = Path(executable).resolve()
            ripgrep = find_ripgrep(args.rg_bin)
        except OSError as exc:
            native_error = exc

    def record_error(trial: Path, exc: Exception) -> None:
        detail = f"{type(exc).__name__}: {exc}"
        error = {"repo": trial.parent.name, "arm": trial.name, "detail": detail}
        save(trial / "error.json", error)
        print(f"{error['repo']} {error['arm']}: {detail}", file=sys.stderr, flush=True)

    run_failed = False
    ready = []
    codex_command = shutil.which("codex") if use_codex else None
    codex = Path(codex_command).resolve() if codex_command else None
    for chain, arm, trial in jobs:
        if native_error is not None and arm in OPENCODE_ARMS:
            record_error(trial, native_error)
            run_failed = True
            continue
        if arm in CODEX_ARMS and codex is None:
            record_error(trial, FileNotFoundError("Could not find the Codex CLI on PATH."))
            run_failed = True
            continue
        ready.append((chain, arm, trial))
    if ready:
        link_run_inputs(out, args)

    groups = (
        [job for job in ready if job[1] == "codex"],
        [job for job in ready if job[1] == WRAPPED_CODEX_ARM],
        [job for job in ready if job[1] not in CODEX_ARMS],
    )
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for pending in groups:
            idle = list(ports)
            futures = {}
            while pending or futures:
                for port in idle[:]:
                    busy = {trial for trial, _ in futures.values()}
                    index = next(
                        (
                            i
                            for i, (_, arm, trial) in enumerate(pending)
                            if arm != WRAPPED_ARM
                            or not any(
                                other.parent == trial.parent
                                and other.name in {"full-gatekeeper", "opencode"}
                                for other in busy | {job[2] for job in pending}
                            )
                        ),
                        None,
                    )
                    if index is None:
                        break
                    chain, arm, trial = pending.pop(index)
                    idle.remove(port)
                    api_model = openai_model if arm == "full-gatekeeper" else None
                    backend = (
                        CODEX_MODEL if arm in CODEX_ARMS else api_model or f"Ollama port {port}"
                    )
                    print(f"Starting {trial.parent.name} {arm} on {backend}", flush=True)
                    if arm == "codex" and reuse_control and codex is not None:
                        future = pool.submit(run_control, chain, out, codex, args.timeout)
                    else:
                        future = pool.submit(
                            run_arm,
                            chain,
                            out,
                            arm,
                            port,
                            codex if arm in CODEX_ARMS else binary,
                            ripgrep,
                            args.timeout,
                            thinking=args.thinking,
                            model_name=args.model,
                            openai_model=api_model,
                        )
                    futures[future] = trial, port
                done, _ = wait(futures, timeout=1, return_when=FIRST_COMPLETED)
                for future in done:
                    trial, port = futures.pop(future)
                    idle.append(port)
                    try:
                        future.result()
                    except Exception as exc:
                        record_error(trial, exc)
                        run_failed = True
                if done:
                    summarize(out)
                    write_output_index(out, chains, arms)
                    write_report(out, chains, arms)
    summarize(out)
    write_output_index(out, chains, arms)
    write_report(out, chains, arms)
    return int(run_failed)


if __name__ == "__main__":
    raise SystemExit(main())
