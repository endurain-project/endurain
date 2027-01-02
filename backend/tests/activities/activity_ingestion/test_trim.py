"""Trimming a stored activity to a stretch of its recording: what it recomputes, what it refuses, what it leaves.

The oracle is a synthetic file with one record every 30 seconds, 40 m of distance per record and a heart rate rising by
one a record, so the values of a stretch of it are arithmetic rather than a table copied from a real run.
"""

import uuid
from datetime import timedelta
from typing import Any

import jasil.runtime as platform_runtime
import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.events as activity_events
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
import modules.activities.activity_ingestion.schema as ingestion_schema
import modules.activities.activity_ingestion.trim_service as trim_service
import modules.activities.activity_laps.models as lap_models
import modules.activities.activity_streams.integration_service as stream_integration
import modules.activities.activity_streams.models as stream_models
import modules.activities.activity_streams.track_overview as stream_track_overview
from tests._factories.activities import make_activity
from tests._factories.garmin import DEFAULT_ACTIVITY_START
from tests._factories.health import make_health_weight
from tests._factories.ingestion import fit_file, retained_file
from tests._factories.reprocess import STRENGTH, TRIATHLON, import_fixture
from tests._factories.users import make_user

#: The record spacing and the distance and heart rate each record carries, as :func:`fit_file` writes them.
_STEP_SECONDS = 30
_STEP_METRES = 40
_FIRST_HEART_RATE = 120

#: The stretch kept throughout: records 5 to 15 of a 20-record recording, so 10 steps of distance.
_KEEP_FROM_MS = 150_000
_KEEP_TO_MS = 450_000
_KEPT_STEPS = 10

#: Distance of the whole recording: 20 records, so 19 steps of distance.
_WHOLE_METRES = 760

#: What a clear hands back to what a fresh import stored. A speed the route was measured at is left out: a re-analysis
#: reads the route as it is stored, whose coordinates carry less precision than the file's own.
_RESTORED = (
    "distance",
    "end_time",
    "timezone",
    "total_elapsed_time",
    "total_timer_time",
    "pace",
    "elevation_gain",
    "elevation_loss",
    "average_hr",
    "max_hr",
)


@pytest.fixture
def owner(db: Session):
    """A user with the body an estimate of calories needs, and a timezone a trim falls back to."""
    user = make_user(db, timezone="Europe/Lisbon", birthdate="1990-05-05", gender="male")
    make_health_weight(db, user.id)
    db.commit()
    return user


@pytest.fixture
def other(db: Session):
    """A second user, whose activities a trim has no business touching."""
    user = make_user(db, timezone="Europe/Lisbon")
    db.commit()
    return user


def _import(db: Session, user_id: uuid.UUID, storage, tmp_path) -> uuid.UUID:
    """Store a synthetic file through the real ingestion and return the one activity it made."""
    source = tmp_path / "run.fit"
    source.write_bytes(fit_file())
    [activity_id] = import_fixture(db, user_id, source, tmp_path, storage)
    return activity_id


def _trim(
    db: Session, user_id: uuid.UUID, activity_id: uuid.UUID, window: tuple[int, int] | None, *, if_match: str = '"1"'
) -> None:
    """Trim through the service, which owns the transaction a route's handler opens."""
    start, end = (None, None) if window is None else window
    trim_service.trim_activity(
        user_id, activity_id, ingestion_schema.TrimActivity(trim_start_ms=start, trim_end_ms=end), db, if_match=if_match
    )


def _row(db: Session, activity_id: uuid.UUID) -> activity_models.Activity:
    db.expire_all()
    row = db.get(activity_models.Activity, activity_id)
    assert row is not None
    return row


def _store_thumbnail_key(db: Session, activity_id: uuid.UUID) -> None:
    """Say an activity's map thumbnail is stored, the way a render would have recorded it."""
    db.execute(
        update(activity_models.Activity)
        .where(activity_models.Activity.id == activity_id)
        .values(map_thumbnail_path=f"{activity_id}.webp")
    )
    db.commit()


