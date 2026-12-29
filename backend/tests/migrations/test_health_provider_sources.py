"""The provider-sources revision names a source's provider in a column and gives apps and origins their sources."""

import json
import uuid
from datetime import UTC, date, datetime

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "a3f81c6e4d27"
_REVISION = "c84e1f7a3b96"
_OLD_STAMP = datetime(2026, 1, 1, tzinfo=UTC)


def _execute(engine, statement, **values):
    with engine.begin() as connection:
        return connection.execute(sa.text(statement), values)


def _rows(engine, statement, **values):
    with engine.connect() as connection:
        return connection.execute(sa.text(statement), values).all()


def _insert_source(engine, user_id, kind, **values):
    """Insert a data source with the given columns."""
    table = sa.Table("health_data_sources", sa.MetaData(), autoload_with=engine)
    source_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            table.insert().values(id=source_id, user_id=user_id, kind=kind, **{"updated_at": _OLD_STAMP, **values})
        )
    return source_id


def _insert_steps(engine, user_id, source, source_id, day=1):
    steps_id = uuid.uuid4()
    _execute(
        engine,
        "INSERT INTO health_steps (id, user_id, date, steps, source, data_source_id) "
        "VALUES (:id, :user_id, :day, 100, :source, :source_id)",
        id=steps_id,
        user_id=user_id,
        day=date(2026, 1, day),
        source=source,
        source_id=source_id,
    )
    return steps_id


def _insert_key(engine, user_id):
    key_id = uuid.uuid4()
    _execute(
        engine,
        "INSERT INTO users_api_keys "
        "(id, user_id, name, key_hash, key_prefix, scopes, is_active, created_at, expires_at) "
        "VALUES (:id, :user_id, 'bridge', :hash, 'x', '[]', true, now(), now())",
        id=key_id,
        user_id=user_id,
        hash=key_id.hex,
    )
    return key_id


@pytest.fixture
def user_id(upgrade_db):
    """A user on the schema before the revision."""
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    owner = uuid.uuid4()
    _execute(
        upgrade_db,
        "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
        "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
        "VALUES (:id, 'Ada', 'ada', 'ada@example.com', 'us', true, false, true, 'female', 'regular', "
        "'monday', 'metric', 'euro')",
        id=owner,
    )
    return owner


