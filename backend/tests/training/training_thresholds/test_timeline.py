"""The in-memory threshold resolver: recorded rows, the measured resting heart rate and the estimated max."""

import uuid
from datetime import date, timedelta

import pytest

import modules.training.training_thresholds.constants as constants
import modules.training.training_thresholds.contracts as contracts
import modules.training.training_thresholds.integration_service as integration_service
import modules.training.training_thresholds.schema as schema
import modules.training.training_thresholds.service as service
from tests._factories.health import make_health_sleep
from tests._factories.training import make_threshold
from tests._factories.users import make_user

_METRIC = constants.ThresholdMetric
_USER = uuid.uuid4()
_ON = date(2025, 3, 20)


def _row(value, effective_from=date(2024, 1, 1), *, sport=None, metric="max_hr", source="entered"):
    return schema.TrainingThresholdRead(
        id=uuid.uuid4(),
        user_id=_USER,
        metric=metric,
        sport=sport,
        value=value,
        effective_from=effective_from,
        source=source,
        activity_id=uuid.uuid4() if source == "detected" else None,
    )


def _detected(value=170, effective_from=date(2025, 3, 1), *, sport="run", metric="threshold_hr"):
    return _row(value, effective_from, sport=sport, metric=metric, source="detected")


def _timeline(*rows, birthdate=None, nights=()):
    return contracts.ThresholdTimeline(recorded=tuple(rows), birthdate=birthdate, resting_nights=tuple(nights))


def _value_on(timeline, day, sport=None, metric="max_hr"):
    found = timeline.resolve(_METRIC(metric), sport, day)
    return found.value if found else None


class TestEntered:
    def test_no_rows_resolve_to_nothing(self):
        assert _timeline().resolve(_METRIC.MAX_HR, None, date(2024, 6, 1)) is None

    def test_one_global_row_is_the_value_after_its_date(self):
        row = _row(180)

        found = _timeline(row).resolve(_METRIC.MAX_HR, None, date(2024, 6, 1))

        assert found == contracts.ResolvedThreshold(
            value=180.0, source=constants.ThresholdSource.ENTERED, as_of=row.effective_from
        )

    def test_the_latest_row_on_or_before_the_date_is_in_force(self):
        timeline = _timeline(_row(180), _row(185, date(2025, 1, 1)))

        assert (
            _value_on(timeline, date(2024, 6, 1)),
            _value_on(timeline, date(2025, 6, 1)),
            _value_on(timeline, date(2025, 1, 1)),
        ) == (180, 185, 185)

    def test_a_date_before_every_row_takes_the_earliest_row(self):
        timeline = _timeline(_row(185, date(2025, 1, 1)), _row(180))

        assert _value_on(timeline, date(2023, 6, 1)) == 180

    def test_a_row_for_the_sport_wins_over_a_newer_row_for_all_sports(self):
        timeline = _timeline(_row(175, date(2023, 1, 1), sport="bike"), _row(190, date(2025, 1, 1)))

        assert _value_on(timeline, date(2025, 6, 1), "bike") == 175

    def test_a_later_row_for_the_sport_leaves_the_all_sports_value_in_force_before_it(self):
        timeline = _timeline(_row(190, date(2022, 1, 1)), _row(185, date(2026, 12, 1), sport="run"))

        assert _value_on(timeline, date(2025, 6, 1), "run") == 190
        assert _value_on(timeline, date(2026, 12, 10), "run") == 185

    def test_with_nothing_in_force_the_earliest_row_for_the_sport_wins_over_the_earliest_for_all_sports(self):
        timeline = _timeline(_row(190, date(2026, 6, 1)), _row(185, date(2026, 12, 1), sport="run"))

        assert _value_on(timeline, date(2025, 6, 1), "run") == 185

    def test_with_nothing_in_force_the_earliest_of_several_rows_for_the_sport_wins(self):
        timeline = _timeline(_row(186, date(2027, 1, 1), sport="run"), _row(185, date(2026, 12, 1), sport="run"))

        assert _value_on(timeline, date(2025, 6, 1), "run") == 185

    def test_a_row_for_the_sport_in_force_wins_over_a_newer_all_sports_row_in_force(self):
        timeline = _timeline(_row(190, date(2025, 1, 1)), _row(185, date(2023, 1, 1), sport="run"))

        assert _value_on(timeline, date(2025, 6, 1), "run") == 185

    def test_another_sport_falls_back_to_the_row_for_all_sports(self):
        timeline = _timeline(_row(175, sport="bike"), _row(190))

        assert _value_on(timeline, date(2024, 6, 1), "run") == 190

    def test_rows_for_a_sport_alone_do_not_answer_for_all_sports(self):
        assert _value_on(_timeline(_row(175, sport="bike")), date(2024, 6, 1)) is None

    def test_another_metrics_rows_are_never_returned(self):
        assert _value_on(_timeline(_row(50, metric="resting_hr")), date(2024, 6, 1)) is None


