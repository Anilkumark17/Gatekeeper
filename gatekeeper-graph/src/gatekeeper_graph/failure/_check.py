"""Subprocess entry point for isolated Python checks."""

from __future__ import annotations

import json
import os
import runpy
import sys
from pathlib import Path
from typing import Any


def guard(root: Path) -> None:
    runtime = tuple(
        Path(path).resolve() for path in sys.path if path and not Path(path).is_relative_to(root)
    )

    def check(raw: Any, *, write: bool = False, dir_fd: Any = None) -> None:
        if isinstance(raw, int):
            if write and raw not in {1, 2}:
                raise PermissionError("writes by file descriptor are disabled")
            return
        if raw is None:
            return
        if dir_fd not in {None, -1}:
            raise PermissionError("directory descriptors are disabled")
        path = Path(os.fsdecode(raw)).resolve()
        if path.is_relative_to(root):
            return
        if path == Path(os.devnull) or (not write and any(path.is_relative_to(p) for p in runtime)):
            return
        raise PermissionError(f"path outside the disposable Python workspace: {raw}")

    # Resolving a path inside the audit callback can trigger further read events.
    busy = False

    def audit(event: str, args: tuple[Any, ...]) -> None:
        nonlocal busy
        if busy:
            return
        busy = True
        try:
            if event == "open":
                raw, _, flags = args
                check(raw, write=bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)))
            elif event == "sqlite3.connect":
                database = os.fsdecode(args[0])
                if database.startswith("file:"):
                    raise PermissionError("SQLite file URIs need an OS-isolated runner")
                if database not in {":memory:", ""}:
                    check(database, write=True)
            elif event in {"os.listdir", "os.scandir", "os.chdir"}:
                check(args[0])
            elif event in {
                "os.remove",
                "os.rmdir",
                "os.truncate",
                "os.mkdir",
                "os.chmod",
                "os.chown",
                "os.utime",
                "os.setxattr",
                "os.removexattr",
                "os.chflags",
            }:
                directory_fd = (
                    args[-1]
                    if event
                    in {
                        "os.remove",
                        "os.rmdir",
                        "os.mkdir",
                        "os.chmod",
                        "os.chown",
                        "os.utime",
                    }
                    else None
                )
                check(args[0], write=True, dir_fd=directory_fd)
            elif event == "os.rename":
                check(args[0], write=True, dir_fd=args[2])
                check(args[1], write=True, dir_fd=args[3])
            elif event in {
                "os.link",
                "os.symlink",
                "os.fork",
                "os.forkpty",
                "os.exec",
                "os.system",
                "os.posix_spawn",
                "subprocess.Popen",
                "ctypes.dlopen",
            } or event.startswith("socket."):
                raise PermissionError(f"{event} is disabled in the disposable Python workspace")
        finally:
            busy = False

    sys.addaudithook(audit)


class PublicResults:
    def __init__(self) -> None:
        self.collected: list[str] = []
        self.results: dict[str, dict[str, str]] = {}

    def pytest_collection_finish(self, session: Any) -> None:
        self.collected = sorted(item.nodeid for item in session.items)

    def pytest_runtest_logreport(self, report: Any) -> None:
        status = str(report.outcome)
        if hasattr(report, "wasxfail"):
            status = "xpass" if status == "passed" else "xfail"
        self.results.setdefault(report.nodeid, {})[report.when] = status


def main() -> int:
    mode, receipt, *args = sys.argv[1:]
    root = Path.cwd().resolve()
    guard(root)
    sys.path[:0] = [str(root), str(root / "src")]
    if mode == "pytest":
        import pytest

        config = next(
            (
                name
                for name in ("pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg")
                if (root / name).is_file()
            ),
            os.devnull,
        )
        evidence = PublicResults()
        status = pytest.main(
            [
                "-c",
                config,
                "--rootdir",
                ".",
                "-o",
                "addopts=",
                "-p",
                "no:cacheprovider",
                "--tb=short",
                "-q",
                "--",
                *args,
            ],
            plugins=[evidence],
        )
        Path(receipt).write_text(json.dumps(vars(evidence)), encoding="utf-8")
        return int(status)
    if args[0] == "-m":
        sys.argv = args[1:]
        runpy.run_module(args[1], run_name="__main__", alter_sys=True)
    else:
        sys.argv = args
        runpy.run_path(args[0], run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
