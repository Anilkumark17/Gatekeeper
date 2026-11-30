"""Build a public snapshot and constrain patches to its existing Python sources."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Any

from gatekeeper_graph.memory.index import digest, eligible, is_test

PUBLIC_REASONING = ".gatekeeper/reasoning.json"
_ROOT_FILES = {
    "README.md",
    "readme.md",
    "ARCHITECTURE.md",
    "architecture.md",
    "gatekeeper.contracts.json",
    "pyproject.toml",
    "pytest.ini",
    "setup.cfg",
    "tox.ini",
}
_PUBLIC_DIRS = {"src", "lib", "app", "tests", "test", "public_tests"}
_PRIVATE_WORDS = {
    "hidden",
    "oracle",
    "evaluator",
    "evaluation",
    "reference",
    "solution",
    "solutions",
}
FileState = dict[str, tuple[str, int]]
Remaining = Callable[[], float]


def public_path(path: str) -> bool:
    parts = PurePosixPath(path).parts
    if (
        not parts
        or path != "/".join(parts)
        or any(
            part in {"/", "..", "__pycache__"} or not re.fullmatch(r"[\w. -]+", part)
            for part in parts
        )
    ):
        return False
    return path == PUBLIC_REASONING or (
        eligible(path)
        and not any(set(re.split(r"[_. -]+", p.casefold())) & _PRIVATE_WORDS for p in parts)
    )


def within(path: str, selections: list[str]) -> bool:
    return any(path == item or path.startswith(item + "/") for item in selections)


def public_scope(root: Path, requested: list[str]) -> list[str]:
    if requested:
        for item in requested:
            if not public_path(item) or safe_path(root, item) is None:
                raise ValueError(f"invalid public input: {item}")
        return sorted(set(requested))
    return sorted(
        p.name
        for p in root.iterdir()
        if public_path(p.name)
        and not p.is_symlink()
        and (
            p.name in (_PUBLIC_DIRS | _ROOT_FILES)
            or (p.suffix == ".py" and p.is_file())
            or (p.is_dir() and (p / "__init__.py").is_file())
        )
    )


def safe_path(root: Path, relative: str) -> Path | None:
    if not public_path(relative):
        return None
    path = root
    for part in PurePosixPath(relative).parts:
        path = path / part
        if path.is_symlink():
            return None
    return path


def _entries(root: Path, selections: list[str]) -> Iterator[tuple[str, Path]]:
    for rel in selections:
        path = safe_path(root, rel)
        if path is None:
            raise ValueError(f"symlink in public input: {rel}")
        if path.is_file():
            yield rel, path
        elif path.is_dir():
            for base, folders, names in os.walk(path):
                directory = Path(base)
                folders[:] = sorted(
                    name
                    for name in folders
                    if public_path((directory / name).relative_to(root).as_posix())
                    and not (directory / name).is_symlink()
                )
                for name in sorted(names):
                    child = directory / name
                    relative = child.relative_to(root).as_posix()
                    if public_path(relative) and stat.S_ISREG(child.lstat().st_mode):
                        yield relative, child


def _read(source: Path) -> tuple[bytes, int]:
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as fp:
        mode = os.fstat(fp.fileno()).st_mode
        if not stat.S_ISREG(mode):
            raise ValueError(f"public input is not a regular file: {source.name}")
        return fp.read(), stat.S_IMODE(mode) & 0o777


def snapshot(
    root: Path, selections: list[str], remaining: Remaining, destination: Path | None = None
) -> FileState:
    files: FileState = {}
    if destination is not None:
        destination.mkdir()
    for rel, source in _entries(root, selections):
        remaining()
        if rel in files:
            continue
        content, mode = _read(source)
        files[rel] = (digest(content), mode)
        if destination is not None:
            write_file(destination, rel, content, mode)
    return files


def write_file(root: Path, relative: str, content: bytes | None, mode: int = 0o644) -> None:
    path = safe_path(root, relative)
    if path is None:
        raise ValueError(f"unsafe path: {relative}")
    if content is None:
        path.unlink(missing_ok=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        path.chmod(mode & 0o777)


def fingerprint(files: FileState) -> str:
    return digest(json.dumps(files, sort_keys=True).encode())


def git(
    root: Path,
    remaining: Remaining,
    *args: str,
    stdin: bytes | None = None,
    standalone: bool = False,
) -> bytes:
    env = {
        "PATH": os.defpath,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_NO_REPLACE_OBJECTS": "1",
    }
    if standalone:
        env["GIT_CEILING_DIRECTORIES"] = str(root.parent)
    result = subprocess.run(
        ["git", "--no-pager", "-C", str(root), *args],
        input=stdin,
        capture_output=True,
        timeout=min(remaining(), 30),
        env=env,
        check=False,
    )
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip() or "git command failed")
    return result.stdout


def local_changes(root: Path, files: FileState, remaining: Remaining) -> set[str]:
    try:
        tracked = git(
            root, remaining, "diff", "HEAD", "--no-ext-diff", "--name-only", "-z", "--", "."
        )
        untracked = git(
            root, remaining, "ls-files", "--others", "--exclude-standard", "-z", "--", "."
        )
    except ValueError:
        return set()
    return {
        name for name in (tracked + untracked).decode(errors="replace").split("\0") if name in files
    }


def revision_snapshot(
    root: Path, revision: str, selections: list[str], dest: Path, remaining: Remaining
) -> tuple[str, FileState]:
    rev = git(root, remaining, "rev-parse", "--verify", "--end-of-options", revision + "^{commit}")
    commit = rev.decode().strip()
    prefix = git(root, remaining, "rev-parse", "--show-prefix").decode().removesuffix("\n")
    tree = git(root, remaining, "ls-tree", "-r", "-z", "--full-tree", commit, "--", prefix or ".")
    dest.mkdir()
    for entry in tree.split(b"\0"):
        if not entry:
            continue
        meta, raw = entry.split(b"\t", 1)
        mode, kind, oid = meta.decode().split()
        path = raw.decode(errors="replace").removeprefix(prefix)
        if (
            kind == "blob"
            and mode in {"100644", "100755"}
            and public_path(path)
            and within(path, selections)
        ):
            data = git(root, remaining, "cat-file", "blob", oid)
            write_file(dest, path, data, int(mode[-3:], 8))
    return commit, snapshot(dest, selections, remaining)


def source_path(path: str, files: FileState, protected: set[str]) -> bool:
    parts = PurePosixPath(path).parts
    return bool(
        path in files
        and path not in protected
        and path.endswith(".py")
        and not is_test(path)
        and not set(parts[:-1]).intersection({"test", "tests", "public_tests", "testing"})
        and parts[-1] not in {"conftest.py", "setup.py", "sitecustomize.py", "usercustomize.py"}
        and not parts[-1].endswith("_test.py")
    )


def patch_paths(patch: str, root: Path, remaining: Remaining) -> list[str]:
    if not patch or len(patch.encode()) > 256_000:
        raise ValueError("patch must contain a diff of at most 256 kB")
    if any(
        line.startswith(
            (
                "rename ",
                "copy ",
                "new file mode ",
                "deleted file mode ",
                "old mode ",
                "new mode ",
                "GIT binary patch",
                "Binary files ",
            )
        )
        for line in patch.splitlines()
    ):
        raise ValueError("patch must edit existing source files without changing mode")
    summary = git(
        root, remaining, "apply", "--numstat", "-z", "-", stdin=patch.encode(), standalone=True
    )
    try:
        paths = [item.split("\t", 2)[2] for item in summary.decode().split("\0") if item]
    except (UnicodeError, IndexError) as exc:
        raise ValueError("patch contains an unsupported path") from exc
    if not paths or not all(public_path(path) for path in paths) or len(set(paths)) != len(paths):
        raise ValueError("patch contains an unsafe, duplicate, or missing path")
    return paths


def apply_diff(
    root: Path,
    patch: str,
    remaining: Remaining,
    recheck: Callable[[], None] | None = None,
) -> None:
    args = ("apply", "--whitespace=nowarn")
    git(root, remaining, *args, "--check", "-", stdin=patch.encode(), standalone=True)
    if recheck:
        recheck()
    git(root, remaining, *args, "-", stdin=patch.encode(), standalone=True)


def make_diff(original: Path, replacements: dict[str, bytes], remaining: Remaining) -> str:
    # Git produces canonical headers and handles missing final newlines.
    with TemporaryDirectory(prefix="diff-", dir=original.parent) as tmp:
        root = Path(tmp)
        for name, new in sorted(replacements.items()):
            old, mode = _read(original / name)
            write_file(root / "a", name, old, mode)
            write_file(root / "b", name, new, mode)
        result = subprocess.run(
            [
                "git",
                "diff",
                "--no-index",
                "--no-prefix",
                "--no-ext-diff",
                "--no-textconv",
                "a",
                "b",
            ],
            cwd=root,
            capture_output=True,
            env={"PATH": os.defpath},
            check=False,
            timeout=min(remaining(), 30),
        )
        if result.returncode not in {0, 1}:
            raise ValueError("could not generate source diff")
        return result.stdout.decode()


def validate_tree(root: Path, expected: set[str] | None = None) -> None:
    files = set()
    for current, directories, names in os.walk(root):
        for name in directories + names:
            path = Path(current) / name
            relative = path.relative_to(root).as_posix()
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode) and (public_path(relative) or relative == ".gatekeeper"):
                continue
            if not stat.S_ISREG(mode) or not public_path(relative):
                raise ValueError(f"unsafe entry in disposable source: {relative}")
            files.add(relative)
    if expected is not None and files != expected:
        raise ValueError("saved snapshot has changed")


def fresh_copy(original: Path, destination: Path) -> Path:
    validate_tree(original)
    return shutil.copytree(original, destination, symlinks=True)


def file_state(data: dict[str, Any]) -> FileState:
    return {name: (str(value[0]), int(value[1])) for name, value in data.items()}
