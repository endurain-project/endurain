"""Activity database models."""

import uuid
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    DECIMAL,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database import Base
from core.sync import TombstoneMixin, UpdatedAtMixin
from modules.activities.activity import constants as activity_constants


class Activity(UpdatedAtMixin, Base):
    """Fitness activity record.

    Attributes:
        id: Primary key, a random UUID.
        user_id: Owner user ID.
        parent_activity_id: The multisport parent of a leg; null on every other activity.
        name: Activity name.
        description: Public description.
        private_notes: Private notes (owner only).
        distance: Distance in meters.
        activity_type: Numeric sport type code.
        start_time: Activity start (timezone-aware).
        end_time: Activity end (timezone-aware).
        timezone: IANA timezone string.
        total_elapsed_time: Total elapsed time (s).
        total_timer_time: Active timer time (s).
        city: City of the activity.
        town: Town of the activity.
        country: Country of the activity.
        created_at: Creation timestamp.
        elevation_gain: Elevation gain (m).
        elevation_loss: Elevation loss (m).
        pace: Pace in s/m.
        average_speed: Average speed (m/s).
        max_speed: Maximum speed (m/s).
        average_power: Average power (W).
        max_power: Maximum power (W).
        normalized_power: Normalized power (W).
        average_hr: Average heart rate (bpm).
        max_hr: Maximum heart rate (bpm).
        average_cad: Average cadence (rpm).
        max_cad: Maximum cadence (rpm).
        workout_feeling: Workout feeling (0-100).
        workout_rpe: Workout RPE (10-100).
        calories: Calories consumed (kcal).
        calories_method: Where calories came from, a stored ``CaloriesMethod``; NULL without calories.
        visibility: 0 - public, 1 - followers, 2 - private.
        gear_links: The activity's gear, at most one of each gear type.
        gear_ids: The ids of the activity's gear, in id order; setting it replaces the gear.
        strava_gear_id: Strava gear ID.
        garminconnect_gear_ids: The Garmin Connect gear IDs the activity was recorded with, in Garmin's order.
        is_hidden: Whether the activity is hidden.
        excluded_from_thresholds: Whether no training threshold is detected from the activity.
        hide_start_time: Hide start time from others.
        hide_location: Hide location from others.
        hide_map: Hide map from others.
        hide_hr: Hide heart rate from others.
        hide_calories: Hide calories from others.
        hide_power: Hide power from others.
        hide_cadence: Hide cadence from others.
        hide_elevation: Hide elevation from others.
        hide_speed: Hide speed from others.
        hide_pace: Hide pace from others.
        hide_laps: Hide laps from others.
        hide_workout_sets_steps: Hide workout sets and steps.
        hide_gear: Hide gear from others.
        hide_photos: Hide photos from others.
        tracker_manufacturer: Device manufacturer.
        tracker_model: Device model.
        heart_rate_source: The heart-rate sensors the file names, a stored ``HeartRateSource``; NULL when unknown.
        total_cycles: Cycles recorded (strides, strokes or revolutions).
        pool_length: Length of the pool of a lap swim, in metres.
        pool_length_unit: The unit the pool is measured in, a stored ``PoolLengthUnit``.
        length_count: Pool lengths swum, rests left out; NULL unless each has a time.
        swim_stroke: The stroke of a lap swim, a stored ``SwimStroke``.
        map_thumbnail_path: Path to the static map thumbnail.
        sources: The activity's sources, the best first.
        location_next_lookup_at: Earliest time the location backfill may look this activity up again.
        thumbnail_next_attempt_at: Earliest time the thumbnail backfill may try this activity again.
        analysis_version: The version of the file analysis that computed the derived values; 0 before versions.
        start_latitude: Latitude of the activity's start point, in degrees; null without a position.
        start_longitude: Longitude of the activity's start point, in degrees; null without a position.
        file_id: Opaque id of the retained source file row, null for a leg, a provider activity and an activity whose
            file was not retained.
        trim_start_ms: First sample offset to keep, in milliseconds from the activity's start; null together with
            ``trim_end_ms`` when the activity is not trimmed.
        trim_end_ms: Last sample offset to keep, in milliseconds from the activity's start; null together with
            ``trim_start_ms`` when the activity is not trimmed.
        updated_at: When the activity last changed, including a derived change such as its thumbnail or media.
    """

    __tablename__ = "activities"

    __table_args__ = (
        Index("ix_activities_user_id_updated_at_id", "user_id", "updated_at", "id"),
        # The look for the same effort reads a user's activities by the window their start falls in, and the global map
        # reads them newest first in keyset slices.
        Index("ix_activities_user_id_start_time", "user_id", "start_time"),
        # The legs of a multisport parent are read through it.
        Index("ix_activities_user_id_parent_activity_id", "user_id", "parent_activity_id"),
        # The cascade from a deleted parent and the read of its legs look them up by the parent alone.
        Index("ix_activities_parent_activity_id", "parent_activity_id"),
        # The reprocess migration walks the activities below the current analysis version in id order.
        Index("ix_activities_analysis_version_id", "analysis_version", "id"),
        CheckConstraint("parent_activity_id <> id", name="ck_activities_parent_not_self"),
        # A trim is a window, so it is either both bounds or neither, and the bounds cannot cross.
        CheckConstraint("(trim_start_ms IS NULL) = (trim_end_ms IS NULL)", name="ck_activities_trim_bounds_together"),
        CheckConstraint(
            "trim_end_ms IS NULL OR trim_end_ms >= trim_start_ms", name="ck_activities_trim_bounds_ordered"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="User ID that the activity belongs",
    )
    parent_activity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("activities.id", ondelete="CASCADE"),
        nullable=True,
        comment="Multisport parent activity ID, set on a leg and null on every other activity",
    )
    name: Mapped[str | None] = mapped_column(
        String(250),
        nullable=True,
        comment="Activity name (May include spaces)",
    )
    description: Mapped[str | None] = mapped_column(
        String(2500),
        nullable=True,
        comment="Activity description (May include spaces)",
    )
    private_notes: Mapped[str | None] = mapped_column(
        String(2500),
        nullable=True,
        comment="Activity private notes (May include spaces)",
    )
    distance: Mapped[int] = mapped_column(
        nullable=False,
        comment="Distance in meters",
    )
    activity_type: Mapped[int] = mapped_column(
        nullable=False,
        comment=("Gear type (1 - mountain bike, 2 - gravel bike, ...)"),
    )
    start_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="Activity start date (DATETIME)",
    )
    end_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="Activity end date (DATETIME)",
    )
    timezone: Mapped[str | None] = mapped_column(
        String(250),
        nullable=True,
        comment="Activity timezone (May include spaces)",
    )
    total_elapsed_time: Mapped[Decimal] = mapped_column(
        DECIMAL(precision=20, scale=10),
        nullable=False,
        comment="Activity total elapsed time (s)",
    )
    total_timer_time: Mapped[Decimal] = mapped_column(
        DECIMAL(precision=20, scale=10),
        nullable=False,
        comment="Activity total timer time (s)",
    )
    city: Mapped[str | None] = mapped_column(
        String(250),
        nullable=True,
        comment="Activity city (May include spaces)",
    )
    town: Mapped[str | None] = mapped_column(
        String(250),
        nullable=True,
        comment="Activity town (May include spaces)",
    )
    country: Mapped[str | None] = mapped_column(
        String(250),
        nullable=True,
        comment="Activity country (May include spaces)",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="Activity creation date (DATETIME)",
    )
    version: Mapped[int] = mapped_column(
        nullable=False,
        server_default="1",
        default=1,
        comment="Optimistic-concurrency counter, surfaced to clients as the ETag",
    )
    analysis_version: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        server_default="0",
        default=0,
        comment=(
            "The version of the file analysis that computed the activity's derived values; 0 for one computed "
            "before versions existed"
        ),
    )

    start_latitude: Mapped[float | None] = mapped_column(
        Double,
        nullable=True,
        comment="Latitude of the activity's start point, in degrees; NULL when the activity has no position",
    )
    start_longitude: Mapped[float | None] = mapped_column(
        Double,
        nullable=True,
        comment="Longitude of the activity's start point, in degrees; NULL when the activity has no position",
    )
    file_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("activity_files.id"),
        nullable=True,
        index=True,
        comment="Retained source file the activity was imported from; NULL for a leg or an activity with no file row",
    )
    trim_start_ms: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="First sample offset to keep, in ms from the start; NULL with trim_end_ms when untrimmed",
    )
    trim_end_ms: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Last sample offset to keep, in ms from the start; NULL with trim_start_ms when untrimmed",
    )

    # SQLAlchemy bumps ``version`` on each ORM flush and adds it to the UPDATE's
    # WHERE clause, raising StaleDataError when the row moved underneath. The
    # If-Match check runs on the row the edit loaded, so this guard covers the
    # rest of the window, between that load and the write.
    #
    # ``version`` changes only for user and provider edits. Derived values written
    # in the background (thumbnail key, resolved location, retry deferrals) use
    # Core UPDATEs that leave it alone, so they never fail a user's If-Match.
    __mapper_args__ = {"version_id_col": version}  # noqa: RUF012
    elevation_gain: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Elevation gain in meters",
    )
    elevation_loss: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Elevation loss in meters",
    )
    pace: Mapped[Decimal | None] = mapped_column(
        DECIMAL(precision=20, scale=10),
        nullable=True,
        comment="Pace seconds per meter (s/m)",
    )
    average_speed: Mapped[Decimal | None] = mapped_column(
        DECIMAL(precision=20, scale=10),
        nullable=True,
        comment="Average speed in meters per second (m/s)",
    )
    max_speed: Mapped[Decimal | None] = mapped_column(
        DECIMAL(precision=20, scale=10),
        nullable=True,
        comment="Max speed in meters per second (m/s)",
    )
    average_power: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Average power (watts)",
    )
    max_power: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Max power (watts)",
    )
    normalized_power: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Normalized power (watts)",
    )
    average_hr: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Average heart rate (bpm)",
    )
    max_hr: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Max heart rate (bpm)",
    )
    average_cad: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Average cadence (rpm; spm on foot)",
    )
    max_cad: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Max cadence (rpm; spm on foot)",
    )
    workout_feeling: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Workout feeling (0 to 100)",
    )
    workout_rpe: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Workout RPE (10 to 100)",
    )
    calories: Mapped[int | None] = mapped_column(
        nullable=True,
        comment=("The number of kilocalories consumed during this activity"),
    )
    calories_method: Mapped[int | None] = mapped_column(
        SmallInteger,
        nullable=True,
        comment="Where calories came from: 1 - recorded, 2 - power, 3 - heart rate, 4 - MET; NULL without calories",
    )
    visibility: Mapped[int] = mapped_column(
        nullable=False,
        default=0,
        comment="0 - public, 1 - followers, 2 - private",
    )
    strava_gear_id: Mapped[str | None] = mapped_column(
        String(45),
        nullable=True,
        comment="Strava gear ID",
    )
    garminconnect_gear_ids: Mapped[list[str]] = mapped_column(
        ARRAY(String(45)),
        nullable=False,
        default=list,
        server_default="{}",
        comment="Garmin Connect gear IDs the activity was recorded with, in Garmin's order",
    )
    is_hidden: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        comment="Whether the owner hides the activity from everyone else",
    )
    excluded_from_thresholds: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        server_default=false(),
        comment="Whether the owner leaves the activity out of the detected training thresholds",
    )
    hide_start_time: Mapped[bool] = mapped_column(
        nullable=False,
        comment="Hide activity start time",
    )
    hide_location: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        comment="Hide activity location",
    )
    hide_map: Mapped[bool] = mapped_column(
        nullable=False,
        comment="Hide activity map",
    )
    hide_hr: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        comment="Hide activity heart rate",
    )
    hide_calories: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        comment="Hide activity calories",
    )
    hide_power: Mapped[bool] = mapped_column(
        nullable=False,
        comment="Hide activity power",
    )
    hide_cadence: Mapped[bool] = mapped_column(
        nullable=False,
        comment="Hide activity cadence",
    )
    hide_elevation: Mapped[bool] = mapped_column(
        nullable=False,
        comment="Hide activity elevation",
    )
    hide_speed: Mapped[bool] = mapped_column(
        nullable=False,
        comment="Hide activity speed",
    )
    hide_pace: Mapped[bool] = mapped_column(
        nullable=False,
        comment="Hide activity pace",
    )
    hide_laps: Mapped[bool] = mapped_column(
        nullable=False,
        comment="Hide activity laps",
    )
    hide_workout_sets_steps: Mapped[bool] = mapped_column(
        nullable=False,
        comment="Hide activity workout sets and steps",
    )
    hide_gear: Mapped[bool] = mapped_column(
        nullable=False,
        comment="Hide activity gear",
    )
    hide_photos: Mapped[bool] = mapped_column(
        nullable=False,
        comment="Hide activity photos",
    )
    tracker_manufacturer: Mapped[str | None] = mapped_column(
        String(250),
        nullable=True,
        comment=("Tracker manufacturer (e.g., Garmin, Suunto, Polar)"),
    )
    tracker_model: Mapped[str | None] = mapped_column(
        String(250),
        nullable=True,
        comment=("Tracker model (e.g., Forerunner 245, Ambit3 Peak, Vantage V2)"),
    )
    heart_rate_source: Mapped[int | None] = mapped_column(
        SmallInteger,
        nullable=True,
        comment="Heart-rate sensors the file names: 1 - external, 2 - wrist, 3 - mixed; NULL when unknown",
    )
    map_thumbnail_path: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment=("Relative path to the pre-generated static map thumbnail image"),
    )
    total_cycles: Mapped[int | None] = mapped_column(
        nullable=True,
        comment=("Total number of cycles (e.g., pedal strokes) recorded"),
    )
    pool_length: Mapped[Decimal | None] = mapped_column(
        DECIMAL(precision=20, scale=10),
        nullable=True,
        comment="Length of the pool of a lap swim (m); NULL when not recorded",
    )
    pool_length_unit: Mapped[int | None] = mapped_column(
        SmallInteger,
        nullable=True,
        comment="Unit the pool is measured in: 1 - metres, 2 - yards; NULL when not recorded",
    )
    length_count: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="Pool lengths swum, rests left out; NULL unless the file times each of them",
    )
    swim_stroke: Mapped[int | None] = mapped_column(
        SmallInteger,
        nullable=True,
        comment="FIT swim_stroke code of a lap swim, 5 (mixed) for several strokes; NULL when not recorded",
    )
    sources: Mapped[list[ActivitySource]] = relationship(
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by=lambda: (ActivitySource.precedence.desc(), ActivitySource.received_at, ActivitySource.id),
    )

    gear_links: Mapped[list[ActivityGear]] = relationship(
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by=lambda: ActivityGear.gear_id,
    )

    @property
    def gear_ids(self) -> list[uuid.UUID]:
        """The ids of the activity's gear, in id order."""
        return [link.gear_id for link in self.gear_links]

    @gear_ids.setter
    def gear_ids(self, gear_ids: Iterable[uuid.UUID]) -> None:
        """Replace the activity's gear, keeping the links of the gear it still has.

        A change of the gear is a change of the activity, so it writes the row: its ``version`` and ``updated_at``
        move, which a change of the links alone would not do.
        """
        wanted = sorted(set(gear_ids))
        if wanted == self.gear_ids:
            return
        kept = {link.gear_id: link for link in self.gear_links if link.gear_id in wanted}
        self.gear_links = [kept.get(gear_id) or ActivityGear(gear_id=gear_id) for gear_id in wanted]
        self.updated_at = func.now()

    def _provider_id(self, kind: str) -> int | None:
        """Return the provider id of the best source of a kind, as the integer the API carries.

        Args:
            kind: The source kind.

        Returns:
            The id, or ``None`` when the activity has no source of that kind.
        """
        external_id = next((source.external_id for source in self.sources if source.kind == kind), None)
        return int(external_id) if external_id is not None else None

    @property
    def strava_activity_id(self) -> int | None:
        """The Strava activity id of the activity's best Strava source, or ``None``."""
        return self._provider_id(activity_constants.SOURCE_KIND_STRAVA)

    @property
    def garminconnect_activity_id(self) -> int | None:
        """The Garmin Connect activity id of the activity's best Garmin source, or ``None``."""
        return self._provider_id(activity_constants.SOURCE_KIND_GARMIN)

    location_next_lookup_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Earliest time the location backfill retries an activity with no resolved location",
    )
    thumbnail_next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Earliest time the thumbnail backfill retries an activity that has no thumbnail",
    )


