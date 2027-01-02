"""The stored daily loads: a recompute stores what the live series computes, and the series reads them."""

from datetime import UTC, date, datetime, timedelta

import jasil.runtime as platform_runtime
import pytest
from sqlalchemy import update

import core.database as core_database
import core.date_range as core_date_range
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
import modules.training.training_load.contracts as contracts
import modules.training.training_load.crud as crud
import modules.training.training_load.events as events
import modules.training.training_load.models as models
import modules.training.training_load.recompute_claim_store as recompute_claim_store
import modules.training.training_load.schema as schema
import modules.training.training_load.service as service
import modules.users.users.integration_service as users_integration
from tests._factories.activities import make_activity, make_samples
from tests._factories.training import make_effort, make_threshold

_TYPE = activity_constants.ActivityType


@pytest.fixture
def claims():
    return recompute_claim_store.RecomputeClaimStore(platform_runtime.get_active_platform().state)


@pytest.fixture
def today(db, user):
    return users_integration.local_today(user.id, db)


def _activity(db, user_id, day: date, activity_type=_TYPE.RUN, *, hours=1.0, **overrides):
    start = datetime(day.year, day.month, day.day, 8, tzinfo=UTC)
    return make_activity(
        db,
        user_id,
        activity_type=activity_type.stored,
        start_time=start,
        end_time=start + timedelta(hours=hours),
        total_timer_time=hours * 3600,
        **overrides,
    )


@pytest.fixture
def history(db, user, today):
    """Runs measured by heart rate over the last weeks, a yoga session whose load is estimated from them, and a hike on
    the day of the last run."""
    for metric, value in (("resting_hr", 50), ("max_hr", 190), ("threshold_hr", 170)):
        make_threshold(db, user.id, metric=metric, value=value, effective_from=today - timedelta(days=400))
    for days_ago in (30, 20, 9, 3):
        make_effort(db, _activity(db, user.id, today - timedelta(days=days_ago)), hr_min_bpm=150 + days_ago)
    _activity(db, user.id, today - timedelta(days=2), _TYPE.YOGA, workout_rpe=60)
    _activity(db, user.id, today - timedelta(days=3), _TYPE.HIKE)
    db.commit()


def _window(today):
    return core_date_range.DateRange(today - timedelta(days=59), today)


def _never_computed(db, user_id):
    row = db.get(models.TrainingLoadComputation, user_id)
    row.computed_version, row.computed_at = None, None
    db.commit()


def _request(db, user_id):
    crud.request_recompute(user_id, db)
    db.commit()


def _pending(db, user_id):
    computation = crud.get_computation(user_id, db)
    assert computation is not None
    return computation.pending


