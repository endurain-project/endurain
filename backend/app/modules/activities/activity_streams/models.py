"""ORM models for activity stream data."""

import uuid
from datetime import datetime

from sqlalchemy import (
    REAL,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Integer,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import (
    Mapped,
    mapped_column,
)

import modules.activities.activity_streams.constants as activity_streams_constants
from core.database import Base


class ActivitySamples(Base):
    """ORM model for the columnar time series of an activity, one row per activity.

    Every channel is an array aligned with ``offsets_ms``: element ``i`` of each channel belongs to the sample at
    ``offsets_ms[i]``. A channel is NULL when the activity has no such channel; an element is NULL where a sample
    has no value. The array columns are stored with PostgreSQL ``lz4`` compression, set by the Alembic revision.

    Attributes:
        activity_id: Primary key and FK to the parent activity.
        offsets_ms: Each sample's time in milliseconds from the activity's start time.
        latitude: Latitude per sample, in degrees.
        longitude: Longitude per sample, in degrees.
        elevation: Elevation per sample, in meters.
        heart_rate: Heart rate per sample, in bpm.
        power: Power per sample, in watts.
        cadence: Cadence per sample, in rpm (spm on foot).
        speed: Speed per sample, in m/s.
        temperature: Temperature per sample, in degrees Celsius.
        distance: Distance from the activity start per sample, in meters.
        track_overview: The positions simplified for the global map; ``None`` until computed.
        stored_at: When the row was written; a replacement of the samples moves it forward.
    """

    __tablename__ = "activity_samples"
    __table_args__ = (
        *(
            CheckConstraint(
                f"{name} IS NULL OR cardinality({name}) = cardinality(offsets_ms)",
                name=f"ck_activity_samples_{name}_len",
            )
            for name in activity_streams_constants.SAMPLE_CHANNELS
        ),
        CheckConstraint("(latitude IS NULL) = (longitude IS NULL)", name="ck_activity_samples_lat_lon_together"),
    )

    activity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("activities.id", ondelete="CASCADE"),
        primary_key=True,
        comment="Activity the samples belong to",
    )
    offsets_ms: Mapped[list[int]] = mapped_column(
        ARRAY(Integer),
        nullable=False,
        comment="Each sample's time in milliseconds from the activity start time; may be negative",
    )
    latitude: Mapped[list[float | None] | None] = mapped_column(
        ARRAY(Double), nullable=True, comment="Latitude per sample, in degrees; NULL when the activity has no GPS"
    )
    longitude: Mapped[list[float | None] | None] = mapped_column(
        ARRAY(Double), nullable=True, comment="Longitude per sample, in degrees; NULL when the activity has no GPS"
    )
    elevation: Mapped[list[float | None] | None] = mapped_column(
        ARRAY(REAL), nullable=True, comment="Elevation per sample, in meters; NULL when the activity has none"
    )
    heart_rate: Mapped[list[float | None] | None] = mapped_column(
        ARRAY(REAL), nullable=True, comment="Heart rate per sample, in bpm; NULL when the activity has none"
    )
    power: Mapped[list[float | None] | None] = mapped_column(
        ARRAY(REAL), nullable=True, comment="Power per sample, in watts; NULL when the activity has none"
    )
    cadence: Mapped[list[float | None] | None] = mapped_column(
        ARRAY(REAL),
        nullable=True,
        comment="Cadence per sample, in rpm (spm on foot); NULL when the activity has none",
    )
    speed: Mapped[list[float | None] | None] = mapped_column(
        ARRAY(REAL), nullable=True, comment="Speed per sample, in m/s; NULL when the activity has none"
    )
    temperature: Mapped[list[float | None] | None] = mapped_column(
        ARRAY(REAL),
        nullable=True,
        comment="Temperature per sample, in degrees Celsius; NULL when the activity has none",
    )
    distance: Mapped[list[float | None] | None] = mapped_column(
        ARRAY(REAL),
        nullable=True,
        comment="Distance from the activity start per sample, in meters; NULL when the activity covers none",
    )
    track_overview: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="Simplified track as an encoded polyline, empty when there is no line to draw; NULL until computed",
    )
    stored_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        comment="When the samples were written; a replacement of them moves it forward",
    )


