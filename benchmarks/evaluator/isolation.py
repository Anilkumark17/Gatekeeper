"""
Workspace isolation and security enforcement for Gatekeeper benchmarks.
"""

import os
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
