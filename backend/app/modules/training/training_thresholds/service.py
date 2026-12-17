"""Application logic for training thresholds.

Owns the commit for the user's own requests, the rule that a value is not dated in the future, and the
effective value of a threshold: the recorded one, entered or detected from the athlete's activities, or one
measured or estimated for an athlete with none.

A detected value is derived from the athlete's activities, so a client can neither change nor delete it. A value
the athlete enters overrides the detected ones it covers: recording one, or moving it to another date, deletes the
detected values on or after its date in its scope. Recording, moving or deleting one publishes
``training_thresholds.entered_changed`` for the detection to run again, which detects again the values a deleted or
later-dated one no longer covers. Every write takes the user's thresholds lock, which the detection takes too.
"""

import uuid
from datetime import date, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

import core.etag as core_etag
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import modules.health.health_sleep.integration_service as health_sleep_integration
import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_thresholds.contracts as training_thresholds_contracts
import modules.training.training_thresholds.crud as training_thresholds_crud
import modules.training.training_thresholds.estimates as training_thresholds_estimates
import modules.training.training_thresholds.event_publishers as training_thresholds_event_publishers
import modules.training.training_thresholds.schema as training_thresholds_schema
import modules.users.users.integration_service as users_integration
import modules.users.users_profile.contracts as users_profile_contracts

logger = core_logger.get_logger(__name__)


def _require_not_future(user_id: uuid.UUID, effective_from: date | None, db: Session) -> None:
    """Refuse a date after the user's local today.

    Args:
        user_id: The athlete.
        effective_from: The date sent, or ``None`` when none was sent.
        db: Database session.

    Raises:
        InvalidInputError: If the date is after the user's local today.
    """
    if effective_from is not None and effective_from > users_integration.local_today(user_id, db):
        raise core_exceptions.InvalidInputError("A threshold cannot be dated in the future")


def _refuse_detected(stored: training_thresholds_schema.TrainingThresholdRead) -> None:
    """Refuse to change or delete a value detected from an activity.

    Args:
        stored: The stored value.

    Raises:
        ConflictError: If the value was detected.
    """
    if stored.source == training_thresholds_constants.ThresholdSource.DETECTED:
        raise core_exceptions.ConflictError("A detected threshold cannot be changed; record your own value instead")


def list_thresholds(
    user_id: uuid.UUID,
    page: core_pagination.PageParams,
    db: Session,
    metric: training_thresholds_constants.ThresholdMetric | None = None,
) -> training_thresholds_schema.TrainingThresholdPage:
    """List one page of a user's threshold values, optionally of one metric.

    Args:
        user_id: The user whose values to list.
        page: The requested window.
        db: Database session.
        metric: Optional filter by metric.

    Returns:
        The page of values.
    """
    items = training_thresholds_crud.get_thresholds_page(
        user_id, db, metric, limit=page.num_records, offset=page.offset
    )
    total = training_thresholds_crud.count_thresholds(user_id, db, metric)
    return training_thresholds_schema.TrainingThresholdPage.build(items, total, page.page_number, page.num_records)


def get_threshold(
    user_id: uuid.UUID, threshold_id: uuid.UUID, db: Session
) -> training_thresholds_schema.TrainingThresholdRead:
    """Return one of a user's threshold values.

    Args:
        user_id: The user who owns the value.
        threshold_id: The value to fetch.
        db: Database session.

    Returns:
        The value.

    Raises:
        NotFoundError: If the user has no such value.
    """
    return training_thresholds_crud.get_threshold(user_id, threshold_id, db)


