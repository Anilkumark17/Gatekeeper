"""Preview or remove failed/incomplete benchmark campaign artifacts."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

OUTPUT_DIR_NAMES = {"out", "results"}
SKIP_DISCOVERY_DIRS = {
    ".git",
    ".venv",
    "evaluator_assets",
    "node_modules",
    "seed_repos",
    "venv",
}
SKIP_SCAN_DIRS = SKIP_DISCOVERY_DIRS | {
    "checkout",
    "env",
    "inputs",
    "runs",
    "seeds",
    "workspace",
    "workspaces",
}
TIMESTAMPED_RESULT = re.compile(r"^(?P<run>(?:benchmark|comparison)_.+)_\d{10}\.json$")


def raise_walk_error(error: OSError) -> None:
    raise error


def discover_output_roots(repo_root: Path) -> list[Path]:
    roots = set()
    for relative in ("out", "benchmarks/results", "gatekeeper-graph/out"):
        path = repo_root / relative
        if path.is_dir() and not path.is_symlink():
            roots.add(path)

    for base in (repo_root / "benchmarks", repo_root / "gatekeeper-graph/benchmarks"):
        if not base.is_dir():
            continue
        for current, directories, _ in os.walk(
            base, topdown=True, followlinks=False, onerror=raise_walk_error
        ):
            current_path = Path(current)
            remaining = []
            for name in sorted(directories):
                path = current_path / name
                if name in SKIP_DISCOVERY_DIRS or path.is_symlink():
                    continue
                if name in OUTPUT_DIR_NAMES:
                    roots.add(path)
                    continue
                remaining.append(name)
            directories[:] = remaining

    return sorted(roots)


def is_campaign_manifest(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    has_models = isinstance(value.get("models"), list) or isinstance(value.get("model"), str)
    return (
        isinstance(value.get("errors"), dict)
        and isinstance(value.get("inputs"), dict)
        and isinstance(value.get("arms"), list)
        and "trials" in value
        and has_models
    )


def expected_jobs(manifest: dict) -> int | None:
    models = manifest.get("models")
    if isinstance(models, list):
        model_count = len(models)
    elif isinstance(manifest.get("model"), str):
        model_count = 1
    else:
        return None
    if model_count < 1:
        return None

    inputs = manifest.get("inputs")
    datasets = manifest.get("datasets")
    dataset_count = len(inputs) if isinstance(inputs, dict) else (
        len(datasets) if isinstance(datasets, list) else 0
    )
    arms = manifest.get("arms")
    modes = manifest.get("thinking_modes", [None])
    trials = manifest.get("trials")
    if (
        not dataset_count
        or not isinstance(arms, list)
        or not arms
        or not isinstance(modes, list)
        or not modes
        or not isinstance(trials, int)
        or isinstance(trials, bool)
        or trials < 1
    ):
        return None
    return model_count * dataset_count * len(arms) * len(modes) * trials


def completed_jobs(campaign: Path) -> int:
    count = 0
    for current, directories, files in os.walk(
        campaign, topdown=True, followlinks=False, onerror=raise_walk_error
    ):
        directories[:] = [
            name for name in directories
            if name not in SKIP_SCAN_DIRS | {"interrupted"}
            and not (Path(current) / name).is_symlink()
        ]
        if "complete.json" in files and not (Path(current) / "complete.json").is_symlink():
            count += 1
    return count


def campaign_is_active(campaign: Path) -> bool:
    lock_path = campaign / ".campaign.lock"
    if lock_path.is_symlink():
        return True
    if not lock_path.is_file():
        return False

    with lock_path.open("rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(lock, fcntl.LOCK_UN)
    return False


def find_campaigns(output_roots: list[Path]) -> list[tuple[Path, dict]]:
    campaigns = []
    for output_root in output_roots:
        for current, directories, files in os.walk(
            output_root, topdown=True, followlinks=False, onerror=raise_walk_error
        ):
            current_path = Path(current)
            directories[:] = [
                name for name in sorted(directories)
                if name not in SKIP_SCAN_DIRS
                and not (current_path / name).is_symlink()
            ]
            if "manifest.json" not in files:
                continue
            manifest_path = current_path / "manifest.json"
            if manifest_path.is_symlink():
                print(f"Review only: skipping symlinked manifest {manifest_path}", file=sys.stderr)
                continue
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as error:
                print(f"Review only: cannot read {manifest_path}: {error}", file=sys.stderr)
                continue
            if is_campaign_manifest(manifest):
                campaigns.append((current_path, manifest))
                directories.clear()
    return campaigns


def find_repeated_timestamped_results(output_roots: list[Path]) -> dict[str, list[Path]]:
    groups: dict[str, list[Path]] = {}
    for output_root in output_roots:
        for current, directories, files in os.walk(
            output_root, topdown=True, followlinks=False, onerror=raise_walk_error
        ):
            current_path = Path(current)
            directories[:] = [
                name for name in directories
                if name not in SKIP_SCAN_DIRS
                and not (current_path / name).is_symlink()
            ]
            for name in files:
                match = TIMESTAMPED_RESULT.fullmatch(name)
                if match:
                    groups.setdefault(match.group("run"), []).append(current_path / name)
    return {key: sorted(paths) for key, paths in groups.items() if len(paths) > 1}


def find_chain_run_artifacts(
    output_roots: list[Path],
) -> tuple[list[tuple[Path, str]], dict[str, list[Path]]]:
    candidates = []
    repeats: dict[str, list[Path]] = {}
    operational_errors = {
        "error",
        "execution_error",
        "infrastructure_error",
        "transport_error",
    }

    for output_root in output_roots:
        for current, directories, files in os.walk(
            output_root, topdown=True, followlinks=False, onerror=raise_walk_error
        ):
            current_path = Path(current)
            directories[:] = [
                name for name in directories
                if name not in SKIP_SCAN_DIRS
                and not (current_path / name).is_symlink()
            ]
            if "selection.json" not in files:
                continue

            selection = current_path / "selection.json"
            if selection.is_symlink():
                continue
            digest = hashlib.sha256(selection.read_bytes()).hexdigest()
            repeats.setdefault(digest, []).append(current_path)

            results_path = current_path / "results.json"
            if not results_path.is_file() or results_path.is_symlink():
                continue
            try:
                results = json.loads(results_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as error:
                print(f"Review only: cannot read {results_path}: {error}", file=sys.stderr)
                continue
            statuses = [
                row.get("status") for row in results
            ] if isinstance(results, list) and all(
                isinstance(row, dict) and isinstance(row.get("status"), str)
                for row in results
            ) else []
            if statuses and all(status in operational_errors for status in statuses):
                candidates.append(
                    (current_path, f"all {len(statuses)} recorded jobs ended in operational errors")
                )

    repeated = {
        digest: sorted(paths)
        for digest, paths in repeats.items()
        if len(paths) > 1
    }
    return candidates, repeated


def remove_candidate(repo_root: Path, path: Path) -> None:
    relative = path.relative_to(repo_root)
    if not relative.parts or ".git" in relative.parts or path.is_symlink():
        raise ValueError(f"Refusing to remove protected path: {path}")
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="Git repository root (defaults to the directory containing this script)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="List failed/incomplete campaigns and suspected repeats (the default)",
    )
    mode.add_argument(
        "--apply",
        action="store_true",
        help="Delete only failed/incomplete campaign directories listed by the scan",
    )
    args = parser.parse_args()

    repo_root = args.root.resolve()
    git_marker = repo_root / ".git"
    if not repo_root.is_dir() or git_marker.is_symlink() or not git_marker.exists():
        parser.error(f"{repo_root} is not a Git repository root")

    try:
        output_roots = discover_output_roots(repo_root)
        campaigns = find_campaigns(output_roots)
        repeated = find_repeated_timestamped_results(output_roots)
        failed_runs, repeated_selections = find_chain_run_artifacts(output_roots)
    except OSError as error:
        print(f"Could not scan benchmark outputs: {error}", file=sys.stderr)
        return 1

    print("Benchmark output roots:")
    for root in output_roots:
        print(f"  {root.relative_to(repo_root)}")

    candidates: list[tuple[Path, str]] = list(failed_runs)
    active_campaigns = set()
    for campaign, manifest in campaigns:
        if campaign_is_active(campaign):
            active_campaigns.add(campaign)
            print(f"Active campaign; leaving untouched: {campaign.relative_to(repo_root)}")
            continue

        errors = manifest["errors"]
        if errors:
            candidates.append((campaign, f"campaign error: {errors}"))
            continue

        expected = expected_jobs(manifest)
        if expected is not None:
            completed = completed_jobs(campaign)
            if completed < expected:
                candidates.append(
                    (campaign, f"incomplete campaign: {completed}/{expected} jobs completed")
                )

    for campaign in campaigns:
        campaign_path = campaign[0]
        if campaign_path in active_campaigns:
            continue
        if any(path == campaign_path or campaign_path in path.parents for path, _ in candidates):
            continue
        interrupted = campaign_path / "interrupted"
        if interrupted.is_dir() and not interrupted.is_symlink():
            candidates.append((interrupted, "archived interrupted runs"))

    unique_candidates = []
    for path, reason in sorted(candidates, key=lambda item: (len(item[0].parts), item[0])):
        if path in output_roots:
            print(f"Review only: refusing to select an output root for deletion: {path}")
            continue
        if not any(parent == path or parent in path.parents for parent, _ in unique_candidates):
            unique_candidates.append((path, reason))
    candidates = unique_candidates

    print("\nFailed/incomplete cleanup candidates:")
    if not candidates:
        print("  None found.")
    for path, reason in candidates:
        print(f"  {path.relative_to(repo_root)} — {reason}")

    print("\nSuspected repeated timestamped results (report only; never deleted):")
    if not repeated:
        print("  None found.")
    for key, paths in sorted(repeated.items()):
        print(f"  {key}:")
        for path in paths:
            print(f"    {path.relative_to(repo_root)}")

    print("\nRepeated ChainSWE selections (report only; never deleted):")
    if not repeated_selections:
        print("  None found.")
    for digest, paths in sorted(repeated_selections.items()):
        print(f"  selection SHA-256 {digest[:12]}:")
        for path in paths:
            print(f"    {path.relative_to(repo_root)}")

    if args.apply:
        failed = False
        for path, _ in candidates:
            try:
                remove_candidate(repo_root, path)
                print(f"Deleted: {path.relative_to(repo_root)}")
            except (OSError, ValueError) as error:
                print(f"Could not delete {path}: {error}", file=sys.stderr)
                failed = True
        return int(failed)

    if candidates:
        print(f"\nDry run: {len(candidates)} candidate(s). Use --apply to delete these.")
    else:
        print("\nDry run: no failed/incomplete artifacts to delete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