class TestDetected:
    def test_a_detected_row_resolves_like_an_entered_one_with_its_own_source(self):
        found = _timeline(_detected()).resolve(_METRIC.THRESHOLD_HR, "run", date(2025, 7, 1))

        assert found == contracts.ResolvedThreshold(
            value=pytest.approx(169.79, abs=0.01), source=constants.ThresholdSource.DETECTED, as_of=date(2025, 3, 1)
        )

    def test_an_entered_all_sports_row_in_force_wins_over_an_older_detected_row_for_the_sport(self):
        timeline = _timeline(_detected(170), _row(165, date(2025, 6, 1), metric="threshold_hr"))

        found = timeline.resolve(_METRIC.THRESHOLD_HR, "run", date(2025, 7, 1))

        assert found is not None and (found.value, found.source) == (165.0, constants.ThresholdSource.ENTERED)

    def test_the_detected_row_for_the_sport_still_applies_before_the_entered_all_sports_row(self):
        timeline = _timeline(_detected(170), _row(165, date(2025, 6, 1), metric="threshold_hr"))

        assert _value_on(timeline, date(2025, 4, 1), "run", "threshold_hr") == pytest.approx(169.95, abs=0.01)

    def test_an_entered_row_for_the_sport_still_wins_over_an_entered_all_sports_row_in_force(self):
        timeline = _timeline(
            _row(172, date(2025, 3, 1), sport="run", metric="threshold_hr"),
            _row(165, date(2025, 6, 1), metric="threshold_hr"),
        )

        assert _value_on(timeline, date(2025, 7, 1), "run", "threshold_hr") == 172

    def test_an_entered_all_sports_row_of_another_metric_does_not_hide_a_detected_row(self):
        timeline = _timeline(_detected(170), _row(190, date(2025, 6, 1)))

        assert _value_on(timeline, date(2025, 7, 1), "run", "threshold_hr") == pytest.approx(169.79, abs=0.01)

    def test_a_detected_all_sports_row_is_not_hidden_by_an_entered_all_sports_row_dated_before_it(self):
        timeline = _timeline(_row(185, date(2025, 1, 1)), _detected(190, sport=None, metric="max_hr"))

        found = timeline.resolve(_METRIC.MAX_HR, "run", date(2025, 7, 1))

        assert found is not None
        assert (found.value, found.source) == (pytest.approx(189.77, abs=0.01), constants.ThresholdSource.DETECTED)

    def test_a_detected_value_wins_over_the_estimate(self):
        timeline = _timeline(_detected(195, sport=None, metric="max_hr"), birthdate=date(1990, 6, 15))

        found = timeline.resolve(_METRIC.MAX_HR, None, _ON)

        assert found is not None and found.source == constants.ThresholdSource.DETECTED


def _nights(first, *rates):
    return [(first + timedelta(days=offset), float(rate)) for offset, rate in enumerate(rates)]


class TestADetectedHeartRateAges:
    _DAY = date(2015, 3, 1)

    @pytest.mark.parametrize(
        ("metric", "value", "on_date", "expected"),
        [
            pytest.param("max_hr", 190, date(2015, 3, 1), 190.0, id="max, the day it was measured"),
            pytest.param("max_hr", 190, date(2016, 2, 29), 189.3, id="max, a year later"),
            pytest.param("max_hr", 190, date(2025, 3, 1), 183.0, id="max, ten years later"),
            pytest.param("max_hr", 190, date(2014, 3, 1), 190.0, id="max, before every value"),
            pytest.param("threshold_hr", 170, date(2015, 3, 1), 170.0, id="threshold, the day it was measured"),
            pytest.param("threshold_hr", 170, date(2016, 2, 29), 169.37, id="threshold, a year later"),
            pytest.param("threshold_hr", 170, date(2025, 3, 1), 163.74, id="threshold, ten years later"),
            pytest.param("threshold_hr", 170, date(2014, 3, 1), 170.0, id="threshold, before every value"),
        ],
    )
    def test_it_is_worth_less_each_year_after_its_day(self, metric, value, on_date, expected):
        found = _timeline(_row(value, self._DAY, metric=metric, source="detected")).resolve(
            _METRIC(metric), None, on_date
        )

        assert found == contracts.ResolvedThreshold(
            value=pytest.approx(expected, abs=0.01), source=constants.ThresholdSource.DETECTED, as_of=self._DAY
        )

    @pytest.mark.parametrize("metric", ["max_hr", "threshold_hr"])
    def test_an_entered_one_does_not_age(self, metric):
        assert _value_on(_timeline(_row(180, self._DAY, metric=metric)), date(2025, 3, 1), metric=metric) == 180.0

    @pytest.mark.parametrize(
        ("metric", "sport"), [("ftp", "bike"), ("threshold_pace", "run"), ("css", "swim"), ("resting_hr", None)]
    )
    def test_another_detected_metric_does_not_age(self, metric, sport):
        timeline = _timeline(_row(140, self._DAY, metric=metric, sport=sport, source="detected"))

        assert _value_on(timeline, date(2025, 3, 1), sport, metric=metric) == 140.0

    def test_the_age_estimate_does_not_age_further(self):
        assert _value_on(_timeline(birthdate=date(1990, 1, 1)), date(2025, 3, 1)) == 185.0


