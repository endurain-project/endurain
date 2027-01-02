"""Previewing a trim: the answer must be the write's, and the preview must write nothing.

The oracle is not a table of expected figures but the trim itself: what a preview answers for a stretch is compared with
what the row holds after that stretch is trimmed, so the two cannot drift apart without a test failing. The synthetic
file of :mod:`tests.activities.activity_ingestion.test_trim` is reused for the same reason — a stretch of it is
arithmetic.
"""

import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

import core.config as core_config
import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
import modules.activities.activity_ingestion.schema as ingestion_schema
import modules.activities.activity_ingestion.trim_service as trim_service
from tests._factories.activities import make_activity
from tests._factories.health import make_health_weight
from tests._factories.reprocess import STRENGTH, TRIATHLON, import_fixture
from tests._factories.users import make_user
from tests.activities.activity_ingestion.test_trim import (
    _KEEP_FROM_MS,
    _KEEP_TO_MS,
    _WHOLE_METRES,
    _cells,
    _import,
    _lap_rows,
    _legs,
    _offsets,
    _trim,
)

#: What the preview answers, which the trim stores under the same name bar the cadences; compared field by field.
_ANSWERED = (
    "distance",
    "total_elapsed_time",
    "total_timer_time",
    "pace",
    "average_speed",
    "max_speed",
    "elevation_gain",
    "elevation_loss",
    "average_hr",
    "max_hr",
    "average_power",
    "max_power",
    "normalized_power",
    "average_cadence",
    "max_cadence",
    "total_cycles",
)

#: Where the row names a value otherwise than the preview does.
_ROW_COLUMN = {"average_cadence": "average_cad", "max_cadence": "max_cad"}


@pytest.fixture
def owner(db: Session):
    """A user with the body an estimate of calories needs, and a timezone a trim falls back to."""
    user = make_user(db, timezone="Europe/Lisbon", birthdate="1990-05-05", gender="male")
    make_health_weight(db, user.id)
    db.commit()
    return user


@pytest.fixture
def other(db: Session):
    """A second user, who may not read what an activity of another would say."""
    user = make_user(db, timezone="Europe/Lisbon")
    db.commit()
    return user


def _preview(db: Session, user_id: uuid.UUID, activity_id: uuid.UUID, window: tuple[int, int] | None) -> Any:
    """Preview a trim through the service, which is what the route's handler calls."""
    return trim_service.preview_trim(user_id, activity_id, window, db)


def _row(db: Session, activity_id: uuid.UUID) -> activity_models.Activity:
    db.expire_all()
    row = db.get(activity_models.Activity, activity_id)
    assert row is not None
    return row


def _answered(previewed: Any) -> dict[str, Any]:
    """The preview's values as plain numbers, without how it arrived at its calories."""
    return {name: _as_number(getattr(previewed, name)) for name in _ANSWERED}


def _stored(db: Session, activity_id: uuid.UUID) -> dict[str, Any]:
    """What the row holds for every value the preview answers."""
    row = _row(db, activity_id)
    return {name: _as_number(getattr(row, _ROW_COLUMN.get(name, name))) for name in _ANSWERED}


#: The scale every number the row holds of these is stored at (``DECIMAL(20, 10)``).
_SCALE = Decimal("0.0000000001")


def _as_number(value: Any) -> Any:
    """A value as the row holds it: an answer's float read at the row's ten-decimal scale.

    The two sides of the comparison arrive as different exact types — the answer as the float Python computes, the row
    as the exact decimal Postgres rounds to ten places — so they are read at the row's scale, which is finer than any
    figure a client renders.
    """
    if isinstance(value, Decimal):
        return value.quantize(_SCALE)
    if isinstance(value, float):
        return Decimal(repr(value)).quantize(_SCALE)
    if isinstance(value, int):
        return Decimal(value).quantize(_SCALE)
    return value