def create_threshold(
    user_id: uuid.UUID, data: training_thresholds_schema.TrainingThresholdCreate, db: Session
) -> training_thresholds_schema.TrainingThresholdRead:
    """Record a threshold value for a user, replacing the detected values it overrides, and commit.

    Args:
        user_id: The user the value belongs to.
        data: The value to record.
        db: Database session.

    Returns:
        The created value.

    Raises:
        InvalidInputError: If the value is dated after the user's local today.
        ConflictError: If the user already has a value for this threshold, sport and date.
    """
    _require_not_future(user_id, data.effective_from, db)
    training_thresholds_crud.lock_user_thresholds(user_id, db)
    training_thresholds_crud.delete_detected_from(user_id, data.metric, data.sport, data.effective_from, db)
    created = training_thresholds_crud.create_threshold(user_id, data, db)
    training_thresholds_event_publishers.publish_entered_changed(user_id, db)
    db.commit()
    logger.info("Training threshold created", extra=core_logger.context(user_id=user_id, threshold_id=created.id))
    return created


def update_threshold(
    user_id: uuid.UUID,
    threshold_id: uuid.UUID,
    data: training_thresholds_schema.TrainingThresholdUpdate,
    db: Session,
    *,
    if_match: str,
) -> training_thresholds_schema.TrainingThresholdRead:
    """Change a user's entered threshold value and commit.

    The precondition is checked before the body is validated, so a stale ``If-Match`` answers 412 whatever the
    body holds. A new date deletes the detected values on or after it that the value now overrides and publishes
    ``training_thresholds.entered_changed``; a new value alone does neither, as the detection reads only the dates
    of the entered values.

    Args:
        user_id: The user who owns the value.
        threshold_id: The value to change.
        data: The fields to change.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated value.

    Raises:
        NotFoundError: If the user has no such value.
        PreconditionFailedError: If the value changed since the client read it.
        InvalidInputError: If the new value is outside its metric's bounds, or the new date is after the
            user's local today.
        ConflictError: If the value was detected, or the new date matches another of the user's values for
            the threshold and sport.
    """
    training_thresholds_crud.lock_user_thresholds(user_id, db)
    stored = training_thresholds_crud.get_threshold(user_id, threshold_id, db)
    core_etag.require_if_match(if_match, stored.version, "training threshold")
    _refuse_detected(stored)
    if data.value is not None:
        try:
            training_thresholds_schema.check_value(stored.metric, data.value)
        except ValueError as err:
            raise core_exceptions.InvalidInputError(str(err)) from err
    _require_not_future(user_id, data.effective_from, db)
    with core_etag.refuse_stale_write(
        db,
        "training threshold",
        lambda: training_thresholds_crud.threshold_exists(user_id, threshold_id, db),
        "Training threshold not found",
    ):
        moved_to = data.effective_from if data.effective_from != stored.effective_from else None
        if moved_to is not None:
            training_thresholds_crud.delete_detected_from(user_id, stored.metric, stored.sport, moved_to, db)
        updated = training_thresholds_crud.update_threshold(user_id, threshold_id, data, db, if_match=if_match)
        if moved_to is not None:
            training_thresholds_event_publishers.publish_entered_changed(user_id, db)
        db.commit()
    logger.info("Training threshold updated", extra=core_logger.context(user_id=user_id, threshold_id=threshold_id))
    return updated


def delete_threshold(user_id: uuid.UUID, threshold_id: uuid.UUID, db: Session, *, if_match: str) -> None:
    """Delete a user's entered threshold value and commit.

    Args:
        user_id: The user who owns the value.
        threshold_id: The value to delete.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Raises:
        NotFoundError: If the user has no such value.
        PreconditionFailedError: If the value changed since the client read it.
        ConflictError: If the value was detected.
    """
    training_thresholds_crud.lock_user_thresholds(user_id, db)
    stored = training_thresholds_crud.get_threshold(user_id, threshold_id, db)
    core_etag.require_if_match(if_match, stored.version, "training threshold")
    _refuse_detected(stored)
    with core_etag.refuse_stale_write(
        db,
        "training threshold",
        lambda: training_thresholds_crud.threshold_exists(user_id, threshold_id, db),
        "Training threshold not found",
    ):
        training_thresholds_crud.delete_threshold(user_id, threshold_id, db, if_match=if_match)
        training_thresholds_event_publishers.publish_entered_changed(user_id, db)
        db.commit()
    logger.info("Training threshold deleted", extra=core_logger.context(user_id=user_id, threshold_id=threshold_id))


