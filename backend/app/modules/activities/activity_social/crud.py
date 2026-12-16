"""Persistence for activity likes and comments. Stages writes, never commits."""

import uuid
from collections.abc import Collection
from datetime import datetime

from sqlalchemy import and_, delete, exists, func, or_, select, tuple_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

import core.database as core_database
import core.exceptions as core_exceptions
import modules.activities.activity_social.contracts as activity_social_contracts
import modules.activities.activity_social.models as activity_social_models
import modules.activities.activity_social.schema as activity_social_schema
import modules.activities.activity_social.serializers as activity_social_serializers

_UNIQUE_LIKE_CONSTRAINT = "uq_activity_likes_activity_user"

_Like = activity_social_models.ActivityLike
_Comment = activity_social_models.ActivityComment


def create_like(
    activity_id: uuid.UUID,
    activity_owner_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session,
) -> activity_social_schema.ActivityLikeRead:
    """Stage a like.

    The insert runs in a savepoint, so a duplicate leaves the session usable.

    Args:
        activity_id: The activity receiving the like.
        activity_owner_id: The activity's owner.
        user_id: The user liking the activity.
        db: Database session.

    Returns:
        The staged likes.

    Raises:
        ConflictError: If the user already liked the activity.
        IntegrityError: If another constraint fails (the owner liking their own activity, a missing row).
    """
    row = _Like(activity_id=activity_id, activity_owner_id=activity_owner_id, user_id=user_id)
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError as err:
        if core_database.violated_constraint(err) == _UNIQUE_LIKE_CONSTRAINT:
            raise core_exceptions.ConflictError("Activity already liked") from err
        raise
    db.refresh(row)
    return activity_social_serializers.like_to_read_schema(row)


def get_like(
    activity_id: uuid.UUID,
    like_id: uuid.UUID,
    db: Session,
) -> activity_social_schema.ActivityLikeRead | None:
    """Get a like of an activity.

    Args:
        activity_id: The activity the likes must be on.
        like_id: The like ID.
        db: Database session.

    Returns:
        The likes, or None when the activity has no such likes.
    """
    row = db.execute(select(_Like).where(_Like.id == like_id, _Like.activity_id == activity_id)).scalar_one_or_none()
    return activity_social_serializers.like_to_read_schema(row) if row is not None else None


def delete_like(
    activity_id: uuid.UUID,
    like_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session,
) -> activity_social_schema.ActivityLikeRead | None:
    """Stage the deletion of a like its liker added.

    Args:
        activity_id: The activity the like is on.
        like_id: The like ID.
        user_id: The user removing it, who must be the liker.
        db: Database session.

    Returns:
        The deleted likes, or None when nothing matched.
    """
    row = db.execute(
        delete(_Like)
        .where(_Like.id == like_id, _Like.activity_id == activity_id, _Like.user_id == user_id)
        .returning(_Like)
    ).scalar_one_or_none()
    return activity_social_serializers.like_to_read_schema(row) if row is not None else None


def list_likes_after(
    activity_id: uuid.UUID,
    after: tuple[datetime, uuid.UUID] | None,
    num_records: int,
    db: Session,
) -> list[activity_social_schema.ActivityLikeRead]:
    """Get one keyset slice of the likes on an activity, newest first.

    Ordered by ``(created_at DESC, id DESC)``: ``id`` breaks the tie between likes created at the same instant, so
    none is skipped or repeated across slices.

    Args:
        activity_id: The activity.
        after: The ``(created_at, id)`` position to resume strictly after, or None for the first slice.
        num_records: Maximum records to return.
        db: Database session.

    Returns:
        The slice (empty when there is nothing more).
    """
    stmt = select(_Like).where(_Like.activity_id == activity_id)
    if after is not None:
        # Row-value comparison: strictly older, or the same instant with a lower id.
        stmt = stmt.where(tuple_(_Like.created_at, _Like.id) < tuple_(*after))
    stmt = stmt.order_by(_Like.created_at.desc(), _Like.id.desc()).limit(num_records)
    return [activity_social_serializers.like_to_read_schema(row) for row in db.execute(stmt).scalars()]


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


