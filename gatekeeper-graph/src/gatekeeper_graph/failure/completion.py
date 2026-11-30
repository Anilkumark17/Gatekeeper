"""Complete a small, source-backed dependency of a rejected Python edit."""

from __future__ import annotations

import ast
import difflib
from pathlib import Path
from typing import Any

from gatekeeper_graph.failure import evidence
from gatekeeper_graph.failure.workspace import FileState


def _matching_imports(tree: ast.Module, name: str) -> set[str]:
    statements = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        for alias in node.names:
            if (alias.asname or alias.name.split(".", 1)[0]) != name:
                continue
            if isinstance(node, ast.ImportFrom):
                if node.module == "__future__":
                    continue
                statement = ast.ImportFrom(module=node.module, names=[alias], level=node.level)
                statements.add(ast.unparse(statement))
            else:
                statements.add(ast.unparse(ast.Import(names=[alias])))
    return statements


def _insert_local_import(source: bytes, line: int, name: str, statement: str) -> bytes | None:
    tree = ast.parse(source)
    scopes = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body[0].lineno <= line <= (node.end_lineno or node.lineno)
    ]
    if not scopes:
        return None
    scope = max(scopes, key=lambda node: (node.lineno, node.col_offset))
    uses_name = False
    for node in ast.walk(scope):
        if isinstance(node, (ast.Global, ast.Nonlocal)) and name in node.names:
            return None
        if isinstance(node, ast.Name) and node.id == name:
            if not isinstance(node.ctx, ast.Load):
                return None
            uses_name |= node.lineno == line
    if not uses_name or not statement.isascii():
        return None

    body = scope.body[1:] if ast.get_docstring(scope, clean=False) is not None else scope.body
    if not body:
        return None
    anchor = body[0]
    decorators = getattr(anchor, "decorator_list", [])
    start = min([anchor.lineno, *(node.lineno for node in decorators)]) - 1
    lines = source.splitlines(keepends=True)
    indent = lines[start][: anchor.col_offset]
    if not indent or indent.strip():
        return None
    newline = b"\r\n" if lines[start].endswith(b"\r\n") else b"\n"
    lines.insert(start, indent + statement.encode("ascii") + newline)
    return b"".join(lines)


def missing_import(
    original: Path, edits: dict[str, bytes], files: FileState, verdict: dict[str, Any]
) -> tuple[str, str, bytes] | None:
    """Reuse a unique import from the failing file at a changed name lookup."""
    if verdict["status"] != "rejected":
        return None
    check = verdict["regressions"] if verdict.get("original_passed") else verdict["original"]
    if not check or check["status"] != "failed":
        return None
    output = check["output"]
    missing = evidence.UNDEFINED_NAME.search(output)
    if missing is None:
        return None
    frames = evidence.frames(
        output[: missing.start()], files, original, provenance=evidence.VERIFICATION_TRACE
    )
    if not frames or frames[-1]["path"] not in edits:
        return None
    path, line = frames[-1]["path"], frames[-1]["line"]
    updated = edits[path]
    before = (original / path).read_bytes()
    changes = difflib.SequenceMatcher(None, before.splitlines(), updated.splitlines())
    if not any(
        kind != "equal" and start < line <= end for kind, _, _, start, end in changes.get_opcodes()
    ):
        return None
    name = missing[1]
    try:
        imports = _matching_imports(ast.parse(before), name)
        if len(imports) != 1:
            return None
        (statement,) = imports
        supplemented = _insert_local_import(updated, line, name, statement)
        if supplemented is not None:
            return path, statement, supplemented
    except (SyntaxError, ValueError, RecursionError):
        return None
    return None
