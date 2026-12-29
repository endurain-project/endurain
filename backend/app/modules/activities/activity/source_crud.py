"""Persistence for the sources of an activity: the provider ids and file hashes that identify it, and how each arrived.

Two unique indexes make a source identity unique per user: one on a provider id (per kind and recording start) and one
on a file hash (per recording start). They are what settles two imports of the same activity racing each other. Every
activity has at least one source; one nothing identifies has a single ``unknown`` source, which has no identity.
"""

import dataclasses
import uuid
from collections.abc import Collection, Sequence
from datetime import datetime

from sqlalchemy import ColumnElement, case, exists, func, or_, select, text
from sqlalchemy import delete as sa_delete
from sqlalchemy import update as sa_update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, aliased

import core.database as core_database
import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.models as activity_models


def _channel(source: activity_contracts.NewSource) -> str | None:
    """Return the channel a source is stored with.

    Args:
        source: The source to store.

    Returns:
        The channel it records; a Garmin or Strava source that records none takes its provider's sync.
    """
    return source.channel or activity_constants.SYNC_CHANNEL_BY_KIND.get(source.kind)


def to_orm(
    user_id: uuid.UUID, source: activity_contracts.NewSource, *, is_primary: bool = False
) -> activity_models.ActivitySource:
    """Build the row a new source persists.

    Args:
        user_id: The owner of the activity.
        source: The source to store.
        is_primary: Whether the activity's data comes from it.

    Returns:
        The row, not yet attached to an activity.
    """
    return activity_models.ActivitySource(
        user_id=user_id,
        kind=source.kind,
        external_id=source.external_id,
        file_sha256=source.file_sha256,
        session_start=source.session_start,
        precedence=source.precedence,
        channel=_channel(source),
        is_primary=is_primary,
        **dataclasses.asdict(source.app),
    )


def clear_primary(activity_id: uuid.UUID, db: Session) -> None:
    """Stage that an activity's data comes from none of its sources, before another one supplies it.

    Args:
        activity_id: The activity.
        db: Database session; the caller commits.
    """
    db.execute(
        sa_update(activity_models.ActivitySource)
        .where(activity_models.ActivitySource.activity_id == activity_id, activity_models.ActivitySource.is_primary)
        .values(is_primary=False)
    )
    db.flush()


def set_provider_primary(activity_id: uuid.UUID, kind: str, external_id: str, db: Session) -> bool:
    """Stage that an activity's data comes from its source of a provider activity.

    An activity without that source keeps the primary it has.

    Args:
        activity_id: The activity.
        kind: ``garmin`` or ``strava``.
        external_id: The provider's activity id as text.
        db: Database session; the caller commits.

    Returns:
        ``True`` when the activity has that source.
    """
    columns = activity_models.ActivitySource
    source_id = db.scalar(
        select(columns.id)
        .where(columns.activity_id == activity_id, columns.kind == kind, columns.external_id == external_id)
        .order_by(columns.received_at, columns.id)
        .limit(1)
    )
    if source_id is None:
        return False
    clear_primary(activity_id, db)
    db.execute(sa_update(columns).where(columns.id == source_id).values(is_primary=True))
    db.flush()
    return True


def _mark_missing_primary(scope: ColumnElement[bool], db: Session) -> None:
    """Stage a primary source for each activity whose own is gone: the best of the others, and of equals the oldest.

    Of two that arrived together it is the file, as an import that stores a file with the Garmin activity it is of reads
    the data from the file.

    Strava counts as no better than a manual entry, because a Strava activity attached to one never replaces its data.

    Args:
        scope: The condition that selects the sources of the activities to look at.
        db: Database session; the caller commits.
    """
    columns = activity_models.ActivitySource
    other = aliased(activity_models.ActivitySource)
    trust = case(
        (columns.kind == activity_constants.SOURCE_KIND_STRAVA, activity_constants.SOURCE_PRECEDENCE_MANUAL),
        else_=columns.precedence,
    )
    best = (
        select(columns.id)
        .where(scope, ~exists().where(other.activity_id == columns.activity_id, other.is_primary))
        .ext(distinct_on(columns.activity_id))
        .order_by(
            columns.activity_id,
            trust.desc(),
            columns.received_at,
            columns.kind != activity_constants.SOURCE_KIND_FILE,
            columns.id,
        )
    )
    db.execute(sa_update(columns).where(columns.id.in_(best)).values(is_primary=True))
    db.flush()