def effective_threshold(
    user_id: uuid.UUID,
    metric: training_thresholds_constants.ThresholdMetric,
    sport: training_thresholds_constants.TrainingSport | None,
    on_date: date,
    db: Session,
) -> training_thresholds_contracts.ResolvedThreshold | None:
    """Return a threshold in force on a date, recorded, measured or estimated, and where it came from.

    A recorded value, entered or detected from the athlete's activities, wins. Without one, the resting
    heart rate is the median of the recent nights' and the max heart rate is ``220 - age`` on the date; no other
    threshold has a fallback.

    Args:
        user_id: The athlete.
        metric: The threshold.
        sport: The sport, or ``None`` for the value for all sports.
        on_date: The local date.
        db: Database session.

    Returns:
        The value and its source, or ``None`` when none is known.
    """
    recorded = training_thresholds_crud.resolve_recorded(user_id, metric, sport, on_date, db)
    if recorded is not None:
        return training_thresholds_contracts.ResolvedThreshold(
            value=float(recorded.value),
            source=training_thresholds_constants.ThresholdSource(recorded.source),
            as_of=recorded.effective_from,
        )
    if metric is training_thresholds_constants.ThresholdMetric.RESTING_HR:
        return _measured_resting_hr(user_id, on_date, db)
    if metric is training_thresholds_constants.ThresholdMetric.MAX_HR:
        return _estimated_max_hr(user_id, on_date, db)
    return None


def _measured_resting_hr(
    user_id: uuid.UUID, on_date: date, db: Session
) -> training_thresholds_contracts.ResolvedThreshold | None:
    """Return the median resting heart rate of the nights up to a date, when there are enough of them.

    Args:
        user_id: The athlete.
        on_date: The last night counted.
        db: Database session.

    Returns:
        The measured value, or ``None`` when fewer nights than the minimum have one.
    """
    window_start = on_date - timedelta(days=training_thresholds_constants.MEASURED_RESTING_HR_WINDOW_DAYS - 1)
    stats = health_sleep_integration.get_resting_heart_rate_stats(user_id, window_start, on_date, db)
    if stats is None or stats.nights < training_thresholds_constants.MEASURED_RESTING_HR_MIN_NIGHTS:
        return None
    return training_thresholds_contracts.ResolvedThreshold(
        value=stats.median,
        source=training_thresholds_constants.ThresholdSource.MEASURED,
        as_of=stats.latest_date,
    )


def _estimated_max_hr(
    user_id: uuid.UUID, on_date: date, db: Session
) -> training_thresholds_contracts.ResolvedThreshold | None:
    """Return ``220 - age`` on a date, when the athlete's birthdate is known.

    Args:
        user_id: The athlete.
        on_date: The date to take the age on.
        db: Database session.

    Returns:
        The estimate, or ``None`` without a birthdate.
    """
    user = users_integration.get_user(user_id, db)
    if user is None or user.birthdate is None:
        return None
    return training_thresholds_contracts.ResolvedThreshold(
        value=float(training_thresholds_estimates.estimate_max_hr(user.birthdate, on_date)),
        source=training_thresholds_constants.ThresholdSource.ESTIMATED,
        as_of=on_date,
    )


def effective_thresholds(
    user_id: uuid.UUID,
    sport: training_thresholds_constants.TrainingSport | None,
    on_date: date | None,
    db: Session,
) -> training_thresholds_schema.TrainingThresholdsEffectiveRead:
    """Return every threshold in force for the athlete on a date and sport.

    Args:
        user_id: The athlete.
        sport: The sport, or ``None`` for the values for all sports.
        on_date: The local date; the athlete's today when ``None``.
        db: Database session.

    Returns:
        One entry per metric, null where none is known.

    Raises:
        InvalidInputError: If the date is after the athlete's local today.
    """
    _require_not_future(user_id, on_date, db)
    day = on_date or users_integration.local_today(user_id, db)
    values: dict[str, training_thresholds_schema.EffectiveThresholdRead | None] = {}
    for metric in training_thresholds_constants.ThresholdMetric:
        resolved = effective_threshold(user_id, metric, sport, day, db)
        values[metric.value] = (
            training_thresholds_schema.EffectiveThresholdRead(
                value=resolved.value, source=resolved.source, as_of=resolved.as_of
            )
            if resolved
            else None
        )
    return training_thresholds_schema.TrainingThresholdsEffectiveRead(date=day, sport=sport, **values)


