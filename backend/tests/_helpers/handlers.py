"""Helpers for the architecture tests that walk ``except`` handlers."""

import ast
from collections.abc import Iterator


def own_nodes(handler: ast.ExceptHandler) -> Iterator[ast.AST]:
    """Yield the nodes of an ``except`` body, leaving nested handlers to be judged on their own."""
    stack = list(handler.body)
    while stack:
        node = stack.pop()
        yield node
        stack.extend(child for child in ast.iter_child_nodes(node) if not isinstance(child, ast.ExceptHandler))


def raises_unconditionally(handler: ast.ExceptHandler) -> bool:
    """Return whether the handler re-raises on every path, approximated by a top-level ``raise``.

    A ``raise`` nested in an ``if``, ``try`` or loop re-raises only on some paths, so the handler still
    swallows the error on the others. The approximation is conservative: a handler whose every branch
    raises but holds no top-level ``raise`` counts as swallowing, which only adds register entries.
    """
    return any(isinstance(statement, ast.Raise) for statement in handler.body)
