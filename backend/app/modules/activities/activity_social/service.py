"""Application logic for kudos and comments on an activity.

Owns who may give kudos or comment, the block rule, who may see the givers, the comment cap, audit and the commit.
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
import modules.followers.integration_service as followers_integration
import modules.users.users.integration_service as users_integration
import modules.users.users.schema as users_schema

logger = core_logger.get_logger(__name__)

_ACTIVITY_NOT_FOUND = "Activity not found"
_KUDOS_NOT_FOUND = "Kudos not found"
_COMMENT_NOT_FOUND = "Comment not found"


def _require_readable_parent(activity_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> uuid.UUID:
    """Return the activity's owner when the requester may read the activity.

    Args:
        activity_id: The activity.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The owner's ID.

    Raises:
        NotFoundError: If the activity is missing or the requester may not read it.
    """
    parent = activity_integration.resolve_readable_parent(activity_id, requester_user_id, db)
    if parent is None or parent.user_id is None:
        raise core_exceptions.NotFoundError(_ACTIVITY_NOT_FOUND)
    return parent.user_id


def _require_interactable_parent(activity_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> uuid.UUID:
    """Return the activity's owner when the requester may write on the activity.

    A non-owner takes the owner's lock until the caller's transaction ends, so a concurrent block either commits first
    (and is seen here) or waits for the insert to commit (and its cleanup deletes it). The caller must insert and
    commit in the same transaction.

    Args:
        activity_id: The activity.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The owner's ID.

    Raises:
        NotFoundError: If the activity is missing or the requester may not read it.
        AccessConcealedError: If the owner and the requester are in a block relationship.
    """
    owner_id = _require_readable_parent(activity_id, requester_user_id, db)
    if owner_id != requester_user_id and followers_integration.lock_and_check_block(owner_id, requester_user_id, db):
        logger.warning(
            "Refused an activity interaction across a block",
            extra=core_logger.context(activity_id=activity_id, requester_user_id=requester_user_id),
        )
        raise core_exceptions.AccessConcealedError(_ACTIVITY_NOT_FOUND)
    return owner_id


def may_list_givers(owner_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> bool:
    """Tell whether the requester may see who gave kudos to the owner's activity.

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


def _visible_items[ItemT: (activity_social_schema.ActivityKudosRead, activity_social_contracts.ActivityCommentRecord)](
    items: list[ItemT], requester_user_id: uuid.UUID, db: Session
) -> tuple[list[ItemT], dict[uuid.UUID, users_schema.UserPublicRead]]:
    """Drop the items whose author is inactive or awaiting approval, except the requester's own.

    Args:
        items: Fetched kudos or comments.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The kept items and the public profile of each visible author.
    """
    users = users_integration.list_public_profiles({item.user_id for item in items}, db)
    kept = [item for item in items if item.user_id == requester_user_id or item.user_id in users]
    return kept, users


def _page_of[ItemT: (activity_social_schema.ActivityKudosRead, activity_social_contracts.ActivityCommentRecord)](
    fetched: list[ItemT], num_records: int
) -> tuple[list[ItemT], str | None]:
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


def give_kudos(
    activity_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session
) -> activity_social_schema.ActivityKudosRead:
    """Give kudos to an activity the requester may read.

    Args:
        activity_id: The activity.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The kudos.

    Raises:
        NotFoundError: If the activity is missing or not readable.
        AccessConcealedError: If the owner and the requester are in a block relationship.
        PermissionDeniedError: If the requester owns the activity.
        ConflictError: If the requester already gave kudos to it.
    """
    owner_id = _require_interactable_parent(activity_id, requester_user_id, db)
    if owner_id == requester_user_id:
        logger.warning(
            "Refused kudos on the requester's own activity",
            extra=core_logger.context(activity_id=activity_id, requester_user_id=requester_user_id),
        )
        raise core_exceptions.PermissionDeniedError("You cannot give kudos to your own activity")
    kudos = activity_social_crud.create_kudos(activity_id, owner_id, requester_user_id, db)
    activity_social_event_publishers.publish_kudos_given(
        kudos.id, activity_id, owner_id, requester_user_id, db, commit=db.commit
    )
    logger.info(
        "Activity kudos given",
        extra=core_logger.context(activity_id=activity_id, kudos_id=kudos.id, requester_user_id=requester_user_id),
    )
    return kudos


