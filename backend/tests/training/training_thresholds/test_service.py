"""The thresholds service: the effective value and its source, and the refusals of a write, on the real database."""

import uuid
from datetime import UTC, date, datetime, timedelta

import jasil.runtime as platform_runtime
import pytest

import core.exceptions as core_exceptions
import core.pagination as core_pagination
import modules.training.training_thresholds.constants as constants
import modules.training.training_thresholds.contracts as contracts
import modules.training.training_thresholds.crud as crud
import modules.training.training_thresholds.events as events
import modules.training.training_thresholds.schema as schema
import modules.training.training_thresholds.service as service
from tests._factories.activities import make_activity
from tests._factories.health import make_health_sleep
from tests._factories.training import make_detected_threshold, make_threshold
from tests._factories.users import make_user

_ON = date(2025, 3, 20)
_METRIC = constants.ThresholdMetric
_SPORT = constants.TrainingSport


def _tomorrow():
    """The day after today in UTC, the latest date the schema accepts and a UTC user's future."""
    return datetime.now(UTC).date() + timedelta(days=1)


def _nights(db, user_id, *rates, first=date(2025, 3, 10)):
    for offset, rate in enumerate(rates):
        make_health_sleep(db, user_id, date=first + timedelta(days=offset), resting_heart_rate=rate)


class TestEffectiveValue:
    def test_an_entered_value_wins_over_the_measured_one(self, db, user):
        make_threshold(db, user.id, metric="resting_hr", value=48, effective_from=date(2025, 1, 1))
        _nights(db, user.id, 50, 51, 70)

        resolved = service.effective_threshold(user.id, _METRIC.RESTING_HR, None, _ON, db)

        assert resolved is not None
        assert (resolved.value, resolved.source, resolved.as_of) == (48.0, "entered", date(2025, 1, 1))

    def test_the_resting_heart_rate_is_the_median_of_the_nights_in_the_window(self, db, user):
        _nights(db, user.id, 50, 51, 70)

        resolved = service.effective_threshold(user.id, _METRIC.RESTING_HR, None, _ON, db)

        assert resolved is not None
        assert (resolved.value, resolved.source, resolved.as_of) == (51.0, "measured", date(2025, 3, 12))

    def test_an_even_number_of_nights_gives_a_median_that_is_not_rounded(self, db, user):
        _nights(db, user.id, 50, 53, 60, 61)

        resolved = service.effective_threshold(user.id, _METRIC.RESTING_HR, None, _ON, db)

        assert resolved is not None and resolved.value == 56.5

    def test_fewer_than_three_nights_measure_nothing(self, db, user):
        _nights(db, user.id, 50, 51)

        assert service.effective_threshold(user.id, _METRIC.RESTING_HR, None, _ON, db) is None

    def test_the_window_takes_thirteen_days_back_and_not_fourteen_or_a_later_night(self, db, user):
        make_health_sleep(db, user.id, date=date(2025, 3, 7), resting_heart_rate=50)
        make_health_sleep(db, user.id, date=date(2025, 3, 6), resting_heart_rate=90)
        make_health_sleep(db, user.id, date=date(2025, 3, 21), resting_heart_rate=90)
        make_health_sleep(db, user.id, date=date(2025, 3, 8), resting_heart_rate=52)
        make_health_sleep(db, user.id, date=date(2025, 3, 9), resting_heart_rate=54)

        resolved = service.effective_threshold(user.id, _METRIC.RESTING_HR, None, _ON, db)

        assert resolved is not None and (resolved.value, resolved.as_of) == (52.0, date(2025, 3, 9))

    def test_a_night_without_a_resting_heart_rate_is_not_counted(self, db, user):
        _nights(db, user.id, 50, None, 52)

        assert service.effective_threshold(user.id, _METRIC.RESTING_HR, None, _ON, db) is None

    def test_the_max_heart_rate_is_estimated_from_the_age_on_the_date(self, db):
        user = make_user(db, timezone="UTC", birthdate=date(1990, 6, 15))

        before = service.effective_threshold(user.id, _METRIC.MAX_HR, None, date(2024, 6, 14), db)
        on = service.effective_threshold(user.id, _METRIC.MAX_HR, None, date(2024, 6, 15), db)

        assert before is not None and on is not None
        assert (before.value, before.source, before.as_of) == (187.0, "estimated", date(2024, 6, 14))
        assert (on.value, on.as_of) == (186.0, date(2024, 6, 15))

    def test_without_a_birthdate_the_max_heart_rate_is_unknown(self, db, user):
        assert service.effective_threshold(user.id, _METRIC.MAX_HR, None, _ON, db) is None

    def test_a_threshold_without_a_fallback_is_unknown_whatever_else_is_known(self, db):
        user = make_user(db, timezone="UTC", birthdate=date(1990, 6, 15))
        _nights(db, user.id, 50, 51, 52)

        assert service.effective_threshold(user.id, _METRIC.FTP, _SPORT.BIKE, _ON, db) is None

    def test_every_metric_is_reported_with_null_where_none_is_known(self, db):
        user = make_user(db, timezone="UTC", birthdate=date(1990, 6, 15))
        make_threshold(db, user.id, metric="ftp", sport="bike", value=250)

        read = service.effective_thresholds(user.id, "bike", date(2025, 3, 20), db)

        assert read.date == date(2025, 3, 20) and read.sport == "bike"
        assert read.ftp is not None and read.ftp.source == "entered"
        assert read.max_hr is not None and read.max_hr.source == "estimated"
        assert (read.resting_hr, read.threshold_hr, read.threshold_pace, read.css) == (None, None, None, None)

    def test_the_effective_values_default_to_the_users_today(self, db, user):
        read = service.effective_thresholds(user.id, None, None, db)

        assert abs(read.date - datetime.now(UTC).date()) <= timedelta(days=1)

    def test_the_effective_values_of_a_future_date_are_refused(self, db, user):
        with pytest.raises(core_exceptions.InvalidInputError):
            service.effective_thresholds(user.id, None, _tomorrow(), db)


