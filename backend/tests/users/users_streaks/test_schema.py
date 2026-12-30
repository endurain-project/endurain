"""The rules of the streak settings a user sends."""

import uuid

import pytest
from pydantic import ValidationError

import modules.activities.activity.constants as activity_constants
import modules.users.users_streaks.constants as constants
import modules.users.users_streaks.schema as schema

_RUN = activity_constants.ActivityType.RUN
_RIDE = activity_constants.ActivityType.RIDE
_DAYS = constants.StreakTargetUnit.DAYS
_ACTIVITIES = constants.StreakTargetUnit.ACTIVITIES


def _body(**fields):
    return {"enabled": True, "target_unit": "days", "min_per_week": 1, "activity_types": []} | fields


class TestUserStreakSettingsUpdate:
    @pytest.mark.parametrize(("unit", "target"), [(_DAYS, 1), (_DAYS, 7), (_ACTIVITIES, 1), (_ACTIVITIES, 21)])
    def test_a_target_of_up_to_seven_days_or_twenty_one_activities_is_accepted(self, unit, target):
        update = schema.UserStreakSettingsUpdate(enabled=True, target_unit=unit, min_per_week=target, activity_types=[])

        assert (update.target_unit, update.min_per_week) == (unit, target)

    @pytest.mark.parametrize(
        ("unit", "target"), [("days", 8), ("activities", 22), *(("days", target) for target in (0, "3", 2.5, None))]
    )
    def test_any_other_target_is_refused_on_its_field(self, unit, target):
        with pytest.raises(ValidationError) as refused:
            schema.UserStreakSettingsUpdate.model_validate(_body(target_unit=unit, min_per_week=target))

        assert [error["loc"] for error in refused.value.errors()] == [("min_per_week",)]

    @pytest.mark.parametrize("unit", ["weeks", 1, None])
    def test_an_unknown_unit_is_refused(self, unit):
        with pytest.raises(ValidationError) as refused:
            schema.UserStreakSettingsUpdate.model_validate(_body(target_unit=unit))

        assert [error["loc"] for error in refused.value.errors()] == [("target_unit",)]

    def test_repeated_types_are_folded_into_one_order(self):
        update = schema.UserStreakSettingsUpdate(
            enabled=True, target_unit=_DAYS, min_per_week=1, activity_types=[_RIDE, _RUN, _RIDE]
        )

        assert update.activity_types == sorted({_RIDE, _RUN}, key=lambda activity_type: activity_type.stored)

    @pytest.mark.parametrize("activity_type", ["unknown", 1])
    def test_an_unknown_type_is_refused(self, activity_type):
        with pytest.raises(ValidationError):
            schema.UserStreakSettingsUpdate.model_validate(_body(activity_types=[activity_type]))

    @pytest.mark.parametrize("field", ["enabled", "target_unit", "min_per_week", "activity_types"])
    def test_every_field_is_required(self, field):
        body = _body()
        del body[field]

        with pytest.raises(ValidationError):
            schema.UserStreakSettingsUpdate.model_validate(body)

    @pytest.mark.parametrize("field", ["id", "user_id", "version"])
    def test_a_field_the_server_owns_is_refused(self, field):
        with pytest.raises(ValidationError):
            schema.UserStreakSettingsUpdate.model_validate(_body(**{field: str(uuid.uuid4())}))
