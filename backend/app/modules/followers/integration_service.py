"""The followers surface other modules may call.

That is the accepted-followee lookup the activities feed and visibility filter are
built on, the profile follow counts, the check that a follow request is still pending,
and the block check a writer on a user's records runs under the lock of the two users'
pair. The follow graph itself stays behind
``service``, which privacy-checks every read.
"""

import uuid

from sqlalchemy.orm import Session

import modules.followers.contracts as followers_contracts
import modules.followers.crud as followers_crud
import modules.followers.service as followers_service


def list_accepted_followee_ids(user_id: uuid.UUID, db: Session) -> list[uuid.UUID]:
    """List the ids of users the given user follows (accepted only).

    The read the activities feed and the non-owner visibility filter are built
    on, so the activities module never touches the followers table itself.

    Memoized for the life of the session by the CRUD layer: one request asks this
    repeatedly — a paginated list resolves it once for the page and again for the
    total, and an activity detail page asks once per child resource through the
    visibility gate.

    Args:
        user_id: The follower whose accepted followees to list.
        db: Database session.

    Returns:
        The accepted followee user ids (empty list if none).
    """
    return followers_crud.list_accepted_followee_ids(user_id, db)


def get_profile_follow_counts(
    target_user_id: uuid.UUID,
    requester_user_id: uuid.UUID,
    db: Session,
) -> followers_contracts.ProfileFollowCounts | None:
    """Return accepted relationship counts when the viewer may see the network.

    Args:
        target_user_id: The profile owner whose network to count.
        requester_user_id: The authenticated viewer.
        db: Database session.

    Returns:
        Both accepted relationship counts, or None when the network is private to this viewer.
    """
    return followers_service.get_profile_follow_counts(target_user_id, requester_user_id, db)


def lock_pending_request(requester_id: uuid.UUID, target_id: uuid.UUID, db: Session) -> bool:
    """Tell whether a follow request is still pending and keep it so until the transaction ends.

    Args:
        requester_id: The user who asked to follow.
        target_id: The user the request is addressed to.
        db: Database session.

    Returns:
        True when the request is pending; False when it was accepted, withdrawn, rejected or removed by a block.
    """
    return followers_crud.lock_pending_request(requester_id, target_id, db)


def lock_pair_and_check_block(owner_id: uuid.UUID, requester_id: uuid.UUID, db: Session) -> bool:
    """Take the lock of the two users' pair, then tell whether either user has blocked the other.

    A block takes the same lock, so a block and a write guarded by this check cannot interleave, and two writes by
    the same requester on the owner's records take turns, so a cap counted before the insert holds. The lock is held
    until the caller's transaction ends: the caller must insert and commit in that same transaction. The owner
    writing on their own records passes their own ID twice.

    Args:
        owner_id: The user whose records the requester wants to write on.
        requester_id: The user who wants to write.
        db: Database session.

    Returns:
        True when a block exists in either direction.
    """
    followers_crud.lock_pair(owner_id, requester_id, db)
    return followers_crud.exists_block_between(owner_id, requester_id, db)
