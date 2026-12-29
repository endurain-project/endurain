"""Filling a source's days from an import, and taking an import's days back, on the real database.

Steps, weight and sleep share the steps, so each case runs for all three unless it is about one of them.
"""

import threading
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, NamedTuple

import jasil.runtime as platform_runtime
import pytest
import sqlalchemy as sa

import modules.health.health_data_sources.integration_service as health_data_sources_integration
import modules.health.health_sleep.contracts as sleep_contracts
import modules.health.health_sleep.events as health_sleep_events
import modules.health.health_sleep.models as sleep_models
import modules.health.health_sleep.service as sleep_service
import modules.health.health_steps.contracts as steps_contracts
import modules.health.health_steps.models as steps_models
import modules.health.health_steps.service as steps_service
import modules.health.health_weight.contracts as weight_contracts
import modules.health.health_weight.events as health_weight_events
import modules.health.health_weight.models as weight_models
import modules.health.health_weight.service as weight_service
import modules.health.models as health_models
from tests._factories.health import make_health_sleep, make_health_steps, make_health_weight
from tests._factories.users import make_user

_DAY = date(2026, 3, 10)
_NEXT = _DAY + timedelta(days=1)


class _Kind(NamedTuple):
    """How one kind of record is filled, listed, deleted and made, with a field every record of it has."""

    fill: Any
    listed: Any
    delete: Any
    model: Any
    record: Any
    make: Any
    values: dict[str, object]


_STEPS = _Kind(
    steps_service.stage_store_health_steps,
    steps_service.list_stored_health_steps,
    steps_service.stage_delete_stored_health_steps,
    steps_models.HealthSteps,
    steps_contracts.HealthStepsImport,
    make_health_steps,
    {"steps": 9000},
)
_WEIGHT = _Kind(
    weight_service.stage_store_health_weight,
    weight_service.list_stored_health_weight,
    weight_service.stage_delete_stored_health_weight,
    weight_models.HealthWeight,
    weight_contracts.HealthWeightImport,
    make_health_weight,
    {"weight_kg": 70.5},
)
_SLEEP = _Kind(
    sleep_service.stage_store_health_sleep,
    sleep_service.list_stored_health_sleep,
    sleep_service.stage_delete_stored_health_sleep,
    sleep_models.HealthSleep,
    sleep_contracts.HealthSleepImport,
    make_health_sleep,
    {"total_sleep_seconds": 27000},
)

every_kind = pytest.mark.parametrize(
    "kind", [pytest.param(_STEPS, id="steps"), pytest.param(_WEIGHT, id="weight"), pytest.param(_SLEEP, id="sleep")]
)


def _garmin(kind: _Kind, day: date = _DAY, **values: object):
    return kind.record(date=day, **{**kind.values, **values})


def _fill(kind: _Kind, user, records: list, db):
    data_source = health_data_sources_integration.ensure_provider_source(user.id, "garmin", db)
    return kind.fill(user.id, data_source, records, db, fill=True)


def _rows(db, kind: _Kind) -> list:
    db.expire_all()
    return list(db.scalars(sa.select(kind.model).order_by(kind.model.date, kind.model.source)))


@pytest.fixture
def user(db):
    return make_user(db)


@every_kind
class TestFill:
    def test_a_day_the_source_does_not_have_is_created(self, db, user, kind):
        filled = _fill(kind, user, [_garmin(kind), _garmin(kind, _NEXT)], db)

        rows = _rows(db, kind)
        assert [(row.date, row.source, row.version) for row in rows] == [(_DAY, "garmin", 1), (_NEXT, "garmin", 1)]
        assert (set(filled.created), list(filled.updated), filled.unchanged) == ({row.id for row in rows}, [], 0)

    def test_another_sources_record_of_the_day_is_left_alone(self, db, user, kind):
        kind.make(db, user.id, date=_DAY)
        [entered] = _rows(db, kind)

        filled = _fill(kind, user, [_garmin(kind)], db)

        rows = {row.source: row for row in _rows(db, kind)}
        assert (rows["manual"].id, rows["manual"].version) == (entered.id, 1)
        assert list(filled.created) == [rows["garmin"].id]

    def test_a_day_that_lacks_nothing_is_unchanged_so_filling_twice_changes_nothing(self, db, user, kind):
        _fill(kind, user, [_garmin(kind)], db)

        filled = _fill(kind, user, [_garmin(kind)], db)

        assert (list(filled.created), list(filled.updated), filled.unchanged) == ([], [], 1)
        assert [row.version for row in _rows(db, kind)] == [1]

    def test_another_users_day_is_not_the_users(self, db, user, kind):
        other = make_user(db)
        kind.make(db, other.id, date=_DAY, source="garmin")

        _fill(kind, user, [_garmin(kind)], db)

        assert {row.user_id for row in _rows(db, kind)} == {user.id, other.id}

    def test_nothing_to_fill_stores_nothing(self, db, user, kind):
        filled = _fill(kind, user, [], db)

        assert (list(filled.created), list(filled.updated), filled.unchanged) == ([], [], 0)