class TestWhatAPreviewAnswers:
    def test_the_stretch_s_values_are_the_ones_the_trim_stores(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)

        previewed = _preview(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))
        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))

        assert _answered(previewed) == _stored(db, activity_id)

    def test_the_whole_recording_is_answered_for_an_activity_that_is_whole(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)
        assert _row(db, activity_id).distance == _WHOLE_METRES

        previewed = _preview(db, owner.id, activity_id, None)
        _trim(db, owner.id, activity_id, None, if_match=f'"{_row(db, activity_id).version}"')

        assert _answered(previewed) == _stored(db, activity_id)

    def test_the_answer_after_a_trim_is_the_recording_a_clear_hands_back(self, db, owner, storage, tmp_path):
        """A user dragging the handles back out sees the recording that pressing the trim would give back.

        A trim recomputes from the row's laps as they then stand, and the preview reads the same row, which is what lets
        it answer a clear the way the clear will write it.
        """
        activity_id = _import(db, owner.id, storage, tmp_path)
        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))

        previewed = _preview(db, owner.id, activity_id, None)
        _trim(db, owner.id, activity_id, None, if_match=f'"{_row(db, activity_id).version}"')

        assert _answered(previewed) == _stored(db, activity_id)

    def test_the_calories_are_the_ones_the_trim_settles(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)

        previewed = _preview(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))
        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))

        assert previewed.calories == _row(db, activity_id).calories
        assert previewed.calories_method is activity_constants.CaloriesMethod.from_stored(
            _row(db, activity_id).calories_method
        )

    def test_the_calories_answer_the_stretch_and_not_the_recording(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)
        whole = _preview(db, owner.id, activity_id, None)

        kept = _preview(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))

        assert whole.calories is not None and kept.calories is not None
        assert kept.calories < whole.calories

    def test_an_activity_nobody_settled_calories_for_is_still_previewable(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)
        db.execute(
            update(activity_models.Activity)
            .where(activity_models.Activity.id == activity_id)
            .values(calories=None, calories_method=None)
        )
        db.commit()

        assert _preview(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS)).calories is not None


class TestAPreviewWritesNothing:
    def test_the_activity_row_is_left_as_it_was(self, db, owner, storage, tmp_path):
        """Including its version: a preview between two handle movements must not stale the ETag held for the trim."""
        activity_id = _import(db, owner.id, storage, tmp_path)
        row = _row(db, activity_id)
        before = (row.version, row.trim_start_ms, row.trim_end_ms, row.calories, row.calories_method)
        scalars = _stored(db, activity_id)

        previewed = _preview(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))

        after = _row(db, activity_id)
        assert (after.version, after.trim_start_ms, after.trim_end_ms, after.calories, after.calories_method) == before
        assert _stored(db, activity_id) == scalars
        # and the preview's own numbers were not just the row's copied back
        assert _answered(previewed) != scalars

    def test_the_series_and_the_laps_are_left_as_they_were(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)
        offsets = _offsets(db, activity_id)
        laps = _lap_rows(db, activity_id)

        _preview(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))

        assert _offsets(db, activity_id) == offsets
        assert _lap_rows(db, activity_id) == laps

    def test_the_heatmap_is_left_as_it_was(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)
        cells = _cells(db, activity_id)

        _preview(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))

        assert _cells(db, activity_id) == cells

    def test_asking_twice_answers_the_same(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)

        first = _preview(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))
        second = _preview(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))

        assert second == first


class TestWhoMayPreview:
    def test_an_activity_of_another_user_is_not_found(self, db, owner, other, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)

        with pytest.raises(core_exceptions.NotFoundError):
            _preview(db, other.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))