def _positions_only_within(db: Session, activity_id: uuid.UUID, window: tuple[int, int]) -> None:
    """Leave the activity a position only on the samples inside ``window``, as a recording with GPS switched off has."""
    db.expire_all()
    samples = db.get(stream_models.ActivitySamples, activity_id)
    assert samples is not None
    samples.latitude = [
        lat if window[0] <= offset <= window[1] else None
        for offset, lat in zip(samples.offsets_ms, samples.latitude, strict=True)
    ]
    samples.longitude = [
        lon if window[0] <= offset <= window[1] else None
        for offset, lon in zip(samples.offsets_ms, samples.longitude, strict=True)
    ]
    db.commit()


def _offsets(db: Session, activity_id: uuid.UUID) -> list[int]:
    """Every stored sample offset of an activity, which a trim never rewrites."""
    db.expire_all()
    samples = db.get(stream_models.ActivitySamples, activity_id)
    assert samples is not None
    return list(samples.offsets_ms)


def _overview(db: Session, activity_id: uuid.UUID) -> str | None:
    db.expire_all()
    samples = db.get(stream_models.ActivitySamples, activity_id)
    assert samples is not None
    return samples.track_overview


def _stored_at(db: Session, activity_id: uuid.UUID):
    db.expire_all()
    samples = db.get(stream_models.ActivitySamples, activity_id)
    assert samples is not None
    return samples.stored_at


def _peaks(db: Session, activity_id: uuid.UUID) -> stream_models.ActivityPeaks | None:
    db.expire_all()
    return db.get(stream_models.ActivityPeaks, activity_id)


def _laps(db: Session, activity_id: uuid.UUID) -> list[activity_models.ActivityLaps]:
    db.expire_all()
    return list(
        db.execute(
            select(lap_models.ActivityLaps)
            .where(lap_models.ActivityLaps.activity_id == activity_id)
            .order_by(lap_models.ActivityLaps.start_time)
        )
        .scalars()
        .all()
    )


def _cells(db: Session, activity_id: uuid.UUID) -> set[tuple[int, int, int]]:
    """Every heatmap cell an activity claims, as ``(zoom, x, y)``."""
    db.expire_all()
    rows = (
        db.execute(
            select(stream_models.ActivityHeatmapTrack).where(
                stream_models.ActivityHeatmapTrack.activity_id == activity_id
            )
        )
        .scalars()
        .all()
    )
    return {(row.zoom, x, y) for row in rows for x, y in zip(row.cell_x, row.cell_y, strict=True)}


def _scalars(db: Session, activity_id: uuid.UUID, columns: tuple[str, ...]) -> dict[str, Any]:
    """What the activity's row holds for the columns an analysis computes from samples."""
    row = _row(db, activity_id)
    return {column: getattr(row, column) for column in columns}


def _lap_rows(db: Session, activity_id: uuid.UUID) -> list[tuple[Any, float, float]]:
    """Each lap as its start, distance and elapsed seconds."""
    return [
        (lap.start_time, float(lap.total_distance or 0), float(lap.total_elapsed_time or 0))
        for lap in _laps(db, activity_id)
    ]


def _legs(db: Session, parent_id: uuid.UUID) -> list[uuid.UUID]:
    return [
        row.id
        for row in db.execute(
            select(activity_models.Activity)
            .where(activity_models.Activity.parent_activity_id == parent_id)
            .order_by(activity_models.Activity.start_time)
        )
        .scalars()
        .all()
    ]


