"""Merge a user's activities of one effort that were stored apart before v0.22 matched recordings at ingestion.

v0.22 attaches a recording of an effort the owner already has to the activity they have. Two recordings stored before
it (a device file and a GPX upload of one run, or a duplicate stored hidden) stay two activities, so this merges each
such pair once: the activity with the better source is kept and takes the other's sources, the owner-filled fields
it lacks and its media, and the other is deleted. A pair whose owner-filled fields hold different values is not
merged, so nothing the owner wrote is lost. The legs of a multisport activity are deleted with it: the kept leg each
is a recording of, or the kept activity, takes its texts and media.

A pair is merged in steps that hold no session across a storage call: its media is planned, the blobs are copied to
keys under the kept activity, then one transaction under the owner's matching lock moves the media records and merges
the activities, only while both are still as planned.
"""

import uuid
from collections import Counter
from dataclasses import dataclass
from enum import StrEnum

import jasil.providers as platform_providers

import core.database as core_database
import core.logger as core_logger
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_media.integration_service as activity_media_integration

logger = core_logger.get_logger(__name__)

#: The caller recorded on the events a merge publishes.
_EVENT_SOURCE = "migration:activity_merge"
#: How many times a pair that changed while it merged is planned and tried, before it is left apart.
_CHANGED_ATTEMPTS = 3


class _PairOutcome(StrEnum):
    """What merging one planned pair did."""

    MERGED = "merged"
    #: A media record's key is not in the layout a move can address.
    UNMOVABLE = "unmovable"
    #: The pair changed since it was planned: an activity is gone, or its media or fields changed.
    CHANGED = "changed"


@dataclass
class MergeCounts:
    """What merging a user's activities of one effort did.

    Attributes:
        merged: Activities merged into another of their effort, and deleted.
        conflicts: Pairs left apart because an owner-filled field holds a different value in each, or could not hold
            the texts of their legs together.
        unmovable: Pairs left apart because a media record could not be moved.
        changed: Pairs left apart because they changed each time they were tried.
    """

    merged: int = 0
    conflicts: int = 0
    unmovable: int = 0
    changed: int = 0


def merge_same_efforts(user_id: uuid.UUID, storage: platform_providers.StorageProvider) -> MergeCounts:
    """Merge every pair of a user's activities that are of one effort, until no pair is left to merge.

    The pairs are planned again after each round that merged one, so an effort recorded more than twice ends as one
    activity. A pair that changed while it merged is planned and tried again, :data:`_CHANGED_ATTEMPTS` times in all;
    any other pair that is not merged is not tried again in this call. A conflict is counted once, while both of its
    activities are left.

    Args:
        user_id: The owner.
        storage: The blob-storage provider the media is stored in.

    Returns:
        What was done.
    """
    counts = MergeCounts()
    tried: set[tuple[uuid.UUID, uuid.UUID]] = set()
    conflicting: set[tuple[uuid.UUID, uuid.UUID]] = set()
    attempts: Counter[tuple[uuid.UUID, uuid.UUID]] = Counter()
    while True:
        with core_database.SessionLocal() as db:
            plans = [plan for plan in activity_integration.plan_merges(user_id, db) if _pair(plan) not in tried]
        plan_again = False
        for plan in plans:
            pair = _pair(plan)
            tried.add(pair)
            if plan.conflicts:
                conflicting.add(pair)
                logger.debug(
                    "Two activities of one effort were not merged: what the owner wrote in each cannot be kept",
                    extra=_plan_context(plan, user_id, fields=list(plan.conflicts)),
                )
                continue
            outcome = _merge_pair(plan, user_id, storage)
            if outcome is _PairOutcome.MERGED:
                counts.merged += 1
                plan_again = True
                conflicting = {other for other in conflicting if plan.merged_id not in other}
            elif outcome is _PairOutcome.UNMOVABLE:
                counts.unmovable += 1
                logger.debug(
                    "Two activities of one effort were not merged: a media record cannot be moved",
                    extra=_plan_context(plan, user_id),
                )
            else:
                attempts[pair] += 1
                if attempts[pair] < _CHANGED_ATTEMPTS:
                    tried.discard(pair)
                    plan_again = True
                else:
                    counts.changed += 1
                    logger.debug(
                        "Two activities of one effort were not merged: they changed each time they were tried",
                        extra=_plan_context(plan, user_id, attempts=attempts[pair]),
                    )
        if not plan_again:
            counts.conflicts = len(conflicting)
            if counts.conflicts or counts.unmovable or counts.changed:
                logger.warning(
                    "Activities of one effort were left apart",
                    extra=core_logger.context(
                        console=True,
                        user_id=user_id,
                        conflicts=counts.conflicts,
                        unmovable=counts.unmovable,
                        changed=counts.changed,
                    ),
                )
            return counts


def _pair(plan: activity_contracts.MergePlan) -> tuple[uuid.UUID, uuid.UUID]:
    return plan.kept_id, plan.merged_id


def _plan_context(plan: activity_contracts.MergePlan, user_id: uuid.UUID, **fields: object) -> dict[str, object]:
    """Return the log context of a pair."""
    return core_logger.context(
        {"kept_activity_id": plan.kept_id, "merged_activity_id": plan.merged_id, "user_id": user_id, **fields}
    )


def _merge_pair(
    plan: activity_contracts.MergePlan, user_id: uuid.UUID, storage: platform_providers.StorageProvider
) -> _PairOutcome:
    """Merge one planned pair: move its media and its sources to the kept activity, and delete the other.

    Args:
        plan: The pair, with no conflict.
        user_id: The owner.
        storage: The blob-storage provider the media is stored in.

    Returns:
        What was done.
    """
    destinations = {plan.merged_id: plan.kept_id, **{leg.leg_id: leg.into_id for leg in plan.legs}}
    with core_database.SessionLocal() as db:
        moves = activity_media_integration.plan_media_moves(destinations, db)
    if moves is None:
        return _PairOutcome.UNMOVABLE
    activity_media_integration.copy_media_blobs(moves, storage)
    with core_database.SessionLocal() as db:
        activity_integration.lock_user_matching(user_id, db)
        # What is deleted is locked before its media is checked, so no record is added to it until it is gone.
        if (
            activity_integration.lock_merge(plan, user_id, db)
            and activity_media_integration.move_media(destinations, moves, db)
            and activity_integration.merge_activities(plan, user_id, db, source=_EVENT_SOURCE)
        ):
            db.commit()
            logger.debug(
                "Merged an activity into another of its effort",
                extra=core_logger.context(
                    kept_activity_id=plan.kept_id, merged_activity_id=plan.merged_id, user_id=user_id
                ),
            )
            return _PairOutcome.MERGED
        db.rollback()
    return _PairOutcome.CHANGED