class TestWrites:
    def _owner(self, committed_sessions):
        with committed_sessions() as db:
            created = make_user(db, timezone="UTC")
            db.commit()
        return created

    def test_a_value_dated_tomorrow_is_refused(self, db, user):
        data = schema.TrainingThresholdCreate(
            metric=constants.ThresholdMetric.MAX_HR, value=190, effective_from=_tomorrow()
        )

        with pytest.raises(core_exceptions.InvalidInputError):
            service.create_threshold(user.id, data, db)

    def test_an_update_outside_the_stored_metrics_bounds_is_refused_and_within_them_saved(self, committed_sessions):
        owner = self._owner(committed_sessions)
        with committed_sessions() as db:
            created = service.create_threshold(
                owner.id,
                schema.TrainingThresholdCreate(metric="resting_hr", value=50, effective_from=date(2024, 1, 1)),
                db,
            )

        with committed_sessions() as db, pytest.raises(core_exceptions.InvalidInputError):
            service.update_threshold(
                owner.id, created.id, schema.TrainingThresholdUpdate(value=200), db, if_match='"1"'
            )
        with committed_sessions() as db:
            saved = service.update_threshold(
                owner.id, created.id, schema.TrainingThresholdUpdate(value=60), db, if_match='"1"'
            )

        assert (saved.value, saved.version) == (60, 2)

    def test_an_update_dated_tomorrow_is_refused(self, committed_sessions):
        owner = self._owner(committed_sessions)
        with committed_sessions() as db:
            created = service.create_threshold(
                owner.id,
                schema.TrainingThresholdCreate(metric="max_hr", value=190, effective_from=date(2024, 1, 1)),
                db,
            )

        with committed_sessions() as db, pytest.raises(core_exceptions.InvalidInputError):
            service.update_threshold(
                owner.id,
                created.id,
                schema.TrainingThresholdUpdate(effective_from=_tomorrow()),
                db,
                if_match='"1"',
            )

    def test_a_created_value_survives_a_stale_delete_and_goes_with_a_good_one(self, committed_sessions):
        owner = self._owner(committed_sessions)
        with committed_sessions() as db:
            created = service.create_threshold(
                owner.id,
                schema.TrainingThresholdCreate(metric="max_hr", value=190, effective_from=date(2024, 1, 1)),
                db,
            )

        with committed_sessions() as db, pytest.raises(core_exceptions.PreconditionFailedError):
            service.delete_threshold(owner.id, created.id, db, if_match='"7"')
        with committed_sessions() as db:
            assert service.list_thresholds(owner.id, core_pagination.PageParams(1, 25), db).total == 1
            service.delete_threshold(owner.id, created.id, db, if_match='"1"')
        with committed_sessions() as db, pytest.raises(core_exceptions.NotFoundError):
            service.get_threshold(owner.id, created.id, db)


