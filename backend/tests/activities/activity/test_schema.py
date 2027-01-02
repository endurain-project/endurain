"""Tests for activity schema validators."""

import uuid

import pytest
from pydantic import ValidationError

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema
from modules.activities.activity.constants import ActivityType

_ROW = {"distance": 0, "name": "Run", "activity_type": 1}


class TestTimezoneCanonicalization:
    """Legacy timezone aliases are stored under their canonical name."""

    def _activity(self, timezone):
        return activity_schema.ActivityBase(distance=0, name="Run", activity_type=1, timezone=timezone)

    def test_legacy_alias_is_canonicalized(self):
        assert self._activity("GB-Eire").timezone == "Europe/London"

    def test_canonical_name_is_kept(self):
        assert self._activity("Europe/Lisbon").timezone == "Europe/Lisbon"

    def test_none_is_kept(self):
        assert self._activity(None).timezone is None


class TestActivitySummaryRead:
    """The list item is the full read less the fields only the single read carries."""

    def test_has_every_field_of_the_full_read_except_those_only_the_single_read_carries(self):
        full = set(activity_schema.ActivityRead.model_fields)
        assert set(activity_schema.ActivitySummaryRead.model_fields) == full - {
            "private_notes",
            "excluded_from_thresholds",
            "is_race",
            "sources",
        }

    def test_the_request_shape_keeps_the_notes_and_never_takes_the_sources(self):
        assert "private_notes" in activity_schema.ActivityBase.model_fields
        assert "sources" not in activity_schema.ActivityBase.model_fields
        assert "sources" not in activity_schema.ActivityEdit.model_fields
        assert "import_info" not in activity_schema.ActivityRead.model_fields


class TestActivityEditNotNullColumns:
    """A field whose column is NOT NULL may be omitted from an edit but not cleared."""

    @pytest.mark.parametrize(
        "field",
        [
            "name",
            "activity_type",
            "visibility",
            "is_hidden",
            "hide_start_time",
            "hide_location",
            "hide_map",
            "hide_hr",
            "hide_power",
            "hide_cadence",
            "hide_elevation",
            "hide_speed",
            "hide_pace",
            "hide_laps",
            "hide_workout_sets_steps",
            "hide_gear",
            "gear_ids",
        ],
    )
    def test_an_explicit_null_is_rejected(self, field):
        with pytest.raises(ValidationError, match=f"{field} cannot be null"):
            activity_schema.ActivityEdit(**{field: None})

    def test_nullable_fields_can_still_be_cleared(self):
        edit = activity_schema.ActivityEdit(description=None, private_notes=None, gear_ids=[])

        assert edit.model_fields_set == {"description", "private_notes", "gear_ids"}
        assert edit.gear_ids == []

    def test_omitted_fields_are_not_set(self):
        assert activity_schema.ActivityEdit(visibility="followers").model_fields_set == {"visibility"}


class TestGearIds:
    """Gear ids are UUIDs, so an integer or a malformed text never reaches the database, and an activity holds no more
    gear than the most gear types any activity type takes."""

    def test_edit_rejects_a_non_uuid_gear_id(self):
        with pytest.raises(ValidationError, match="gear_ids"):
            activity_schema.ActivityEdit(gear_ids=["1"])

    def test_edit_accepts_uuid_gear_ids(self):
        gear_ids = [uuid.uuid4(), uuid.uuid4()]

        assert activity_schema.ActivityEdit(gear_ids=[str(gear_id) for gear_id in gear_ids]).gear_ids == gear_ids

    def test_base_rejects_a_malformed_gear_id(self):
        with pytest.raises(ValidationError, match="gear_ids"):
            activity_schema.ActivityBase(distance=0, name="Run", activity_type=1, gear_ids=["not-a-uuid"])

    def test_more_gear_than_any_activity_type_takes_is_rejected(self):
        with pytest.raises(ValidationError, match="gear_ids"):
            activity_schema.ActivityEdit(
                gear_ids=[uuid.uuid4() for _ in range(activity_constants.MAX_GEARS_PER_ACTIVITY + 1)]
            )

    def test_the_old_single_gear_field_is_refused(self):
        with pytest.raises(ValidationError, match="gear_id"):
            activity_schema.ActivityEdit(gear_id=str(uuid.uuid4()))


class TestActivityTypeVocabulary:
    """An activity type is one of the keys the application knows, never the stored integer."""

    def test_edit_rejects_an_unknown_type(self):
        with pytest.raises(ValidationError):
            activity_schema.ActivityEdit(activity_type="curling")

    @pytest.mark.parametrize("activity_type", [ActivityType.RUN, ActivityType.JUMP_ROPE])
    def test_edit_accepts_a_known_type(self, activity_type):
        assert activity_schema.ActivityEdit(activity_type=activity_type.value).activity_type is activity_type

    @pytest.mark.parametrize("stored", [1, "1"])
    def test_edit_rejects_the_stored_integer(self, stored):
        with pytest.raises(ValidationError):
            activity_schema.ActivityEdit(activity_type=stored)

    def test_a_stored_row_reads_as_the_key(self):
        assert activity_schema.ActivityBase.model_validate({**_ROW, "activity_type": 2}).activity_type == "trail_run"

    def test_every_type_has_a_unique_key_and_stored_id(self):
        assert len({t.value for t in ActivityType}) == len({t.stored for t in ActivityType}) == len(ActivityType)


class TestActivityEditName:
    """A client-sent activity name is not blank and carries no text direction control."""

    @pytest.mark.parametrize("name", ["   ", "\t", "Morning ‮nur gninrom", "a⁦b", "a‏b"])
    def test_a_blank_or_directional_name_is_refused(self, name):
        with pytest.raises(ValidationError):
            activity_schema.ActivityEdit(name=name)

    @pytest.mark.parametrize("name", ["Morning run", "می‌خواهم", "👨‍👩‍👧"])
    def test_an_ordinary_name_is_kept(self, name):
        assert activity_schema.ActivityEdit(name=name).name == name


class TestActivityEditLongText:
    """A client-sent description or note fits its column once sanitized, so storing it never cuts it."""

    @pytest.mark.parametrize("field", ["description", "private_notes"])
    def test_text_that_sanitizing_lengthens_past_the_limit_is_refused(self, field):
        with pytest.raises(ValidationError):
            activity_schema.ActivityEdit(**{field: '<a href="/x">a</a>' * 130})

    @pytest.mark.parametrize("field", ["description", "private_notes"])
    def test_special_characters_do_not_lengthen_the_text(self, field):
        assert getattr(activity_schema.ActivityEdit(**{field: "&" * 2500}), field) == "&" * 2500

    @pytest.mark.parametrize("field", ["description", "private_notes"])
    def test_text_that_fits_once_sanitized_is_kept(self, field):
        text = "Fish & chips " + "a" * 2400
        assert getattr(activity_schema.ActivityEdit(**{field: text}), field) == text
