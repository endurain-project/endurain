"""The default gear schemas: assignments by activity type, UUID gear ids and no identity fields in an edit."""

import uuid

import pytest
from pydantic import ValidationError

import modules.activities.activity.constants as activity_constants
import modules.users.users_default_gear.schema as schema
from tests._helpers.auth import OTHER_USER_ID

_GEAR_A = uuid.uuid4()
_GEAR_B = uuid.uuid4()


class TestDefaultGearAssignment:
    def test_an_activity_type_takes_its_gear_by_key(self):
        assignment = schema.DefaultGearAssignment(activity_type="treadmill_run", gear_ids=[str(_GEAR_A), _GEAR_B])

        assert assignment.activity_type is activity_constants.ActivityType.TREADMILL_RUN
        assert assignment.gear_ids == [_GEAR_A, _GEAR_B]

    @pytest.mark.parametrize("value", [1, "1", "not-a-uuid"])
    def test_a_non_uuid_gear_id_is_rejected(self, value):
        with pytest.raises(ValidationError, match="gear_ids"):
            schema.DefaultGearAssignment(activity_type="run", gear_ids=[value])

    def test_an_unknown_activity_type_is_rejected(self):
        with pytest.raises(ValidationError, match="activity_type"):
            schema.DefaultGearAssignment(activity_type="unicycle", gear_ids=[])

    def test_more_gear_than_any_activity_type_takes_is_rejected(self):
        with pytest.raises(ValidationError, match="gear_ids"):
            schema.DefaultGearAssignment(
                activity_type="run",
                gear_ids=[uuid.uuid4() for _ in range(activity_constants.MAX_GEARS_PER_ACTIVITY + 1)],
            )


class TestUserDefaultGearRead:
    def test_the_settings_carry_their_assignments_and_version(self):
        record_id = uuid.uuid4()

        settings = schema.UserDefaultGearRead(
            id=record_id,
            user_id=OTHER_USER_ID,
            assignments=[{"activity_type": "run", "gear_ids": [_GEAR_A]}],
            version=3,
        )

        assert (settings.id, settings.user_id, settings.version) == (record_id, OTHER_USER_ID, 3)
        assert settings.assignments == [schema.DefaultGearAssignment(activity_type="run", gear_ids=[_GEAR_A])]


class TestUserDefaultGearUpdate:
    def test_an_edit_carries_only_the_assignments(self):
        update = schema.UserDefaultGearUpdate(assignments=[{"activity_type": "ride", "gear_ids": [_GEAR_B]}])

        assert update.assignments == [schema.DefaultGearAssignment(activity_type="ride", gear_ids=[_GEAR_B])]

    @pytest.mark.parametrize("field", ["id", "user_id", "version", "run_gear_id"])
    def test_an_edit_refuses_any_other_field(self, field):
        with pytest.raises(ValidationError, match=field):
            schema.UserDefaultGearUpdate(assignments=[], **{field: str(uuid.uuid4())})

    def test_an_activity_type_listed_twice_is_rejected(self):
        with pytest.raises(ValidationError, match="at most once"):
            schema.UserDefaultGearUpdate(
                assignments=[
                    {"activity_type": "run", "gear_ids": [_GEAR_A]},
                    {"activity_type": "run", "gear_ids": [_GEAR_B]},
                ]
            )

    def test_an_edit_lists_its_assignments(self):
        with pytest.raises(ValidationError, match="assignments"):
            schema.UserDefaultGearUpdate()