@pytest.fixture
def entered_changes():
    """The user ids each ``training_thresholds.entered_changed`` event published during the test names."""
    user_ids: list[str] = []
    platform_runtime.get_active_platform().events.subscribe(
        events.TRAINING_THRESHOLDS_ENTERED_CHANGED, lambda event: user_ids.append(event.payload["user_id"])
    )
    return user_ids


def _detected(db, user_id):
    return sorted(
        (row.metric, row.sport, row.effective_from)
        for row in crud.list_thresholds(user_id, db)
        if row.source == "detected"
    )


@pytest.fixture
def detected_changes():
    """The user ids each ``training_thresholds.detected_changed`` event published during the test names."""
    user_ids: list[str] = []
    platform_runtime.get_active_platform().events.subscribe(
        events.TRAINING_THRESHOLDS_DETECTED_CHANGED, lambda event: user_ids.append(event.payload["user_id"])
    )
    return user_ids


class TestReplaceDetected:
    def _detected(self, db, user_id, value):
        return [
            contracts.DetectedThreshold(
                metric=_METRIC.THRESHOLD_HR,
                sport=_SPORT.RUN,
                value=value,
                effective_from=date(2025, 3, 1),
                activity_id=make_activity(db, user_id).id,
            )
        ]

    def test_a_change_publishes_that_the_detected_values_changed(self, db, user, detected_changes):
        assert service.replace_detected_thresholds(user.id, self._detected(db, user.id, 170), db) == 1
        db.commit()

        assert detected_changes == [str(user.id)]

    def test_a_replacement_that_changes_nothing_publishes_nothing(self, db, user, detected_changes):
        detected = self._detected(db, user.id, 170)
        service.replace_detected_thresholds(user.id, detected, db)
        db.commit()
        detected_changes.clear()

        assert service.replace_detected_thresholds(user.id, detected, db) == 0
        db.commit()

        assert detected_changes == []


class TestDetectedValues:
    def test_a_detected_value_is_the_effective_one_and_says_so(self, db, user):
        make_detected_threshold(db, user.id, value=170, effective_from=date(2025, 3, 1))

        resolved = service.effective_threshold(user.id, _METRIC.THRESHOLD_HR, _SPORT.RUN, date(2025, 3, 1), db)

        assert resolved is not None
        assert (resolved.value, resolved.source, resolved.as_of) == (170.0, "detected", date(2025, 3, 1))

    def test_the_effective_read_reports_a_detected_source(self, db, user):
        make_detected_threshold(db, user.id, value=170, effective_from=date(2025, 3, 1))

        read = service.effective_thresholds(user.id, _SPORT.RUN, _ON, db)

        assert read.threshold_hr is not None and read.threshold_hr.source == "detected"

    def test_an_entered_value_for_all_sports_replaces_an_older_detected_one_for_the_sport(self, db, user):
        make_detected_threshold(db, user.id, value=170, effective_from=date(2025, 3, 1))
        make_threshold(db, user.id, metric="threshold_hr", sport=None, value=165, effective_from=date(2025, 6, 1))

        resolved = service.effective_threshold(user.id, _METRIC.THRESHOLD_HR, _SPORT.RUN, date(2025, 7, 1), db)

        assert resolved is not None and (resolved.value, resolved.source) == (165.0, "entered")

    def test_an_update_of_a_detected_value_is_refused(self, db, user):
        detected = make_detected_threshold(db, user.id)

        with pytest.raises(core_exceptions.ConflictError, match="detected threshold cannot be changed"):
            service.update_threshold(
                user.id, detected.id, schema.TrainingThresholdUpdate(value=175), db, if_match='"1"'
            )

    def test_a_delete_of_a_detected_value_is_refused(self, db, user):
        detected = make_detected_threshold(db, user.id)

        with pytest.raises(core_exceptions.ConflictError, match="detected threshold cannot be changed"):
            service.delete_threshold(user.id, detected.id, db, if_match='"1"')

        assert crud.threshold_exists(user.id, detected.id, db)

    def test_a_stale_version_is_refused_before_a_detected_value_is(self, db, user):
        detected = make_detected_threshold(db, user.id)

        with pytest.raises(core_exceptions.PreconditionFailedError):
            service.delete_threshold(user.id, detected.id, db, if_match='"9"')
        with pytest.raises(core_exceptions.PreconditionFailedError):
            service.update_threshold(
                user.id, detected.id, schema.TrainingThresholdUpdate(value=175), db, if_match='"9"'
            )

    def test_a_missing_value_is_not_found_on_delete(self, db, user):
        with pytest.raises(core_exceptions.NotFoundError):
            service.delete_threshold(user.id, uuid.uuid4(), db, if_match='"1"')