class TestMeasuredRestingHeartRate:
    def test_the_median_of_the_nights_is_measured_as_of_the_latest(self):
        found = _timeline(nights=_nights(date(2025, 3, 10), 50, 51, 70)).resolve(_METRIC.RESTING_HR, None, _ON)

        assert found == contracts.ResolvedThreshold(
            value=51.0, source=constants.ThresholdSource.MEASURED, as_of=date(2025, 3, 12)
        )

    def test_an_even_number_of_nights_gives_a_median_that_is_not_rounded(self):
        timeline = _timeline(nights=_nights(date(2025, 3, 10), 50, 53, 60, 61))

        assert _value_on(timeline, _ON, metric="resting_hr") == 56.5

    def test_exactly_the_minimum_number_of_nights_measures(self):
        count = constants.MEASURED_RESTING_HR_MIN_NIGHTS
        timeline = _timeline(nights=_nights(date(2025, 3, 10), *[50] * count))

        assert _value_on(timeline, _ON, metric="resting_hr") == 50.0

    def test_one_night_fewer_than_the_minimum_measures_nothing(self):
        count = constants.MEASURED_RESTING_HR_MIN_NIGHTS - 1
        timeline = _timeline(nights=_nights(date(2025, 3, 10), *[50] * count))

        assert _value_on(timeline, _ON, metric="resting_hr") is None

    def test_the_window_takes_thirteen_days_back_and_not_fourteen_or_a_later_night(self):
        timeline = _timeline(
            nights=[
                (date(2025, 3, 6), 90.0),
                (date(2025, 3, 7), 50.0),
                (date(2025, 3, 8), 52.0),
                (date(2025, 3, 9), 54.0),
                (date(2025, 3, 21), 90.0),
            ]
        )

        found = timeline.resolve(_METRIC.RESTING_HR, None, _ON)

        assert found is not None and (found.value, found.as_of) == (52.0, date(2025, 3, 9))

    def test_nights_all_outside_the_window_measure_nothing(self):
        timeline = _timeline(nights=_nights(date(2025, 2, 1), 50, 51, 52))

        assert _value_on(timeline, _ON, metric="resting_hr") is None

    def test_an_entered_value_wins_over_the_measured_one(self):
        timeline = _timeline(
            _row(48, date(2025, 1, 1), metric="resting_hr"), nights=_nights(date(2025, 3, 10), 50, 51, 70)
        )

        found = timeline.resolve(_METRIC.RESTING_HR, None, _ON)

        assert found is not None and (found.value, found.source) == (48.0, constants.ThresholdSource.ENTERED)

    def test_other_metrics_are_not_measured(self):
        assert _value_on(_timeline(nights=_nights(date(2025, 3, 10), 50, 51, 52)), _ON, metric="threshold_hr") is None


class TestEstimatedMaxHeartRate:
    def test_the_age_is_taken_on_the_date(self):
        timeline = _timeline(birthdate=date(1990, 6, 15))

        before = timeline.resolve(_METRIC.MAX_HR, None, date(2024, 6, 14))
        on = timeline.resolve(_METRIC.MAX_HR, None, date(2024, 6, 15))

        assert before == contracts.ResolvedThreshold(
            value=187.0, source=constants.ThresholdSource.ESTIMATED, as_of=date(2024, 6, 14)
        )
        assert on is not None and (on.value, on.as_of) == (186.0, date(2024, 6, 15))

    def test_without_a_birthdate_the_max_heart_rate_is_unknown(self):
        assert _value_on(_timeline(), _ON) is None

    def test_an_entered_value_wins_over_the_estimate(self):
        timeline = _timeline(_row(181), birthdate=date(1990, 6, 15))

        found = timeline.resolve(_METRIC.MAX_HR, None, _ON)

        assert found is not None and found.source == constants.ThresholdSource.ENTERED


