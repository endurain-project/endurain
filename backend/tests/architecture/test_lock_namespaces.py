"""Every advisory-lock namespace belongs to one lock.

A two-key advisory lock (``core.database.lock_user_scope``, ``lock_user_pair_scope``) is keyed by a namespace
and a hash of its subject. Two locks sharing a namespace are one lock for the same subject, so unrelated writers
wait on each other. Each namespace is a module-level ``*_LOCK_NAMESPACE`` integer; this test fails a repeated one.
"""

import ast
import pathlib
from collections import defaultdict

_APP = pathlib.Path("app")


def _lock_namespaces() -> dict[int, list[str]]:
    """Map each ``*_LOCK_NAMESPACE`` value declared under ``app`` to the ``file:name`` entries declaring it."""
    found: dict[int, list[str]] = defaultdict(list)
    for path in sorted(_APP.rglob("*.py")):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                targets, value = [node.target], node.value
            else:
                continue
            for target in targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id.endswith("_LOCK_NAMESPACE")
                    and isinstance(value, ast.Constant)
                    and isinstance(value.value, int)
                ):
                    found[value.value].append(f"{path.relative_to(_APP)}:{target.id}")
    return found


def test_the_scan_finds_the_lock_namespaces():
    assert len(_lock_namespaces()) >= 5


def test_no_two_locks_share_a_namespace():
    shared = {namespace: names for namespace, names in _lock_namespaces().items() if len(names) > 1}

    assert shared == {}