def mark_missing_primary(activity_id: uuid.UUID, db: Session) -> None:
    """Stage a primary source for an activity that has none: the best of its sources, and of equals the oldest.

    Args:
        activity_id: The activity.
        db: Database session; the caller commits.
    """
    _mark_missing_primary(activity_models.ActivitySource.activity_id == activity_id, db)


def _identity(user_id: uuid.UUID, source: activity_contracts.NewSource) -> list[ColumnElement[bool]]:
    """Build the conditions that select the row holding a source's identity, as the unique indexes see it.

    Args:
        user_id: The owner.
        source: The identity to look up.

    Returns:
        The where-clause conditions.
    """
    columns = activity_models.ActivitySource
    conditions = [
        columns.user_id == user_id,
        columns.session_start.is_not_distinct_from(source.session_start),
    ]
    if source.external_id is not None:
        conditions += [columns.kind == source.kind, columns.external_id == source.external_id]
    else:
        conditions.append(columns.file_sha256 == source.file_sha256)
    return conditions


def get_activity_id_by_source(
    user_id: uuid.UUID, source: activity_contracts.NewSource, db: Session
) -> uuid.UUID | None:
    """Return the activity a user's source identity already belongs to.

    Args:
        user_id: The owner.
        source: The identity: a provider id or a file hash, with its recording start.
        db: Database session.

    Returns:
        The activity's id, or ``None`` when the user has no such source; an unknown or a manual source identifies
        no activity.
    """
    if source.kind in activity_constants.IDENTITYLESS_SOURCE_KINDS:
        return None
    return db.scalars(
        select(activity_models.ActivitySource.activity_id).where(*_identity(user_id, source)).limit(1)
    ).first()


def provider_source_exists(user_id: uuid.UUID, kind: str, external_id: str, db: Session) -> bool:
    """Return whether a user has a source of a provider activity, whichever recording of it.

    Args:
        user_id: The owner.
        kind: ``garmin`` or ``strava``.
        external_id: The provider's activity id as text.
        db: Database session.

    Returns:
        ``True`` when a source with that id exists.
    """
    return (
        db.scalars(
            select(activity_models.ActivitySource.id)
            .where(
                activity_models.ActivitySource.user_id == user_id,
                activity_models.ActivitySource.kind == kind,
                activity_models.ActivitySource.external_id == external_id,
            )
            .limit(1)
        ).first()
        is not None
    )


def list_provider_activity_types(
    user_id: uuid.UUID, kind: str, external_ids: Collection[str], db: Session
) -> list[activity_constants.ActivityType]:
    """Return the types of a user's activities that have a source of the given provider activities.

    Args:
        user_id: The owner.
        kind: ``garmin`` or ``strava``.
        external_ids: The provider's activity ids as text.
        db: Database session.

    Returns:
        One type per source found.
    """
    stmt = (
        select(activity_models.Activity.activity_type)
        .join(activity_models.ActivitySource, activity_models.ActivitySource.activity_id == activity_models.Activity.id)
        .where(
            activity_models.ActivitySource.user_id == user_id,
            activity_models.ActivitySource.kind == kind,
            activity_models.ActivitySource.external_id.in_(external_ids),
        )
    )
    return [activity_constants.ActivityType.from_stored(stored) for stored in db.scalars(stmt)]


def delete_unknown_source(activity_id: uuid.UUID, db: Session) -> None:
    """Stage the deletion of an activity's unknown source, once another source says where its recording came from.

    Args:
        activity_id: The activity.
        db: Database session; the caller commits.
    """
    db.execute(
        sa_delete(activity_models.ActivitySource).where(
            activity_models.ActivitySource.activity_id == activity_id,
            activity_models.ActivitySource.kind == activity_constants.SOURCE_KIND_UNKNOWN,
        )
    )
    db.flush()


