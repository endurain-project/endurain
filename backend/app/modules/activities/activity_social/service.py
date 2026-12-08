"""Application logic for likes and comments on an activity.

Owns who may like or comment, the block rule, who may see the likers, the comment cap, audit and the commit.
``crud.py`` is pure persistence and the router is a thin HTTP adapter.
"""

import uuid

import jasil.audit as jasil_audit
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_social.audit_actions as activity_social_audit_actions
import modules.activities.activity_social.constants as activity_social_constants
import modules.activities.activity_social.contracts as activity_social_contracts
import modules.activities.activity_social.crud as activity_social_crud
import modules.activities.activity_social.event_publishers as activity_social_event_publishers
import modules.activities.activity_social.schema as activity_social_schema
import modules.activities.activity_social.serializers as activity_social_serializers
import modules.auth.identity_providers.constants as identity_providers_constants
import modules.auth.identity_providers.contracts as identity_providers_contracts
import modules.auth.schema as auth_schema
import modules.followers.integration_service as followers_integration
import modules.users.users.integration_service as users_integration
import modules.users.users.schema as users_schema

logger = core_logger.get_logger(__name__)

_ACTIVITY_NOT_FOUND = "Activity not found"
_LIKE_NOT_FOUND = "Like not found"
_COMMENT_NOT_FOUND = "Comment not found"