class TestRecompute:
    def test_the_stored_series_is_the_one_computed_from_the_activities(self, db, user, today, claims, history):
        _never_computed(db, user.id)
        live = service.load_series(user.id, _window(today), db)

        assert service.recompute(user.id, claims, db) is True

        stored = service.load_series(user.id, _window(today), db)
        assert stored.days == live.days
        assert any(day.load > 0 for day in stored.days)
        assert [[part.activity_type for part in day.by_type] for day in stored.days[-4:]] == [
            [_TYPE.RUN, _TYPE.HIKE],
            [_TYPE.YOGA],
            [],
            [],
        ]

    def test_a_run_that_becomes_a_trail_run_moves_its_load_and_leaves_that_of_the_day(
        self, db, user, today, claims, history
    ):
        day = today - timedelta(days=12)
        run = _activity(db, user.id, day)
        make_effort(db, run, hr_min_bpm=160)
        _request(db, user.id)
        service.recompute(user.id, claims, db)
        load = crud.get_daily_loads(user.id, None, db)[day]
        assert crud.get_loads_by_type(user.id, day, day, db) == {day: {_TYPE.RUN: load}}

        db.execute(
            update(activity_models.Activity)
            .where(activity_models.Activity.id == run.id)
            .values(activity_type=_TYPE.TRAIL_RUN.stored)
        )
        _request(db, user.id)
        service.recompute(user.id, claims, db)

        assert crud.get_daily_loads(user.id, None, db)[day] == load
        assert crud.get_loads_by_type(user.id, day, day, db) == {day: {_TYPE.TRAIL_RUN: load}}

    def test_it_stores_only_the_days_with_activities(self, db, user, today, claims, history):
        _request(db, user.id)

        service.recompute(user.id, claims, db)

        assert set(crud.get_daily_loads(user.id, None, db)) == {
            today - timedelta(days=days_ago) for days_ago in (30, 20, 9, 3, 2)
        }

    def test_it_clears_the_request_it_computed(self, db, user, claims, history):
        _request(db, user.id)

        service.recompute(user.id, claims, db)

        assert not _pending(db, user.id)

    def test_without_a_request_it_computes_nothing(self, db, user, claims, history):
        assert service.recompute(user.id, claims, db) is False

        assert crud.get_daily_loads(user.id, None, db) == {}

    def test_a_refresh_computes_without_a_request(self, db, user, claims, history):
        assert service.recompute(user.id, claims, db, refresh=True) is True

        assert crud.get_daily_loads(user.id, None, db) != {}

    def test_it_leaves_the_work_to_the_holder_of_the_claim(self, db, user, claims, history):
        _request(db, user.id)
        owner = claims.claim(user.id)
        assert owner is not None

        assert service.recompute(user.id, claims, db) is False

        assert _pending(db, user.id)
        claims.release(user.id, owner)

    def test_a_change_during_the_recompute_is_computed_before_it_ends(self, db, user, claims, history, monkeypatch):
        _request(db, user.id)
        compute = service._daily_loads_through
        calls = []

        def change_once(user_id, end, session):
            calls.append(end)
            if len(calls) == 1:
                with core_database.SessionLocal() as other:
                    crud.request_recompute(user_id, other)
                    other.commit()
            return compute(user_id, end, session)

        monkeypatch.setattr(service, "_daily_loads_through", change_once)

        service.recompute(user.id, claims, db)

        assert len(calls) == 2
        assert not _pending(db, user.id)

    def test_a_request_skipped_while_the_claim_was_held_is_computed_after_its_release(self, db, user, claims, history):
        class _RequestingOnRelease(recompute_claim_store.RecomputeClaimStore):
            """Stages a request as the claim is released, as a recompute that found it held would leave one."""

            released = 0

            def release(self, user_id, owner):
                if not self.released:
                    with core_database.SessionLocal() as other:
                        crud.request_recompute(user_id, other)
                        other.commit()
                self.released += 1
                super().release(user_id, owner)

        requesting = _RequestingOnRelease(platform_runtime.get_active_platform().state)
        _request(db, user.id)

        service.recompute(user.id, requesting, db)

        assert requesting.released == 2
        assert not _pending(db, user.id)

    def test_an_older_computation_writes_no_days_over_a_newer_one(self, db, user, today, claims, history):
        _request(db, user.id)
        crud.request_recompute(user.id, db)
        crud.mark_computed(user.id, 3, db)
        crud.replace_days(user.id, {today: 42.0}, {today: {_TYPE.HIKE: 42.0}}, db)
        db.commit()

        service._compute(user.id, 2, db)

        assert crud.get_daily_loads(user.id, None, db) == {today: 42.0}
        assert crud.get_loads_by_type(user.id, None, None, db) == {today: {_TYPE.HIKE: 42.0}}

    def test_the_days_of_a_deleted_activity_are_dropped(self, db, user, today, claims, history):
        _request(db, user.id)
        service.recompute(user.id, claims, db)
        latest = _activity(db, user.id, today)
        db.commit()
        _request(db, user.id)
        service.recompute(user.id, claims, db)
        assert today in crud.get_daily_loads(user.id, None, db)

        db.delete(db.get(activity_models.Activity, latest.id))
        db.commit()
        _request(db, user.id)
        service.recompute(user.id, claims, db)

        assert today not in crud.get_daily_loads(user.id, None, db)


