"""Trimming a stored activity to a stretch of its recording: what it recomputes, what it refuses, what it leaves.

The oracle is a synthetic file with one record every 30 seconds, 40 m of distance per record and a heart rate rising by
one a record, so the values of a stretch of it are arithmetic rather than a table copied from a real run.
"""

import uuid
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

import modules.activities.activity.models as activity_models
import modules.activities.activity_laps.models as lap_models
import modules.activities.activity_streams.models as stream_models
from tests._factories.health import make_health_weight
from tests._factories.ingestion import fit_file
from tests._factories.reprocess import import_fixture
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