class TestLoading:
    def test_the_timeline_holds_the_rows_the_birthdate_and_the_nights_in_the_window(self, db):
        user = make_user(db, timezone="UTC", birthdate=date(1990, 6, 15))
        row = make_threshold(db, user.id, value=180)
        for day in (date(2025, 3, 6), date(2025, 3, 7), date(2025, 3, 20), date(2025, 3, 21)):
            make_health_sleep(db, user.id, date=day, resting_heart_rate=50)

        timeline = service.load_timeline(user.id, _ON, _ON, db)

        assert timeline.recorded == (row,)
        assert timeline.birthdate == date(1990, 6, 15)
        assert timeline.resting_nights == ((date(2025, 3, 7), 50.0), (date(2025, 3, 20), 50.0))

    def test_without_a_first_day_every_night_up_to_the_last_day_is_loaded(self, db, user):
        for day in (date(2020, 1, 1), date(2025, 3, 20), date(2025, 3, 21)):
            make_health_sleep(db, user.id, date=day, resting_heart_rate=50)

        timeline = service.load_timeline(user.id, None, _ON, db)

        assert [night for night, _ in timeline.resting_nights] == [date(2020, 1, 1), date(2025, 3, 20)]

    def test_a_range_measures_each_day_from_its_own_window(self, db, user):
        for offset, rate in enumerate((50, 51, 52, 80, 81, 82)):
            make_health_sleep(db, user.id, date=date(2025, 1, 1) + timedelta(days=offset), resting_heart_rate=rate)
        timeline = service.load_timeline(user.id, date(2025, 1, 3), date(2025, 1, 6), db)

        assert _value_on(timeline, date(2025, 1, 3), metric="resting_hr") == 51.0
        assert _value_on(timeline, date(2025, 1, 6), metric="resting_hr") == 66.0

    def test_a_user_without_a_record_has_no_values_or_nights(self, db):
        user = make_user(db, birthdate=date(1990, 6, 15))

        timeline = service.load_timeline(user.id, None, _ON, db)

        assert (timeline.recorded, timeline.birthdate, timeline.resting_nights) == ((), date(1990, 6, 15), ())

    def test_a_user_who_no_longer_exists_has_an_empty_timeline(self, db):
        timeline = service.load_timeline(uuid.uuid4(), None, _ON, db)

        assert (timeline.recorded, timeline.birthdate, timeline.resting_nights) == ((), None, ())


class TestAgreementWithEffectiveThreshold:
    @pytest.mark.parametrize("first_day", [None, date(2025, 2, 1)])
    def test_every_metric_resolves_the_same_on_every_date_and_sport(self, db, first_day):
        user = make_user(db, timezone="UTC", birthdate=date(1990, 3, 10))
        make_threshold(db, user.id, value=185, effective_from=date(2025, 2, 10))
        make_threshold(db, user.id, sport="run", value=181, effective_from=date(2025, 2, 20))
        make_threshold(db, user.id, metric="ftp", sport="bike", value=250, effective_from=date(2025, 2, 15))
        make_threshold(db, user.id, metric="threshold_hr", value=165, effective_from=date(2025, 3, 5))
        make_threshold(db, user.id, metric="resting_hr", value=48, effective_from=date(2025, 3, 12))
        make_threshold(db, user.id, metric="css", sport="swim", value=100, effective_from=date(2025, 2, 25))
        make_threshold(db, user.id, metric="threshold_pace", sport="run", value=270, effective_from=date(2025, 3, 1))
        for offset in range(0, 40, 2):
            make_health_sleep(
                db, user.id, date=date(2025, 2, 1) + timedelta(days=offset), resting_heart_rate=50 + offset % 7
            )
        last_day = date(2025, 3, 20)
        timeline = integration_service.threshold_timeline(user.id, first_day, last_day, db)
        sports = (None, *constants.TrainingSport)
        days = [date(2025, 2, 1) + timedelta(days=offset) for offset in range(0, 48)]

        for day in days:
            for metric in constants.ThresholdMetric:
                for sport in sports:
                    assert timeline.resolve(metric, sport, day) == service.effective_threshold(
                        user.id, metric, sport, day, db
                    ), (day, metric, sport)