class TestTheEmptyFieldsOfADay:
    def test_a_night_gains_what_it_lacks_and_keeps_what_it_has(self, db, user):
        stage = {"stage_type": 0, "duration_seconds": 1800}
        night = make_health_sleep(
            db,
            user.id,
            date=_DAY,
            source="garmin",
            total_sleep_seconds=20000,
            sleep_score_quality="GOOD",
            sleep_stages=[stage],
        )

        filled = _fill(_SLEEP, user, [_garmin(_SLEEP, overnight_hrv_ms=61.5, awake_count=0)], db)

        [row] = _rows(db, _SLEEP)
        assert list(filled.updated) == [night.id]
        assert (row.overnight_hrv_ms, row.awake_count, row.version) == (Decimal("61.5"), 0, 2)
        assert (row.total_sleep_seconds, row.sleep_score_quality, len(row.sleep_stages)) == (20000, "GOOD", 1)

    def test_a_weight_without_a_bmi_gets_it_from_the_users_height(self, db):
        user = make_user(db, height=180)

        _fill(_WEIGHT, user, [_garmin(_WEIGHT, weight_kg=81.0), _garmin(_WEIGHT, _NEXT, bmi=21.3)], db)

        assert [row.bmi for row in _rows(db, _WEIGHT)] == [Decimal("25.00"), Decimal("21.30")]

    @pytest.mark.parametrize(
        ("given_weight", "height", "bmi"),
        [
            pytest.param(90.0, 180, Decimal("25.00"), id="another-weight-is-worked-out-from-the-one-kept"),
            pytest.param(90.0, None, None, id="another-weight-without-a-height-has-none"),
            pytest.param(81.004, 180, Decimal("24.10"), id="the-same-weight-takes-the-reported-one"),
        ],
    )
    def test_the_bmi_a_day_gains_is_the_one_of_the_weight_it_keeps(self, db, given_weight, height, bmi):
        user = make_user(db, height=height)
        make_health_weight(db, user.id, date=_DAY, source="garmin", weight_kg=81.0, bmi=None)

        _fill(_WEIGHT, user, [_garmin(_WEIGHT, weight_kg=given_weight, bmi=24.1, body_fat_percent=20.0)], db)

        [row] = _rows(db, _WEIGHT)
        assert (row.weight_kg, row.bmi, row.body_fat_percent) == (Decimal("81.00"), bmi, Decimal("20.00"))