def list_user_comments(user_id: uuid.UUID, db: Session) -> list[activity_social_schema.UserActivityCommentRead]:
    """Get every comment a user wrote, on any activity, oldest first.

    Args:
        user_id: The author.
        db: Database session.

    Returns:
        The comments.
    """
    rows = db.execute(select(_Comment).where(_Comment.user_id == user_id).order_by(_Comment.created_at, _Comment.id))
    return [
        activity_social_serializers.comment_to_user_read_schema(activity_social_serializers.comment_to_record(row))
        for row in rows.scalars()
    ]


def list_user_comments_after(
    user_id: uuid.UUID,
    after: tuple[datetime, uuid.UUID] | None,
    num_records: int,
    db: Session,
) -> list[activity_social_schema.UserActivityCommentRead]:
    """Get one keyset slice of the comments a user wrote, on any activity, newest first.

    Args:
        user_id: The author.
        after: The ``(created_at, id)`` position to resume strictly after, or None for the first slice.
        num_records: Maximum records to return.
        db: Database session.

    Returns:
        The slice (empty when there is nothing more).
    """
    stmt = select(_Comment).where(_Comment.user_id == user_id)
    if after is not None:
        stmt = stmt.where(tuple_(_Comment.created_at, _Comment.id) < tuple_(*after))
    stmt = stmt.order_by(_Comment.created_at.desc(), _Comment.id.desc()).limit(num_records)
    return [
        activity_social_serializers.comment_to_user_read_schema(activity_social_serializers.comment_to_record(row))
        for row in db.execute(stmt).scalars()
    ]


def delete_user_comment(
    user_id: uuid.UUID,
    comment_id: uuid.UUID,
    db: Session,
) -> activity_social_contracts.ActivityCommentRecord | None:
    """Stage the deletion of a comment a user wrote, on any activity.

    Args:
        user_id: The author, who must have written it.
        comment_id: The comment ID.
        db: Database session.

    Returns:
        The deleted comment, or None when the user wrote no such comment.
    """
    row = db.execute(
        delete(_Comment).where(_Comment.id == comment_id, _Comment.user_id == user_id).returning(_Comment)
    ).scalar_one_or_none()
    return activity_social_serializers.comment_to_record(row) if row is not None else None


def list_user_likes(user_id: uuid.UUID, db: Session) -> list[activity_social_schema.ActivityLikeRead]:
    """Get every like a user gave, on any activity, oldest first.

    Args:
        user_id: The liker.
        db: Database session.

    Returns:
        The likes.
    """
    rows = db.execute(select(_Like).where(_Like.user_id == user_id).order_by(_Like.created_at, _Like.id))
    return [activity_social_serializers.like_to_read_schema(row) for row in rows.scalars()]


def count_for_activities(
    activity_ids: Collection[uuid.UUID],
    db: Session,
) -> tuple[dict[uuid.UUID, int], dict[uuid.UUID, int]]:
    """Count the likes and the comments of each of a set of activities.

    Args:
        activity_ids: The activities to count for.
        db: Database session.

    Returns:
        The likes counts and the comment counts, each keyed by activity ID with no entry for an activity that has none.
    """
    likes = db.execute(
        select(_Like.activity_id, func.count()).where(_Like.activity_id.in_(activity_ids)).group_by(_Like.activity_id)
    ).all()
    comments = db.execute(
        select(_Comment.activity_id, func.count())
        .where(_Comment.activity_id.in_(activity_ids))
        .group_by(_Comment.activity_id)
    ).all()
    return dict(likes), dict(comments)