def restore_unknown_source(
    activity_id: uuid.UUID,
    channel: str | None,
    app: activity_contracts.SourceApp,
    db: Session,
    *,
    is_primary: bool = False,
) -> None:
    """Stage what a restored archive records of an activity's unknown source.

    Args:
        activity_id: The activity.
        channel: How the source reached the activity, or ``None`` when it is not known.
        app: The app that sent it.
        db: Database session; the caller commits.
        is_primary: Whether the activity's data comes from it.
    """
    db.execute(
        sa_update(activity_models.ActivitySource)
        .where(
            activity_models.ActivitySource.activity_id == activity_id,
            activity_models.ActivitySource.kind == activity_constants.SOURCE_KIND_UNKNOWN,
        )
        .values(channel=channel, is_primary=is_primary, **dataclasses.asdict(app))
    )
    db.flush()


def add_source_if_absent(
    activity_id: uuid.UUID,
    user_id: uuid.UUID,
    source: activity_contracts.NewSource,
    db: Session,
    *,
    is_primary: bool = False,
) -> bool:
    """Stage a source unless the user already holds its identity.

    Args:
        activity_id: The activity the source belongs to.
        user_id: The owner.
        source: The source to store.
        db: Database session; the caller commits.
        is_primary: Whether the activity's data comes from it, which it may only when it comes from no other.

    Returns:
        ``True`` when the row was stored, ``False`` when the identity existed, or for an unknown or a manual source
        when the activity holds one already.
    """
    result = db.execute(
        pg_insert(activity_models.ActivitySource)
        .values(
            id=uuid.uuid7(),
            activity_id=activity_id,
            user_id=user_id,
            kind=source.kind,
            external_id=source.external_id,
            file_sha256=source.file_sha256,
            session_start=source.session_start,
            precedence=source.precedence,
            channel=_channel(source),
            is_primary=is_primary,
            **dataclasses.asdict(source.app),
        )
        .on_conflict_do_nothing()
        .returning(activity_models.ActivitySource.id)
    )
    return result.first() is not None


def mark_strava_sources_bulk_imported(
    activity_id: uuid.UUID, user_id: uuid.UUID, external_ids: Collection[str], db: Session
) -> list[uuid.UUID]:
    """Stage the bulk-import channel on the owner's Strava sources of an activity, or of one of its legs.

    A Strava export that carries the activity's file records the Strava activity as the owner's own, so unlinking
    Strava keeps the id. Only a source whose own activity holds a source of another kind changes: such an activity is
    not live Strava data, so the mark changes neither who may see it, nor what its recompute takes from Strava, nor what
    an unlink deletes (the activity stays either way): only that the Strava source survives the unlink.

    Args:
        activity_id: The activity, which may be a multisport activity whose leg holds a source.
        user_id: The owner.
        external_ids: The Strava activity ids, as text.
        db: Database session; the caller commits.

    Returns:
        The ids of the activities, the given one or its legs, whose source changed; empty when none did.
    """
    other = aliased(activity_models.ActivitySource)
    changed = db.scalars(
        sa_update(activity_models.ActivitySource)
        .where(
            activity_models.ActivitySource.user_id == user_id,
            activity_models.ActivitySource.kind == activity_constants.SOURCE_KIND_STRAVA,
            activity_models.ActivitySource.external_id.in_(external_ids),
            activity_models.ActivitySource.channel.is_distinct_from(activity_constants.SOURCE_CHANNEL_BULK_IMPORT),
            activity_models.ActivitySource.activity_id.in_(
                select(activity_models.Activity.id).where(
                    or_(
                        activity_models.Activity.id == activity_id,
                        activity_models.Activity.parent_activity_id == activity_id,
                    )
                )
            ),
            exists().where(
                other.activity_id == activity_models.ActivitySource.activity_id,
                other.kind != activity_constants.SOURCE_KIND_STRAVA,
            ),
        )
        .values(channel=activity_constants.SOURCE_CHANNEL_BULK_IMPORT)
        .returning(activity_models.ActivitySource.activity_id)
    )
    activity_ids = list(dict.fromkeys(changed))
    db.flush()
    return activity_ids


