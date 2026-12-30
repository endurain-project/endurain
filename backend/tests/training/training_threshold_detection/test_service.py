"""What settling does to a user's detected thresholds, on PostgreSQL."""

import uuid
from datetime import UTC, date, datetime, timedelta
from unittest import mock

import pytest
from sqlalchemy import delete, text, update
from sqlalchemy.exc import OperationalError

import core.database as core_database
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
import modules.training.training_load.constants as training_load_constants
import modules.training.training_load.models as training_load_models
import modules.training.training_threshold_detection.service as detection_service
import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_thresholds.crud as training_thresholds_crud
import modules.training.training_thresholds.integration_service as training_thresholds_integration
from tests._factories.activities import make_activity_at, make_samples
from tests._factories.training import make_effort, make_threshold
from tests._factories.users import make_user

_METRIC = training_thresholds_constants.ThresholdMetric
_SPORT = training_thresholds_constants.TrainingSport
_DETECTED = training_thresholds_constants.ThresholdSource.DETECTED

#: One sample a minute for an hour: a gap well under the pause threshold, and a window as long as the longest peak.
_HOUR_OF_SAMPLES = list(range(0, 3_600_001, 60_000))

#: A run every few months over two years, each with a constant heart rate at most 3 bpm from an earlier one: the max
#: heart rate and the threshold heart rate for running both start at the second, which the first confirms, and rise at
#: the fourth and fifth; the third is lower than the second.
_RUNS = [
    (date(2024, 1, 10), 150.0),
    (date(2024, 6, 10), 152.0),
    (date(2024, 9, 10), 149.0),
    (date(2025, 3, 10), 153.0),
    (date(2025, 11, 10), 156.0),
]


def _run(
    db,
    user_id: uuid.UUID,
    day: date,
    heart_rate: float,
    *,
    activity_type=activity_constants.ActivityType.RUN,
    source: activity_constants.HeartRateSource | None = None,
):
    """Stage an hour-long activity on a day with a constant heart rate, read by a sensor when one is given."""
    activity = make_activity_at(
        db,
        user_id,
        datetime(day.year, day.month, day.day, 8, tzinfo=UTC),
        activity_type=activity_type.stored,
        average_hr=round(heart_rate),
        heart_rate_source=source,
    )
    make_samples(db, activity, _HOUR_OF_SAMPLES, heart_rate=[heart_rate] * len(_HOUR_OF_SAMPLES))
    return activity


def _confirmed_run(db, user_id: uuid.UUID, day: date, heart_rate: float) -> None:
    """Stage a run on a day and one of the same heart rate the week before, which confirms it."""
    _run(db, user_id, day - timedelta(days=7), heart_rate)
    _run(db, user_id, day, heart_rate)


def _detected(db, user_id: uuid.UUID) -> set[tuple[_METRIC, _SPORT | None, int, date]]:
    return {
        (row.metric, row.sport, row.value, row.effective_from)
        for row in training_thresholds_crud.list_thresholds(user_id, db)
        if row.source == _DETECTED
    }


def _history(metric: _METRIC, sport: _SPORT | None, values: list[tuple[int, date]]):
    return {(metric, sport, value, day) for value, day in values}


_FULL_HISTORY = {
    *_history(
        _METRIC.MAX_HR,
        None,
        [(152, date(2024, 6, 10)), (153, date(2025, 3, 10)), (156, date(2025, 11, 10))],
    ),
    *_history(
        _METRIC.THRESHOLD_HR,
        _SPORT.RUN,
        [(152, date(2024, 6, 10)), (153, date(2025, 3, 10)), (156, date(2025, 11, 10))],
    ),
}


