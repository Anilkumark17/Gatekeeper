"""A lightweight lookup, with precise parsing deferred to graph expansion."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import tomllib
from dataclasses import dataclass
from pathlib import Path

from gatekeeper_graph.contracts import MANIFEST
from gatekeeper_graph.extractor.core import extract_file
from gatekeeper_graph.ignore import is_ignored
from gatekeeper_graph.models import parse_node_id
from gatekeeper_graph.parser.core import parse_source
from gatekeeper_graph.parser.languages import language_for_path
from gatekeeper_graph.resolver.config import load_config
from gatekeeper_graph.resolver.core import resolve_specifier

MAX_BYTES = 256_000
DOCS = {"readme.md", "architecture.md", "pyproject.toml", "package.json", MANIFEST}
PRIVATE = {"evaluator_assets", "hidden_tests", "reference_patches", "oracle", "benchmarks"}
_DECLARATION = re.compile(
    r"(?m)^\s*(?:(?:export|async|default)\s+)*(?:def|class|function|const|interface|type)"
    r"\s+(\w+)"
)
_PY_IMPORT = re.compile(r"(?m)^\s*(?:from\s+([.\w]+)\s+import\s+([\w, ]*)|import\s+([\w., ]+))")
_JS_IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\(\s*)['"]([^'"]+)['"]""")


def eligible(path: str) -> bool:
    parts = Path(path).parts
    return bool(parts) and not (
        is_ignored(path)
        or any(part.startswith(".") or part.casefold() in PRIVATE for part in parts)
    )


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_test(path: str) -> bool:
    source = Path(path)
    return "tests" in source.parts or source.name.startswith("test_") or ".test." in source.name


@dataclass(frozen=True)
class File:
    hash: str
    symbols: str
    imports: str


def component(path: str) -> str:
    parts = Path(path).parts[:-1]
    if parts and parts[0] in {"src", "lib"}:
        parts = parts[1:]
    if len(parts) > 1 and path.endswith(".py"):
        parts = parts[1:]
    return parts[0] if parts else "."


def sync_lookup(db: sqlite3.Connection, root: Path) -> tuple[dict[str, File], int, int]:
    previous = {
        row[0]: (row[1], File(*row[2:]))
        for row in db.execute("SELECT path, stamp, hash, symbols, imports FROM lookup")
    }
    indexed: dict[str, File] = {}
    reads = bytes_read = 0
    for directory, dirs, names in os.walk(root):
        base = Path(directory)
        dirs[:] = sorted(
            name
            for name in dirs
            if eligible((base / name).relative_to(root).as_posix())
            and not (base / name).is_symlink()
        )
        for name in sorted(names):
            path = base / name
            rel = path.relative_to(root).as_posix()
            if not eligible(rel) or path.is_symlink():
                continue
            if path.suffix != ".py" and not language_for_path(rel) and name.lower() not in DOCS:
                continue
            try:
                stat = path.stat()
                if not path.is_file() or stat.st_size > MAX_BYTES:
                    continue
                stamp = f"{stat.st_mtime_ns}:{stat.st_ctime_ns}:{stat.st_size}"
                cached = previous.get(rel)
                if cached and cached[0] == stamp:
                    indexed[rel] = cached[1]
                    continue
                data = path.read_bytes()
            except OSError:
                continue
            text = data.decode("utf-8", errors="replace")
            if path.suffix == ".py":
                refs = []
                for module, imported, absolute in _PY_IMPORT.findall(text):
                    if module:
                        refs.append(module)
                    sep = "" if module.endswith(".") else "."
                    for item in (imported or absolute).split(","):
                        if names := item.split():
                            refs.append(f"{module}{sep}{names[0]}" if module else names[0])
            else:
                refs = _JS_IMPORT.findall(text)
            symbols = " ".join(_DECLARATION.findall(text)[:128])
            indexed[rel] = File(digest(data), symbols, "\n".join(dict.fromkeys(refs)))
            row = indexed[rel]
            db.execute(
                "INSERT OR REPLACE INTO lookup VALUES (?, ?, ?, ?, ?)",
                (rel, stamp, row.hash, row.symbols, row.imports),
            )
            reads += 1
            bytes_read += len(data)
    db.executemany("DELETE FROM lookup WHERE path = ?", ((p,) for p in previous.keys() - indexed))
    return indexed, reads, bytes_read


