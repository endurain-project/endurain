"""Persistence for activity kudos and comments. Stages writes, never commits."""

import uuid
from collections.abc import Collection
from datetime import datetime

from sqlalchemy import and_, delete, exists, func, or_, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import core.database as core_database
import core.exceptions as core_exceptions
import modules.activities.activity_social.contracts as activity_social_contracts
import modules.activities.activity_social.models as activity_social_models
import modules.activities.activity_social.schema as activity_social_schema
import modules.activities.activity_social.serializers as activity_social_serializers

_UNIQUE_KUDOS_CONSTRAINT = "uq_activity_kudos_activity_user"

_Kudos = activity_social_models.ActivityKudos
_Comment = activity_social_models.ActivityComment


def create_kudos(
    activity_id: uuid.UUID,
    activity_owner_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session,
) -> activity_social_schema.ActivityKudosRead:
    """Stage a kudos.

    The insert runs in a savepoint, so a duplicate leaves the session usable.

    Args:
        activity_id: The activity receiving the kudos.
        activity_owner_id: The activity's owner.
        user_id: The user giving the kudos.
        db: Database session.

    Returns:
        The staged kudos.

    Raises:
        ConflictError: If the user already gave kudos to the activity.
        IntegrityError: If another constraint fails (the owner kudoing their own activity, a missing row).
    """
    row = _Kudos(activity_id=activity_id, activity_owner_id=activity_owner_id, user_id=user_id)
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError as err:
        if core_database.violated_constraint(err) == _UNIQUE_KUDOS_CONSTRAINT:
            raise core_exceptions.ConflictError("Kudos already given") from err
        raise
    db.refresh(row)
    return activity_social_serializers.kudos_to_read_schema(row)


def get_kudos(
    activity_id: uuid.UUID,
    kudos_id: uuid.UUID,
    db: Session,
) -> activity_social_schema.ActivityKudosRead | None:
    """Get a kudos of an activity.

    Args:
        activity_id: The activity the kudos must be on.
        kudos_id: The kudos ID.
        db: Database session.

    Returns:
        The kudos, or None when the activity has no such kudos.
    """
    row = db.execute(
        select(_Kudos).where(_Kudos.id == kudos_id, _Kudos.activity_id == activity_id)
    ).scalar_one_or_none()
    return activity_social_serializers.kudos_to_read_schema(row) if row is not None else None


def delete_kudos(
    activity_id: uuid.UUID,
    kudos_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session,
) -> activity_social_schema.ActivityKudosRead | None:
    """Stage the deletion of a kudos its giver gave.

    Args:
        activity_id: The activity the kudos is on.
        kudos_id: The kudos ID.
        user_id: The user taking it back, who must be the giver.
        db: Database session.

    Returns:
        The deleted kudos, or None when nothing matched.
    """
    row = db.execute(
        delete(_Kudos)
        .where(_Kudos.id == kudos_id, _Kudos.activity_id == activity_id, _Kudos.user_id == user_id)
        .returning(_Kudos)
    ).scalar_one_or_none()
    return activity_social_serializers.kudos_to_read_schema(row) if row is not None else None


def list_kudos_after(
    activity_id: uuid.UUID,
    after: tuple[datetime, uuid.UUID] | None,
    num_records: int,
    db: Session,
) -> list[activity_social_schema.ActivityKudosRead]:
    """Get one keyset slice of the kudos on an activity, newest first.

    Ordered by ``(created_at DESC, id DESC)``: ``id`` breaks the tie between kudos created at the same instant, so
    none is skipped or repeated across slices.

    Args:
        activity_id: The activity.
        after: The ``(created_at, id)`` position to resume strictly after, or None for the first slice.
        num_records: Maximum records to return.
        db: Database session.

    Returns:
        The slice (empty when there is nothing more).
    """
    stmt = select(_Kudos).where(_Kudos.activity_id == activity_id)
    if after is not None:
        # Row-value comparison: strictly older, or the same instant with a lower id.
        stmt = stmt.where(tuple_(_Kudos.created_at, _Kudos.id) < tuple_(*after))
    stmt = stmt.order_by(_Kudos.created_at.desc(), _Kudos.id.desc()).limit(num_records)
    return [activity_social_serializers.kudos_to_read_schema(row) for row in db.execute(stmt).scalars()]


def create_comment(
    activity_id: uuid.UUID,
    activity_owner_id: uuid.UUID,
    user_id: uuid.UUID,
    body: str,
    db: Session,
) -> activity_social_contracts.ActivityCommentRecord:
    """Stage a comment.

    Args:
        activity_id: The activity receiving the comment.
        activity_owner_id: The activity's owner.
        user_id: The comment's author.
        body: The comment text.
        db: Database session.

    Returns:
        The staged comment.
    """
    row = _Comment(activity_id=activity_id, activity_owner_id=activity_owner_id, user_id=user_id, body=body)
    db.add(row)
    db.flush()
    db.refresh(row)
    return activity_social_serializers.comment_to_record(row)