class TestTrimmingAStretch:
    def test_the_reads_move_to_the_kept_stretch_while_the_stored_series_stays_whole(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)
        before = _offsets(db, activity_id)

        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))
        row = _row(db, activity_id)

        assert row.start_time == DEFAULT_ACTIVITY_START
        assert (row.trim_start_ms, row.trim_end_ms) == (_KEEP_FROM_MS, _KEEP_TO_MS)
        assert _offsets(db, activity_id) == before

    def test_non_aligned_bounds_are_normalized_to_the_kept_samples(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)

        trimmed = trim_service.trim_activity(
            owner.id,
            activity_id,
            ingestion_schema.TrimActivity(trim_start_ms=149_000, trim_end_ms=449_000),
            db,
            if_match='"1"',
        )
        row = _row(db, activity_id)

        assert (row.trim_start_ms, row.trim_end_ms) == (150_000, 420_000)
        assert (trimmed.start_time, trimmed.trim_start_ms, trimmed.trim_end_ms) == (
            DEFAULT_ACTIVITY_START + timedelta(milliseconds=150_000),
            150_000,
            420_000,
        )
        assert _offsets(db, activity_id) == list(range(0, 570_001, 30_000))

    def test_the_values_are_the_ones_the_kept_samples_add_up_to(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)
        rates = range(_FIRST_HEART_RATE + 5, _FIRST_HEART_RATE + 15 + 1)

        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))
        row = _row(db, activity_id)

        assert float(row.distance) == _KEPT_STEPS * _STEP_METRES
        assert row.total_elapsed_time == _KEPT_STEPS * _STEP_SECONDS
        assert row.end_time == DEFAULT_ACTIVITY_START + timedelta(milliseconds=_KEEP_TO_MS)
        assert (row.average_hr, row.max_hr) == (round(sum(rates) / len(rates)), max(rates))

    def test_the_laps_are_rewritten_over_the_stretch(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)

        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))

        assert _lap_rows(db, activity_id) == [
            (
                DEFAULT_ACTIVITY_START + timedelta(milliseconds=_KEEP_FROM_MS),
                _KEPT_STEPS * _STEP_METRES,
                _KEPT_STEPS * _STEP_SECONDS,
            )
        ]

    def test_calories_the_device_recorded_go_and_the_stretch_s_are_estimated(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)
        db.execute(
            update(activity_models.Activity)
            .where(activity_models.Activity.id == activity_id)
            .values(calories=999, calories_method=activity_constants.CaloriesMethod.RECORDED.stored)
        )
        db.commit()

        trimmed = trim_service.trim_activity(
            owner.id,
            activity_id,
            ingestion_schema.TrimActivity(trim_start_ms=_KEEP_FROM_MS, trim_end_ms=_KEEP_TO_MS),
            db,
            if_match='"1"',
        )
        row = _row(db, activity_id)

        assert row.calories is not None and row.calories != 999
        assert row.calories_method not in (None, activity_constants.CaloriesMethod.RECORDED.stored)
        assert (trimmed.calories, trimmed.calories_method) == (
            row.calories,
            activity_constants.CaloriesMethod.from_stored(row.calories_method),
        )

    def test_the_response_is_the_committed_activity(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)

        trimmed = trim_service.trim_activity(
            owner.id,
            activity_id,
            ingestion_schema.TrimActivity(trim_start_ms=_KEEP_FROM_MS, trim_end_ms=_KEEP_TO_MS),
            db,
            if_match='"1"',
        )

        assert trimmed == activity_integration.get_activity_with_social(activity_id, owner.id, db)

    def test_the_heatmap_keeps_only_the_cells_the_kept_route_passes_through(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)
        whole = _cells(db, activity_id)
        assert whole

        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))
        kept = _cells(db, activity_id)

        assert kept < whole

    def test_the_map_overview_is_the_kept_route(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)
        samples = stream_integration.get_all_samples(activity_id, db)
        assert samples is not None
        whole = _overview(db, activity_id)
        assert whole == stream_track_overview.overview_of(samples.latitude, samples.longitude)

        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))
        activity = activity_integration.get_activity_with_social(activity_id, owner.id, db)
        kept = stream_integration.get_samples(activity, db)
        assert kept is not None

        assert _overview(db, activity_id) == stream_track_overview.overview_of(kept.latitude, kept.longitude)
        assert _overview(db, activity_id) != whole

    def test_the_peaks_are_rebuilt_from_the_kept_samples_without_touching_the_raw_row(
        self, db, owner, storage, tmp_path
    ):
        activity_id = _import(db, owner.id, storage, tmp_path)
        samples = stream_integration.get_all_samples(activity_id, db)
        assert samples is not None
        stored_at = _stored_at(db, activity_id)
        offsets = _offsets(db, activity_id)

        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))

        activity = activity_integration.get_activity_with_social(activity_id, owner.id, db)
        kept = stream_integration.get_samples(activity, db)
        assert kept is not None
        stored_peaks = _peaks(db, activity_id)
        expected_peaks = stream_integration.get_peaks([activity_id], db)[activity_id]
        assert stored_peaks is not None
        assert (
            stored_peaks.heart_rate_5s,
            stored_peaks.heart_rate_20m,
            stored_peaks.heart_rate_60m,
            stored_peaks.power_20m,
            stored_peaks.normalized_power_60m,
            stored_peaks.speed_45m,
        ) == (
            expected_peaks.heart_rate_5s,
            expected_peaks.heart_rate_20m,
            expected_peaks.heart_rate_60m,
            expected_peaks.power_20m,
            expected_peaks.normalized_power_60m,
            expected_peaks.speed_45m,
        )
        assert _offsets(db, activity_id) == offsets
        assert _stored_at(db, activity_id) == stored_at

    def test_the_retained_file_is_left_alone(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)
        content = retained_file(activity_id, storage)

        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))

        assert retained_file(activity_id, storage) == content

    def test_a_stale_etag_writes_nothing(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)

        with pytest.raises(core_exceptions.PreconditionFailedError):
            _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS), if_match='"9"')

        assert _row(db, activity_id).trim_start_ms is None

    def test_an_activity_of_another_user_is_not_found_and_leaves_the_activity_alone(
        self, db, owner, other, storage, tmp_path
    ):
        activity_id = _import(db, owner.id, storage, tmp_path)

        with pytest.raises(core_exceptions.NotFoundError):
            _trim(db, other.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))

        assert _row(db, activity_id).trim_start_ms is None