class ActivityHeatmapTrack(Base):
    """ORM model for the cells an activity adds to its owner's heatmap, one row per grid zoom.

    Derived from the samples' positions when the samples are stored, and deleted with them. An activity's rows, one for
    each zoom from 0 to ``HEATMAP_MAX_GRID_ZOOM``, list every cell its route passes through in the grid of that zoom
    once, so a heatmap counts activities by counting cells. Samples whose positions give fewer than two usable points
    have a single row, at ``HEATMAP_MAX_GRID_ZOOM``, with empty arrays and no bounding box: every samples row with
    positions that has been looked at has a row at that zoom. The array columns are stored with PostgreSQL ``lz4``
    compression, set by the Alembic revision.

    Attributes:
        id: Primary key.
        activity_id: FK to the samples row the track is derived from; unique with ``zoom``.
        zoom: The grid zoom of the row's cells.
        cell_x: Column of each cell.
        cell_y: Row of each cell.
        min_x: Smallest column; NULL without cells.
        max_x: Largest column; NULL without cells.
        min_y: Smallest row; NULL without cells.
        max_y: Largest row; NULL without cells.
    """

    __tablename__ = "activity_heatmap_tracks"
    __table_args__ = (
        UniqueConstraint("activity_id", "zoom", name="uq_activity_heatmap_tracks_activity_id_zoom"),
        CheckConstraint("cardinality(cell_x) = cardinality(cell_y)", name="ck_activity_heatmap_tracks_cells_len"),
        CheckConstraint(
            "(cardinality(cell_x) = 0) = (min_x IS NULL) AND (min_x IS NULL) = (max_x IS NULL) "
            "AND (min_x IS NULL) = (min_y IS NULL) AND (min_x IS NULL) = (max_y IS NULL)",
            name="ck_activity_heatmap_tracks_bbox_with_cells",
        ),
        CheckConstraint("min_x <= max_x AND min_y <= max_y", name="ck_activity_heatmap_tracks_bbox_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    activity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("activity_samples.activity_id", ondelete="CASCADE"),
        nullable=False,
        comment="Activity whose samples the track is derived from",
    )
    zoom: Mapped[int] = mapped_column(
        Integer, nullable=False, comment="Web Mercator zoom of the grid the cells belong to"
    )
    cell_x: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), nullable=False, comment="Column of each grid cell the route passes through"
    )
    cell_y: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), nullable=False, comment="Row of each grid cell the route passes through"
    )
    min_x: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="Smallest column; NULL for a track with no cells"
    )
    max_x: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="Largest column; NULL for a track with no cells"
    )
    min_y: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="Smallest row; NULL for a track with no cells"
    )
    max_y: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="Largest row; NULL for a track with no cells"
    )


class ActivityPeaks(Base):
    """ORM model for the best efforts of an activity's samples, one row per samples row.

    Derived from the samples when they are stored, and deleted with them. A window never spans a pause and a heart rate
    of 0 is a dropout that ends one; a column is NULL when the samples hold no such channel or no continuous stretch as
    long as its window. A row with every column NULL means the samples were looked at and hold no peak.

    Attributes:
        activity_id: Primary key and FK to the samples row the peaks are derived from.
        heart_rate_5s: Best mean heart rate over 5 seconds, in bpm.
        heart_rate_20m: Best mean heart rate over 20 minutes, in bpm.
        heart_rate_60m: Best mean heart rate over 60 minutes, in bpm.
        power_20m: Best mean power over 20 minutes, in watts.
        normalized_power_60m: Best normalized power over 60 minutes, in watts.
        speed_45m: Best mean speed over 45 minutes, in m/s.
    """

    __tablename__ = "activity_peaks"

    activity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("activity_samples.activity_id", ondelete="CASCADE"),
        primary_key=True,
        comment="Activity whose samples the peaks are derived from",
    )
    heart_rate_5s: Mapped[float | None] = mapped_column(
        REAL, nullable=True, comment="Best mean heart rate over 5 seconds, in bpm; NULL when there is none"
    )
    heart_rate_20m: Mapped[float | None] = mapped_column(
        REAL, nullable=True, comment="Best mean heart rate over 20 minutes, in bpm; NULL when there is none"
    )
    heart_rate_60m: Mapped[float | None] = mapped_column(
        REAL, nullable=True, comment="Best mean heart rate over 60 minutes, in bpm; NULL when there is none"
    )
    power_20m: Mapped[float | None] = mapped_column(
        REAL, nullable=True, comment="Best mean power over 20 minutes, in watts; NULL when there is none"
    )
    normalized_power_60m: Mapped[float | None] = mapped_column(
        REAL, nullable=True, comment="Best normalized power over 60 minutes, in watts; NULL when there is none"
    )
    speed_45m: Mapped[float | None] = mapped_column(
        REAL, nullable=True, comment="Best mean speed over 45 minutes, in m/s; NULL when there is none"
    )


class ActivityBestEffort(Base):
    """ORM model for the best efforts of an activity's samples, one row per distance or power window they hold.

    Derived from the samples when they are stored, and deleted with them. An effort is measured in elapsed time, so a
    pause inside it counts. A distance or window the samples are too short for has no row, so samples can have none.

    Attributes:
        id: Primary key.
        activity_id: FK to the samples row the effort is derived from; unique with ``kind``.
        kind: What is measured, the stored integer of an ``EffortKind``.
        value: The elapsed seconds of the distance, or the mean watts over the power window.
        start_offset_ms: Where the effort starts, in milliseconds from the activity start; may be negative.
        end_offset_ms: Where it ends, after ``start_offset_ms``.
    """

    __tablename__ = "activity_best_efforts"
    __table_args__ = (UniqueConstraint("activity_id", "kind", name="uq_activity_best_efforts_activity_id_kind"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    activity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("activity_samples.activity_id", ondelete="CASCADE"),
        nullable=False,
        comment="Activity whose samples the effort is derived from",
    )
    kind: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        comment="What is measured: 1 to 14 a fastest time over a distance, 101 to 105 a highest mean power",
    )
    value: Mapped[float] = mapped_column(
        Double, nullable=False, comment="Elapsed seconds of a distance, or mean watts of a power window"
    )
    start_offset_ms: Mapped[int] = mapped_column(
        Integer, nullable=False, comment="Where the effort starts, in milliseconds from the activity start"
    )
    end_offset_ms: Mapped[int] = mapped_column(
        Integer, nullable=False, comment="Where the effort ends, in milliseconds from the activity start"
    )