class TestEnteredValuesOverrideDetected:
    def _create(self, db, user, **overrides):
        values = {"metric": "threshold_hr", "sport": "run", "value": 165, "effective_from": date(2025, 3, 1)}
        values.update(overrides)
        return service.create_threshold(user.id, schema.TrainingThresholdCreate.model_validate(values), db)

    def test_a_created_value_deletes_the_detected_values_of_its_sport_on_or_after_its_date(self, db, user):
        make_detected_threshold(db, user.id, effective_from=date(2025, 1, 1), value=160)
        make_detected_threshold(db, user.id, effective_from=date(2025, 3, 1), value=165)
        make_detected_threshold(db, user.id, effective_from=date(2025, 5, 1), value=170)
        make_detected_threshold(db, user.id, sport="bike", effective_from=date(2025, 5, 1), value=150)

        self._create(db, user, value=172)

        assert _detected(db, user.id) == [
            ("threshold_hr", "bike", date(2025, 5, 1)),
            ("threshold_hr", "run", date(2025, 1, 1)),
        ]

    def test_a_created_value_for_all_sports_deletes_the_detected_values_of_every_sport(self, db, user):
        make_detected_threshold(db, user.id, sport="run", effective_from=date(2025, 5, 1))
        make_detected_threshold(db, user.id, sport="bike", effective_from=date(2025, 5, 1), value=150)

        self._create(db, user, sport=None)

        assert _detected(db, user.id) == []

    def test_a_created_value_publishes_that_the_entered_values_changed(self, db, user, entered_changes):
        self._create(db, user)

        assert entered_changes == [str(user.id)]

    def test_a_refused_create_publishes_nothing_and_keeps_the_detected_values(self, db, user, entered_changes):
        make_detected_threshold(db, user.id, effective_from=date(2025, 5, 1))

        with pytest.raises(core_exceptions.InvalidInputError):
            self._create(db, user, effective_from=_tomorrow())

        assert entered_changes == []
        assert len(_detected(db, user.id)) == 1

    def test_an_update_that_moves_the_date_deletes_the_detected_values_from_the_new_date(
        self, db, user, entered_changes
    ):
        entered = make_threshold(
            db, user.id, metric="threshold_hr", sport="run", value=165, effective_from=date(2025, 6, 1)
        )
        make_detected_threshold(db, user.id, effective_from=date(2025, 1, 1), value=160)
        make_detected_threshold(db, user.id, effective_from=date(2025, 3, 1), value=162)
        make_detected_threshold(db, user.id, sport="bike", effective_from=date(2025, 3, 1), value=150)

        moved = service.update_threshold(
            user.id, entered.id, schema.TrainingThresholdUpdate(effective_from=date(2025, 3, 1)), db, if_match='"1"'
        )

        assert moved.effective_from == date(2025, 3, 1)
        assert _detected(db, user.id) == [
            ("threshold_hr", "bike", date(2025, 3, 1)),
            ("threshold_hr", "run", date(2025, 1, 1)),
        ]
        assert entered_changes == [str(user.id)]

    def test_an_update_of_the_value_alone_leaves_the_detected_values_and_publishes_the_change(
        self, db, user, entered_changes
    ):
        # The detection measures the activities after an entered value against it, so a new value alone can change
        # what it gives.
        entered = make_threshold(
            db, user.id, metric="threshold_hr", sport="run", value=165, effective_from=date(2025, 1, 1)
        )
        make_detected_threshold(db, user.id, effective_from=date(2024, 1, 1), value=160)

        service.update_threshold(
            user.id,
            entered.id,
            schema.TrainingThresholdUpdate(value=166, effective_from=date(2025, 1, 1)),
            db,
            if_match='"1"',
        )

        assert len(_detected(db, user.id)) == 1
        assert entered_changes == [str(user.id)]

    def test_a_delete_publishes_that_the_entered_values_changed(self, db, user, entered_changes):
        entered = make_threshold(db, user.id)

        service.delete_threshold(user.id, entered.id, db, if_match='"1"')

        assert entered_changes == [str(user.id)]