class TestMaxHrWithABirthdate:
    def test_only_a_peak_above_the_age_estimate_on_its_day_is_a_max_heart_rate(self, db):
        # Born mid-1990: 220 - 33 = 187 in January 2024, 220 - 35 = 185 in November 2025.
        user = make_user(db, timezone="UTC", birthdate=date(1990, 6, 15))
        for day, heart_rate in _RUNS:
            _run(db, user.id, day, heart_rate)
        _run(db, user.id, date(2025, 11, 20), 190.0)
        _run(db, user.id, date(2025, 12, 1), 190.0)

        detection_service.settle_user(user.id, db)

        detected = _detected(db, user.id)
        assert {row for row in detected if row[0] == _METRIC.MAX_HR} == {(_METRIC.MAX_HR, None, 190, date(2025, 12, 1))}
        assert {row for row in detected if row[0] == _METRIC.THRESHOLD_HR} == {
            row for row in _FULL_HISTORY if row[0] == _METRIC.THRESHOLD_HR
        } | {(_METRIC.THRESHOLD_HR, _SPORT.RUN, 190, date(2025, 12, 1))}


class TestSettleUser:
    def test_two_years_of_activities_give_dated_increasing_values(self, db, user):
        for day, heart_rate in _RUNS:
            _run(db, user.id, day, heart_rate)

        changed = detection_service.settle_user(user.id, db)

        assert changed == len(_FULL_HISTORY)
        assert _detected(db, user.id) == _FULL_HISTORY

    def test_each_value_names_the_activity_that_set_it(self, db, user):
        activities = {day: _run(db, user.id, day, heart_rate) for day, heart_rate in _RUNS}

        detection_service.settle_user(user.id, db)

        by_day = {
            row.effective_from: row.activity_id
            for row in training_thresholds_crud.list_thresholds(user.id, db)
            if row.metric == _METRIC.MAX_HR
        }
        assert by_day == {day: activities[day].id for day in (date(2024, 6, 10), date(2025, 3, 10), date(2025, 11, 10))}

    @pytest.mark.parametrize(
        ("first", "then", "expected"),
        [
            pytest.param(None, None, [(160, date(2025, 2, 1))], id="unknown"),
            pytest.param(
                activity_constants.HeartRateSource.WRIST,
                activity_constants.HeartRateSource.EXTERNAL,
                [(160, date(2025, 2, 1)), (150, date(2025, 4, 1))],
                id="the wrist then an external sensor",
            ),
        ],
    )
    def test_the_stored_heart_rate_source_decides_whether_a_lower_value_replaces_a_higher_one(
        self, db, user, first, then, expected
    ):
        for month, heart_rate, source in ((1, 160.0, first), (2, 160.0, first), (3, 150.0, then), (4, 150.0, then)):
            _run(db, user.id, date(2025, month, 1), heart_rate, source=source)

        detection_service.settle_user(user.id, db)

        assert _detected(db, user.id) == {
            *_history(_METRIC.MAX_HR, None, expected),
            *_history(_METRIC.THRESHOLD_HR, _SPORT.RUN, expected),
        }

    def test_a_second_settle_writes_nothing(self, db, user):
        for day, heart_rate in _RUNS:
            _run(db, user.id, day, heart_rate)
        detection_service.settle_user(user.id, db)
        versions = {row.id: row.version for row in training_thresholds_crud.list_thresholds(user.id, db)}

        assert detection_service.settle_user(user.id, db) == 0

        assert {row.id: row.version for row in training_thresholds_crud.list_thresholds(user.id, db)} == versions

    def test_deleting_the_activity_that_set_a_value_removes_it_and_the_next_settle_restores_the_history(self, db, user):
        activities = {day: _run(db, user.id, day, heart_rate) for day, heart_rate in _RUNS}
        detection_service.settle_user(user.id, db)

        db.execute(
            delete(activity_models.Activity).where(activity_models.Activity.id == activities[date(2024, 6, 10)].id)
        )
        db.flush()
        assert not {row for row in _detected(db, user.id) if row[3] == date(2024, 6, 10)}

        changed = detection_service.settle_user(user.id, db)

        assert changed == 2
        assert _detected(db, user.id) == {
            *_history(
                _METRIC.MAX_HR,
                None,
                [(149, date(2024, 9, 10)), (153, date(2025, 3, 10)), (156, date(2025, 11, 10))],
            ),
            *_history(
                _METRIC.THRESHOLD_HR,
                _SPORT.RUN,
                [(149, date(2024, 9, 10)), (153, date(2025, 3, 10)), (156, date(2025, 11, 10))],
            ),
        }

    def test_hiding_the_activity_that_set_a_value_removes_it_and_showing_it_brings_it_back(self, db, user):
        activities = {day: _run(db, user.id, day, heart_rate) for day, heart_rate in _RUNS}
        entered = make_threshold(db, user.id, metric="ftp", sport="bike", value=250, effective_from=date(2024, 1, 1))
        detection_service.settle_user(user.id, db)
        setter = activities[date(2025, 11, 10)]

        db.execute(
            update(activity_models.Activity).where(activity_models.Activity.id == setter.id).values(is_hidden=True)
        )
        detection_service.settle_user(user.id, db)
        while_hidden = _detected(db, user.id)
        db.execute(
            update(activity_models.Activity).where(activity_models.Activity.id == setter.id).values(is_hidden=False)
        )
        detection_service.settle_user(user.id, db)

        assert while_hidden == {row for row in _FULL_HISTORY if row[3] != date(2025, 11, 10)}
        assert _detected(db, user.id) == _FULL_HISTORY
        assert entered.id in {row.id for row in training_thresholds_crud.list_thresholds(user.id, db)}

    def test_an_activity_left_out_of_the_thresholds_sets_none_until_it_is_back(self, db, user):
        activities = {day: _run(db, user.id, day, heart_rate) for day, heart_rate in _RUNS}
        detection_service.settle_user(user.id, db)
        setter = activities[date(2025, 11, 10)]
        activity = activity_models.Activity

        db.execute(update(activity).where(activity.id == setter.id).values(excluded_from_thresholds=True))
        detection_service.settle_user(user.id, db)
        while_left_out = _detected(db, user.id)
        db.execute(update(activity).where(activity.id == setter.id).values(excluded_from_thresholds=False))
        detection_service.settle_user(user.id, db)

        assert while_left_out == {row for row in _FULL_HISTORY if row[3] != date(2025, 11, 10)}
        assert _detected(db, user.id) == _FULL_HISTORY

    def test_an_entered_value_cuts_detection_from_its_date(self, db, user):
        for day, heart_rate in _RUNS:
            _run(db, user.id, day, heart_rate)
        make_threshold(db, user.id, metric="max_hr", sport=None, value=185, effective_from=date(2025, 1, 1))

        detection_service.settle_user(user.id, db)

        assert _detected(db, user.id) == {
            *_history(_METRIC.MAX_HR, None, [(152, date(2024, 6, 10))]),
            *{row for row in _FULL_HISTORY if row[0] == _METRIC.THRESHOLD_HR},
        }

    def test_a_value_entered_after_detection_removes_the_detected_values_from_its_date(self, db, user):
        for day, heart_rate in _RUNS:
            _run(db, user.id, day, heart_rate)
        detection_service.settle_user(user.id, db)
        make_threshold(db, user.id, metric="max_hr", sport=None, value=185, effective_from=date(2025, 1, 1))

        changed = detection_service.settle_user(user.id, db)

        assert changed == 2
        assert _detected(db, user.id) == {
            *_history(_METRIC.MAX_HR, None, [(152, date(2024, 6, 10))]),
            *{row for row in _FULL_HISTORY if row[0] == _METRIC.THRESHOLD_HR},
        }

    def test_a_user_who_is_gone_has_nothing_to_settle(self, db):
        assert detection_service.settle_user(uuid.uuid4(), db) == 0

    def test_a_user_without_activities_gets_nothing(self, db, user):
        assert detection_service.settle_user(user.id, db) == 0
        assert _detected(db, user.id) == set()

    def test_another_users_activities_do_not_count(self, db, user):
        other = make_user(db, timezone="UTC")
        _run(db, other.id, date(2024, 1, 10), 190.0)
        _run(db, user.id, date(2024, 2, 10), 190.0)

        detection_service.settle_user(user.id, db)

        assert _detected(db, user.id) == set()

    def test_takes_the_users_lock_before_it_reads_and_commits_once(self, db, user):
        _run(db, user.id, date(2024, 1, 10), 150.0)
        events: list[str] = []
        real_lock = core_database.lock_user_scope
        real_commit = db.commit

        def lock(namespace, user_id, session):
            events.append(f"lock {user_id}")
            real_lock(namespace, user_id, session)

        def commit():
            events.append("commit")
            real_commit()

        with (
            mock.patch.object(core_database, "lock_user_scope", side_effect=lock),
            mock.patch.object(db, "commit", side_effect=commit),
        ):
            detection_service.settle_user(user.id, db)

        assert events == [f"lock {user.id}", "commit"]

    def test_waits_while_a_write_of_the_users_entered_values_holds_their_lock(self, committed_sessions):
        with committed_sessions() as db:
            user_id = make_user(db, timezone="UTC").id
            db.commit()

        with committed_sessions() as holder, committed_sessions() as waiter:
            training_thresholds_integration.lock_user_thresholds(user_id, holder)
            waiter.execute(text("SET LOCAL lock_timeout = '1s'"))

            with pytest.raises(OperationalError):
                detection_service.settle_user(user_id, waiter)


