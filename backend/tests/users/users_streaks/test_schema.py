"""The rules of the streak settings a user sends."""

import uuid

import pytest
from pydantic import ValidationError

import modules.activities.activity.constants as activity_constants
import modules.users.users_streaks.schema as schema

_RUN = activity_constants.ActivityType.RUN
_RIDE = activity_constants.ActivityType.RIDE


class TestUserStreakSettingsUpdate:
    @pytest.mark.parametrize("days", [1, 7])
    def test_a_target_of_one_to_seven_days_is_accepted(self, days):
        update = schema.UserStreakSettingsUpdate(min_active_days_per_week=days, activity_types=[])

        assert update.min_active_days_per_week == days

    @pytest.mark.parametrize("days", [0, 8, "3", 2.5, None])
    def test_any_other_target_is_refused(self, days):
        with pytest.raises(ValidationError):
            schema.UserStreakSettingsUpdate.model_validate({"min_active_days_per_week": days, "activity_types": []})

    def test_repeated_types_are_folded_into_one_order(self):
        update = schema.UserStreakSettingsUpdate(min_active_days_per_week=1, activity_types=[_RIDE, _RUN, _RIDE])

        assert update.activity_types == sorted({_RIDE, _RUN}, key=lambda activity_type: activity_type.stored)

    @pytest.mark.parametrize("activity_type", ["unknown", 1])
    def test_an_unknown_type_is_refused(self, activity_type):
        with pytest.raises(ValidationError):
            schema.UserStreakSettingsUpdate.model_validate(
                {"min_active_days_per_week": 1, "activity_types": [activity_type]}
            )

    @pytest.mark.parametrize("field", ["min_active_days_per_week", "activity_types"])
    def test_every_field_is_required(self, field):
        body = {"min_active_days_per_week": 1, "activity_types": []}
        del body[field]

        with pytest.raises(ValidationError):
            schema.UserStreakSettingsUpdate.model_validate(body)

    @pytest.mark.parametrize("field", ["id", "user_id", "version"])
    def test_a_field_the_server_owns_is_refused(self, field):
        with pytest.raises(ValidationError):
            schema.UserStreakSettingsUpdate.model_validate(
                {"min_active_days_per_week": 1, "activity_types": [], field: str(uuid.uuid4())}
            )