class TestStoredSeries:
    def test_a_current_series_is_read_from_the_stored_days(self, db, user, today):
        crud.replace_days(user.id, {today - timedelta(days=1): 70.0}, {}, db)
        db.commit()

        series = service.load_series(user.id, _window(today), db)

        assert series.updating is False
        assert [day.load for day in series.days][-2:] == [70.0, 0.0]

    def test_the_types_of_a_day_are_in_the_order_of_their_stored_integer(self, db, user, today):
        by_type = {_TYPE.YOGA: 10.0, _TYPE.RIDE: 30.0, _TYPE.RUN: 20.0}
        crud.replace_days(user.id, {today: 60.0}, {today: by_type}, db)
        db.commit()

        yesterday, day = service.load_series(user.id, _window(today), db).days[-2:]

        assert day.by_type == (
            contracts.TypeLoad(_TYPE.RUN, 20.0),
            contracts.TypeLoad(_TYPE.RIDE, 30.0),
            contracts.TypeLoad(_TYPE.YOGA, 10.0),
        )
        assert yesterday.by_type == ()

    def test_a_pending_series_is_the_stored_one_while_it_updates(self, db, user, today, history):
        crud.replace_days(user.id, {today - timedelta(days=1): 70.0}, {}, db)
        _request(db, user.id)

        series = service.load_series(user.id, _window(today), db)

        assert series.updating is True
        assert [day.load for day in series.days][-2:] == [70.0, 0.0]
        assert series.week.load == 70.0

    def test_a_series_never_computed_is_computed_from_the_activities(self, db, user, today, history):
        _never_computed(db, user.id)

        series = service.load_series(user.id, _window(today), db)

        assert series.updating is False
        assert any(day.load > 0 for day in series.days)

    def test_a_window_that_ends_before_today_reads_the_days_up_to_its_end(self, db, user, today, claims, history):
        _request(db, user.id)
        service.recompute(user.id, claims, db)
        _never_computed(db, user.id)
        window = core_date_range.DateRange(today - timedelta(days=40), today - timedelta(days=5))
        live = service.load_series(user.id, window, db)
        _request(db, user.id)
        service.recompute(user.id, claims, db)

        assert service.load_series(user.id, window, db).days == live.days

    def test_the_week_and_the_trend_are_the_ones_computed_from_the_activities(self, db, user, today, claims, history):
        for days_ago in range(1, 76, 5):
            _activity(db, user.id, today - timedelta(days=days_ago))
        _never_computed(db, user.id)
        live = service.load_series(user.id, _window(today), db)
        _request(db, user.id)
        service.recompute(user.id, claims, db)

        stored = service.load_series(user.id, _window(today), db)

        assert (stored.week, stored.trend) == (live.week, live.trend)
        assert None not in (live.week.change_percent, live.trend.change_percent)
        assert len(live.week.previous_loads) == 4

    def test_a_stored_day_without_load_does_not_start_the_history(self, db, user, today):
        loads = {399: 0.0} | dict.fromkeys(range(43), 40.0)
        crud.replace_days(user.id, {today - timedelta(days=n): load for n, load in loads.items()}, {}, db)
        db.commit()

        series = service.load_series(user.id, _window(today), db)

        assert series.week == contracts.WeekLoad(280.0, pytest.approx(0, abs=1e-9), (280.0,) * 4)
        assert series.trend == contracts.LoadTrend(pytest.approx(0, abs=1e-9), pytest.approx(40))

    @pytest.mark.parametrize("window_days", [1, 7, 365, 1096])
    def test_the_week_and_the_trend_depend_on_the_last_day_of_the_window_only(self, db, user, today, window_days):
        end = today - timedelta(days=10)
        loads = dict.fromkeys(range(8, 43), 20.0) | dict.fromkeys(range(1, 8), 30.0)
        crud.replace_days(
            user.id, {end - timedelta(days=n): load for n, load in loads.items()} | {today: 900.0, end: 900.0}, {}, db
        )
        db.commit()

        series = service.load_series(user.id, core_date_range.DateRange(end - timedelta(days=window_days - 1), end), db)

        assert series.week == contracts.WeekLoad(210.0, pytest.approx(50.0), (140.0,) * 4)
        assert series.trend == contracts.LoadTrend(pytest.approx(12.1431, abs=1e-4), pytest.approx(54.6517, abs=1e-4))


class TestRequests:
    def test_settling_an_effort_makes_the_loads_pending(self, db, user, today):
        activity = _activity(db, user.id, today)
        make_samples(db, activity, [0, 1000, 2000, 3000, 4000], heart_rate=[150.0] * 5)
        db.commit()

        service.settle_effort(activity.id, db)

        assert _pending(db, user.id)

    def test_a_settings_write_makes_the_loads_pending_and_says_so(self, db, user):
        published = []
        platform_runtime.get_active_platform().events.subscribe(
            events.TRAINING_LOAD_SETTINGS_CHANGED, lambda event: published.append(event.payload["user_id"])
        )

        service.update_settings(
            user.id, schema.TrainingLoadSettingsUpdate(heart_rate_first_sports=["run"]), db, if_match="*"
        )

        assert _pending(db, user.id)
        assert published == [str(user.id)]

    def test_restoring_the_settings_makes_the_loads_pending(self, db, user):
        service.restore_profile_records([{"heart_rate_first_sports": ["run"]}], user.id, None, db)
        db.commit()

        assert _pending(db, user.id)
