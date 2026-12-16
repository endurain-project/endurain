"""The provider integration tables revision moves each user's Strava and Garmin Connect data out of
``users_integrations`` as stored, and its downgrade puts it back."""

import json
import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker

from tests._helpers import alembic_chain
from tests._helpers.concurrency import Worker, wait_until_a_session_waits_for_a_lock

_PREVIOUS_HEAD = "3f6b2d8a9c41"
_REVISION = "304dc6e88eb3"
_LINKED = uuid.UUID("00000000-0000-0000-0000-000000000001")
_UNLINKED = uuid.UUID("00000000-0000-0000-0000-000000000002")
_WITHOUT_ROW = uuid.UUID("00000000-0000-0000-0000-000000000003")
_EXPIRES = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
_REVOKED = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)
_GARMIN_TOKEN = {"di_token": "gAAAA-garmin-access", "di_refresh_token": "gAAAA-garmin-refresh", "is_cn": False}


def _insert_user(engine, user_id: uuid.UUID) -> None:
    name = f"user{user_id.int}"
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, :name, :name, :email, 'us', true, false, "
                "true, 'female', 'regular', 'monday', 'metric', 'euro')"
            ).bindparams(id=user_id, name=name, email=f"{name}@example.com")
        )


def _insert_integrations(engine, user_id: uuid.UUID, **values: object) -> None:
    row = {
        "strava_client_id": None,
        "strava_client_secret": None,
        "strava_token": None,
        "strava_refresh_token": None,
        "strava_token_expires_at": None,
        "strava_revoked_at": None,
        "strava_sync_gear": False,
        "garminconnect_token": None,
        "garminconnect_sync_gear": False,
        "version": 1,
        **values,
    }
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users_integrations (id, user_id, strava_client_id, strava_client_secret, strava_token, "
                "strava_refresh_token, strava_token_expires_at, strava_revoked_at, strava_sync_gear, "
                "garminconnect_token, garminconnect_sync_gear, version) VALUES (gen_random_uuid(), :user_id, "
                ":strava_client_id, :strava_client_secret, :strava_token, :strava_refresh_token, "
                ":strava_token_expires_at, :strava_revoked_at, :strava_sync_gear, CAST(:garminconnect_token AS json), "
                ":garminconnect_sync_gear, :version)"
            ).bindparams(user_id=user_id, **row)
        )


def _arrange(engine) -> None:
    """Three users at the previous head: one linked to both providers, one unlinked, one with no integrations row."""
    alembic_chain.upgrade(engine, _PREVIOUS_HEAD)
    for user_id in (_LINKED, _UNLINKED, _WITHOUT_ROW):
        _insert_user(engine, user_id)
    _insert_integrations(
        engine,
        _LINKED,
        strava_client_id="gAAAA-client-id",
        strava_client_secret="gAAAA-client-secret",
        strava_token="gAAAA-access",
        strava_refresh_token="gAAAA-refresh",
        strava_token_expires_at=_EXPIRES,
        strava_revoked_at=_REVOKED,
        strava_sync_gear=True,
        garminconnect_token=json.dumps(_GARMIN_TOKEN),
        garminconnect_sync_gear=True,
        version=7,
    )
    # An unlink assigned ``None`` to the JSON column, which stored a JSON ``null``.
    _insert_integrations(engine, _UNLINKED, garminconnect_token="null")


def _rows(engine, query: str) -> dict[uuid.UUID, tuple]:
    with engine.connect() as connection:
        return {row[0]: tuple(row[1:]) for row in connection.execute(sa.text(query))}


