"""
Workspace isolation and security enforcement for Gatekeeper benchmarks.
"""

import json
import os
import sys
import sysconfig
from pathlib import Path
from typing import Tuple, List

FORBIDDEN_PATTERNS = [
    "hidden_tests",
    "reference_solutions",
    "requirements.json",
    "manifest.json",
    ".eval-context"
]


class IsolationViolationError(Exception):
    """Raised when an agent workspace contains unauthorized evaluator assets."""
    pass


def verify_workspace_isolation(workspace_path: Path, assets_dir: Path) -> Tuple[bool, List[str]]:
    """
    Verifies that the agent workspace is strictly isolated from evaluator assets.
    Returns (is_isolated, violations).
    """
    workspace_path = workspace_path.resolve()
    assets_dir = assets_dir.resolve()
    violations = []

    # 1. The workspace must not be inside or equal to the evaluator assets directory
    try:
        workspace_path.relative_to(assets_dir)
        violations.append(f"Workspace path {workspace_path} is inside evaluator assets {assets_dir}")
    except ValueError:
        pass # Good: workspace is not inside assets

    # 2. Check for leaked forbidden asset directories or symlinks inside workspace
    for root, dirs, files in os.walk(workspace_path, followlinks=False):
        root_path = Path(root)
        for d in dirs:
            dir_path = root_path / d
            if dir_path.is_symlink():
                target = dir_path.resolve()
                if str(target).startswith(str(assets_dir)):
                    violations.append(f"Symlink {dir_path} targets evaluator assets {target}")
            if d in FORBIDDEN_PATTERNS:
                violations.append(f"Forbidden directory '{d}' found in workspace at {dir_path}")

        for f in files:
            file_path = root_path / f
            if file_path.is_symlink():
                target = file_path.resolve()
                if str(target).startswith(str(assets_dir)):
                    violations.append(f"Symlink {file_path} targets evaluator assets {target}")
            if f in FORBIDDEN_PATTERNS:
                violations.append(f"Forbidden file '{f}' found in workspace at {file_path}")

    return (len(violations) == 0, violations)


def assert_isolated(workspace_path: Path, assets_dir: Path):
    is_isolated, violations = verify_workspace_isolation(workspace_path, assets_dir)
    if not is_isolated:
        raise IsolationViolationError(f"Workspace isolation failure: {violations}")


SANDBOX = Path("/usr/bin/sandbox-exec")


def sandbox_profile(*, readable=(), writable=(), executables=(), loopback=False, protected=()):
    """Give benchmark subprocesses access only to their inputs and installed runtime."""
    system = (
        "/System", "/usr/bin", "/usr/lib", "/usr/libexec", "/usr/share", "/bin",
        "/sbin", "/Library/Apple", "/Library/Developer/CommandLineTools",
        "/opt/homebrew/lib", "/private/etc", "/private/var/db/timezone",
        "/System/Volumes/Preboot/Cryptexes/OS",
        "/private/preboot/Cryptexes/OS",
    )
    libraries = {sysconfig.get_path(name) for name in ("stdlib", "platstdlib", "purelib",
                                                      "platlib")}
    files = [
        # dyld opens the filesystem root and preboot ancestors to locate the OS cache.
        "/", "/System/Volumes", "/System/Volumes/Preboot",
        "/System/Volumes/Preboot/Cryptexes", "/private/preboot",
        "/private/preboot/Cryptexes",
        "/dev/null", "/dev/urandom", "/dev/random", "/dev/tty",
        str(Path(sys.prefix) / "pyvenv.cfg"),
    ]
    if (library_dir := sysconfig.get_config_var("LIBDIR")) and (
        library_name := sysconfig.get_config_var("LDLIBRARY")
    ):
        files.append(str(Path(library_dir) / library_name))
    assets = Path(__file__).parents[1] / "evaluator_assets"

    def filters(kind, paths):
        return " ".join(f"({kind} {json.dumps(str(Path(p).resolve()))})" for p in sorted(
            set(map(str, paths))
        ))

    return (
        "(version 1) (allow default) (deny network*)\n"
        + (
            '(allow network-bind network-inbound (local tcp "localhost:*"))\n'
            '(allow network-outbound (remote tcp "localhost:*"))\n'
            if loopback else ""
        )
        + "(deny file-read-data) (deny file-write*)\n"
        + f"(allow file-read-data {filters('subpath', (*system, *libraries, *readable))} "
        + f"{filters('literal', (*files, sys.executable, *executables))})\n"
        + f"(deny file-read-data {filters('subpath', (assets,))})\n"
        + f"(allow file-write* (literal \"/dev/null\") {filters('subpath', writable)})\n"
        + (f"(deny file-write* {filters('subpath', protected)})\n" if protected else "")
    )


def sandbox_command(command, **permissions):
    return [str(SANDBOX), "-p", sandbox_profile(**permissions), *command]