def recent_likers_for_activities(
    activity_ids: Collection[uuid.UUID],
    per_activity: int,
    db: Session,
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Find the latest likers of each of a set of activities, in one query.

    Args:
        activity_ids: The activities to look at.
        per_activity: How many likers to keep for each, newest like first.
        db: Database session.

    Returns:
        The liker user IDs keyed by activity ID, newest like first, with no entry for an activity nobody liked.
    """
    ranked = (
        select(
            _Like.activity_id,
            _Like.user_id,
            func.row_number()
            .over(partition_by=_Like.activity_id, order_by=(_Like.created_at.desc(), _Like.id.desc()))
            .label("position"),
        )
        .where(_Like.activity_id.in_(activity_ids))
        .subquery()
    )
    rows = db.execute(
        select(ranked.c.activity_id, ranked.c.user_id)
        .where(ranked.c.position <= per_activity)
        .order_by(ranked.c.activity_id, ranked.c.position)
    ).all()
    likers: dict[uuid.UUID, list[uuid.UUID]] = {}
    for activity_id, user_id in rows:
        likers.setdefault(activity_id, []).append(user_id)
    return likers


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


def lock_like_activity_id(like_id: uuid.UUID, db: Session) -> uuid.UUID | None:
    """Read the activity a like is on now, locking the like ``FOR SHARE`` until the transaction ends.

    A regroup or merge moving the like, or a block or delete removing it, waits for this transaction, or this read
    waits for it to commit and sees where the like is, or that it is gone.

    Args:
        like_id: The like ID.
        db: Database session, in the transaction that acts on the like.

    Returns:
        The activity the like is on, or None when the like is gone.
    """
    return db.scalar(select(_Like.activity_id).where(_Like.id == like_id).with_for_update(read=True))


def lock_comment_activity_id(comment_id: uuid.UUID, db: Session) -> uuid.UUID | None:
    """Read the activity a comment is on now, locking the comment ``FOR SHARE`` until the transaction ends.

    A regroup or merge moving the comment, or a block or delete removing it, waits for this transaction, or this read
    waits for it to commit and sees where the comment is, or that it is gone.

    Args:
        comment_id: The comment ID.
        db: Database session, in the transaction that acts on the comment.

    Returns:
        The activity the comment is on, or None when the comment is gone.
    """
    return db.scalar(select(_Comment.activity_id).where(_Comment.id == comment_id).with_for_update(read=True))


def viewer_likes_for_activities(
    activity_ids: Collection[uuid.UUID],
    user_id: uuid.UUID,
    db: Session,
) -> dict[uuid.UUID, uuid.UUID]:
    """Find the likes a user left on each of a set of activities.

    Args:
        activity_ids: The activities to look at.
        user_id: The liker.
        db: Database session.

    Returns:
        The user's like ID keyed by activity ID, with no entry for an activity they did not like.
    """
    rows = db.execute(
        select(_Like.activity_id, _Like.id).where(_Like.activity_id.in_(activity_ids), _Like.user_id == user_id)
    ).all()
    return dict(rows)


def delete_between(user_a_id: uuid.UUID, user_b_id: uuid.UUID, db: Session) -> None:
    """Stage the deletion of every like and comment either user left on the other's activities.

    Args:
        user_a_id: One user.
        user_b_id: The other user.
        db: Database session.
    """
    for model in (_Like, _Comment):
        db.execute(
            delete(model).where(
                or_(
                    and_(model.activity_owner_id == user_a_id, model.user_id == user_b_id),
                    and_(model.activity_owner_id == user_b_id, model.user_id == user_a_id),
                )
            )
        )


def move_to(absorbed_ids: Collection[uuid.UUID], into_id: uuid.UUID, db: Session) -> None:
    """Stage moving the likes and comments of absorbed activities onto the activity that absorbed them.

    Every comment moves with its id, author, body and ``created_at``. A user keeps one like on the survivor: of their
    likes on the absorbed activities and the survivor, the earliest (``created_at``, then ``id``) stays, so the time
    they first liked the effort is what the survivor shows, and the rest are dropped. ``activity_owner_id`` is
    unchanged, as they all share one owner.

    Args:
        absorbed_ids: The activities that became legs of the survivor or are merged into it.
        into_id: The surviving activity.
        db: Database session.
    """
    activity_ids = [*absorbed_ids, into_id]
    earlier = aliased(_Like)
    db.execute(
        delete(_Like).where(
            _Like.activity_id.in_(activity_ids),
            exists().where(
                earlier.user_id == _Like.user_id,
                earlier.activity_id.in_(activity_ids),
                tuple_(earlier.created_at, earlier.id) < tuple_(_Like.created_at, _Like.id),
            ),
        )
    )
    for model in (_Like, _Comment):
        db.execute(update(model).where(model.activity_id.in_(absorbed_ids)).values(activity_id=into_id))