class TestUpgrade:
    def test_a_garmin_source_becomes_a_provider_source_and_keeps_its_id_and_records(self, upgrade_db, user_id):
        manual = _insert_source(upgrade_db, user_id, "manual")
        garmin = _insert_source(upgrade_db, user_id, "garmin")
        steps = _insert_steps(upgrade_db, user_id, "garmin", garmin)

        alembic_chain.upgrade(upgrade_db, _REVISION)

        sources = {
            row.id: (row.kind, row.provider, row.version, row.updated_at == _OLD_STAMP)
            for row in _rows(upgrade_db, "SELECT id, kind, provider, version, updated_at FROM health_data_sources")
        }
        assert sources == {manual: ("manual", None, 1, True), garmin: ("provider", "garmin", 1, False)}
        [row] = _rows(upgrade_db, "SELECT id, source, data_source_id FROM health_steps")
        assert tuple(row) == (steps, "garmin", garmin)

    def test_garmin_connect_is_renamed_where_a_notification_or_a_job_names_it(self, upgrade_db, user_id):
        options = {"provider": "garminconnect", "data": "health", "outcome": "succeeded"}
        for kind, values in ((24, options), (24, {**options, "provider": "strava"}), (31, options)):
            _execute(
                upgrade_db,
                "INSERT INTO notifications (id, user_id, type, options, read, created_at) "
                "VALUES (:id, :user_id, :type, :options, false, now())",
                id=uuid.uuid4(),
                user_id=user_id,
                type=kind,
                options=json.dumps(values),
            )
        for provider in ("garminconnect", "strava"):
            _execute(
                upgrade_db,
                "INSERT INTO activity_ingestion_jobs (id, user_id, kind, status, provider, created_at, updated_at) "
                "VALUES (:id, :user_id, 'refresh', 'completed', :provider, now(), now())",
                id=uuid.uuid4(),
                user_id=user_id,
                provider=provider,
            )

        alembic_chain.upgrade(upgrade_db, _REVISION)

        stored = [(row.type, row.options) for row in _rows(upgrade_db, "SELECT type, options FROM notifications")]
        assert sorted(stored, key=lambda row: (row[0], row[1]["provider"])) == [
            (24, {**options, "provider": "garmin"}),
            (24, {**options, "provider": "strava"}),
            (31, options),
        ]
        jobs = _rows(upgrade_db, "SELECT provider FROM activity_ingestion_jobs")
        assert {row.provider for row in jobs} == {"garmin", "strava"}

    @pytest.mark.parametrize(
        ("kind", "values", "check"),
        [
            ("garmin", {}, "kind"),
            ("provider", {}, "provider"),
            ("manual", {"provider": "garmin"}, "provider"),
            ("provider", {"provider": "client"}, "provider_name"),
            ("provider", {"provider": "Garmin"}, "provider_name"),
            ("provider", {"provider": "garmin", "app_id": "org.example.app"}, "app_client"),
            ("manual", {"origin_app": "com.example.ring"}, "app_client"),
        ],
    )
    def test_a_source_that_names_the_wrong_writer_is_refused(self, upgrade_db, user_id, kind, values, check):
        alembic_chain.upgrade(upgrade_db, _REVISION)

        with pytest.raises(IntegrityError, match=f'"ck_health_data_sources_{check}"'):
            _insert_source(upgrade_db, user_id, kind, **values)

    def test_a_source_belongs_to_an_app_or_to_a_key(self, upgrade_db, user_id):
        alembic_chain.upgrade(upgrade_db, _REVISION)
        key = _insert_key(upgrade_db, user_id)

        with pytest.raises(IntegrityError, match="ck_health_data_sources_app_or_key"):
            _insert_source(upgrade_db, user_id, "client", app_id="org.example.app", api_key_id=key)

    @pytest.mark.parametrize("origin", [None, "com.example.ring"])
    @pytest.mark.parametrize("writer", ["manual", "provider", "app", "key"])
    def test_a_writer_has_one_source_per_origin(self, upgrade_db, user_id, writer, origin):
        alembic_chain.upgrade(upgrade_db, _REVISION)
        kind, values = {
            "manual": ("manual", {}),
            "provider": ("provider", {"provider": "polar"}),
            "app": ("client", {"app_id": "org.example.app", "origin_app": origin}),
            "key": ("client", {"api_key_id": _insert_key(upgrade_db, user_id), "origin_app": origin}),
        }[writer]
        _insert_source(upgrade_db, user_id, kind, **values)

        with pytest.raises(IntegrityError, match="uq_health_data_sources"):
            _insert_source(upgrade_db, user_id, kind, **values)
        if kind == "client":
            _insert_source(upgrade_db, user_id, kind, **{**values, "origin_app": "com.example.watch"})


class TestDowngrade:
    def test_every_record_is_kept_and_a_source_the_kinds_cannot_name_becomes_a_client(self, upgrade_db, user_id):
        alembic_chain.upgrade(upgrade_db, _REVISION)
        key = _insert_key(upgrade_db, user_id)
        garmin = _insert_source(upgrade_db, user_id, "provider", provider="garmin")
        polar = _insert_source(upgrade_db, user_id, "provider", provider="polar")
        app = _insert_source(upgrade_db, user_id, "client", app_id="org.example.app", name="Example")
        first = _insert_source(upgrade_db, user_id, "client", api_key_id=key, created_at=_OLD_STAMP)
        second = _insert_source(upgrade_db, user_id, "client", api_key_id=key, origin_app="com.example.ring")
        for source, source_id in (("garmin", garmin), ("polar", polar), ("client", app)):
            _insert_steps(upgrade_db, user_id, source, source_id)

        alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

        sources = {
            row.id: (row.kind, row.name, row.api_key_id)
            for row in _rows(upgrade_db, "SELECT id, kind, name, api_key_id FROM health_data_sources")
        }
        assert sources == {
            garmin: ("garmin", None, None),
            polar: ("client", "polar", None),
            app: ("client", "Example", None),
            first: ("client", None, key),
            second: ("client", None, None),
        }
        records = {row.data_source_id: row.source for row in _rows(upgrade_db, "SELECT * FROM health_steps")}
        assert records == {garmin: "garmin", polar: "client", app: "client"}
