"""Settle a user's detected training thresholds: replay their activities and store the values the rules give.

Settling is idempotent and reads only stored values, so every trigger runs the same work: a created activity, an
activity that changed sport, was hidden or shown, or was left out of the thresholds or counted again, a change to the
athlete's entered values, and the daily sweep. The sweep is the reconciliation net that also catches a reprocess, a
better source, a profile restore, a merge and a delete, which publish nothing the detection listens to. It also catches
an effort stored after its activity was settled, until when the threshold pace is deduced without it.
"""

import functools
import uuid

import jasil.orm as jasil_orm
from sqlalchemy.orm import Session

import core.logger as core_logger
import core.pagination as core_pagination
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.integration_service as activity_streams_integration
import modules.training.training_load.integration_service as training_load_integration
import modules.training.training_threshold_detection.constants as detection_constants
import modules.training.training_threshold_detection.detection as detection
import modules.training.training_thresholds.integration_service as training_thresholds_integration
import modules.users.users.integration_service as users_integration

logger = core_logger.get_logger(__name__)


def settle_user(user_id: uuid.UUID, db: Session) -> int:
    """Detect a user's thresholds from all their activities and store them in place of the ones stored.

    An activity hidden from everyone, or that its owner leaves out of the thresholds, is not one of them, so a value it
    set goes until it is shown or counted again.

    The user's thresholds lock is taken before the activities and entered values are read, and held until the one
    commit at the end, so neither another settling of the user nor a write of their entered values can interleave
    with the reads, the computation and the write.

    Args:
        user_id: The athlete.
        db: Database session.

    Returns:
        The number of detected values inserted, updated or deleted; 0 when nothing changed or the user is gone.
    """
    user = users_integration.get_user(user_id, db)
    if user is None:
        return 0
    training_thresholds_integration.lock_user_thresholds(user_id, db)
    day_refs: list[activity_contracts.ActivityDayRef] = []
    peaks: dict[uuid.UUID, activity_streams_contracts.ActivityPeaks] = {}
    efforts: dict[uuid.UUID, activity_streams_contracts.TrainingEffort] = {}
    for page in core_pagination.iter_keyset_pages(
        lambda after_id: activity_integration.list_day_refs(
            user_id, db, after_id=after_id, limit=core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE
        ),
        lambda ref: ref.id,
        page_size=core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
    ):
        day_refs.extend(page)
        peaks.update(activity_streams_integration.get_peaks([ref.id for ref in page], db))
        runs = [ref.id for ref in page if ref.activity_type in detection_constants.PACE_DEDUCTION_TYPES]
        efforts.update(training_load_integration.get_current_efforts(runs, db))
    birthdate = user.birthdate
    detected = detection.detect(
        day_refs,
        peaks,
        efforts,
        training_thresholds_integration.list_entered_thresholds(user_id, db),
        users_integration.local_today(user_id, db),
        max_hr_estimate=None
        if birthdate is None
        else functools.partial(training_thresholds_integration.estimate_max_hr, birthdate),
    )
    changed = training_thresholds_integration.replace_detected_thresholds(user_id, detected, db)
    db.commit()
    logger.debug("Settled a user's detected thresholds", extra=core_logger.context(user_id=user_id, changed=changed))
    return changed


def sweep(db: Session) -> int:
    """Settle the detected thresholds of every user who has activities.

    Reconciliation net for the detection subscribers: it reaches an activity whose event was missed, and the effects
    of a reprocess, a better source, a profile restore, a merge or a delete, none of which publish an event the
    detection listens to. A user whose settling fails is rolled back and logged, and the sweep moves on to the next;
    the next sweep tries them again. A database out of reach stops the sweep, as every later user would fail too.

    Args:
        db: Database session.

    Returns:
        The number of detected values inserted, updated or deleted.
    """
    changed = 0
    for owners in core_pagination.iter_keyset_pages(
        lambda after_id: activity_integration.list_activity_owner_ids(
            db, after_id=after_id, limit=core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE
        ),
        lambda user_id: user_id,
        page_size=core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
    ):
        for user_id in owners:
            try:
                changed += settle_user(user_id, db)
            except Exception as err:
                db.rollback()
                if jasil_orm.is_database_unavailable(err):
                    raise
                logger.warning(
                    "Could not settle a user's detected thresholds; the sweep moves on",
                    exc_info=err,
                    extra=core_logger.context(user_id=user_id),
                )
    extra = core_logger.context(changed=changed)
    if changed:
        logger.info("Threshold detection sweep complete", extra=extra)
    else:
        logger.debug("Threshold detection sweep complete", extra=extra)
    return changed