def get_kudos(
    activity_id: uuid.UUID, kudos_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session
) -> activity_social_schema.ActivityKudosRead:
    """Return one kudos the requester may see.

    Args:
        activity_id: The activity.
        kudos_id: The kudos.
        requester_user_id: The authenticated caller.
        db: Database session.

    Returns:
        The kudos.

    Raises:
        NotFoundError: If the activity is not readable, the kudos is missing, or it is another user's and the
            requester may not list the givers or its giver is inactive.
    """
    owner_id = _require_readable_parent(activity_id, requester_user_id, db)
    kudos = activity_social_crud.get_kudos(activity_id, kudos_id, db)
    if kudos is None:
        raise core_exceptions.NotFoundError(_KUDOS_NOT_FOUND)
    if kudos.user_id != requester_user_id:
        if not may_list_givers(owner_id, requester_user_id, db):
            raise core_exceptions.NotFoundError(_KUDOS_NOT_FOUND)
        if not _visible_items([kudos], requester_user_id, db)[0]:
            raise core_exceptions.NotFoundError(_KUDOS_NOT_FOUND)
    return kudos


def remove_kudos(activity_id: uuid.UUID, kudos_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> None:
    """Take back the requester's own kudos, even after losing access to the activity.

    Args:
        activity_id: The activity.
        kudos_id: The kudos.
        requester_user_id: The authenticated caller.
        db: Database session.

    Raises:
        NotFoundError: If the kudos is missing or is not the requester's.
    """
    if activity_social_crud.delete_kudos(activity_id, kudos_id, requester_user_id, db) is None:
        raise core_exceptions.NotFoundError(_KUDOS_NOT_FOUND)
    db.commit()
    logger.info(
        "Activity kudos removed",
        extra=core_logger.context(activity_id=activity_id, kudos_id=kudos_id, requester_user_id=requester_user_id),
    )


def list_kudos(
    activity_id: uuid.UUID, requester_user_id: uuid.UUID, cursor: str | None, num_records: int, db: Session
) -> activity_social_schema.ActivityKudosPage:
    """Return one slice of the kudos on an activity, newest first.

    The page is empty when the activity is not readable or the requester may not see the givers.

    Args:
        activity_id: The activity.
        requester_user_id: The authenticated caller.
        cursor: Opaque cursor from the previous slice, or ``None`` to start.
        num_records: Slice size.
        db: Database session.

    Returns:
        The slice, the cursor for the next one and the public profile of each visible giver.
    """
    after = core_pagination.decode_uuid_cursor(cursor) if cursor else None
    parent = activity_integration.resolve_readable_parent(activity_id, requester_user_id, db)
    if parent is None or parent.user_id is None or not may_list_givers(parent.user_id, requester_user_id, db):
        return activity_social_schema.ActivityKudosPage(items=[], num_records=num_records, next_cursor=None)
    # Over-fetch by one: the extra row proves another slice exists without a second query.
    fetched = activity_social_crud.list_kudos_after(activity_id, after, num_records + 1, db)
    page_rows, next_cursor = _page_of(fetched, num_records)
    items, users = _visible_items(page_rows, requester_user_id, db)
    return activity_social_schema.ActivityKudosPage(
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
        NotFoundError: If the activity is missing or not readable.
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
        NotFoundError: If the activity is not readable, the comment is missing, or its author is inactive and is not
            the requester.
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

    The page is empty when the activity is not readable.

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
    if activity_integration.resolve_readable_parent(activity_id, requester_user_id, db) is None:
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
        NotFoundError: If the comment is missing.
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
    activity_social_crud.delete_comment(activity_id, comment_id, db)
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