def test_the_upgrade_copies_every_users_data_as_stored_into_the_provider_tables(upgrade_db):
    _arrange(upgrade_db)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _rows(upgrade_db, "SELECT user_id, client_id, client_secret FROM strava_clients") == {
        _LINKED: ("gAAAA-client-id", "gAAAA-client-secret"),
        _UNLINKED: (None, None),
        _WITHOUT_ROW: (None, None),
    }
    assert _rows(
        upgrade_db,
        "SELECT user_id, access_token, refresh_token, token_expires_at, revoked_at, sync_gear FROM strava_links",
    ) == {
        _LINKED: ("gAAAA-access", "gAAAA-refresh", _EXPIRES, _REVOKED, True),
        _UNLINKED: (None, None, None, None, False),
        _WITHOUT_ROW: (None, None, None, None, False),
    }
    assert _rows(
        upgrade_db, "SELECT user_id, token, token IS NULL, json_typeof(token), sync_gear FROM garmin_links"
    ) == {
        _LINKED: (_GARMIN_TOKEN, False, "object", True),
        _UNLINKED: (None, True, None, False),
        _WITHOUT_ROW: (None, True, None, False),
    }
    assert "users_integrations" not in sa.inspect(upgrade_db).get_table_names()


def _migrate_while_a_write_is_open(engine, migrate, write: str) -> None:
    """Run ``migrate`` while a process of the other release holds ``write`` uncommitted, then commit the write."""
    with engine.connect() as writer:
        transaction = writer.begin()
        writer.execute(sa.text(write).bindparams(user_id=_LINKED))
        migration = Worker(migrate)
        wait_until_a_session_waits_for_a_lock(sessionmaker(bind=engine), unless_done=migration)
        transaction.commit()
    migration.join()
    assert migration.error is None


def test_the_upgrade_copies_a_token_write_that_commits_while_it_runs(upgrade_db):
    _arrange(upgrade_db)

    _migrate_while_a_write_is_open(
        upgrade_db,
        lambda: alembic_chain.upgrade(upgrade_db, _REVISION),
        "UPDATE users_integrations SET strava_token = 'gAAAA-refreshed' WHERE user_id = :user_id",
    )

    assert _rows(upgrade_db, "SELECT user_id, access_token FROM strava_links")[_LINKED] == ("gAAAA-refreshed",)


def test_the_downgrade_copies_a_token_write_that_commits_while_it_runs(upgrade_db):
    _arrange(upgrade_db)
    alembic_chain.upgrade(upgrade_db, _REVISION)

    _migrate_while_a_write_is_open(
        upgrade_db,
        lambda: alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD),
        "UPDATE strava_links SET access_token = 'gAAAA-refreshed' WHERE user_id = :user_id",
    )

    assert _rows(upgrade_db, "SELECT user_id, strava_token FROM users_integrations")[_LINKED] == ("gAAAA-refreshed",)


def test_the_downgrade_restores_one_users_integrations_row_per_user_at_the_first_version(upgrade_db):
    _arrange(upgrade_db)
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _rows(
        upgrade_db,
        "SELECT user_id, strava_client_id, strava_client_secret, strava_token, strava_refresh_token, "
        "strava_token_expires_at, strava_revoked_at, strava_sync_gear, garminconnect_token, "
        "garminconnect_sync_gear, version FROM users_integrations",
    ) == {
        _LINKED: (
            "gAAAA-client-id",
            "gAAAA-client-secret",
            "gAAAA-access",
            "gAAAA-refresh",
            _EXPIRES,
            _REVOKED,
            True,
            _GARMIN_TOKEN,
            True,
            1,
        ),
        _UNLINKED: (None, None, None, None, None, None, False, None, False, 1),
        _WITHOUT_ROW: (None, None, None, None, None, None, False, None, False, 1),
    }
    assert not {"strava_clients", "strava_links", "garmin_links"} & set(sa.inspect(upgrade_db).get_table_names())


def test_the_downgrade_restores_the_baseline_shape_of_users_integrations(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    inspector = sa.inspect(upgrade_db)
    assert inspector.get_pk_constraint("users_integrations")["name"] == "users_integrations_pkey"
    assert [
        (index["name"], index["column_names"], index["unique"]) for index in inspector.get_indexes("users_integrations")
    ] == [("ix_users_integrations_user_id", ["user_id"], True)]
    (foreign_key,) = inspector.get_foreign_keys("users_integrations")
    assert (foreign_key["name"], foreign_key["referred_table"], foreign_key["options"].get("ondelete")) == (
        "users_integrations_user_id_fkey",
        "users",
        "CASCADE",
    )
