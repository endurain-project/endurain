"""Application logic for follower relationships.

The privacy-aware read surface (whether a requester may view a target's follower
/ following graph) and the follow / accept / unfollow writes. Access decisions
live here, not in the router, so the same rule applies however this module is
reached.

A user's follow graph is visible only to the user and their accepted followers.
Endurain has no public-profile concept: profiles are never public, and only
individual activities can be shared (via server-level public links), so no
"public" tier applies to the follow graph.

This is the module's *own* application layer. What other modules may consume
lives in :mod:`modules.followers.integration_service`.
"""

import operator
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

import jasil.audit as jasil_audit
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import modules.followers.audit_actions as followers_audit_actions
import modules.followers.constants as followers_constants
import modules.followers.contracts as followers_contracts
import modules.followers.contributor_registry as followers_contributor_registry
import modules.followers.crud as followers_crud
import modules.followers.event_publishers as followers_event_publishers
import modules.followers.schema as followers_schema
import modules.users.users.integration_service as users_integration
import modules.users.users.schema as users_schema

logger = core_logger.get_logger(__name__)


def _requester_may_view_network(target_user_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> bool:
    """Return whether the requester may view the target's follower/following graph.

    A user's social graph is visible only to the user themselves and to their
    **accepted** followers. There is no public-profile tier: profiles are never
    public in Endurain (only individual activities can be shared, via server-level
    public links), so no other authenticated user can enumerate the graph.

    Args:
        target_user_id: The user whose network is being listed.
        requester_user_id: The authenticated user making the request.
        db: Database session.

    Returns:
        True if the requester is permitted to view the network.
    """
    if requester_user_id == target_user_id:
        return True

    relationship = followers_crud.get_follower_for_user_id_and_target_user_id(requester_user_id, target_user_id, db)
    return relationship is not None and relationship.status == followers_constants.FollowStatus.ACCEPTED


def _ensure_may_view_network(target_user_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session) -> None:
    """Raise :class:`AccessConcealedError` unless the requester may view the target's network.

    Args:
        target_user_id: The user whose network is being listed.
        requester_user_id: The authenticated user making the request.
        db: Database session.

    Raises:
        AccessConcealedError: When the requester may not view this network. Answered like a
            missing resource, so the endpoint cannot be used to probe a user's privacy.
    """
    if not _requester_may_view_network(target_user_id, requester_user_id, db):
        logger.warning(
            "Denied access to a user's follower network",
            extra=core_logger.context(requester_user_id=requester_user_id, target_user_id=target_user_id),
        )
        raise core_exceptions.AccessConcealedError("User not found")


def _with_profiles(
    page: followers_schema.FollowRelationshipPage,
    other_user_id: Callable[[followers_schema.FollowRelationshipRead], uuid.UUID],
    db: Session,
) -> followers_schema.FollowRelationshipPage:
    """Attach the public profile of the user on the other side of every row, in one read.

    Args:
        page: The page of relationships.
        other_user_id: Picks the other side's user ID from a row.
        db: Database session.

    Returns:
        The page with ``users`` filled in.
    """
    profiles = users_integration.list_public_profiles({other_user_id(row) for row in page.items}, db)
    return page.model_copy(update={"users": profiles})


def _list_network(
    target_user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    list_page: Callable[..., list[followers_schema.FollowRelationshipRead]],
    count: Callable[..., int],
    other_user_id: Callable[[followers_schema.FollowRelationshipRead], uuid.UUID],
    db: Session,
    *,
    page_number: int,
    num_records: int,
    accepted_only: bool,
) -> followers_schema.FollowRelationshipPage:
    """Return one page of one side of a user's follow network with the matching total.

    Args:
        target_user_id: The user whose network to list.
        requester_user_id: The authenticated requester.
        list_page: The crud function that reads one page of the chosen side.
        count: The crud function that counts the chosen side.
        other_user_id: Picks the user on the other side of the network from a row.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.
        accepted_only: Exclude pending follow requests when True.

    Returns:
        The page envelope, with the other side's profiles. ``total`` counts every row matching the
        same filter, not just this page.

    Raises:
        AccessConcealedError: When the requester may not view this network; answered like a missing user.
    """
    # Checked once here so the page and its total share a single authorisation
    # decision rather than each re-deriving it.
    _ensure_may_view_network(target_user_id, requester_user_id, db)
    effective_accepted_only = accepted_only or requester_user_id != target_user_id
    items = list_page(
        target_user_id,
        db,
        page_number=page_number,
        num_records=num_records,
        accepted_only=effective_accepted_only,
    )
    total = count(target_user_id, db, accepted_only=effective_accepted_only)
    page = followers_schema.FollowRelationshipPage.build(items, total, page_number, num_records)
    return _with_profiles(page, other_user_id, db)


def list_followers(
    target_user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_NUM_RECORDS,
    accepted_only: bool = False,
) -> followers_schema.FollowRelationshipPage:
    """Return one page of the target's followers with the matching total.

    Args:
        target_user_id: The user whose followers to list.
        requester_user_id: The authenticated requester.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.
        accepted_only: Exclude pending follow requests when True.

    Returns:
        The page envelope. ``total`` counts every follower matching the same
        filter, not just this page.

    Raises:
        AccessConcealedError: When the requester may not view this network;
            answered like a missing user.
    """
    return _list_network(
        target_user_id,
        requester_user_id,
        followers_crud.get_all_followers_by_user_id,
        followers_crud.count_followers_by_user_id,
        operator.attrgetter("follower_id"),
        db,
        page_number=page_number,
        num_records=num_records,
        accepted_only=accepted_only,
    )


def list_following(
    target_user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_NUM_RECORDS,
    accepted_only: bool = False,
) -> followers_schema.FollowRelationshipPage:
    """Return one page of who the target follows with the matching total.

    Args:
        target_user_id: The user whose following list to return.
        requester_user_id: The authenticated requester.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.
        accepted_only: Exclude pending follow requests when True.

    Returns:
        The page envelope. ``total`` counts every followee matching the same
        filter, not just this page.

    Raises:
        AccessConcealedError: When the requester may not view this network;
            answered like a missing user.
    """
    return _list_network(
        target_user_id,
        requester_user_id,
        followers_crud.get_all_following_by_user_id,
        followers_crud.count_following_by_user_id,
        operator.attrgetter("followee_id"),
        db,
        page_number=page_number,
        num_records=num_records,
        accepted_only=accepted_only,
    )


def get_profile_follow_counts(
    target_user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
) -> followers_contracts.ProfileFollowCounts | None:
    """Return accepted network counts, or None when the viewer cannot see the network.

    Args:
        target_user_id: The profile owner whose network to count.
        requester_user_id: The authenticated viewer.
        db: Database session.

    Returns:
        Both accepted relationship counts, or None when the network is private to this viewer.
    """
    if not _requester_may_view_network(target_user_id, requester_user_id, db):
        return None
    return followers_contracts.ProfileFollowCounts(
        followers=followers_crud.count_followers_by_user_id(target_user_id, db, accepted_only=True),
        following=followers_crud.count_following_by_user_id(target_user_id, db, accepted_only=True),
    )


def list_pending_requests(
    requester_user_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_NUM_RECORDS,
) -> followers_schema.FollowRelationshipPage:
    """Return one page of follow requests awaiting the caller's decision.

    Always scoped to the caller: a pending request is private to the two parties,
    so there is no ``target_user_id`` to pass and therefore nothing to probe.

    Args:
        requester_user_id: The authenticated caller.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page envelope, with the profile of each requester.
    """
    items = followers_crud.get_pending_requests_for_user_id(
        requester_user_id, db, page_number=page_number, num_records=num_records
    )
    total = followers_crud.count_pending_requests_for_user_id(requester_user_id, db)
    page = followers_schema.FollowRelationshipPage.build(items, total, page_number, num_records)
    return _with_profiles(page, operator.attrgetter("follower_id"), db)


def reject_follow_request(requester_user_id: uuid.UUID, follower_id: uuid.UUID, db: Session) -> None:
    """Decline a pending follow request addressed to the caller and publish ``follower.request_removed``.

    Records the decline, so the requester cannot ask the caller again for
    :data:`~modules.followers.constants.FOLLOW_REQUEST_COOLDOWN`.

    Distinct from :func:`delete_relationship`, which severs an already-accepted
    relationship. Both delete the same row, but only one of them is a decision
    the requester never had granted — so this one is scoped to ``PENDING``, and
    an accepted follower is removed through the relationship route instead of
    silently through here.

    Args:
        requester_user_id: The authenticated user declining the request.
        follower_id: The user whose pending request is declined.
        db: Database session.

    Raises:
        NotFoundError: When no pending request from that user exists.
    """
    followers_crud.delete_follower(follower_id, requester_user_id, db, status=followers_constants.FollowStatus.PENDING)
    followers_crud.record_decline(follower_id, requester_user_id, datetime.now(UTC), db)
    followers_event_publishers.publish_follower_request_removed(
        follower_id, requester_user_id, db, commit=db.commit, source="api:reject_follow_request"
    )
    logger.info(
        "Follow request rejected",
        extra=core_logger.context(requester_user_id=requester_user_id, follower_id=follower_id),
    )


def delete_relationship(
    followee_id: uuid.UUID, follower_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session
) -> None:
    """Delete a follow relationship on behalf of either party.

    One operation serves unfollow and remove-follower: the row is the same and
    the direction is explicit in the arguments, so the only difference is which
    of the two parties asked.

    Args:
        followee_id: The user being followed.
        follower_id: The user doing the following.
        requester_user_id: The authenticated caller, who must be one of the two.
        db: Database session.

    Publishes ``follower.request_removed`` when the deleted row was still a pending request, records a
    decline when the followee removed it, and stages a ``followers.follow.remove`` audit row when it was
    an accepted relationship.

    Raises:
        AccessConcealedError: When the caller is not part of the relationship; answered as a
            missing relationship so it does not confirm one exists.
    """
    if requester_user_id not in (followee_id, follower_id):
        logger.warning(
            "Blocked an attempt to delete a follow relationship the caller is not part of",
            extra=core_logger.context(
                requester_user_id=requester_user_id, followee_id=followee_id, follower_id=follower_id
            ),
        )
        raise core_exceptions.AccessConcealedError("Follow relationship not found")
    deleted_status = followers_crud.delete_follower(follower_id, followee_id, db)
    # Only an accepted relationship granted access; a pending request taken back never did.
    if deleted_status == followers_constants.FollowStatus.ACCEPTED:
        jasil_audit.stage(
            db,
            followers_audit_actions.FOLLOW_REMOVE,
            target_type="user",
            target_id=str(follower_id),
            target_owner_id=str(followee_id),
        )
    # Only a request that was still pending has a notification to take back.
    if deleted_status == followers_constants.FollowStatus.PENDING:
        # The followee removing a pending request is a decline, whichever route did it.
        if requester_user_id == followee_id:
            followers_crud.record_decline(follower_id, followee_id, datetime.now(UTC), db)
        followers_event_publishers.publish_follower_request_removed(
            follower_id, followee_id, db, commit=db.commit, source="api:delete_follow_relationship"
        )
    else:
        db.commit()
    logger.info(
        "Deleted a follow relationship",
        extra=core_logger.context(
            requester_user_id=requester_user_id, followee_id=followee_id, follower_id=follower_id
        ),
    )


def get_user_relationship(
    other_user_id: uuid.UUID, requester_user_id: uuid.UUID, db: Session
) -> followers_schema.RelationshipRead:
    """Return the authenticated user's relationship with another user (both directions).

    Only ever reports relationships the requester is part of — their outgoing
    follow of ``other_user_id`` and ``other_user_id``'s incoming follow of them —
    so there is no way to probe arbitrary pairs.

    Args:
        other_user_id: The other user in the relationship.
        requester_user_id: The authenticated requester.
        db: Database session.

    Returns:
        The requester's outgoing and incoming follow relationships with the other
        user (either may be None), and whether the requester blocked the other user.
    """
    outgoing = followers_crud.get_follower_for_user_id_and_target_user_id(requester_user_id, other_user_id, db)
    incoming = followers_crud.get_follower_for_user_id_and_target_user_id(other_user_id, requester_user_id, db)
    return followers_schema.RelationshipRead(
        outgoing=outgoing,
        incoming=incoming,
        is_blocked=followers_crud.is_blocked(requester_user_id, other_user_id, db),
    )


def _ensure_cooldown_over(requester_user_id: uuid.UUID, target_user_id: uuid.UUID, db: Session) -> None:
    """Refuse a request while the target's decline of the requester is recent.

    Args:
        requester_user_id: The user requesting to follow.
        target_user_id: The user who may have declined an earlier request.
        db: Database session.

    Raises:
        TooManyRequestsError: When the cooldown has not ended; ``retry_at`` is when it does.
    """
    declined_at = followers_crud.get_last_decline_at(requester_user_id, target_user_id, db)
    if declined_at is None:
        return
    retry_at = declined_at + followers_constants.FOLLOW_REQUEST_COOLDOWN
    if retry_at > datetime.now(UTC):
        logger.debug(
            "Refused a follow request: the target declined an earlier one recently",
            extra=core_logger.context(requester_user_id=requester_user_id, target_user_id=target_user_id),
        )
        raise core_exceptions.TooManyRequestsError(
            "This user declined an earlier follow request; try again later",
            scope=core_exceptions.TooManyRequestsScope.FOLLOW_REQUEST,
            retry_at=retry_at,
        )


def follow_user(
    requester_user_id: uuid.UUID, target_user_id: uuid.UUID, db: Session
) -> followers_schema.FollowRelationshipRead:
    """Create a follow request and publish ``follower.requested``.

    The CRUD row write is the source of truth; the notification is produced by the
    ``follower.requested`` subscriber reacting to the published event, so the
    request succeeds even if notification delivery later fails.

    Args:
        requester_user_id: The authenticated user requesting to follow.
        target_user_id: The user to follow.
        db: Database session.

    Returns:
        The newly created follow relationship as a DTO.

    Raises:
        InvalidInputError: If the requester targets themselves.
        NotFoundError: If the target user does not exist, is inactive or awaits approval, or has blocked
            the requester. The answer is the same for all four, so a follow reveals nothing about hidden
            accounts or blocks.
        TooManyRequestsError: If the target declined a request from the requester less than
            :data:`~modules.followers.constants.FOLLOW_REQUEST_COOLDOWN` ago; ``retry_at`` is when it ends.
        ConflictError: If the requester blocked the target, the relationship already exists or the target
            already has the maximum pending requests.
    """
    if requester_user_id == target_user_id:
        # Prevent self-follow, which would otherwise pollute counts and
        # notifications.
        raise core_exceptions.InvalidInputError("Cannot follow yourself")

    # Checked before the pending cap, so a hidden account answers not found, never "too many pending".
    users_integration.get_public_profile(target_user_id, db)
    # A block between the two users takes this same lock, so the block checks below hold until the insert commits.
    followers_crud.lock_pending_requests(target_user_id, db)
    if followers_crud.is_blocked(target_user_id, requester_user_id, db):
        raise core_exceptions.NotFoundError("User not found")
    if followers_crud.is_blocked(requester_user_id, target_user_id, db):
        # The requester blocked the target themselves, so saying so discloses nothing.
        raise core_exceptions.ConflictError("Unblock this user first")
    _ensure_cooldown_over(requester_user_id, target_user_id, db)
    if (
        followers_crud.count_pending_requests_for_user_id(target_user_id, db)
        >= followers_constants.MAX_PENDING_REQUESTS
    ):
        logger.debug(
            "Refused a follow request: the target has too many pending",
            extra=core_logger.context(requester_user_id=requester_user_id, target_user_id=target_user_id),
        )
        raise core_exceptions.ConflictError("This user has too many pending follow requests")
    follower = followers_crud.create_follower(requester_user_id, target_user_id, db)
    followers_event_publishers.publish_follower_requested(requester_user_id, target_user_id, db, commit=db.commit)
    logger.info(
        "Follow requested",
        extra=core_logger.context(requester_user_id=requester_user_id, target_user_id=target_user_id),
    )
    return follower


def accept_follow_request(
    requester_user_id: uuid.UUID,
    follower_id: uuid.UUID,
    db: Session,
) -> followers_schema.FollowRelationshipRead:
    """Accept a pending follow request and publish ``follower.accepted``.

    Args:
        requester_user_id: The authenticated user accepting the request.
        follower_id: The user whose pending request is being accepted.
        db: Database session.

    Returns:
        The accepted relationship, read back after the flush.

    Raises:
        ConflictError: When the requester already follows the maximum number of users.
        NotFoundError: When no pending request from that user exists.
    """
    followers_crud.lock_accepted_followees(follower_id, db)
    if (
        followers_crud.count_following_by_user_id(follower_id, db, accepted_only=True)
        >= followers_constants.MAX_ACCEPTED_FOLLOWEES
    ):
        logger.debug(
            "Refused a follow acceptance: the follower follows too many users",
            extra=core_logger.context(requester_user_id=requester_user_id, follower_id=follower_id),
        )
        raise core_exceptions.ConflictError("This user already follows the maximum number of users")
    relationship = followers_crud.accept_follower(requester_user_id, follower_id, db)
    jasil_audit.stage(
        db,
        followers_audit_actions.FOLLOW_ACCEPT,
        target_type="user",
        target_id=str(follower_id),
        target_owner_id=str(requester_user_id),
    )
    followers_event_publishers.publish_follower_accepted(requester_user_id, follower_id, db, commit=db.commit)
    logger.info(
        "Follow request accepted",
        extra=core_logger.context(requester_user_id=requester_user_id, follower_id=follower_id),
    )
    return relationship


def block_user(blocker_id: uuid.UUID, blocked_id: uuid.UUID, db: Session) -> None:
    """Block a user: end every follow between the two and refuse the blocked user's future requests.

    Every like and comment between the two is deleted, in both directions, in the block's transaction. The
    installed cleaners run on every call, so blocking again repairs any leftovers.

    The answer is the same for a user that does not exist, so the route cannot be used to look users up.
    Nothing tells the blocked user: only a pending request is taken back, as when it is withdrawn.
    Blocking again writes no audit row.

    Args:
        blocker_id: The user who blocks.
        blocked_id: The user to block; must differ from the blocker (the route checks it).
        db: Database session.
    """
    if users_integration.get_user(blocked_id, db) is None:
        return
    # A follow in either direction takes the addressee's lock; holding both makes a follow either commit before the
    # block (and be removed by it) or see the block. A like or comment between the two takes the pair's lock, for the
    # same reason. Every block takes them in one order, both pending locks sorted by user and then the pair lock, so
    # two blocks cannot deadlock; a follow and an interaction each take only one of them.
    for user_id in sorted((blocker_id, blocked_id), key=str):
        followers_crud.lock_pending_requests(user_id, db)
    followers_crud.lock_pair(blocker_id, blocked_id, db)
    created = followers_crud.create_block(blocker_id, blocked_id, db)
    removed = followers_crud.delete_follows_between(blocker_id, blocked_id, db)
    cleaners = followers_contributor_registry.cleaners()
    cleaners.interactions(blocker_id, blocked_id, db)
    cleaners.interaction_notifications(blocker_id, blocked_id, db)
    if created:
        jasil_audit.stage(
            db,
            followers_audit_actions.BLOCK_ADD,
            target_type="user",
            target_id=str(blocked_id),
            target_owner_id=str(blocker_id),
        )
    pending = [row for row in removed if row.status == followers_constants.FollowStatus.PENDING]
    if not pending:
        db.commit()
    for row in pending:
        followers_event_publishers.publish_follower_request_removed(
            row.follower_id, row.followee_id, db, commit=db.commit, source="api:block_user"
        )
    logger.info(
        "Blocked a user",
        extra=core_logger.context(blocker_id=blocker_id, blocked_id=blocked_id, created=created),
    )


def unblock_user(blocker_id: uuid.UUID, blocked_id: uuid.UUID, db: Session) -> None:
    """Remove a block.

    Args:
        blocker_id: The user who blocked.
        blocked_id: The user to unblock.
        db: Database session.

    Raises:
        NotFoundError: When the user has not blocked that user.
    """
    followers_crud.delete_block(blocker_id, blocked_id, db)
    jasil_audit.stage(
        db,
        followers_audit_actions.BLOCK_REMOVE,
        target_type="user",
        target_id=str(blocked_id),
        target_owner_id=str(blocker_id),
    )
    db.commit()
    logger.info("Unblocked a user", extra=core_logger.context(blocker_id=blocker_id, blocked_id=blocked_id))


def list_blocked_users(
    blocker_id: uuid.UUID,
    db: Session,
    *,
    page_number: int = 1,
    num_records: int = core_pagination.DEFAULT_NUM_RECORDS,
) -> users_schema.UserPublicPage:
    """Return one page of the users the caller blocked, newest block first.

    A blocked user who is inactive or awaiting approval has no public profile, so the list leaves them out
    and ``total`` does not count them.

    Args:
        blocker_id: The user who blocked.
        db: Database session.
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The page of public profiles.
    """
    visible = users_integration.select_publicly_visible_user_ids()
    total = followers_crud.count_blocked_users(blocker_id, visible, db)
    blocked_ids = followers_crud.list_blocked_user_ids(
        blocker_id, visible, db, limit=num_records, offset=core_pagination.page_offset(page_number, num_records)
    )
    profiles = users_integration.list_public_profiles(blocked_ids, db)
    items = [profiles[user_id] for user_id in blocked_ids if user_id in profiles]
    return users_schema.UserPublicPage.build(items, total, page_number, num_records)