class ActivityDeletion(TombstoneMixin, Base):
    """A deleted activity, kept so a syncing client learns of the deletion.

    Attributes:
        id: Primary key, a random UUID.
        user_id: Owner of the deleted activity.
        record_id: The id the activity had.
        deleted_at: When the activity was deleted.
        file_id: The retained source file row the activity referenced, null for a leg and an activity with no file
            row. Not a foreign key: the tombstone outlives the file row.
    """

    __tablename__ = "activity_deletions"

    __table_args__ = (
        Index("ix_activity_deletions_user_id_deleted_at_id", "user_id", "deleted_at", "id"),
        Index(
            "ix_activity_deletions_with_file_deleted_at_id",
            "deleted_at",
            "id",
            postgresql_where=text("file_id IS NOT NULL"),
        ),
    )

    record_id: Mapped[uuid.UUID] = mapped_column(nullable=False, comment="The id the deleted record had")
    file_id: Mapped[uuid.UUID | None] = mapped_column(
        nullable=True,
        comment="Retained source file row the deleted activity referenced; no foreign key",
    )


class ActivityGear(Base):
    """One gear an activity was done with.

    Attributes:
        activity_id: The activity; the row goes with it.
        gear_id: The gear; the row goes with it.
    """

    __tablename__ = "activity_gears"

    # The primary key serves the activity's gear; this index serves a gear's activities.
    __table_args__ = (Index("ix_activity_gears_gear_id_activity_id", "gear_id", "activity_id"),)

    activity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("activities.id", ondelete="CASCADE"),
        primary_key=True,
        comment="Activity the gear was used on",
    )
    gear_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("gear.id", ondelete="CASCADE"),
        primary_key=True,
        comment="Gear used on the activity",
    )