class TestWhatAFillPublishes:
    """One event for the whole fill: a subscriber recomputes the user's whole history on each."""

    @pytest.fixture
    def published(self):
        """The weight and sleep changes published during the test."""
        events: list = []
        bus = platform_runtime.get_active_platform().events
        for name in (health_weight_events.HEALTH_WEIGHT_CHANGED, health_sleep_events.HEALTH_SLEEP_CHANGED):
            bus.subscribe(name, events.append)
        return events

    @pytest.fixture
    def user(self, committed_sessions):
        with committed_sessions() as db:
            created = make_user(db)
            db.commit()
        return created

    def _commit(self, sessions, act):
        with sessions() as db:
            result = act(db)
            db.commit()
        return result

    def test_the_nights_are_one_change_and_so_is_taking_them_back(self, committed_sessions, user, published):
        filled = self._commit(
            committed_sessions, lambda db: _fill(_SLEEP, user, [_garmin(_SLEEP), _garmin(_SLEEP, _NEXT)], db)
        )
        assert [event.event_type for event in published] == ["health_sleep.changed"]

        self._commit(committed_sessions, lambda db: _SLEEP.delete(filled.created, user.id, db))

        assert [event.event_type for event in published] == ["health_sleep.changed"] * 2

    def test_the_weights_are_one_change_that_names_the_days(self, committed_sessions, user, published):
        first, second = _garmin(_WEIGHT, bmi=21.0), _garmin(_WEIGHT, _NEXT, bmi=21.0)
        self._commit(committed_sessions, lambda db: _fill(_WEIGHT, user, [first], db))

        filled = self._commit(committed_sessions, lambda db: _fill(_WEIGHT, user, [first, second], db))
        self._commit(committed_sessions, lambda db: _WEIGHT.delete(filled.created, user.id, db))

        assert [event.payload["dates"] for event in published] == [
            [_DAY.isoformat()],
            [_NEXT.isoformat()],
            [_NEXT.isoformat()],
        ]

    @pytest.mark.parametrize("kind", [_WEIGHT, _SLEEP], ids=["weight", "sleep"])
    def test_a_fill_or_a_deletion_that_changes_nothing_publishes_nothing(
        self, committed_sessions, user, published, kind
    ):
        record = _garmin(kind, **({"bmi": 21.0} if kind is _WEIGHT else {}))
        self._commit(committed_sessions, lambda db: _fill(kind, user, [record], db))
        published.clear()

        self._commit(committed_sessions, lambda db: _fill(kind, user, [record], db))
        self._commit(committed_sessions, lambda db: kind.delete([uuid.uuid4()], user.id, db))

        assert published == []


@every_kind
def test_a_day_a_sync_stores_meanwhile_is_filled_instead_of_refused(committed_sessions, kind):
    with committed_sessions() as db:
        user = make_user(db)
        # The source exists, so the two writers only meet on the day.
        kind.make(db, user.id, date=_NEXT, source="garmin")
        db.commit()
    outcome: list = []

    def fill() -> None:
        with committed_sessions() as db:
            outcome.append(_fill(kind, user, [_garmin(kind)], db))
            db.commit()

    with committed_sessions() as syncing:
        kind.make(syncing, user.id, date=_DAY, source="garmin")
        filling = threading.Thread(target=fill)
        filling.start()
        with committed_sessions() as db:
            _wait_until_blocked(db)
        syncing.commit()
        filling.join(timeout=20)

    [filled] = outcome
    assert list(filled.created) == []
    with committed_sessions() as db:
        assert len(_rows(db, kind)) == 2


def _wait_until_blocked(db) -> None:
    """Wait until another session of the database waits for a lock."""
    waiting = sa.text(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    pause = threading.Event()
    for _ in range(200):
        blocked = db.scalar(waiting)
        db.rollback()
        if blocked:
            return
        pause.wait(0.05)
    raise AssertionError("the fill never waited for the sync")


@every_kind
class TestTakingAnImportBack:
    def test_a_record_says_its_day_and_whether_anything_changed_it_since(self, db, user, kind):
        first, second = _fill(kind, user, [_garmin(kind), _garmin(kind, _NEXT)], db).created
        db.execute(sa.update(kind.model).where(kind.model.id == second).values(version=2))

        stored = kind.listed([first, second, uuid.uuid4()], user.id, db, lock=True)

        assert {(record.id, record.date, record.changed) for record in stored} == {
            (first, _DAY, False),
            (second, _NEXT, True),
        }

    def test_the_named_records_go_and_a_client_is_told(self, db, user, kind):
        first, second = _fill(kind, user, [_garmin(kind), _garmin(kind, _NEXT)], db).created

        kind.delete([first], user.id, db)

        assert [row.id for row in _rows(db, kind)] == [second]
        deleted = db.scalars(sa.select(health_models.HealthRecordDeletion)).all()
        assert [(row.record_id, row.record_type) for row in deleted] == [(first, kind.model.__tablename__)]

    def test_another_users_record_is_neither_listed_nor_deleted(self, db, user, kind):
        record = kind.make(db, make_user(db).id, date=_DAY, source="garmin")

        kind.delete([record.id], user.id, db)

        assert kind.listed([record.id], user.id, db, lock=False) == []
        assert len(_rows(db, kind)) == 1
        assert db.scalars(sa.select(health_models.HealthRecordDeletion)).all() == []