def _readable_parent_owner(activity_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> uuid.UUID | None:
    """Return the owner of an activity the requester may read and that can hold likes and comments.

    A multisport leg answers like a missing activity: likes and comments go on the multisport activity it belongs
    to, which is the one the feed and the activity page show.

    Args:
        activity_id: The activity.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The owner's ID, or None when the activity is missing, not readable or a multisport leg.
    """
    parent = activity_integration.resolve_readable_parent(activity_id, requester_user_id, db)
    if parent is None or parent.user_id is None or parent.parent_activity_id is not None:
        return None
    return parent.user_id


def _require_readable_parent(activity_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> uuid.UUID:
    """Return the activity's owner when the requester may read the activity and it can hold likes and comments.

    Args:
        activity_id: The activity.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The owner's ID.

    Raises:
        NotFoundError: If the activity is missing, the requester may not read it or it is a multisport leg.
    """
    owner_id = _readable_parent_owner(activity_id, requester_user_id, db)
    if owner_id is None:
        raise core_exceptions.NotFoundError(_ACTIVITY_NOT_FOUND)
    return owner_id


def _require_interactable_parent(activity_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> uuid.UUID:
    """Return the activity's owner when the requester may write on the activity.

    First keeps the activity from becoming a multisport leg until the caller's transaction ends: a regroup either
    commits first (and the leg is refused here) or waits for the insert to commit (and moves it to the multisport
    activity). Then takes the lock of the (owner, requester) pair, the owner's own pair when they write on their own
    activity. A concurrent block between the two either commits first (and is seen here) or waits for the insert to
    commit (and its cleanup deletes it), and two writes by the same user on the owner's activities take turns, so the
    comment cap holds. The caller must insert and commit in the same transaction.

    Args:
        activity_id: The activity.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The owner's ID.

    Raises:
        NotFoundError: If the activity is missing, the requester may not read it or it is a multisport leg.
        AccessConcealedError: If the owner and the requester are in a block relationship.
    """
    activity_integration.lock_against_regrouping(activity_id, db)
    owner_id = _require_readable_parent(activity_id, requester_user_id, db)
    if followers_integration.lock_pair_and_check_block(owner_id, requester_user_id, db):
        logger.warning(
            "Refused an activity interaction across a block",
            extra=core_logger.context(activity_id=activity_id, requester_user_id=requester_user_id),
        )
        raise core_exceptions.AccessConcealedError(_ACTIVITY_NOT_FOUND)
    return owner_id


def may_list_likers(owner_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> bool:
    """Tell whether the requester may see who liked the owner's activity.

    Args:
        owner_id: The activity's owner.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        True for the owner and the owner's accepted followers.
    """
    return owner_id == requester_user_id or owner_id in followers_integration.list_accepted_followee_ids(
        requester_user_id, db
    )


def _visible_items[ItemT: (activity_social_schema.ActivityLikeRead, activity_social_contracts.ActivityCommentRecord)](
    items: list[ItemT], requester_user_id: uuid.UUID, db: Session
) -> tuple[list[ItemT], dict[uuid.UUID, users_schema.UserPublicRead]]:
    """Drop the items whose author is inactive or awaiting approval, except the requester's own.

    Args:
        items: Fetched likes or comments.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The kept items and the public profile of each visible author.
    """
    users = users_integration.list_public_profiles({item.user_id for item in items}, db)
    kept = [item for item in items if item.user_id == requester_user_id or item.user_id in users]
    return kept, users


def _page_of[
    ItemT: (
        activity_social_schema.ActivityLikeRead,
        activity_social_contracts.ActivityCommentRecord,
        activity_social_schema.UserActivityCommentRead,
    )
](fetched: list[ItemT], num_records: int) -> tuple[list[ItemT], str | None]:
    """Cut an over-fetched slice to the page and encode the cursor of the next one.

    The cursor comes from the last fetched row of the page, before any row is hidden.

    Args:
        fetched: Up to ``num_records + 1`` rows, newest first.
        num_records: The page size.

    Returns:
        The page rows and the cursor for the next slice, or ``None`` at the end.
    """
    page_rows = fetched[:num_records]
    next_cursor = (
        core_pagination.encode_cursor(page_rows[-1].created_at, page_rows[-1].id)
        if len(fetched) > num_records and page_rows
        else None
    )
    return page_rows, next_cursor


def add_like(
    activity_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session
) -> activity_social_schema.ActivityLikeRead:
    """Like an activity the requester may read.

    Args:
        activity_id: The activity.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The like.

    Raises:
        NotFoundError: If the activity is missing, not readable or a multisport leg.
        AccessConcealedError: If the owner and the requester are in a block relationship.
        PermissionDeniedError: If the requester owns the activity.
        ConflictError: If the requester already liked it.
    """
    owner_id = _require_interactable_parent(activity_id, requester_user_id, db)
    if owner_id == requester_user_id:
        logger.warning(
            "Refused likes on the requester's own activity",
            extra=core_logger.context(activity_id=activity_id, requester_user_id=requester_user_id),
        )
        raise core_exceptions.PermissionDeniedError("You cannot like your own activity")
    like = activity_social_crud.create_like(activity_id, owner_id, requester_user_id, db)
    activity_social_event_publishers.publish_like_created(
        like.id, activity_id, owner_id, requester_user_id, db, commit=db.commit
    )
    logger.info(
        "Activity liked",
        extra=core_logger.context(activity_id=activity_id, like_id=like.id, requester_user_id=requester_user_id),
    )
    return like


def get_like(
    activity_id: uuid.UUID, like_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session
) -> activity_social_schema.ActivityLikeRead:
    """Return one like the requester may see.

    Args:
        activity_id: The activity.
        like_id: The like.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The like.

    Raises:
        NotFoundError: If the activity is not readable or is a multisport leg, the like is missing, or it is another
            user's and the requester may not list the likers or its liker is inactive.
    """
    owner_id = _require_readable_parent(activity_id, requester_user_id, db)
    like = activity_social_crud.get_like(activity_id, like_id, db)
    if like is None:
        raise core_exceptions.NotFoundError(_LIKE_NOT_FOUND)
    if like.user_id != requester_user_id:
        if not may_list_likers(owner_id, requester_user_id, db):
            raise core_exceptions.NotFoundError(_LIKE_NOT_FOUND)
        if not _visible_items([like], requester_user_id, db)[0]:
            raise core_exceptions.NotFoundError(_LIKE_NOT_FOUND)
    return like


def remove_like(activity_id: uuid.UUID, like_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> None:
    """Remove the requester's own like, even after losing access to the activity.

    Args:
        activity_id: The activity.
        like_id: The like.
        requester_user_id: The authenticated caller.
        db: Database session.

    Raises:
        NotFoundError: If the like is missing or is not the requester's.
    """
    if activity_social_crud.delete_like(activity_id, like_id, requester_user_id, db) is None:
        raise core_exceptions.NotFoundError(_LIKE_NOT_FOUND)
    db.commit()
    logger.info(
        "Activity like removed",
        extra=core_logger.context(activity_id=activity_id, like_id=like_id, requester_user_id=requester_user_id),
    )


def list_likes(
    activity_id: uuid.UUID, requester_user_id: uuid.UUID, cursor: str | None, num_records: int, db: Session
) -> activity_social_schema.ActivityLikePage:
    """Return one slice of the likes on an activity, newest first.

    The page is empty when the activity is not readable, is a multisport leg or the requester may not see the likers.

    Args:
        activity_id: The activity.
        requester_user_id: The authenticated caller.
        cursor: Opaque cursor from the previous slice, or ``None`` to start.
        num_records: Slice size.
        db: Database session.

    Returns:
        The slice, the cursor for the next one and the public profile of each visible liker.
    """
    after = core_pagination.decode_uuid_cursor(cursor) if cursor else None
    owner_id = _readable_parent_owner(activity_id, requester_user_id, db)
    if owner_id is None or not may_list_likers(owner_id, requester_user_id, db):
        return activity_social_schema.ActivityLikePage(items=[], num_records=num_records, next_cursor=None)
    # Over-fetch by one: the extra row proves another slice exists without a second query.
    fetched = activity_social_crud.list_likes_after(activity_id, after, num_records + 1, db)
    page_rows, next_cursor = _page_of(fetched, num_records)
    items, users = _visible_items(page_rows, requester_user_id, db)
    return activity_social_schema.ActivityLikePage(
        items=items, num_records=num_records, next_cursor=next_cursor, users=users
    )


def post_comment(
    activity_id: uuid.UUID, requester_user_id: uuid.UUID, body: str, db: Session
) -> activity_social_schema.ActivityCommentRead:
    """Leave a comment on an activity the requester may read.

    Args:
        activity_id: The activity.
        requester_user_id: The authenticated caller.
        body: The comment text.
        db: Database session.

    Returns:
        The comment.

    Raises:
        NotFoundError: If the activity is missing, not readable or a multisport leg.
        AccessConcealedError: If the owner and the requester are in a block relationship.
        ConflictError: If the requester already has the most comments allowed on the activity.
    """
    owner_id = _require_interactable_parent(activity_id, requester_user_id, db)
    if (
        activity_social_crud.count_user_comments(activity_id, requester_user_id, db)
        >= activity_social_constants.MAX_COMMENTS_PER_USER_PER_ACTIVITY
    ):
        raise core_exceptions.ConflictError("Comment limit reached for this activity")
    comment = activity_social_crud.create_comment(activity_id, owner_id, requester_user_id, body, db)
    activity_social_event_publishers.publish_comment_created(
        comment.id, activity_id, owner_id, requester_user_id, db, commit=db.commit
    )
    logger.info(
        "Activity comment posted",
        extra=core_logger.context(activity_id=activity_id, comment_id=comment.id, requester_user_id=requester_user_id),
    )
    return activity_social_serializers.comment_to_read_schema(comment, requester_user_id)


def get_comment(
    activity_id: uuid.UUID, comment_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session
) -> activity_social_schema.ActivityCommentRead:
    """Return one comment the requester may see.

    Args:
        activity_id: The activity.
        comment_id: The comment.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The comment.

    Raises:
        NotFoundError: If the activity is not readable or is a multisport leg, the comment is missing, or its author
            is inactive and is not the requester.
    """
    _require_readable_parent(activity_id, requester_user_id, db)
    comment = activity_social_crud.get_comment(activity_id, comment_id, db)
    if comment is None or not _visible_items([comment], requester_user_id, db)[0]:
        raise core_exceptions.NotFoundError(_COMMENT_NOT_FOUND)
    return activity_social_serializers.comment_to_read_schema(comment, requester_user_id)


def list_comments(
    activity_id: uuid.UUID, requester_user_id: uuid.UUID, cursor: str | None, num_records: int, db: Session
) -> activity_social_schema.ActivityCommentPage:
    """Return one slice of the comments on an activity, newest first.

    The page is empty when the activity is not readable or is a multisport leg.

    Args:
        activity_id: The activity.
        requester_user_id: The authenticated caller.
        cursor: Opaque cursor from the previous slice, or ``None`` to start.
        num_records: Slice size.
        db: Database session.

    Returns:
        The slice, the cursor for the next one and the public profile of each visible author.
    """
    after = core_pagination.decode_uuid_cursor(cursor) if cursor else None
    if _readable_parent_owner(activity_id, requester_user_id, db) is None:
        return activity_social_schema.ActivityCommentPage(items=[], num_records=num_records, next_cursor=None)
    # Over-fetch by one: the extra row proves another slice exists without a second query.
    fetched = activity_social_crud.list_comments_after(activity_id, after, num_records + 1, db)
    page_rows, next_cursor = _page_of(fetched, num_records)
    kept, users = _visible_items(page_rows, requester_user_id, db)
    items = [activity_social_serializers.comment_to_read_schema(comment, requester_user_id) for comment in kept]
    return activity_social_schema.ActivityCommentPage(
        items=items, num_records=num_records, next_cursor=next_cursor, users=users
    )


def delete_comment(activity_id: uuid.UUID, comment_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> None:
    """Delete a comment as its author or as the activity's owner, even after losing access to the activity.

    An owner deleting another user's comment is audited.

    Args:
        activity_id: The activity.
        comment_id: The comment.
        requester_user_id: The authenticated caller.
        db: Database session.

    Raises:
        NotFoundError: If the comment is missing, also when a concurrent delete removed it first.
        AccessConcealedError: If the requester is neither the comment's author nor the activity's owner.
    """
    comment = activity_social_crud.get_comment(activity_id, comment_id, db)
    if comment is None:
        raise core_exceptions.NotFoundError(_COMMENT_NOT_FOUND)
    if requester_user_id not in (comment.user_id, comment.activity_owner_id):
        logger.warning(
            "Refused to delete a comment the requester neither wrote nor owns",
            extra=core_logger.context(
                activity_id=activity_id, comment_id=comment_id, requester_user_id=requester_user_id
            ),
        )
        raise core_exceptions.AccessConcealedError(_COMMENT_NOT_FOUND)
    if activity_social_crud.delete_comment(activity_id, comment_id, db) is None:
        # A concurrent delete committed after the read: that request deleted it and wrote the audit row.
        raise core_exceptions.NotFoundError(_COMMENT_NOT_FOUND)
    if requester_user_id != comment.user_id:
        jasil_audit.stage(
            db,
            activity_social_audit_actions.COMMENT_MODERATE,
            target_type="activity_comment",
            target_id=str(comment.id),
            target_owner_id=str(comment.user_id),
            details=activity_social_audit_actions.CommentModerateDetails(activity_id=activity_id),
        )
    db.commit()
    logger.info(
        "Activity comment deleted",
        extra=core_logger.context(activity_id=activity_id, comment_id=comment_id, requester_user_id=requester_user_id),
    )


def list_user_comments(
    user_id: uuid.UUID, cursor: str | None, num_records: int, db: Session
) -> activity_social_schema.UserActivityCommentPage:
    """Return one slice of every comment a user wrote, on any activity, newest first, for an administrator.

    Args:
        user_id: The author.
        cursor: Opaque cursor from the previous slice, or ``None`` to start.
        num_records: Slice size.
        db: Database session.

    Returns:
        The slice and the cursor for the next one.
    """
    after = core_pagination.decode_uuid_cursor(cursor) if cursor else None
    # Over-fetch by one: the extra row proves another slice exists without a second query.
    fetched = activity_social_crud.list_user_comments_after(user_id, after, num_records + 1, db)
    page_rows, next_cursor = _page_of(fetched, num_records)
    return activity_social_schema.UserActivityCommentPage(
        items=page_rows, num_records=num_records, next_cursor=next_cursor
    )


def delete_user_comment(
    user_id: uuid.UUID,
    comment_id: uuid.UUID,
    step_up: auth_schema.StepUpVerification,
    verify_step_up: identity_providers_contracts.StepUpVerifier,
    db: Session,
) -> None:
    """Delete a comment a user wrote, on any activity, as an administrator after their step-up, and audit it.

    Args:
        user_id: The author.
        comment_id: The comment.
        step_up: The administrator's step-up verification.
        verify_step_up: Verifies the step-up for the calling administrator.
        db: Database session.

    Raises:
        StepUpFailedError: If the step-up does not verify.
        NotFoundError: If the user wrote no such comment, also when a concurrent delete removed it first.
    """
    verify_step_up(step_up, identity_providers_constants.StepUpAction.ADMIN_ACTIVITY_COMMENT_DELETE)
    db.commit()
    comment = activity_social_crud.delete_user_comment(user_id, comment_id, db)
    if comment is None:
        raise core_exceptions.NotFoundError(_COMMENT_NOT_FOUND)
    jasil_audit.stage(
        db,
        activity_social_audit_actions.COMMENT_ADMIN_REMOVE,
        target_type="activity_comment",
        target_id=str(comment.id),
        target_owner_id=str(comment.user_id),
        details=activity_social_audit_actions.CommentModerateDetails(activity_id=comment.activity_id),
    )
    db.commit()
    logger.info(
        "Activity comment deleted by an administrator",
        extra=core_logger.context(activity_id=comment.activity_id, comment_id=comment_id, user_id=user_id),
    )
