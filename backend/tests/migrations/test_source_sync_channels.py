"""The revision that gives a provider's source with no recorded channel its provider's sync channel."""

from datetime import UTC, datetime

import sqlalchemy as sa

from tests._helpers import alembic_chain
from tests.migrations.test_drop_activity_import_info import _insert_activity, _insert_source, _insert_user

_PREVIOUS_HEAD = "a47c3e9b1f62"
_REVISION = "e6b3f9a1c4d7"
_WHEN = datetime(2026, 3, 1, 8, 30, 15, tzinfo=UTC)


def _channels(engine) -> dict[tuple[str, str | None], str | None]:
    with engine.connect() as connection:
        rows = connection.execute(sa.text("SELECT kind, external_id, file_sha256, channel FROM activity_sources"))
        return {(row.kind, row.external_id or row.file_sha256): row.channel for row in rows}


def test_a_provider_source_without_a_channel_gets_its_providers_sync(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    user_id = _insert_user(upgrade_db)
    for kind, channel, ids in (
        ("garmin", None, {"external_id": "1"}),
        ("strava", None, {"external_id": "2"}),
        ("garmin", "bulk_import", {"external_id": "3"}),
        ("strava", "bulk_import", {"external_id": "4"}),
        ("file", None, {"file_sha256": "a" * 64}),
    ):
        activity_id = _insert_activity(upgrade_db, user_id)
        _insert_source(upgrade_db, user_id, activity_id, kind=kind, channel=channel, received_at=_WHEN, **ids)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _channels(upgrade_db) == {
        ("garmin", "1"): "garmin_sync",
        ("strava", "2"): "strava_sync",
        ("garmin", "3"): "bulk_import",
        ("strava", "4"): "bulk_import",
        ("file", "a" * 64): None,
    }


def test_the_downgrade_keeps_the_channels(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    user_id = _insert_user(upgrade_db)
    activity_id = _insert_activity(upgrade_db, user_id)
    _insert_source(upgrade_db, user_id, activity_id, kind="garmin", channel=None, received_at=_WHEN, external_id="1")
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _channels(upgrade_db) == {("garmin", "1"): "garmin_sync"}
