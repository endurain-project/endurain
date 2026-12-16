"""Every distributed test runs in CI: the distributed workflow's matrix names each one, by file or by test.

The default ``pytest`` run skips the tests under ``tests/distributed`` (they need PostgreSQL, Redis and an S3 store), so
a test the matrix does not name never runs anywhere.
"""

import ast
import re
from pathlib import Path

_BACKEND_DIR = Path(__file__).parents[2]
_DISTRIBUTED_DIR = _BACKEND_DIR / "tests" / "distributed"
_WORKFLOW = _BACKEND_DIR.parent / ".github" / "workflows" / "test-backend-distributed.yml"


def _matrix_entries() -> list[str]:
    entries = re.findall(r"^\s+tests: (\S+)$", _WORKFLOW.read_text(), re.MULTILINE)
    assert entries, f"no matrix entries found in {_WORKFLOW}"
    return entries


def _test_ids() -> list[str]:
    ids = []
    for path in sorted(_DISTRIBUTED_DIR.glob("test_*.py")):
        file = path.relative_to(_BACKEND_DIR).as_posix()
        for node in ast.parse(path.read_text()).body:
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
                ids.append(f"{file}::{node.name}")
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                ids.extend(
                    f"{file}::{node.name}::{method.name}"
                    for method in node.body
                    if isinstance(method, ast.FunctionDef) and method.name.startswith("test_")
                )
    return ids


def test_the_distributed_workflow_runs_every_distributed_test() -> None:
    entries = _matrix_entries()

    def runs(test_id: str) -> bool:
        return any(test_id == entry or test_id.startswith(f"{entry}::") for entry in entries)

    missing = [test_id for test_id in _test_ids() if not runs(test_id)]

    assert missing == [], f"add these to the matrix of {_WORKFLOW.name}: {missing}"