def get_comment(
    activity_id: uuid.UUID,
    comment_id: uuid.UUID,
    db: Session,
) -> activity_social_contracts.ActivityCommentRecord | None:
    """Get a comment of an activity.

    Args:
        activity_id: The activity the comment must be on.
        comment_id: The comment ID.
        db: Database session.

    Returns:
        The comment, or None when the activity has no such comment.
    """
    row = db.execute(
        select(_Comment).where(_Comment.id == comment_id, _Comment.activity_id == activity_id)
    ).scalar_one_or_none()
    return activity_social_serializers.comment_to_record(row) if row is not None else None


def delete_comment(
    activity_id: uuid.UUID,
    comment_id: uuid.UUID,
    db: Session,
) -> activity_social_contracts.ActivityCommentRecord | None:
    """Stage the deletion of a comment. The caller decides who may delete it.

    Args:
        activity_id: The activity the comment is on.
        comment_id: The comment ID.
        db: Database session.

    Returns:
        The deleted comment, or None when nothing matched.
    """
    row = db.execute(
        delete(_Comment).where(_Comment.id == comment_id, _Comment.activity_id == activity_id).returning(_Comment)
    ).scalar_one_or_none()
    return activity_social_serializers.comment_to_record(row) if row is not None else None


def list_comments_after(
    activity_id: uuid.UUID,
    after: tuple[datetime, uuid.UUID] | None,
    num_records: int,
    db: Session,
) -> list[activity_social_contracts.ActivityCommentRecord]:
    """Get one keyset slice of the comments on an activity, newest first.

    Args:
        activity_id: The activity.
        after: The ``(created_at, id)`` position to resume strictly after, or None for the first slice.
        num_records: Maximum records to return.
        db: Database session.

    Returns:
        The slice (empty when there is nothing more).
    """
    stmt = select(_Comment).where(_Comment.activity_id == activity_id)
    if after is not None:
        stmt = stmt.where(tuple_(_Comment.created_at, _Comment.id) < tuple_(*after))
    stmt = stmt.order_by(_Comment.created_at.desc(), _Comment.id.desc()).limit(num_records)
    return [activity_social_serializers.comment_to_record(row) for row in db.execute(stmt).scalars()]


def count_for_activities(
    activity_ids: Collection[uuid.UUID],
    db: Session,
) -> tuple[dict[uuid.UUID, int], dict[uuid.UUID, int]]:
    """Count the kudos and the comments of each of a set of activities.

    Args:
        activity_ids: The activities to count for.
        db: Database session.

    Returns:
        The kudos counts and the comment counts, each keyed by activity ID with no entry for an activity that has none.
    """
    kudos = db.execute(
        select(_Kudos.activity_id, func.count())
        .where(_Kudos.activity_id.in_(activity_ids))
        .group_by(_Kudos.activity_id)
    ).all()
    comments = db.execute(
        select(_Comment.activity_id, func.count())
        .where(_Comment.activity_id.in_(activity_ids))
        .group_by(_Comment.activity_id)
    ).all()
    return dict(kudos), dict(comments)


def count_user_comments(activity_id: uuid.UUID, user_id: uuid.UUID, db: Session) -> int:
    """Count the comments one user left on an activity.

    Args:
        activity_id: The activity.
        user_id: The author.
        db: Database session.

    Returns:
        The number of comments.
    """
    return db.execute(
        select(func.count())
        .select_from(_Comment)
        .where(_Comment.activity_id == activity_id, _Comment.user_id == user_id)
    ).scalar_one()


def kudos_exists(kudos_id: uuid.UUID, db: Session) -> bool:
    """Tell whether a kudos still exists.

    Args:
        kudos_id: The kudos ID.
        db: Database session.

    Returns:
        True when the kudos exists.
    """
    return db.execute(select(exists().where(_Kudos.id == kudos_id))).scalar_one()


def comment_exists(comment_id: uuid.UUID, db: Session) -> bool:
    """Tell whether a comment still exists.

    Args:
        comment_id: The comment ID.
        db: Database session.

    Returns:
        True when the comment exists.
    """
    return db.execute(select(exists().where(_Comment.id == comment_id))).scalar_one()


def viewer_kudos_for_activities(
    activity_ids: Collection[uuid.UUID],
    user_id: uuid.UUID,
    db: Session,
) -> dict[uuid.UUID, uuid.UUID]:
    """Find the kudos a user gave to each of a set of activities.

    Args:
        activity_ids: The activities to look at.
        user_id: The giver.
        db: Database session.

    Returns:
        The user's kudos ID keyed by activity ID, with no entry for an activity they gave none to.
    """
    rows = db.execute(
        select(_Kudos.activity_id, _Kudos.id).where(_Kudos.activity_id.in_(activity_ids), _Kudos.user_id == user_id)
    ).all()
    return dict(rows)


def delete_between(user_a_id: uuid.UUID, user_b_id: uuid.UUID, db: Session) -> None:
    """Stage the deletion of every kudos and comment either user gave on the other's activities.

    Args:
        user_a_id: One user.
        user_b_id: The other user.
        db: Database session.
    """
    for model in (_Kudos, _Comment):
        db.execute(
            delete(model).where(
                or_(
                    and_(model.activity_owner_id == user_a_id, model.user_id == user_b_id),
                    and_(model.activity_owner_id == user_b_id, model.user_id == user_a_id),
                )
            )
        )