class TestPuttingATrimRight:
    def test_everything_the_activity_says_about_itself_comes_back(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)
        whole = _scalars(db, activity_id, _RESTORED)
        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))
        assert _scalars(db, activity_id, _RESTORED) != whole

        _trim(db, owner.id, activity_id, None, if_match=f'"{_row(db, activity_id).version}"')

        assert _scalars(db, activity_id, _RESTORED) == whole

    def test_a_lap_the_cut_rewrote_keeps_what_the_cut_wrote_for_it(self, db, owner, storage, tmp_path):
        """The accepted loss: every sample and every total of the activity comes back, a moved lap does not.

        A lap's start is the one thing about it the samples cannot speak for. The cut rewrote the lap that starts the
        stretch, and after that a clear reads the row's lap as a device lap that is whole, so it keeps what the cut
        wrote. The activity's own values are read from the samples again and come back in full.
        """
        activity_id = _import(db, owner.id, storage, tmp_path)
        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))
        cut_lap = _lap_rows(db, activity_id)

        _trim(db, owner.id, activity_id, None, if_match=f'"{_row(db, activity_id).version}"')

        assert _lap_rows(db, activity_id) == cut_lap
        assert float(_row(db, activity_id).distance) == _WHOLE_METRES

    def test_the_heatmap_comes_back_whole(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)
        whole = _cells(db, activity_id)
        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))

        _trim(db, owner.id, activity_id, None, if_match=f'"{_row(db, activity_id).version}"')

        assert _cells(db, activity_id) == whole