class ActivitySource(Base):
    """One source an activity was recorded or imported from: a provider activity id, a file's content, or none.

    An activity has one source per identity that reached it, and at least one: an activity nothing identifies holds
    one ``unknown`` source, and one the athlete entered by hand one ``manual`` source; neither has an identity.
    Re-importing a known identity is a no-op.

    Attributes:
        id: Primary key, a time-ordered UUID (version 7), so sources staged in one transaction, which share a
            ``received_at``, are read back in the order they were staged.
        activity_id: The activity the source belongs to; the row goes with it.
        user_id: Owner of the activity, so the unique indexes are per user.
        kind: ``file``, ``garmin``, ``strava``, ``unknown`` or ``manual``.
        external_id: The provider's activity id as text; set for ``garmin`` and ``strava``.
        file_sha256: Hex SHA-256 of the file; set for ``file``. Copied, not referenced, so the identity outlives the
            retained file.
        session_start: The start of the recording, whole seconds. A multi-activity file shares one hash and one Garmin
            id between its activities, so the start tells them apart. Null for a whole file (a multisport activity),
            for a Strava activity, an unknown source and a manual one.
        precedence: How much the source's data is trusted: 2 a device file or an unknown source, 1 a generic file, 0 the
            Strava API, -1 a manual entry.
        channel: How the source reached the activity: ``upload``, ``bulk_import``, ``strava_sync``, ``garmin_sync`` or
            ``manual``; ``None`` when it is not known.
        app_id: Reverse-domain name of the app that sent the activity, as the app claims it.
        app_name: The name the app gave itself; without an ``app_id``, the name of the API key.
        origin_app: Package name or bundle id of the app that recorded the activity, as the sender claims it.
        origin_name: Its readable name.
        received_at: When the source reached the activity.
        is_primary: Whether the activity's data comes from this source, as it does from one of its sources.
    """

    __tablename__ = "activity_sources"

    __table_args__ = (
        # A null ``session_start`` is a value of its own, so a whole file, or a Strava activity, is unique too.
        Index(
            "uq_activity_sources_external",
            "user_id",
            "kind",
            "external_id",
            "session_start",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("external_id IS NOT NULL"),
        ),
        Index(
            "uq_activity_sources_file",
            "user_id",
            "file_sha256",
            "session_start",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("file_sha256 IS NOT NULL"),
        ),
        # An unknown or a manual source has no identity, so the indexes above leave it out; these keep each one per
        # activity. They are separate indexes because a profile restore stores the unknown source before the archived
        # ones.
        Index(
            "uq_activity_sources_unknown",
            "activity_id",
            unique=True,
            postgresql_where=text("kind = 'unknown'"),
        ),
        Index(
            "uq_activity_sources_manual",
            "activity_id",
            unique=True,
            postgresql_where=text("kind = 'manual'"),
        ),
        Index("uq_activity_sources_primary", "activity_id", unique=True, postgresql_where=text("is_primary")),
        Index("ix_activity_sources_activity_id_kind", "activity_id", "kind"),
        CheckConstraint(f"kind IN {activity_constants.SOURCE_KINDS}", name="ck_activity_sources_kind"),
        CheckConstraint(
            "num_nonnulls(external_id, file_sha256) = CASE WHEN kind IN ('unknown', 'manual') THEN 0 ELSE 1 END",
            name="ck_activity_sources_one_identity",
        ),
        CheckConstraint(f"channel IN {activity_constants.SOURCE_CHANNELS}", name="ck_activity_sources_channel"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    activity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("activities.id", ondelete="CASCADE"),
        nullable=False,
        comment="Activity the source belongs to",
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        comment="User ID that owns the activity",
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False, comment="file, garmin, strava, unknown or manual")
    external_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="Provider activity ID as text, for a garmin or strava source"
    )
    file_sha256: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="Hex SHA-256 of the file, for a file source"
    )
    session_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment=(
            "Start of the recording in whole seconds; null for a whole file, a Strava activity, an unknown source and "
            "a manual one"
        ),
    )
    precedence: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        comment="2 device file or unknown, 1 generic file, 0 Strava API, -1 manual; the higher is the better record",
    )
    channel: Mapped[str | None] = mapped_column(
        String(16),
        nullable=True,
        comment=(
            "How the source reached the activity: upload, bulk_import, strava_sync, garmin_sync or manual; "
            "null when not known"
        ),
    )
    app_id: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Reverse-domain name of the app that sent the activity, as the app claims it",
    )
    app_name: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="Name the app gave itself; without an app_id, the name of the API key"
    )
    origin_app: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Package name or bundle id of the app that recorded the activity, as the sender claims it",
    )
    origin_name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="Readable name of the app that recorded the activity, as the sender claims it",
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        comment="When the source reached the activity",
    )
    is_primary: Mapped[bool] = mapped_column(
        nullable=False,
        server_default=false(),
        default=False,
        comment="Whether the activity's data comes from this source",
    )