class Dependencies:
    def __init__(self, root: Path, files: dict[str, File]) -> None:
        self.paths = frozenset(files)
        self.config = load_config(root)
        self.modules: dict[str, str] = {}
        for path in sorted(self.paths):
            if path.endswith(".py"):
                name = path.removeprefix("src/").removesuffix(".py").replace("/", ".")
                self.modules.setdefault(name.removesuffix(".__init__"), path)

    def resolve(self, path: str, ref: str) -> str | None:
        if not path.endswith(".py"):
            dest = resolve_specifier(path, ref, self.paths, self.config)
            return dest if dest in self.paths else None
        if ref.startswith("."):
            package = path.removeprefix("src/").rsplit("/", 1)
            try:
                ref = importlib.util.resolve_name(
                    ref, package[0].replace("/", ".") if len(package) > 1 else ""
                )
            except ImportError:
                return None
        return self.modules.get(ref)

    def approximate(self, path: str, file: File) -> set[str]:
        return {
            target
            for ref in file.imports.splitlines()
            if (target := self.resolve(path, ref)) is not None and target != path
        }

    def precise(self, path: str, source: bytes) -> tuple[str, list[tuple[str, int]], bool]:
        if path.endswith(".py"):
            try:
                tree = ast.parse(source)
            except (SyntaxError, ValueError):
                return "", [], False
            symbols = [
                n.name
                for n in tree.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            ]
            refs: list[tuple[str, int]] = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    refs.extend((alias.name, node.lineno) for alias in node.names)
                elif isinstance(node, ast.ImportFrom):
                    module = "." * node.level + (node.module or "")
                    refs.append((module, node.lineno))
                    sep = "" if module.endswith(".") else "."
                    refs.extend((f"{module}{sep}{alias.name}", node.lineno) for alias in node.names)
            return ", ".join(symbols[:15]), refs, True
        parsed = parse_source(source, path)
        if parsed is None:
            return "", [], False
        extraction = extract_file(parsed)
        refs = [(ref.specifier, ref.line) for ref in extraction.imports]
        refs.extend(
            (ref.from_specifier, ref.line)
            for ref in extraction.exports
            if ref.from_specifier is not None
        )
        names = [name for node in extraction.nodes if (name := parse_node_id(node.id)[2])]
        return ", ".join(names)[:200], refs, not parsed.root.has_error


def architecture_description(root: Path, paths: dict[str, File]) -> tuple[str, str | None]:
    entry: str | None
    for name in ("pyproject.toml", "package.json", "README.md", "readme.md"):
        if name not in paths:
            continue
        text = (root / name).read_text(encoding="utf-8", errors="replace")
        if name == "pyproject.toml":
            try:
                project = tomllib.loads(text).get("project", {})
            except ValueError:
                continue
            if not isinstance(project, dict):
                continue
            entry = ", ".join(project.get("scripts", {}))
            description = f"{project.get('name', '')}. {project.get('description', '')}"
        elif name == "package.json":
            try:
                package = json.loads(text)
            except ValueError:
                continue
            if not isinstance(package, dict):
                continue
            binary = package.get("bin")
            main = package.get("main")
            entry = (
                main
                if isinstance(main, str)
                else (
                    ", ".join(binary)
                    if isinstance(binary, dict)
                    else binary
                    if isinstance(binary, str)
                    else None
                )
            )
            description = f"{package.get('name', '')}. {package.get('description', '')}"
        else:
            description = next(
                (line.lstrip("# ").strip() for line in text.splitlines() if line.strip()), ""
            )
            entry = ""
        if description.strip(". ") or entry:
            return (f"{description} Entry points: {entry}" if entry else description)[:240], name
    return "Workspace component boundaries", None