def _paced_run(db, user_id: uuid.UUID, day: date, speed: float, *, activity_type=activity_constants.ActivityType.RUN):
    """Stage an activity on a day with no samples, and its effort: 125 s at each of 130 to 165 bpm.

    Its speed is ``speed`` at 160 bpm, and 0.02 m/s more at each bpm above the one before.
    """
    activity = make_activity_at(
        db, user_id, datetime(day.year, day.month, day.day, 8, tzinfo=UTC), activity_type=activity_type.stored
    )
    held = (125.0,) * 36
    meters = tuple((speed + 0.02 * (bpm - 160)) * 125.0 for bpm in range(130, 166))
    make_effort(db, activity, hr_min_bpm=130, hr_seconds=held, hr_graded_meters=meters, hr_moving_seconds=held)
    return activity


def _age_effort(db, activity_id: uuid.UUID) -> None:
    """Set the stored effort of an activity back to the version before the current one."""
    effort = training_load_models.TrainingActivityEffort
    db.execute(
        update(effort)
        .where(effort.activity_id == activity_id)
        .values(effort_version=training_load_constants.EFFORT_VERSION - 1)
    )


def _paces(db, user_id: uuid.UUID) -> list[tuple[int, date, uuid.UUID | None]]:
    return sorted(
        (
            (row.value, row.effective_from, row.activity_id)
            for row in training_thresholds_crud.list_thresholds(user_id, db)
            if row.metric == _METRIC.THRESHOLD_PACE and row.source == _DETECTED
        ),
        key=lambda pace: pace[1],
    )


