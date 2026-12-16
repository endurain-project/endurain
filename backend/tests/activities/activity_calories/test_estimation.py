"""How an activity's calories are estimated from what it recorded and its owner's body."""

from datetime import date

import pytest

import modules.activities.activity.constants as activity_constants
import modules.activities.activity_calories.estimation as estimation

_TYPE = activity_constants.ActivityType
_METHOD = activity_constants.CaloriesMethod

_MAN = estimation.Body(weight_kg=80.0, age=40, sex=estimation.Sex.MALE)
_WOMAN = estimation.Body(weight_kg=60.0, age=30, sex=estimation.Sex.FEMALE)
_UNSPECIFIED = estimation.Body(weight_kg=70.0, age=35, sex=None)
_NOBODY = estimation.Body(weight_kg=None, age=None, sex=None)


def _estimate(
    body: estimation.Body = _MAN,
    *,
    activity_type: activity_constants.ActivityType = _TYPE.RUN,
    active_seconds: float | None = 3600.0,
    average_power: int | None = None,
    average_hr: int | None = None,
) -> estimation.Estimate | None:
    return estimation.estimate(
        activity_type=activity_type,
        active_seconds=active_seconds,
        average_power=average_power,
        average_hr=average_hr,
        body=body,
    )


class TestFromPower:
    def test_a_ride_with_power_is_its_work_at_a_cyclists_efficiency(self):
        # 200 W for an hour is 720 kJ of work; at 24% efficiency the body spends 720 / 0.24 / 4.184 kcal.
        assert _estimate(activity_type=_TYPE.RIDE, average_power=200) == estimation.Estimate(717, _METHOD.POWER)

    def test_needs_nothing_of_the_owner(self):
        assert _estimate(_NOBODY, activity_type=_TYPE.VIRTUAL_RIDE, average_power=200) == estimation.Estimate(
            717, _METHOD.POWER
        )

    def test_is_taken_over_the_heart_rate(self):
        estimate = _estimate(activity_type=_TYPE.RIDE, average_power=200, average_hr=150)

        assert estimate is not None
        assert estimate.method is _METHOD.POWER

    def test_is_not_used_for_a_run_whose_power_is_not_a_bikes(self):
        estimate = _estimate(activity_type=_TYPE.RUN, average_power=250, average_hr=150)

        assert estimate is not None
        assert estimate.method is _METHOD.HEART_RATE


class TestFromHeartRate:
    def test_a_man_by_keytels_formula(self):
        # (-55.0969 + 0.6309 * 150 + 0.1988 * 80 + 0.2017 * 40) / 4.184 kcal a minute, for 60 minutes.
        assert _estimate(average_hr=150) == estimation.Estimate(911, _METHOD.HEART_RATE)

    def test_a_woman_by_keytels_formula(self):
        # (-20.4022 + 0.4472 * 150 - 0.1263 * 60 + 0.074 * 30) / 4.184 kcal a minute, for 60 minutes.
        assert _estimate(_WOMAN, average_hr=150) == estimation.Estimate(593, _METHOD.HEART_RATE)

    def test_an_owner_whose_sex_is_unspecified_gets_the_met_estimate(self):
        assert _estimate(_UNSPECIFIED, average_hr=150) == estimation.Estimate(686, _METHOD.MET)

    def test_an_owner_without_an_age_gets_the_met_estimate(self):
        body = estimation.Body(weight_kg=80.0, age=None, sex=estimation.Sex.MALE)

        assert _estimate(body, average_hr=150) == estimation.Estimate(784, _METHOD.MET)

    def test_a_heart_rate_too_low_for_the_formula_gets_the_met_estimate(self):
        estimate = _estimate(activity_type=_TYPE.YOGA, average_hr=40)

        assert estimate == estimation.Estimate(200, _METHOD.MET)


class TestFromTheMetabolicEquivalent:
    def test_is_the_types_met_times_the_weight_times_the_hours(self):
        # A run is 9.8 MET: 9.8 * 80 kg * 1 h.
        assert _estimate() == estimation.Estimate(784, _METHOD.MET)

    def test_counts_the_active_time(self):
        assert _estimate(activity_type=_TYPE.WALK, active_seconds=1800.0) == estimation.Estimate(140, _METHOD.MET)

    @pytest.mark.parametrize("activity_type", [t for t in _TYPE if t is not _TYPE.MULTISPORT], ids=str)
    def test_every_type_but_multisport_has_a_met(self, activity_type):
        estimate = _estimate(activity_type=activity_type)

        assert estimate is not None
        assert estimate.calories > 0


class TestNoEstimate:
    def test_without_a_weight_or_power(self):
        assert _estimate(_NOBODY, average_hr=150) is None

    @pytest.mark.parametrize("active_seconds", [None, 0.0])
    def test_without_active_time(self, active_seconds):
        assert _estimate(activity_type=_TYPE.RIDE, average_power=200, active_seconds=active_seconds) is None

    def test_for_a_multisport_activity_which_adds_up_its_legs(self):
        assert _estimate(activity_type=_TYPE.MULTISPORT) is None


class TestTheWeightOnADay:
    _WEIGHTS = ((date(2026, 1, 10), 82.0), (date(2026, 3, 1), 80.0), (date(2026, 6, 1), 78.0))

    @pytest.mark.parametrize(
        ("day", "weight"),
        [
            (date(2026, 3, 1), 80.0),
            (date(2026, 5, 31), 80.0),
            (date(2026, 12, 1), 78.0),
            (date(2025, 12, 1), 82.0),
        ],
        ids=["the day's", "the latest before it", "the last one", "the earliest after it, when none is before"],
    )
    def test_is(self, day, weight):
        assert estimation.weight_on(self._WEIGHTS, day) == weight

    def test_is_none_without_records(self):
        assert estimation.weight_on((), date(2026, 3, 1)) is None


class TestTheAgeOnADay:
    @pytest.mark.parametrize(
        ("day", "age"),
        [(date(2026, 5, 19), 39), (date(2026, 5, 20), 40), (date(1986, 5, 20), 0)],
        ids=["the day before the birthday", "the birthday", "the day of birth"],
    )
    def test_is_the_completed_years(self, day, age):
        assert estimation.age_on(date(1986, 5, 20), day) == age

    def test_is_none_without_a_birthdate(self):
        assert estimation.age_on(None, date(2026, 5, 20)) is None

    def test_is_none_before_the_birth(self):
        assert estimation.age_on(date(1986, 5, 20), date(1986, 5, 19)) is None
