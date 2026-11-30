"""Bound the duration and output of each check in a fresh disposable copy."""

from __future__ import annotations

import json
import os
import re
import selectors
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from gatekeeper_graph.failure.workspace import Remaining, fresh_copy, public_path

OUTPUT_BYTES = 48_000
_BOOTSTRAP = Path(__file__).with_name("_check.py")
_ERROR = re.compile(r"(?m)^(?:E\s+)?((?:[\w.]+\.)?\w+(?:Error|Exception)|AssertionError)\b")


class Exhausted(ValueError):
    pass


@dataclass(frozen=True)
class Execution:
    returncode: int | None
    output: str
    seconds: float
    error: str | None = None


def execute(
    command: list[str],
    cwd: Path,
    env: dict[str, str],
    timeout: float,
    *,
    stdin: bytes | None = None,
    output_limit: int = OUTPUT_BYTES,
) -> Execution:
    started = time.monotonic()
    deadline = started + timeout
    output = bytearray()
    error = None
    # The request is written before spawning so stdin cannot block the wall-clock limit.
    from tempfile import TemporaryFile

    try:
        with TemporaryFile() as input_file:
            input_file.write(stdin or b"")
            input_file.seek(0)
            proc = subprocess.Popen(
                command,
                cwd=cwd,
                env=env,
                stdin=input_file,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            assert proc.stdout is not None
            try:
                with proc.stdout, selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout, selectors.EVENT_READ)
                    while True:
                        wait = deadline - time.monotonic()
                        if wait <= 0 or not selector.select(wait):
                            raise subprocess.TimeoutExpired(command[0], timeout)
                        chunk = os.read(proc.stdout.fileno(), 8192)
                        if not chunk:
                            break
                        output.extend(chunk)
                        if len(output) > output_limit:
                            del output[:-output_limit]
                exit_code = proc.wait(timeout=max(0, deadline - time.monotonic()))
                if exit_code < 0:
                    error = f"{Path(command[0]).name} stopped by {signal.Signals(-exit_code).name}"
            except subprocess.TimeoutExpired:
                error = "timeout"
                exit_code = None
            finally:
                # Descendants holding files or pipes must stop before the copy is removed.
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
    except OSError as exc:
        error = str(exc)
        exit_code = None
    return Execution(exit_code, output.decode(errors="replace"), time.monotonic() - started, error)


_SANDBOX = "/usr/bin/sandbox-exec"
public_check_sandbox: ContextVar[Callable[[list[str], Path], list[str]] | None] = ContextVar(
    "public_check_sandbox", default=None
)


@lru_cache(maxsize=1)
def _mac_sandbox_available() -> bool:
    if sys.platform != "darwin" or not Path(_SANDBOX).is_file():
        return False
    try:
        return (
            subprocess.run(
                [_SANDBOX, "-p", "(version 1) (allow default)", "/usr/bin/true"],
                capture_output=True,
                timeout=1,
                check=False,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def _mac_sandbox(command: list[str], root: Path) -> list[str]:
    profile = (
        "(version 1) (allow default) (deny network*) (deny file-write*) "
        f'(allow file-write* (subpath {json.dumps(str(root))}) (literal "/dev/null"))'
    )
    return [_SANDBOX, "-p", profile, *command]


def application_paths(argv: list[str], files: set[str]) -> list[str]:
    direct = argv[1] if len(argv) > 1 and Path(argv[0]).name.startswith("python") else argv[0]
    if direct == "-m" and len(argv) > 2:
        module = argv[2].replace(".", "/")
        return [
            path
            for prefix in ("", "src/")
            for tail in (".py", "/__main__.py")
            if (path := prefix + module + tail) in files
        ]
    direct = direct.removeprefix("./")
    return [direct] if direct in files else []


def _command(
    root: Path,
    selectors_: list[str],
    argv: list[str],
    receipt: Path,
) -> list[str]:
    python = [sys.executable, "-I", "-B", str(_BOOTSTRAP)]
    if selectors_:
        check = [*python, "pytest", receipt.as_posix(), *selectors_]
        if sandbox := public_check_sandbox.get():
            return sandbox(check, root)
        return _mac_sandbox(check, root) if _mac_sandbox_available() else check
    if Path(argv[0]).name in {"python", "python3", Path(sys.executable).name}:
        args = argv[1:]
        module = len(args) >= 2 and args[0] == "-m"
        script = bool(
            args and public_path(args[0].removeprefix("./")) and (root / args[0]).is_file()
        )
        if not (module or script):
            raise ValueError("Python application command needs a public script or a module")
        check = [*python, "application", "-", *args]
        if sandbox := public_check_sandbox.get():
            return sandbox(check, root)
        return _mac_sandbox(check, root) if _mac_sandbox_available() else check
    raise ValueError("application commands must use a Python script or module")


def check(
    original: Path,
    remaining: Remaining,
    test_seconds: float,
    *,
    selectors_: list[str] | None = None,
    argv: list[str] | None = None,
    expect: str | None = None,
) -> dict[str, Any]:
    selections = selectors_ or []
    application = argv or []
    started = time.monotonic()
    with TemporaryDirectory(prefix="check-", dir=original.parent) as tmp:
        root = fresh_copy(original, Path(tmp) / "workspace")
        home = root / ".failure-runtime"
        home.mkdir()
        receipt = home / "pytest.json"
        env = {
            "PATH": os.defpath,
            "HOME": str(home),
            "TMPDIR": str(home),
            "XDG_CACHE_HOME": str(home),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "TERM": "dumb",
            "NO_COLOR": "1",
        }
        try:
            command = _command(root, selections, application, receipt.relative_to(root))
        except ValueError as exc:
            result = Execution(None, "", time.monotonic() - started, str(exc))
        else:
            result = execute(command, root, env, min(remaining(), test_seconds))
        output = result.output.replace(str(root) + "/", "").replace(str(root), ".")
        behavior: dict[str, Any] = {}
        if receipt.is_file() and not receipt.is_symlink() and not home.is_symlink():
            with suppress(ValueError, OSError):
                behavior = json.loads(receipt.read_bytes())
        identities = behavior.get("collected", [])
        stages = behavior.get("results", {})
    signature = None
    if expect:
        signature = expect if expect in output else None
    elif match := _ERROR.search(output):
        signature = match[1]
    status = "execution_error"
    if result.error == "timeout":
        status = "timeout"
    elif not result.error and selections and identities and stages and result.returncode in {0, 1}:
        status = "passed" if result.returncode == 0 else "failed"
    elif not result.error and not selections:
        if result.returncode == 0:
            status = "passed"
        elif result.returncode not in {None, 126, 127} and result.returncode > 0 and signature:
            status = "failed"
    return {
        "status": status,
        "command": ["python", "-m", "pytest", *selections] if selections else application,
        "exit_code": result.returncode,
        "output": output,
        "signature": signature,
        "tests": stages,
        "collected": identities,
        "seconds": result.seconds,
        "error": result.error,
        "isolation": (
            "macOS sandbox" if public_check_sandbox.get() or _mac_sandbox_available()
            else "Python audit hooks"
        ),
    }


def all_passed(run: dict[str, Any]) -> bool:
    return bool(
        run["status"] == "passed"
        and run["collected"]
        and all(
            run["tests"].get(node) == {"setup": "passed", "call": "passed", "teardown": "passed"}
            for node in run["collected"]
        )
    )