class TestTheDeducedPace:
    def test_the_stored_efforts_give_a_pace_that_follows_the_runs(self, db, user):
        make_threshold(db, user.id, metric="threshold_hr", sport="run", value=160, effective_from=date(2024, 1, 1))
        fast = _paced_run(db, user.id, date(2025, 1, 10), 4.0)
        slow = _paced_run(db, user.id, date(2025, 6, 10), 3.2)
        _paced_run(db, user.id, date(2025, 11, 10), 5.0, activity_type=activity_constants.ActivityType.TRAIL_RUN)

        assert detection_service.settle_user(user.id, db) == 2

        assert _paces(db, user.id) == [(250, date(2025, 1, 10), fast.id), (313, date(2025, 6, 10), slow.id)]
        assert detection_service.settle_user(user.id, db) == 0

    def test_is_read_at_the_threshold_heart_rate_the_same_settle_detects(self, db, user):
        _run(db, user.id, date(2025, 1, 1), 160.0)
        _run(db, user.id, date(2025, 1, 8), 160.0)
        run = _paced_run(db, user.id, date(2025, 1, 10), 4.0)

        detection_service.settle_user(user.id, db)

        assert _paces(db, user.id) == [(250, date(2025, 1, 10), run.id)]

    def test_an_effort_of_an_older_version_does_not_count_until_it_is_computed_again(self, db, user):
        make_threshold(db, user.id, metric="threshold_hr", sport="run", value=160, effective_from=date(2024, 1, 1))
        current = _paced_run(db, user.id, date(2025, 1, 10), 4.0)
        older = _paced_run(db, user.id, date(2025, 6, 10), 3.2)
        _age_effort(db, older.id)

        detection_service.settle_user(user.id, db)

        assert _paces(db, user.id) == [(250, date(2025, 1, 10), current.id)]


