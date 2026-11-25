"""Read a small declarative Vitest config subset without executing JavaScript."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from gatekeeper_graph.parser.core import parse_source
from gatekeeper_graph.parser.nodes import text_of


def read_config(root: Path) -> tuple[dict[str, tuple[str, ...]], tuple[str, ...], tuple[str, ...]]:
    paths = sorted([*root.glob("vitest.config.*"), *root.glob("vite.config.*")])
    if not paths:
        return {}, (), ()
    aliases: dict[str, tuple[str, ...]] = {}
    reasons = []
    for path in paths:
        try:
            raw = path.read_bytes()
            parsed = parse_source(raw, path.name)
            if parsed is None or parsed.root.has_error:
                raise ValueError("unparsed config")
            statements = [n for n in parsed.root.named_children if n.type != "comment"]
            imports = [n for n in statements if n.type == "import_statement"]
            if any(
                '"vitest/config"' not in text_of(n, raw)
                and "'vitest/config'" not in text_of(n, raw)
                for n in imports
            ):
                raise ValueError("config imports executable setup")
            exports = [n for n in statements if n.type == "export_statement"]
            if len(exports) != 1 or len(statements) != len(imports) + 1:
                raise ValueError("executable config statements")
            value = exports[0].named_children[-1]
            if value.type == "call_expression":
                if text_of(value.named_children[0], raw) != "defineConfig":
                    raise ValueError("unknown config factory")
                arguments = value.child_by_field_name("arguments")
                if arguments is None or len(arguments.named_children) != 1:
                    raise ValueError("nonliteral config")
                value = arguments.named_children[0]

            def literal(node: Any, raw: bytes = raw) -> Any:
                if node.type == "object":
                    result = {}
                    for pair in node.named_children:
                        if pair.type == "comment":
                            continue
                        key, val = (
                            pair.child_by_field_name("key"),
                            pair.child_by_field_name("value"),
                        )
                        if key is None or val is None:
                            raise ValueError("nonliteral config property")
                        name = text_of(key, raw)
                        if key.type == "string":
                            name = ast.literal_eval(name)
                        result[name] = literal(val)
                    return result
                if node.type == "array":
                    return [
                        literal(child) for child in node.named_children if child.type != "comment"
                    ]
                if node.type == "string":
                    return ast.literal_eval(text_of(node, raw))
                if node.type in {"true", "false"}:
                    return node.type == "true"
                raise ValueError("nonliteral config value")

            data = literal(value)
            if not isinstance(data, dict) or set(data) - {"resolve", "test"}:
                raise ValueError("unsupported config keys")
            resolve, test = data.get("resolve", {}), data.get("test", {})
            if not isinstance(resolve, dict) or set(resolve) - {"alias"}:
                raise ValueError("unsupported resolver configuration")
            if not isinstance(test, dict) or set(test) - {"include", "globals"}:
                raise ValueError("test setup/hooks or unsupported runner configuration")
            for name, target in resolve.get("alias", {}).items():
                if not isinstance(name, str) or not isinstance(target, str):
                    raise ValueError("nonliteral module alias")
                if name.startswith((".", "/")):
                    raise ValueError("relative/absolute import alias requires full verification")
                absolute = (root / target).resolve()
                aliases[name] = (absolute.relative_to(root.resolve()).as_posix(),)
        except (OSError, ValueError, SyntaxError, AttributeError, TypeError) as error:
            reasons.append(path.name + ": " + str(error))
    return aliases, tuple(p.name for p in paths), tuple(reasons)
