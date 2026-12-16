"""The reconciliation of the retained files reads the recent deletion tombstones through their partial index."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import core.database as core_database
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
import modules.activities.activity_file_storage.constants as activity_file_storage_constants
from tests._factories.users import make_user
from tests.performance import _support as support

_ROWS = 400


def _node_types(plan: dict) -> list[tuple[str, str | None]]:
    """Return every ``(node type, index name)`` of a plan tree."""
    found = [(plan["Node Type"], plan.get("Index Name"))]
    for child in plan.get("Plans", []):
        found.extend(_node_types(child))
    return found


def test_the_tombstones_of_the_window_are_read_through_the_partial_index(committed_sessions):
    now = datetime.now(UTC)
    with committed_sessions() as db:
        user = make_user(db)
        db.add_all(
            activity_models.ActivityDeletion(
                user_id=user.id,
                record_id=uuid.uuid4(),
                file_id=uuid.uuid4() if index % 4 == 0 else None,
                deleted_at=now - timedelta(days=index % 60),
            )
            for index in range(_ROWS)
        )
        db.commit()
    with core_database.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.exec_driver_sql("ANALYZE activity_deletions")
    since = now - activity_file_storage_constants.DELETION_WINDOW

    with committed_sessions() as db, support.captured_statements() as seen:
        page = activity_integration.list_deleted_file_ids(since, None, 50, db)
    [statement] = [item for item in seen if "activity_deletions" in item.statement]

    assert page, "the window holds tombstones that name a file"
    with core_database.engine.connect() as connection:
        connection.exec_driver_sql("SET LOCAL enable_seqscan = off")
        rows = connection.exec_driver_sql(
            f"EXPLAIN (FORMAT JSON) {statement.statement}", statement.parameters
        ).scalar_one()
    plan = (rows if isinstance(rows, list) else json.loads(rows))[0]["Plan"]
    nodes = _node_types(plan)
    assert "Seq Scan" not in [kind for kind, _index in nodes], nodes
    assert any(index == "ix_activity_deletions_with_file_deleted_at_id" for _kind, index in nodes), nodes