class TestSweep:
    def test_settles_every_owner_of_activities(self, db, user):
        other = make_user(db, timezone="UTC")
        make_user(db, timezone="UTC")
        _confirmed_run(db, user.id, date(2024, 1, 10), 150.0)
        _confirmed_run(db, other.id, date(2024, 2, 10), 170.0)

        changed = detection_service.sweep(db)

        assert changed == 4
        assert _detected(db, user.id) == {
            (_METRIC.MAX_HR, None, 150, date(2024, 1, 10)),
            (_METRIC.THRESHOLD_HR, _SPORT.RUN, 150, date(2024, 1, 10)),
        }
        assert _detected(db, other.id) == {
            (_METRIC.MAX_HR, None, 170, date(2024, 2, 10)),
            (_METRIC.THRESHOLD_HR, _SPORT.RUN, 170, date(2024, 2, 10)),
        }

    def test_a_second_sweep_changes_nothing(self, db, user):
        _confirmed_run(db, user.id, date(2024, 1, 10), 150.0)
        detection_service.sweep(db)

        assert detection_service.sweep(db) == 0

    def test_a_user_whose_settling_fails_is_logged_and_the_sweep_goes_on(self, committed_sessions, monkeypatch, caplog):
        bad, good = _committed_runners(committed_sessions)
        error = RuntimeError("boom")
        _failing_for(monkeypatch, bad, error)

        with committed_sessions() as db, caplog.at_level("INFO"):
            changed = detection_service.sweep(db)

        assert changed == 2
        with committed_sessions() as db:
            assert len(_detected(db, bad)) == 0
            assert len(_detected(db, good)) == 2
        [record] = [r for r in caplog.records if getattr(r, "user_id", None) == bad]
        assert record.levelname == "WARNING" and record.exc_info[1] is error

    def test_a_database_out_of_reach_stops_the_sweep(self, committed_sessions, monkeypatch):
        bad, good = _committed_runners(committed_sessions)
        outage = OperationalError("SELECT 1", {}, Exception("connection lost"), connection_invalidated=True)
        _failing_for(monkeypatch, bad, outage)

        with committed_sessions() as db, pytest.raises(OperationalError):
            detection_service.sweep(db)

        with committed_sessions() as db:
            assert len(_detected(db, good)) == 0


def _committed_runners(committed_sessions) -> tuple[uuid.UUID, uuid.UUID]:
    """Commit two users with a confirmed run each; return their ids, the first in the order the sweep visits them."""
    with committed_sessions() as db:
        users = [make_user(db, timezone="UTC").id for _ in range(2)]
        for user_id in users:
            _confirmed_run(db, user_id, date(2024, 1, 10), 150.0)
        db.commit()
    first, second = sorted(users)
    return first, second


def _failing_for(monkeypatch, failing_user_id: uuid.UUID, error: Exception) -> None:
    """Make settling one user raise an error; every other user settles as usual."""
    settle = detection_service.settle_user

    def settle_or_fail(user_id, db):
        if user_id == failing_user_id:
            raise error
        return settle(user_id, db)

    monkeypatch.setattr(detection_service, "settle_user", settle_or_fail)