def export_profile_section(ctx: users_profile_contracts.ProfileExportContext) -> None:
    """Write the athlete's threshold values to the profile archive.

    Args:
        ctx: The export context.
    """
    ctx.archive.write_json(
        training_thresholds_constants.PROFILE_ARCHIVE_PATH,
        training_thresholds_crud.list_thresholds(ctx.user_id, ctx.db),
    )


def restore_profile_section(ctx: users_profile_contracts.ProfileImportContext) -> None:
    """Stage the threshold values of a profile archive.

    An archive from before v0.23 has no thresholds entry; its user entry may carry the max heart rate the
    profile held then, which becomes a value for all sports dated at the account's creation, as the v0.23
    migration dated it. A record the API would refuse (invalid, dated after the user's local today, or a
    duplicate of a value the account has) is skipped, and so is a detected one: detected values come from the
    activities, which detect them again. A record without a source is an entered one. The account's detected
    values that a restored one overrides, in its scope on or after its date, are deleted, as recording a value would.

    Args:
        ctx: The import context.
    """
    if training_thresholds_constants.PROFILE_ARCHIVE_PATH in ctx.archive.names:
        records = ctx.archive.load_json(training_thresholds_constants.PROFILE_ARCHIVE_PATH)
    else:
        records = _legacy_max_hr_records(ctx)
    training_thresholds_crud.lock_user_thresholds(ctx.user_id, ctx.db)
    staged = 0
    editable = training_thresholds_schema.TrainingThresholdCreate.model_fields
    today = users_integration.local_today(ctx.user_id, ctx.db)
    for archived in records:
        if archived.get("source") == training_thresholds_constants.ThresholdSource.DETECTED:
            continue
        fields = {key: value for key, value in archived.items() if key in editable}
        try:
            threshold = training_thresholds_schema.TrainingThresholdCreate.model_validate(fields)
        except ValidationError:
            logger.warning("Skipped an invalid training threshold")
            continue
        if threshold.effective_from > today:
            logger.warning("Skipped a training threshold dated in the future")
            continue
        try:
            with ctx.db.begin_nested():
                training_thresholds_crud.delete_detected_from(
                    ctx.user_id, threshold.metric, threshold.sport, threshold.effective_from, ctx.db
                )
                training_thresholds_crud.create_threshold(ctx.user_id, threshold, ctx.db)
        except core_exceptions.ConflictError:
            logger.warning("Skipped a training threshold the account already has")
            continue
        staged += 1
    ctx.counts[training_thresholds_constants.PROFILE_SECTION_KEY] = staged
    logger.debug("Imported training thresholds", extra=core_logger.context(count=staged))


def _legacy_max_hr_records(ctx: users_profile_contracts.ProfileImportContext) -> list[dict[str, Any]]:
    """Turn the max heart rate an archive from before v0.23 kept on the user into a threshold record.

    Args:
        ctx: The import context.

    Returns:
        One max heart rate record for all sports, effective from the account's creation date, or none when the
        archive has no max heart rate.
    """
    users = ctx.archive.load_json(training_thresholds_constants.LEGACY_PROFILE_USER_PATH)
    max_heart_rate = users[0].get("max_heart_rate") if users else None
    if not isinstance(max_heart_rate, int) or isinstance(max_heart_rate, bool):
        return []
    return [
        {
            "metric": training_thresholds_constants.ThresholdMetric.MAX_HR.value,
            "sport": None,
            "value": max_heart_rate,
            "effective_from": users_integration.get_created_date(ctx.user_id, ctx.db).isoformat(),
        }
    ]