class TestWhenThereIsNothingToPreview:
    def test_a_multisport_activity_is_refused(self, db, owner, storage, tmp_path):
        [parent_id] = import_fixture(db, owner.id, TRIATHLON, tmp_path, storage)

        with pytest.raises(core_exceptions.ConflictError):
            _preview(db, owner.id, parent_id, (0, 60_000))

    def test_a_leg_of_one_is_refused(self, db, owner, storage, tmp_path):
        [parent_id] = import_fixture(db, owner.id, TRIATHLON, tmp_path, storage)
        with pytest.raises(core_exceptions.ConflictError):
            _preview(db, owner.id, _legs(db, parent_id)[0], (0, 60_000))

    def test_an_activity_with_workout_sets_is_refused(self, db, owner, storage, tmp_path):
        [activity_id] = import_fixture(db, owner.id, STRENGTH, tmp_path, storage)

        with pytest.raises(core_exceptions.ConflictError):
            _preview(db, owner.id, activity_id, (0, 60_000))

    def test_an_activity_with_no_samples_is_refused(self, db, owner):
        activity = make_activity(db, owner.id)
        db.commit()

        with pytest.raises(core_exceptions.ConflictError):
            _preview(db, owner.id, activity.id, (0, 60_000))

    def test_a_window_that_keeps_no_sample_is_refused(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)

        with pytest.raises(core_exceptions.InvalidInputError):
            _preview(db, owner.id, activity_id, (9_000_000, 9_100_000))


class TestTheAnsweredShape:
    def test_no_field_the_server_owns_is_answered(self):
        owned = {"id", "user_id", "version", "created_at", "updated_at", "source"}

        assert not owned & set(ingestion_schema.TrimPreview.model_fields)

    def test_every_answered_value_is_one_the_trim_stores(self):
        from modules.activities.activity.constants import DERIVED_FIELDS

        stored = set(DERIVED_FIELDS) | {"total_cycles"}
        assert set(_ANSWERED) - set(_ROW_COLUMN) <= stored


class TestThroughTheRoute:
    """The route as a client reaches it, since a query string is text while a body carries numbers.

    Everything above calls the service, which takes the bounds as Python numbers; only these tests send
    the query string the trim strip sends, which is what proves the bounds arrive as the numbers the
    service wants rather than refused as text.
    """

    def test_a_query_string_answers_the_stretch(self, make_signed_in, committed_sessions, storage, tmp_path):
        me = make_signed_in(timezone="Europe/Lisbon", birthdate="1990-05-05", gender="male")
        with committed_sessions() as db:
            activity_id = _import(db, me.user.id, storage, tmp_path)

        response = me.client.get(
            f"{core_config.ROOT_PATH}/activities/{activity_id}/trim-preview",
            params={"trim_start_ms": _KEEP_FROM_MS, "trim_end_ms": _KEEP_TO_MS},
        )

        assert response.status_code == 200
        with committed_sessions() as db:
            answered = _answered(_preview(db, me.user.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS)))
        for name, value in answered.items():
            assert _as_number(response.json()[name]) == pytest.approx(value), name

    def test_a_missing_bound_is_refused(self, make_signed_in, committed_sessions, storage, tmp_path):
        me = make_signed_in()
        with committed_sessions() as db:
            activity_id = _import(db, me.user.id, storage, tmp_path)

        response = me.client.get(
            f"{core_config.ROOT_PATH}/activities/{activity_id}/trim-preview", params={"trim_start_ms": _KEEP_FROM_MS}
        )

        assert response.status_code == 422

    def test_bounds_given_backwards_are_refused(self, make_signed_in, committed_sessions, storage, tmp_path):
        me = make_signed_in()
        with committed_sessions() as db:
            activity_id = _import(db, me.user.id, storage, tmp_path)

        response = me.client.get(
            f"{core_config.ROOT_PATH}/activities/{activity_id}/trim-preview",
            params={"trim_start_ms": _KEEP_TO_MS, "trim_end_ms": _KEEP_FROM_MS},
        )

        assert response.status_code == 422

    def test_another_user_is_not_answered(self, make_signed_in, committed_sessions, storage, tmp_path):
        owner = make_signed_in()
        other = make_signed_in()
        with committed_sessions() as db:
            activity_id = _import(db, owner.user.id, storage, tmp_path)

        response = other.client.get(
            f"{core_config.ROOT_PATH}/activities/{activity_id}/trim-preview",
            params={"trim_start_ms": _KEEP_FROM_MS, "trim_end_ms": _KEEP_TO_MS},
        )

        assert response.status_code == 404