class TestTheThumbnail:
    """The static map the home and list cards show, rendered from the route the activity was made of."""

    def test_a_render_of_the_recording_gives_way_to_one_of_the_stretch(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)
        _store_thumbnail_key(db, activity_id)

        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))

        assert _row(db, activity_id).map_thumbnail_path is None

    def test_a_render_of_the_stretch_gives_way_to_one_of_the_recording(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)
        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))
        _store_thumbnail_key(db, activity_id)

        _trim(db, owner.id, activity_id, None, if_match=f'"{_row(db, activity_id).version}"')

        assert _row(db, activity_id).map_thumbnail_path is None

    def test_the_render_stays_while_the_measured_route_is_the_same(self, db, owner, storage, tmp_path):
        """Only the samples a card's map is drawn from decide, so a cut of the stretches without one costs nothing."""
        activity_id = _import(db, owner.id, storage, tmp_path)
        _positions_only_within(db, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))
        _store_thumbnail_key(db, activity_id)

        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))

        assert _row(db, activity_id).map_thumbnail_path == f"{activity_id}.webp"

    def test_the_event_names_the_bounds_the_new_render_is_asked_for(self, db, owner, storage, tmp_path):
        """The seam between clearing and rendering: ``activity.updated``'s field list is all a subscriber reads.

        A trim clears the render of the route the activity no longer keeps; the subscriber of this event renders the
        route it does keep, and reads no row to decide it should. A trim that wrote its window under other names would
        clear the render and never ask for a new one, and only this test would notice.
        """
        delivered: list = []
        bus = platform_runtime.get_active_platform().events
        bus.subscribe(activity_events.ACTIVITY_UPDATED, delivered.append)
        activity_id = _import(db, owner.id, storage, tmp_path)

        _trim(db, owner.id, activity_id, (_KEEP_FROM_MS, _KEEP_TO_MS))

        assert delivered, "a trim publishes nothing for a subscriber to react to"
        assert set(activity_constants.ROUTE_BOUND_FIELDS) <= set(delivered[-1].payload["changed_fields"])


class TestWhenNothingCanBeTrimmed:
    def test_a_multisport_activity_is_refused(self, db, owner, storage, tmp_path):
        [parent_id] = import_fixture(db, owner.id, TRIATHLON, tmp_path, storage)

        with pytest.raises(core_exceptions.ConflictError):
            _trim(db, owner.id, parent_id, (0, 60_000))

    def test_a_leg_of_one_is_refused(self, db, owner, storage, tmp_path):
        [parent_id] = import_fixture(db, owner.id, TRIATHLON, tmp_path, storage)

        with pytest.raises(core_exceptions.ConflictError):
            _trim(db, owner.id, _legs(db, parent_id)[0], (0, 60_000))

    def test_an_activity_with_workout_sets_is_refused(self, db, owner, storage, tmp_path):
        [activity_id] = import_fixture(db, owner.id, STRENGTH, tmp_path, storage)

        with pytest.raises(core_exceptions.ConflictError):
            _trim(db, owner.id, activity_id, (0, 60_000))

    def test_an_activity_with_no_samples_is_refused(self, db, owner):
        activity = make_activity(db, owner.id)
        db.commit()

        with pytest.raises(core_exceptions.ConflictError):
            _trim(db, owner.id, activity.id, (0, 60_000))

    def test_a_window_that_keeps_no_sample_is_refused_and_leaves_the_activity_alone(self, db, owner, storage, tmp_path):
        activity_id = _import(db, owner.id, storage, tmp_path)

        with pytest.raises(core_exceptions.InvalidInputError):
            _trim(db, owner.id, activity_id, (9_000_000, 9_100_000))

        assert _row(db, activity_id).trim_start_ms is None

    def test_bounds_are_either_both_set_or_neither(self):
        import pydantic

        with pytest.raises(pydantic.ValidationError):
            ingestion_schema.TrimActivity(trim_start_ms=1000)
