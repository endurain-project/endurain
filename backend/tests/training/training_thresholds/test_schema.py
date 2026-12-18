"""Tests for the training thresholds schemas."""

import uuid
from datetime import date

import pytest
from pydantic import ValidationError

import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_thresholds.schema as training_thresholds_schema

_Metric = training_thresholds_constants.ThresholdMetric


def _create(**overrides: object) -> training_thresholds_schema.TrainingThresholdCreate:
    values: dict[str, object] = {"metric": "max_hr", "sport": None, "value": 190, "effective_from": date(2024, 1, 1)}
    values.update(overrides)
    return training_thresholds_schema.TrainingThresholdCreate.model_validate(values)


class TestSportRules:
    """The sport a metric may be recorded for."""

    @pytest.mark.parametrize("sport", [None, "bike", "run"])
    def test_max_hr_is_accepted_for_all_sports_and_for_one_sport(self, sport):
        assert _create(metric="max_hr", sport=sport).sport == sport

    def test_resting_hr_is_accepted_for_all_sports(self):
        assert _create(metric="resting_hr", sport=None, value=50).sport is None

    def test_resting_hr_is_refused_for_a_sport(self):
        with pytest.raises(ValidationError):
            _create(metric="resting_hr", sport="run", value=50)

    @pytest.mark.parametrize("sport", ["bike", "run"])
    def test_ftp_is_accepted_for_cycling_and_running(self, sport):
        assert _create(metric="ftp", sport=sport, value=250).sport == sport

    def test_ftp_is_refused_for_all_sports(self):
        with pytest.raises(ValidationError):
            _create(metric="ftp", sport=None, value=250)

    @pytest.mark.parametrize("sport", ["swim", "walk", "hike", "rowing", "snow_ski", "kayaking"])
    def test_ftp_is_refused_for_the_other_sports(self, sport):
        with pytest.raises(ValidationError):
            _create(metric="ftp", sport=sport, value=250)

    def test_threshold_pace_is_accepted_for_running(self):
        assert _create(metric="threshold_pace", sport="run", value=300).sport == "run"

    @pytest.mark.parametrize("sport", ["swim", "bike", "walk", "hike", "rowing", "kayaking"])
    def test_threshold_pace_is_refused_for_the_other_sports(self, sport):
        with pytest.raises(ValidationError):
            _create(metric="threshold_pace", sport=sport, value=300)

    def test_threshold_pace_is_refused_for_all_sports(self):
        with pytest.raises(ValidationError):
            _create(metric="threshold_pace", sport=None, value=300)

    def test_css_is_accepted_for_swimming(self):
        assert _create(metric="css", sport="swim", value=100).sport == "swim"

    def test_css_is_refused_for_running(self):
        with pytest.raises(ValidationError):
            _create(metric="css", sport="run", value=100)

    def test_an_unknown_sport_is_refused(self):
        with pytest.raises(ValidationError):
            _create(sport="curling")

    def test_an_unknown_metric_is_refused(self):
        with pytest.raises(ValidationError):
            _create(metric="vo2max")


def _sport_for(metric: _Metric) -> str | None:
    """A sport the metric accepts."""
    if metric is _Metric.CSS:
        return "swim"
    if metric in (_Metric.FTP, _Metric.THRESHOLD_PACE):
        return "run"
    return None


class TestValueBounds:
    """The value bounds of every metric, at their edges."""

    @pytest.mark.parametrize(("metric", "bounds"), list(training_thresholds_constants.VALUE_BOUNDS.items()))
    def test_the_lowest_and_the_highest_value_are_accepted(self, metric, bounds):
        lowest, highest = bounds
        assert _create(metric=metric, sport=_sport_for(metric), value=lowest).value == lowest
        assert _create(metric=metric, sport=_sport_for(metric), value=highest).value == highest

    @pytest.mark.parametrize(("metric", "bounds"), list(training_thresholds_constants.VALUE_BOUNDS.items()))
    def test_a_value_just_outside_the_bounds_is_refused(self, metric, bounds):
        lowest, highest = bounds
        for value in (lowest - 1, highest + 1):
            with pytest.raises(ValidationError):
                _create(metric=metric, sport=_sport_for(metric), value=value)

    def test_check_value_names_the_metric_and_its_bounds(self):
        with pytest.raises(ValueError, match="max_hr must be between 30 and 250"):
            training_thresholds_schema.check_value(_Metric.MAX_HR, 251)

    def test_a_fractional_value_is_refused(self):
        with pytest.raises(ValidationError):
            _create(value=190.5)


class TestServerOwnedFields:
    """A request never carries a field the server owns."""

    @pytest.mark.parametrize("field", ["id", "user_id", "version"])
    def test_create_refuses_the_field(self, field):
        with pytest.raises(ValidationError):
            _create(**{field: uuid.uuid4() if field != "version" else 1})

    @pytest.mark.parametrize("field", ["id", "user_id", "version"])
    def test_update_refuses_the_field(self, field):
        with pytest.raises(ValidationError):
            training_thresholds_schema.TrainingThresholdUpdate.model_validate(
                {field: uuid.uuid4() if field != "version" else 1}
            )

    @pytest.mark.parametrize("field", ["source", "activity_id"])
    def test_create_refuses_the_detection_fields(self, field):
        value = "detected" if field == "source" else uuid.uuid4()

        with pytest.raises(ValidationError):
            _create(**{field: value})

    @pytest.mark.parametrize("field", ["source", "activity_id"])
    def test_update_refuses_the_detection_fields(self, field):
        value = "detected" if field == "source" else uuid.uuid4()

        with pytest.raises(ValidationError):
            training_thresholds_schema.TrainingThresholdUpdate.model_validate({field: value})


class TestRead:
    """What a client reads of a stored value."""

    def _read(self, **overrides: object) -> training_thresholds_schema.TrainingThresholdRead:
        values: dict[str, object] = {
            "id": uuid.uuid4(),
            "user_id": uuid.uuid4(),
            "metric": "max_hr",
            "sport": None,
            "value": 190,
            "effective_from": date(2024, 1, 1),
            "source": "entered",
            "activity_id": None,
        }
        values.update(overrides)
        return training_thresholds_schema.TrainingThresholdRead.model_validate(values)

    def test_an_entered_value_names_no_activity(self):
        read = self._read()

        assert (read.source, read.activity_id) == ("entered", None)

    def test_a_detected_value_names_its_activity(self):
        activity_id = uuid.uuid4()

        read = self._read(source="detected", activity_id=activity_id)

        assert (read.source, read.activity_id) == ("detected", activity_id)


class TestUpdate:
    """The fields a PATCH changes."""

    @pytest.mark.parametrize("field", ["value", "effective_from"])
    def test_a_null_is_refused(self, field):
        with pytest.raises(ValidationError):
            training_thresholds_schema.TrainingThresholdUpdate.model_validate({field: None})

    def test_an_empty_body_is_accepted(self):
        assert training_thresholds_schema.TrainingThresholdUpdate.model_validate({}).model_fields_set == set()

    def test_the_metric_cannot_change(self):
        with pytest.raises(ValidationError):
            training_thresholds_schema.TrainingThresholdUpdate.model_validate({"metric": "ftp"})