def delete_strava_sources_for_user(user_id: uuid.UUID, db: Session) -> int:
    """Stage the deletion of every Strava source a user has, except those a Strava export import recorded.

    A bulk-import source is the record of the user's own file, not of the link to Strava, so unlinking keeps it. An
    activity whose data came from a deleted source gets its best other source as the primary one.

    Args:
        user_id: The owner.
        db: Database session; the caller commits.

    Returns:
        The number of rows deleted.
    """
    unlinked = (
        activity_models.ActivitySource.user_id == user_id,
        activity_models.ActivitySource.kind == activity_constants.SOURCE_KIND_STRAVA,
        activity_models.ActivitySource.channel.is_distinct_from(activity_constants.SOURCE_CHANNEL_BULK_IMPORT),
    )
    # A client reads the sources and does not edit them, so ``updated_at`` moves and ``version`` does not.
    db.execute(
        sa_update(activity_models.Activity)
        .where(activity_models.Activity.id.in_(select(activity_models.ActivitySource.activity_id).where(*unlinked)))
        .values(updated_at=func.now())
    )
    deleted = core_database.rowcount(db, sa_delete(activity_models.ActivitySource).where(*unlinked))
    _mark_missing_primary(activity_models.ActivitySource.user_id == user_id, db)
    return deleted


def list_for_activities(activity_ids: Sequence[uuid.UUID], db: Session) -> list[activity_contracts.SourceRead]:
    """Read the sources of the given activities.

    Args:
        activity_ids: The activities.
        db: Database session.

    Returns:
        The sources, oldest first, for the profile export.
    """
    if not activity_ids:
        return []
    rows = db.scalars(
        select(activity_models.ActivitySource)
        .where(activity_models.ActivitySource.activity_id.in_(activity_ids))
        .order_by(activity_models.ActivitySource.received_at, activity_models.ActivitySource.id)
    ).all()
    return [
        activity_contracts.SourceRead(
            activity_id=row.activity_id,
            kind=row.kind,
            external_id=row.external_id,
            file_sha256=row.file_sha256,
            session_start=row.session_start,
            precedence=row.precedence,
            channel=row.channel,
            app=activity_contracts.SourceApp(row.app_id, row.app_name, row.origin_app, row.origin_name),
            received_at=row.received_at,
            is_primary=row.is_primary,
        )
        for row in rows
    ]


def floor_to_second(start: datetime) -> datetime:
    """Drop the sub-second part of a start, the precision a source's recording start is kept at.

    Args:
        start: An aware start time.

    Returns:
        The start in whole seconds.
    """
    return start.replace(microsecond=0)


def lock_user_matching(user_id: uuid.UUID, db: Session) -> None:
    """Take the user's matching lock until the transaction ends.

    Two imports of one user that are about to look for the same effort take turns: the second finds what the first
    stored. The lock is held in the database, so it holds across replicas, and ends with the transaction.

    Args:
        user_id: The owner whose imports take turns.
        db: Database session, in the transaction that matches and stores.
    """
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended('activity_match:' || :user_id, 0))"),
        {"user_id": str(user_id)},
    )


def set_file_source_precedence(activity_id: uuid.UUID, file_sha256: str, precedence: int, db: Session) -> None:
    """Stage the precedence of an activity's file source of the given content.

    Args:
        activity_id: The activity.
        file_sha256: Hex SHA-256 of the file the source identifies.
        precedence: The precedence the file's format earns.
        db: Database session; the caller commits.
    """
    db.execute(
        sa_update(activity_models.ActivitySource)
        .where(
            activity_models.ActivitySource.activity_id == activity_id,
            activity_models.ActivitySource.kind == activity_constants.SOURCE_KIND_FILE,
            activity_models.ActivitySource.file_sha256 == file_sha256,
        )
        .values(precedence=precedence)
    )
    db.flush()


def best_precedence(activity_id: uuid.UUID, db: Session) -> int:
    """Read the best precedence among an activity's sources.

    Args:
        activity_id: The activity.
        db: Database session.

    Returns:
        The best precedence.

    Raises:
        ProcessingError: When the activity has no source, which every activity has, so it is gone.
    """
    best = db.scalar(
        select(func.max(activity_models.ActivitySource.precedence)).where(
            activity_models.ActivitySource.activity_id == activity_id
        )
    )
    if best is None:
        raise core_exceptions.ProcessingError("The activity has no source")
    return best
