"""ORM-to-record and record-to-read-schema transformation for activity likes and comments."""

import uuid

import modules.activities.activity_social.contracts as activity_social_contracts
import modules.activities.activity_social.models as activity_social_models
import modules.activities.activity_social.schema as activity_social_schema


def like_to_read_schema(orm_like: activity_social_models.ActivityLike) -> activity_social_schema.ActivityLikeRead:
    """Convert an ORM ``ActivityLike`` row to its read schema.

    Args:
        orm_like: The ORM row to convert.

    Returns:
        The likes read schema.
    """
    return activity_social_schema.ActivityLikeRead.model_validate(orm_like)


def comment_to_record(
    orm_comment: activity_social_models.ActivityComment,
) -> activity_social_contracts.ActivityCommentRecord:
    """Convert an ORM ``ActivityComment`` row to its record.

    Args:
        orm_comment: The ORM row to convert.

    Returns:
        The comment record.
    """
    return activity_social_contracts.ActivityCommentRecord(
        id=orm_comment.id,
        activity_id=orm_comment.activity_id,
        activity_owner_id=orm_comment.activity_owner_id,
        user_id=orm_comment.user_id,
        body=orm_comment.body,
        created_at=orm_comment.created_at,
    )


def comment_to_read_schema(
    comment: activity_social_contracts.ActivityCommentRecord,
    viewer_user_id: uuid.UUID,
) -> activity_social_schema.ActivityCommentRead:
    """Build the comment a viewer sees.

    Args:
        comment: The stored comment.
        viewer_user_id: The user reading it.

    Returns:
        The comment read schema, deletable by its author and by the activity's owner.
    """
    return activity_social_schema.ActivityCommentRead(
        id=comment.id,
        activity_id=comment.activity_id,
        user_id=comment.user_id,
        body=comment.body,
        created_at=comment.created_at,
        is_deletable=viewer_user_id in (comment.user_id, comment.activity_owner_id),
    )


def comment_to_user_read_schema(
    comment: activity_social_contracts.ActivityCommentRecord,
) -> activity_social_schema.UserActivityCommentRead:
    """Build the comment its author's own listing shows.

    Args:
        comment: The stored comment.

    Returns:
        The comment read schema without the viewer-relative fields.
    """
    return activity_social_schema.UserActivityCommentRead(
        id=comment.id,
        activity_id=comment.activity_id,
        user_id=comment.user_id,
        body=comment.body,
        created_at=comment.created_at,
    )
