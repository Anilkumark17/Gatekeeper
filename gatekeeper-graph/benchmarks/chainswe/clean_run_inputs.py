"""Remove seed and environment entries for repositories absent from a run's selection."""

import argparse
import fcntl
import json
import os
import re
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

INPUT_DIRS = ("seeds", "env")
REPOSITORY = re.compile(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+")


def selected_repos(manifest_path: Path) -> set[str]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    selected = manifest.get("selected") if isinstance(manifest, dict) else None
    if not isinstance(selected, list) or not selected:
        raise ValueError("selection.json has no selected repositories")
    repos = set()
    for entry in selected:
        repo = entry.get("repo") if isinstance(entry, dict) else None
        if not isinstance(repo, str) or not REPOSITORY.fullmatch(repo):
            raise ValueError("selection.json contains an invalid repository")
        name = repo.rsplit("/", 1)[1].lower()
        if name in {".", ".."}:
            raise ValueError("selection.json contains an invalid repository name")
        repos.add(name)
    return repos


def narrow_shared_link(path: Path, entries_to_keep: list[Path]) -> None:
    original_target = path.readlink()
    shared_dir = path.resolve(strict=True)
    with TemporaryDirectory(prefix=f".{path.name}-", dir=path.parent) as temp:
        scoped = Path(temp) / path.name
        scoped.mkdir()
        for entry in entries_to_keep:
            (scoped / entry.name).symlink_to(
                shared_dir / entry.name, target_is_directory=entry.is_dir()
            )

        path.unlink()
        try:
            scoped.rename(path)
        except BaseException:
            path.symlink_to(original_target, target_is_directory=True)
            raise


def prune_inputs(path: Path, repos: set[str], dry_run: bool) -> int:
    if not path.is_dir():
        return 0
    entries = sorted(path.iterdir())
    unused = {
        entry
        for entry in entries
        if entry.name.lower() not in repos and (entry.is_symlink() or entry.is_dir())
    }
    if not unused:
        return 0

    if not dry_run:
        if path.is_symlink():
            narrow_shared_link(path, [entry for entry in entries if entry not in unused])
        else:
            directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                for entry in sorted(unused):
                    if entry.is_symlink():
                        os.unlink(entry.name, dir_fd=directory)
                    else:
                        shutil.rmtree(entry.name, dir_fd=directory)
            finally:
                os.close(directory)

    action = "Would remove" if dry_run else "Removed"
    for entry in sorted(unused):
        print(f"{action} {entry}")
    return len(unused)


def prune_run(run: Path, dry_run: bool) -> int:
    directory = os.open(run, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(directory, fcntl.LOCK_SH if dry_run else fcntl.LOCK_EX)
        manifest = run / "selection.json"
        if manifest.is_symlink() or not manifest.is_file():
            return 0
        repos = selected_repos(manifest)
        return sum(prune_inputs(run / kind, repos, dry_run) for kind in INPUT_DIRS)
    finally:
        os.close(directory)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "runs_dir", type=Path, help="Directory containing run-* and reference-* outputs"
    )
    parser.add_argument("--dry-run", action="store_true", help="Show what would be removed")
    args = parser.parse_args()
    if not args.runs_dir.is_dir():
        parser.error(f"{args.runs_dir} is missing or is not a directory")

    count = 0
    had_errors = False
    for run in sorted(args.runs_dir.iterdir()):
        if run.is_symlink() or not run.is_dir() or not run.name.startswith(("run-", "reference-")):
            continue
        try:
            count += prune_run(run, args.dry_run)
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"Could not finish cleanup for {run} ({exc})", file=sys.stderr)
            had_errors = True

    if not had_errors:
        action = "Would remove" if args.dry_run else "Removed"
        print(f"{action} {count} unused input entries.")
    return int(had_errors)


if __name__ == "__main__":
    raise SystemExit(main())
