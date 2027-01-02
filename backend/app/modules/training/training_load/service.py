"""Training load: settle each activity's effort, and compute loads, fitness, fatigue and form from it.

What depends on the activity alone, its effort, is stored as the activity changes. A load is computed from the effort,
the activity's summary and the thresholds in force on the activity's day, so back-dating a threshold changes the loads
it covers. An activity that no method measures gets an estimated load from its active time.

The load of each day is stored too, in all and by activity type, so the daily series reads no activity. A change of
what the loads read (an activity, an effort, a threshold, a night's resting heart rate, the body profile or the
settings) is requested in the user's computation row, and :func:`recompute` replays the user's whole history into the
stored days. Until then the series reads the days from before the change and says it is updating. A user whose days
were never computed, as one with activities stored before v2027.1 whose turn in the data migration has not come, has the
series computed when read. The load of one activity is always computed when read.

The perceived exertion is calibrated against heart rate loads computed from the samples only, which the stored effort
holds. Until an activity's effort is computed, as after a bulk import, or computed again when a version that did not
keep the recorded time stored it, its heart rate load can only come from its average heart rate, so it calibrates
nothing; an estimate of a later activity may then move to another method once the effort is written.
"""

import bisect
import time
import uuid
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import jasil.orm as jasil_orm
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

import core.date_range as core_date_range
import core.etag as core_etag
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.integration_service as activity_streams_integration
import modules.training.training_load.constants as training_load_constants
import modules.training.training_load.contracts as training_load_contracts
import modules.training.training_load.crud as training_load_crud
import modules.training.training_load.event_publishers as training_load_event_publishers
import modules.training.training_load.maths as training_load_maths
import modules.training.training_load.recompute_claim_store as training_load_recompute_claim_store
import modules.training.training_load.schema as training_load_schema
import modules.training.training_thresholds.constants as thresholds_constants
import modules.training.training_thresholds.contracts as thresholds_contracts
import modules.training.training_thresholds.integration_service as thresholds_integration
import modules.users.users.integration_service as users_integration
import modules.users.users.schema as users_schema
import modules.users.users_profile.contracts as users_profile_contracts

logger = core_logger.get_logger(__name__)

_METRIC = thresholds_constants.ThresholdMetric

#: The sports whose load is measured by heart rate before any other method.
type _HeartRateFirst = Collection[thresholds_constants.TrainingSport]

#: A method's result: the load and the intensity factor, ``None`` when its inputs cannot give a load.
type _Result = tuple[float, float | None] | None

type _Measurement = tuple[activity_contracts.TrainingLoadInputs, training_load_contracts.ActivityLoad, _Rated | None]

#: What the usual load is told apart by: the sport, or the type itself without one, so that yoga skips tennis's load.
type _SportKey = thresholds_constants.TrainingSport | activity_constants.ActivityType

#: The load of an activity nothing is served or known of.
_NO_LOAD = training_load_contracts.ActivityLoad(
    load=None,
    intensity=None,
    method=None,
    threshold_metric=None,
    threshold_value=None,
    threshold_source=None,
    missing=(),
)

#: The load of each activity type of each day.
type _LoadsByType = dict[date, dict[activity_constants.ActivityType, float]]


@dataclass(frozen=True)
class _Candidate:
    """A load method whose data an activity has.

    Attributes:
        method: The method.
        metrics: The thresholds it needs, the one the load is measured against first.
        compute: Gives the result from the resolved ``metrics``.
    """

    method: training_load_constants.TrainingLoadMethod
    metrics: tuple[_METRIC, ...]
    compute: Callable[[Mapping[_METRIC, thresholds_contracts.ResolvedThreshold]], _Result]


@dataclass(frozen=True)
class _Measured:
    """What a measured activity lends to the estimates of the activities after it.

    Attributes:
        day: Its local date.
        hourly_load: Its measured load per hour of active time.
    """

    day: date
    hourly_load: float


@dataclass(frozen=True)
class _Rated:
    """What an activity with a perceived exertion and a heart rate load from its samples lends to the calibration.

    Attributes:
        day: Its local date.
        rpe: Its perceived exertion.
        hourly_load: Its heart rate load per hour of active time.
    """

    day: date
    rpe: int
    hourly_load: float


def _day_of(entry: _Measured | _Rated) -> date:
    return entry.day


def _window[E: (_Measured, _Rated)](entries: Sequence[E], day: date) -> Sequence[E]:
    """Return the entries of the ``USUAL_WINDOW_DAYS`` days before a day, that day excluded; ``entries`` are by day."""
    first_day = day - timedelta(days=training_load_constants.USUAL_WINDOW_DAYS)
    first = bisect.bisect_left(entries, first_day, key=_day_of)
    return entries[first : bisect.bisect_left(entries, day, key=_day_of)]


class _History:
    """The measured activities of an athlete, that an estimate reads over the days before its activity.

    Only measured activities are added: an estimate fed back would make the usual load and the calibration of the
    perceived exertion feed on themselves.
    """

    def __init__(self) -> None:
        self._by_sport: dict[_SportKey, list[_Measured]] = {}
        self._rated: list[_Rated] = []
        self._sorted = True

    def add(self, inputs: activity_contracts.TrainingLoadInputs, load: float) -> None:
        """Record the measured load of an activity; one without active time has no hourly load and is left out."""
        seconds = inputs.active_seconds or 0.0
        if seconds > 0:
            measured = _Measured(inputs.local_date, training_load_maths.hourly_load(load, seconds))
            self._by_sport.setdefault(_sport_key(inputs), []).append(measured)
            self._sorted = False

    def add_rated(self, rated: _Rated) -> None:
        """Record what a measured activity lends to the calibration of the perceived exertion, all sports together."""
        self._rated.append(rated)
        self._sorted = False

    def _sort(self) -> None:
        if not self._sorted:
            # Activities arrive in id order, which is not the order they took place in.
            for measured in self._by_sport.values():
                measured.sort(key=_day_of)
            self._rated.sort(key=_day_of)
            self._sorted = True

    def before(self, inputs: activity_contracts.TrainingLoadInputs) -> Sequence[_Measured]:
        """Return the measured activities of an activity's sport over the ``USUAL_WINDOW_DAYS`` days before its day."""
        self._sort()
        return _window(self._by_sport.get(_sport_key(inputs), []), inputs.local_date)

    def rpe_rate(self, rpe: int, day: date) -> float | None:
        """Return the hourly load of a perceived exertion, calibrated over the ``USUAL_WINDOW_DAYS`` days before a day.

        Args:
            rpe: The perceived exertion.
            day: The day of the activity it is read for, which is left out of the calibration.

        Returns:
            The load per hour, or ``None`` without a calibration that gives a positive one.
        """
        self._sort()
        rated = _window(self._rated, day)
        return training_load_maths.rpe_rate([entry.rpe for entry in rated], [entry.hourly_load for entry in rated], rpe)


def settle_effort(activity_id: uuid.UUID, db: Session) -> bool:
    """Store the effort of an activity from its samples, or delete it when the activity has no samples, and commit.

    The owner's stored daily loads are requested to be recomputed in the same transaction.

    Args:
        activity_id: The activity.
        db: Database session.

    Returns:
        ``True`` when an effort row was written, empty when the samples hold no effort; ``False`` when the activity is
        gone, has no owner or is multisport (a parent has no load of its own), or has no samples.
    """
    activity = activity_integration.get_activity(activity_id, db)
    if (
        activity is None
        or activity.user_id is None
        or activity.activity_type is activity_constants.ActivityType.MULTISPORT
    ):
        return False
    effort = activity_streams_integration.training_effort_of(activity, db)
    if effort is None:
        training_load_crud.delete_effort(activity_id, db)
    else:
        training_load_crud.upsert_effort(activity_id, activity.user_id, effort, db)
    training_load_crud.request_recompute(activity.user_id, db)
    db.commit()
    logger.debug("Settled an activity's training effort", extra=core_logger.context(activity_id=activity_id))
    return effort is not None


def announce_efforts_caught_up(db: Session) -> None:
    """Publish that the efforts a bulk import may have lost have been settled, and commit.

    Args:
        db: Database session with nothing staged.
    """
    training_load_event_publishers.publish_efforts_caught_up(db, commit=db.commit)
    logger.debug("Announced that the training efforts are caught up")


def activity_load(user_id: uuid.UUID, activity_id: uuid.UUID, db: Session) -> training_load_contracts.ActivityLoad:
    """Compute the training load of one of a user's activities.

    A multisport activity has the sum of the loads of its legs and nothing else. An activity older than the days the
    account sees in detail has nothing at all, or the days left out of the series could be added up from it.

    Args:
        user_id: The requester, who must own the activity.
        activity_id: The activity.
        db: Database session.

    Returns:
        The load, the method and threshold that gave it, and the thresholds whose absence leaves it unmeasured.

    Raises:
        NotFoundError: If the activity does not exist or belongs to someone else.
    """
    activity = activity_integration.get_activity(activity_id, db)
    if activity is None or activity.user_id != user_id:
        raise core_exceptions.NotFoundError("Activity not found")
    load = _loads_by_activity(user_id, [activity], db).get(activity_id)
    if load is None:
        raise core_exceptions.NotFoundError("Activity not found")
    return load


def page_activity_loads(
    user_id: uuid.UUID, page: core_pagination.PageParams, date_range: core_date_range.DateRange, db: Session
) -> tuple[dict[uuid.UUID, training_load_contracts.ActivityLoad], int]:
    """Compute the training loads of one page of a user's activities, each as :func:`activity_load` does.

    Args:
        user_id: The owner.
        page: Which page, and how many activities it holds.
        date_range: The local dates the activities started on.
        db: Database session.

    Returns:
        The load by activity, newest activity first, and the number of activities on all pages.
    """
    activities, total = activity_integration.list_own_activities_in_range(
        user_id,
        db,
        page_number=page.page_number,
        num_records=page.num_records,
        start_date=date_range.start_date,
        end_date=date_range.end_date,
    )
    return _loads_by_activity(user_id, activities, db), total


def get_settings(user_id: uuid.UUID, db: Session) -> training_load_schema.TrainingLoadSettingsRead:
    """Return how a user's training load is measured.

    Args:
        user_id: The user.
        db: Database session.

    Returns:
        The settings.

    Raises:
        NotFoundError: If the user has no settings.
    """
    return training_load_crud.get_settings(user_id, db)


def update_settings(
    user_id: uuid.UUID, data: training_load_schema.TrainingLoadSettingsUpdate, db: Session, *, if_match: str
) -> training_load_schema.TrainingLoadSettingsRead:
    """Replace how a user's training load is measured, and commit.

    The load of an activity is computed when read, so the change applies to it at once; the stored daily loads are
    requested to be recomputed, and the published ``training_load.settings_changed`` recomputes them.

    Args:
        user_id: The user.
        data: The new settings.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated settings.

    Raises:
        NotFoundError: If the user has no settings.
        PreconditionFailedError: If the settings changed since the client read them.
    """
    with core_etag.refuse_stale_write(
        db,
        "training load settings",
        lambda: training_load_crud.settings_exist(user_id, db),
        "Training load settings not found",
    ):
        updated = training_load_crud.update_settings(user_id, data, db, if_match=if_match)
        training_load_crud.request_recompute(user_id, db)
        training_load_event_publishers.publish_settings_changed(user_id, db)
        db.commit()
    logger.info("Updated the training load settings", extra=core_logger.context(user_id=user_id))
    return updated


def restore_profile_records(
    records: list[dict[str, Any]], user_id: uuid.UUID, ids: users_profile_contracts.ProfileIdMaps, db: Session
) -> int:
    """Stage the training load settings of a profile archive over the ones the account has.

    A restored setting requests the user's stored daily loads be recomputed, and stages
    ``training_load.settings_changed``, which recomputes them once the import commits.

    Args:
        records: The archived rows.
        user_id: The importing user.
        ids: The ids restored by earlier sections; the settings read none.
        db: Database session.

    Returns:
        The number of settings staged.
    """
    staged = 0
    for archived in records:
        try:
            data = training_load_schema.TrainingLoadSettingsUpdate.model_validate(
                {"heart_rate_first_sports": archived.get("heart_rate_first_sports")}
            )
        except ValidationError:
            logger.warning("Skipped invalid training load settings")
            continue
        # A system writer (the profile importer), so it names no version.
        training_load_crud.update_settings(user_id, data, db, if_match="*")
        staged += 1
    if staged:
        training_load_crud.request_recompute(user_id, db)
        training_load_event_publishers.publish_settings_changed(user_id, db)
    return staged


def load_series(
    user_id: uuid.UUID, date_range: core_date_range.DateRange, db: Session
) -> training_load_contracts.LoadSeries:
    """Return the load, fitness, fatigue and form of each day of a window, and its week and trend.

    Fitness and fatigue are averages over the user's whole history, so a window shows the values of the full series.
    They are read from the stored daily loads, or computed from the activities for a user whose days were never
    computed. The days older than the ones the account sees in detail are left out, with the loads of their activity
    types, once the series is computed, so they change no other day. The week is withheld whole when it reads such a
    day, and the numbers of the trend when the day they compare with is one.

    Args:
        user_id: The athlete.
        date_range: The window; it ends on the user's local today and spans 90 days unless it says otherwise.
        db: Database session.

    Returns:
        One entry per day of the window that is served, oldest first, the last day left out when there is one, whether a
        recompute of the stored days is pending, and the week and trend up to the last day, which do not depend on the
        first one.

    Raises:
        InvalidInputError: If the window ends after the user's local today, starts after it ends, or spans more than
            1096 days.
    """
    today = users_integration.local_today(user_id, db)
    end = date_range.end_date or today
    start = date_range.start_date or end - timedelta(days=training_load_constants.DEFAULT_WINDOW_DAYS - 1)
    if end > today:
        raise core_exceptions.InvalidInputError("The window must not end in the future")
    if start > end:
        raise core_exceptions.InvalidInputError("The window must not start after it ends")
    if (end - start).days + 1 > training_load_constants.MAX_WINDOW_DAYS:
        raise core_exceptions.InvalidInputError(
            f"The window must not span more than {training_load_constants.MAX_WINDOW_DAYS} days"
        )
    detail_days = users_integration.get_account_limits(user_id, db).activity_detail_days
    first_served = start if detail_days is None else today - timedelta(days=detail_days)
    computation = training_load_crud.get_computation(user_id, db)
    if computation is None or computation.computed_version is None:
        daily, by_type = _daily_loads_through(user_id, end, db)
        updating = False
    else:
        daily, updating = training_load_crud.get_daily_loads(user_id, end, db), computation.pending
        by_type = training_load_crud.get_loads_by_type(user_id, max(start, first_served), end, db)
    first_day = min((day for day, load in daily.items() if load > 0), default=None)
    days = training_load_maths.daily_series(daily, start if first_day is None else first_day, start, end)
    locked = start < first_served
    week = training_load_maths.week_load(daily, first_day, end)
    trend = training_load_maths.load_trend(daily, first_day, end)
    # Without a limit first_served is the start of the window, which the week and the trend do not depend on.
    if detail_days is not None:
        if training_load_maths.oldest_week_load_day(first_day, end) < first_served:
            week = training_load_contracts.WeekLoad(None, None, None, detail_locked=True)
        # A trend that has no number for want of history withholds nothing, so it is not marked.
        if trend.change_percent is not None and training_load_maths.compared_trend_day(end) < first_served:
            trend = training_load_contracts.LoadTrend(None, None, detail_locked=True)
    return training_load_contracts.LoadSeries(
        start_date=start,
        end_date=end,
        days=[replace(day, by_type=_type_loads(by_type.get(day.date, {}))) for day in days if day.date >= first_served],
        updating=updating,
        locked_through=min(end, first_served - timedelta(days=1)) if locked else None,
        detail_days=detail_days if locked else None,
        week=week,
        trend=trend,
    )


def _type_loads(
    loads: Mapping[activity_constants.ActivityType, float],
) -> tuple[training_load_contracts.TypeLoad, ...]:
    """Return the load of each activity type of a day, in the order of the stored types."""
    return tuple(
        training_load_contracts.TypeLoad(activity_type, loads[activity_type])
        for activity_type in sorted(loads, key=lambda activity_type: activity_type.stored)
    )


def request_recompute(user_id: uuid.UUID, db: Session) -> None:
    """Record a change of what a user's loads read, so their stored daily loads are pending, and commit.

    Args:
        user_id: The user whose loads changed.
        db: Database session.
    """
    training_load_crud.request_recompute(user_id, db)
    db.commit()
    logger.debug("Requested a recompute of the daily training loads", extra=core_logger.context(user_id=user_id))


def recompute(
    user_id: uuid.UUID,
    claims: training_load_recompute_claim_store.RecomputeClaimStore,
    db: Session,
    *,
    refresh: bool = False,
) -> bool:
    """Recompute a user's stored daily loads while a change is pending, each pass in its own transaction.

    Holds the user's recompute claim, so recomputes on other workers leave the work to this one; one that finds the
    claim held returns at once. A change requested while the claim is held, by such a recompute or during a pass, is
    seen when the pending state is read again, before and after the release.

    Args:
        user_id: The user.
        claims: The recompute claims.
        db: Database session with nothing staged, as its open transaction is ended; each pass commits.
        refresh: Recompute once even without a pending change, as the scheduled net does for days computed long ago.

    Returns:
        Whether the days were computed; False when nothing was pending, the claim was held or the user is gone.

    Raises:
        StateBackendUnavailableError: When the shared state holding the claim is unreachable.
    """
    computed = False
    while True:
        # Each read of the pending state ends its transaction before the shared state is called, so no connection
        # waits on that call.
        db.rollback()
        owner = claims.claim(user_id)
        if owner is None:
            return computed
        try:
            while (computation := training_load_crud.get_computation(user_id, db)) is not None and (
                computation.pending or (refresh and not computed)
            ):
                _compute(user_id, computation.requested_version, db)
                computed = True
        finally:
            db.rollback()
            claims.release(user_id, owner)
        computation = training_load_crud.get_computation(user_id, db)
        if computation is None or not computation.pending:
            db.rollback()
            return computed


def sweep_loads(
    claims: training_load_recompute_claim_store.RecomputeClaimStore, time_budget: float, db: Session
) -> tuple[int, int]:
    """Recompute the stored daily loads of the users left pending, then of those computed longest ago.

    Reconciliation net for the recompute subscribers: it reaches a change whose event was lost or that publishes none
    (a profile restore, a reprocess, an activity dated after the day it was stored on), and the requests of the
    efforts the effort sweep and the data migrations settle. A user is refreshed once their days are older than
    ``REFRESH_INTERVAL``. A user whose recompute fails is rolled back and logged, and the sweep moves on; one out of
    reach (the database or the shared state) stops it, as every later user would fail too.

    Args:
        claims: The recompute claims.
        time_budget: Seconds after which the sweep stops, the user it is on finished; at least one is.
        db: Database session.

    Returns:
        The users recomputed, and those whose recompute failed.

    Raises:
        StateBackendUnavailableError: When the shared state holding the claims is unreachable.
    """
    deadline = time.monotonic() + time_budget
    refreshed_before = datetime.now(UTC) - training_load_constants.REFRESH_INTERVAL
    recomputed = failed = 0
    attempted: set[uuid.UUID] = set()
    while True:
        due = [
            user_id
            # Listed past the users attempted, whose recompute failed or was left to the holder of their claim.
            for user_id in training_load_crud.list_due_user_ids(
                refreshed_before, training_load_constants.LOAD_SWEEP_BATCH_SIZE + len(attempted), db
            )
            if user_id not in attempted
        ]
        db.rollback()
        if not due:
            return recomputed, failed
        for user_id in due:
            attempted.add(user_id)
            try:
                recomputed += recompute(user_id, claims, db, refresh=True)
            except (SQLAlchemyError, core_exceptions.NotFoundError) as err:
                # A user deleted meanwhile, or a database failure on one user, must not stop the rest; any other
                # error is a bug.
                db.rollback()
                if jasil_orm.is_database_unavailable(err):
                    raise
                failed += 1
                logger.warning(
                    "Could not recompute a user's daily training loads; the sweep moves on",
                    exc_info=err,
                    extra=core_logger.context(user_id=user_id),
                )
            if time.monotonic() >= deadline:
                return recomputed, failed


def _compute(user_id: uuid.UUID, version: int, db: Session) -> None:
    """Store a user's daily loads up to their local today at a version, and commit.

    The version is marked computed before the days are written, which takes the row's lock, so a recompute that read
    an older version than the stored one writes nothing.

    Args:
        user_id: The user.
        version: The ``requested_version`` read before the activities are.
        db: Database session.
    """
    daily, by_type = _daily_loads_through(user_id, users_integration.local_today(user_id, db), db)
    if not training_load_crud.mark_computed(user_id, version, db):
        db.rollback()
        return
    training_load_crud.replace_days(user_id, daily, by_type, db)
    db.commit()
    logger.debug("Recomputed the daily training loads", extra=core_logger.context(user_id=user_id, days=len(daily)))


def _daily_loads_through(user_id: uuid.UUID, end: date, db: Session) -> tuple[dict[date, float], _LoadsByType]:
    """Compute the load of each day of a user's history up to a day, from the activities.

    Args:
        user_id: The athlete.
        end: The last local date.
        db: Database session.

    Returns:
        The total load by local date, for each day with an activity that has one, and the load of each activity type of
        those days.
    """
    timeline = thresholds_integration.threshold_timeline(user_id, None, end, db)
    k = _hrss_exponent(user_id, db)
    heart_rate_first = training_load_crud.get_settings(user_id, db).heart_rate_first_sports
    return _daily_loads(list(_measure_each(user_id, None, end, timeline, k, heart_rate_first, db)))


def _daily_loads(measured: Sequence[_Measurement]) -> tuple[dict[date, float], _LoadsByType]:
    """Add up the load of each day and of each of its types, measured or estimated, in the order of ``measured``.

    Args:
        measured: Each activity of the athlete's history with what measuring it gave, in id order.

    Returns:
        The total load by local date, and the load of each activity type of those days.
    """
    history = _History()
    for inputs, load, rated in measured:
        _record(history, inputs, load, rated)
    daily: dict[date, float] = {}
    by_type: _LoadsByType = {}
    # Added in id order, measured and estimated loads alike, so that a day's floating-point total does not depend on
    # which of its loads are estimates. Nor is it the sum of its types, which can differ from it in the last digits.
    for inputs, load, _ in measured:
        value = _with_estimate(inputs, load, history).load
        if value is not None:
            daily[inputs.local_date] = daily.get(inputs.local_date, 0.0) + value
            types = by_type.setdefault(inputs.local_date, {})
            types[inputs.activity_type] = types.get(inputs.activity_type, 0.0) + value
    return daily, by_type


def _record(
    history: _History,
    inputs: activity_contracts.TrainingLoadInputs,
    measured: training_load_contracts.ActivityLoad,
    rated: _Rated | None,
) -> None:
    """Add a measured activity to the history; an activity without a measured load is left out."""
    if measured.load is not None:
        history.add(inputs, measured.load)
        if rated is not None:
            history.add_rated(rated)


def _hrss_exponent(user_id: uuid.UUID, db: Session) -> float:
    """Return the heart rate stress exponent of a user: the women's for a woman, the men's for anyone else.

    Raises:
        NotFoundError: If the user does not exist.
    """
    user = users_integration.require_user(user_id, db)
    if users_schema.Gender(user.gender) is users_schema.Gender.FEMALE:
        return training_load_constants.HRSS_K_FEMALE
    return training_load_constants.HRSS_K_MALE


def _loads_by_activity(
    user_id: uuid.UUID, activities: Sequence[activity_schema.ActivityRead], db: Session
) -> dict[uuid.UUID, training_load_contracts.ActivityLoad]:
    """Compute the loads of a user's activities as they are served.

    Args:
        user_id: The owner.
        activities: The activities.
        db: Database session.

    Returns:
        The load by activity, in the order given; an activity deleted since it was read is left out.
    """
    locked = activity_integration.list_locked_activity_ids([activity.id for activity in activities], db)
    served = [activity for activity in activities if activity.id not in locked]
    multisport_ids = [
        activity.id for activity in served if activity.activity_type is activity_constants.ActivityType.MULTISPORT
    ]
    legs = activity_integration.get_leg_ids_by_parent(multisport_ids, db) if multisport_ids else {}
    loads = _loads_of(
        user_id,
        [activity.id for activity in served] + [leg_id for leg_ids in legs.values() for leg_id in leg_ids],
        db,
    )
    for parent_id in multisport_ids:
        leg_loads = [loads[leg_id].load for leg_id in legs.get(parent_id, []) if leg_id in loads]
        measured = [load for load in leg_loads if load is not None]
        loads[parent_id] = replace(_NO_LOAD, load=sum(measured) if measured else None)
    loads |= dict.fromkeys(locked, replace(_NO_LOAD, detail_locked=True))
    return {activity.id: loads[activity.id] for activity in activities if activity.id in loads}


def _loads_of(
    user_id: uuid.UUID, activity_ids: Collection[uuid.UUID], db: Session
) -> dict[uuid.UUID, training_load_contracts.ActivityLoad]:
    """Compute the loads of stand-alone activities or legs.

    One hidden from everyone has its load too, as its own page shows it. The history of the ``USUAL_WINDOW_DAYS``
    days before them is read only when one of them is not measured and has active time to estimate a load from.

    Args:
        user_id: The owner.
        activity_ids: The activities; one that is not a stand-alone activity or a leg is left out.
        db: Database session.

    Returns:
        The load of each activity found.
    """
    inputs = activity_integration.list_training_load_inputs(
        user_id, db, activity_ids=activity_ids, limit=len(activity_ids)
    )
    if not inputs:
        return {}
    efforts = training_load_crud.get_efforts([found.id for found in inputs], db)
    days = [found.local_date for found in inputs]
    first_day = min(days) - timedelta(days=training_load_constants.USUAL_WINDOW_DAYS)
    last_day = max(days)
    timeline = thresholds_integration.threshold_timeline(user_id, first_day, last_day, db)
    k = _hrss_exponent(user_id, db)
    heart_rate_first = training_load_crud.get_settings(user_id, db).heart_rate_first_sports
    loads = [(found, _load_of(found, efforts.get(found.id), timeline, k, heart_rate_first)) for found in inputs]
    if all(measured.load is not None or (found.active_seconds or 0.0) <= 0 for found, measured in loads):
        return {found.id: measured for found, measured in loads}
    history = _History()
    for earlier, measured, rated in _measure_each(user_id, first_day, last_day, timeline, k, heart_rate_first, db):
        _record(history, earlier, measured, rated)
    return {found.id: _with_estimate(found, measured, history) for found, measured in loads}


def _measure_each(
    user_id: uuid.UUID,
    first_day: date | None,
    last_day: date,
    timeline: thresholds_contracts.ThresholdTimeline,
    k: float,
    heart_rate_first: _HeartRateFirst,
    db: Session,
) -> Iterator[_Measurement]:
    """Measure every stand-alone activity and leg of a user between two local dates, both included, page by page.

    These are the activities the daily loads and the estimates are made from, so one hidden from everyone is left out.

    Args:
        user_id: The owner.
        first_day: The first date, or ``None`` for the whole history up to ``last_day``.
        last_day: The last date.
        timeline: The athlete's thresholds, loaded for these dates.
        k: The heart rate stress exponent of the athlete.
        heart_rate_first: The sports the athlete measures by heart rate first.
        db: Database session.

    Yields:
        Each activity with its measured load and what it lends to the calibration of the perceived exertion, in id
        order, which is not the order they took place in.
    """
    for page in core_pagination.iter_keyset_pages(
        lambda after_id: activity_integration.list_training_load_inputs(
            user_id, db, after_id=after_id, start_date=first_day, end_date=last_day, exclude_hidden=True
        ),
        lambda inputs: inputs.id,
        page_size=core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE,
    ):
        efforts = training_load_crud.get_efforts([inputs.id for inputs in page], db)
        for inputs in page:
            effort = efforts.get(inputs.id)
            yield (
                inputs,
                _load_of(inputs, effort, timeline, k, heart_rate_first),
                _rated(inputs, effort, timeline, k),
            )


def _sport_key(inputs: activity_contracts.TrainingLoadInputs) -> _SportKey:
    """Return what an activity shares its usual load with: its sport, or its type when it has no sport."""
    return _sport_of(inputs.activity_type) or inputs.activity_type


def _with_estimate(
    inputs: activity_contracts.TrainingLoadInputs,
    measured: training_load_contracts.ActivityLoad,
    history: _History,
) -> training_load_contracts.ActivityLoad:
    """Estimate the load of an activity that no method measured; a measured load is returned as it is.

    Args:
        inputs: What the activity's summary says.
        measured: Its measured load.
        history: The measured activities of its athlete; only those of the days before it are read, of its sport
            for the usual load.

    Returns:
        The measured load; else the load of its perceived exertion, the usual load of the sport, or an assumed one,
        over the active time, with the thresholds that would measure it still named; or no load without active time.
    """
    seconds = inputs.active_seconds or 0.0
    if measured.load is not None or seconds <= 0:
        return measured
    method = training_load_constants.TrainingLoadMethod.RPE
    rpe = _usable_rpe(inputs)
    rate = None if rpe is None else history.rpe_rate(rpe, inputs.local_date)
    if rate is None:
        method = training_load_constants.TrainingLoadMethod.USUAL
        rate = training_load_maths.usual_rate([earlier.hourly_load for earlier in history.before(inputs)])
    if rate is None:
        method = training_load_constants.TrainingLoadMethod.ASSUMED
        rate = (
            training_load_constants.ASSUMED_LOAD_PER_HOUR_ENDURANCE
            if _sport_of(inputs.activity_type) in training_load_constants.ENDURANCE_SPORTS
            else training_load_constants.ASSUMED_LOAD_PER_HOUR_OTHER
        )
    return replace(measured, load=training_load_maths.load_at_rate(rate, seconds), method=method)


def _usable_rpe(inputs: activity_contracts.TrainingLoadInputs) -> int | None:
    """Return the perceived exertion of an activity, ``None`` when it has none or one off the scale."""
    rpe = inputs.workout_rpe
    if rpe is None or not training_load_constants.RPE_LOWEST <= rpe <= training_load_constants.RPE_HIGHEST:
        return None
    return rpe


def _rated(
    inputs: activity_contracts.TrainingLoadInputs,
    effort: activity_streams_contracts.TrainingEffort | None,
    timeline: thresholds_contracts.ThresholdTimeline,
    k: float,
) -> _Rated | None:
    """Return what an activity lends to the calibration of the perceived exertion.

    That is its heart rate load from the samples against the thresholds of its day, whatever method measures it and
    whether or not its sport is measured by heart rate first.

    Args:
        inputs: What the activity's summary says.
        effort: What its samples say, ``None`` when they say nothing.
        timeline: The athlete's thresholds.
        k: The heart rate stress exponent of the athlete.

    Returns:
        The calibration point, or ``None`` without a perceived exertion on the scale, active time, a heart-rate
        histogram with its recorded time, or a positive heart rate load from them.
    """
    rpe = _usable_rpe(inputs)
    seconds = inputs.active_seconds or 0.0
    if rpe is None or seconds <= 0:
        return None
    candidate = _histogram_method(effort, k)
    if candidate is None:
        return None
    load, _ = _apply(candidate, inputs, _sport_of(inputs.activity_type), timeline)
    if load is None or load.load is None or load.load <= 0:
        return None
    return _Rated(inputs.local_date, rpe, training_load_maths.hourly_load(load.load, seconds))


def _sport_of(activity_type: activity_constants.ActivityType) -> thresholds_constants.TrainingSport | None:
    """Return the sport of an activity type, ``None`` for a type that belongs to no sport."""
    sport = activity_constants.SPORT_BY_ACTIVITY_TYPE.get(activity_type.stored)
    return None if sport is None else thresholds_constants.TrainingSport(sport)


def _candidates(
    inputs: activity_contracts.TrainingLoadInputs,
    effort: activity_streams_contracts.TrainingEffort | None,
    sport: thresholds_constants.TrainingSport | None,
    k: float,
    heart_rate_first: _HeartRateFirst,
) -> list[_Candidate]:
    """Return the methods whose data an activity has, in priority order.

    The order is power, swim, pace, heart rate, or heart rate before the others for a sport in ``heart_rate_first``.

    Args:
        inputs: What the activity's summary says.
        effort: What its samples say, ``None`` when they say nothing.
        sport: Its sport.
        k: The heart rate stress exponent of its owner.
        heart_rate_first: The sports its owner measures by heart rate first.

    Returns:
        The candidates; each is a method the activity could be measured by, if the thresholds exist.
    """
    seconds = inputs.active_seconds or 0.0
    candidates: list[_Candidate] = []
    power = inputs.normalized_power
    # A method applies only to the sports its threshold is recorded for, so it never names one the athlete cannot enter.
    if sport in thresholds_constants.ALLOWED_SPORTS[_METRIC.FTP] and power is not None and power > 0 and seconds > 0:
        candidates.append(
            _Candidate(
                training_load_constants.TrainingLoadMethod.POWER,
                (_METRIC.FTP,),
                lambda found: training_load_maths.power_load(seconds, power, found[_METRIC.FTP].value),
            )
        )
    if sport in thresholds_constants.ALLOWED_SPORTS[_METRIC.CSS] and inputs.distance > 0:
        candidates.append(
            _Candidate(
                training_load_constants.TrainingLoadMethod.SWIM,
                (_METRIC.CSS,),
                lambda found: training_load_maths.swim_load(seconds, inputs.distance, found[_METRIC.CSS].value),
            )
        )
    paced = _pace_of(inputs, effort)
    if sport in thresholds_constants.ALLOWED_SPORTS[_METRIC.THRESHOLD_PACE] and paced is not None:
        speed, paced_seconds = paced
        candidates.append(
            _Candidate(
                training_load_constants.TrainingLoadMethod.PACE,
                (_METRIC.THRESHOLD_PACE,),
                lambda found: training_load_maths.pace_load(paced_seconds, speed, found[_METRIC.THRESHOLD_PACE].value),
            )
        )
    heart_rate = _heart_rate_method(inputs, effort, seconds, k)
    if heart_rate is not None:
        candidates.insert(0 if sport in heart_rate_first else len(candidates), heart_rate)
    return candidates


def _pace_of(
    inputs: activity_contracts.TrainingLoadInputs,
    effort: activity_streams_contracts.TrainingEffort | None,
) -> tuple[float, float] | None:
    """Return the speed a pace load measures and the seconds it lasts.

    That is the normalized grade-adjusted speed of the samples over the moving time it covers, else distance over
    active time, as for an effort of a version that did not compute that speed.
    """
    if effort is not None and effort.normalized_graded_speed is not None and effort.moving_seconds is not None:
        return effort.normalized_graded_speed, effort.moving_seconds
    seconds = inputs.active_seconds or 0.0
    return (inputs.distance / seconds, seconds) if inputs.distance > 0 and seconds > 0 else None


#: The thresholds of the heart rate method, the one its load is measured against first.
_HEART_RATES = (_METRIC.THRESHOLD_HR, _METRIC.RESTING_HR, _METRIC.MAX_HR)

#: The sources of a max heart rate that bounds the readings; the athlete's own max can be well above an estimated one.
_BOUNDING_SOURCES = frozenset(
    {thresholds_constants.ThresholdSource.ENTERED, thresholds_constants.ThresholdSource.DETECTED}
)


def _highest_counted_hr(max_hr: thresholds_contracts.ResolvedThreshold) -> float | None:
    """Return the highest heart rate that counts against a max heart rate, ``None`` when the max sets no bound."""
    return max_hr.value + training_load_constants.MAX_HR_MARGIN_BPM if max_hr.source in _BOUNDING_SOURCES else None


def _histogram_method(effort: activity_streams_contracts.TrainingEffort | None, k: float) -> _Candidate | None:
    """Return the heart rate method from the samples' heart-rate histogram over the recorded time.

    There is none without both: an effort of a version that did not keep the recorded time has a histogram alone, so
    it does not give this method until it is computed again.
    """
    if effort is None or effort.hr_min_bpm is None or effort.hr_seconds is None or effort.recorded_seconds is None:
        return None
    hr_min_bpm, hr_seconds, recorded_seconds = effort.hr_min_bpm, effort.hr_seconds, effort.recorded_seconds
    return _Candidate(
        training_load_constants.TrainingLoadMethod.HEART_RATE,
        _HEART_RATES,
        lambda found: training_load_maths.hrss_from_histogram(
            hr_min_bpm,
            hr_seconds,
            recorded_seconds,
            found[_METRIC.RESTING_HR].value,
            found[_METRIC.MAX_HR].value,
            found[_METRIC.THRESHOLD_HR].value,
            k,
            _highest_counted_hr(found[_METRIC.MAX_HR]),
            activity_streams_constants.MIN_HEART_RATE_COVERAGE,
        ),
    )


def _heart_rate_method(
    inputs: activity_contracts.TrainingLoadInputs,
    effort: activity_streams_contracts.TrainingEffort | None,
    seconds: float,
    k: float,
) -> _Candidate | None:
    """Return the heart rate method from a heart-rate histogram, or from the average with active time.

    The average falls back only for a heart rate that is absent from the samples or whose current effort is not
    computed yet. A heart rate the cleaning refused gives no method: the summary's average comes from the same faulty
    readings.
    """
    if effort is not None and effort.hr_rejected:
        return None
    histogram = _histogram_method(effort, k)
    if histogram is not None:
        return histogram
    average_hr = inputs.average_hr
    if average_hr is not None and seconds > 0:
        return _Candidate(
            training_load_constants.TrainingLoadMethod.HEART_RATE,
            _HEART_RATES,
            lambda found: training_load_maths.hrss_from_average(
                seconds,
                average_hr,
                found[_METRIC.RESTING_HR].value,
                found[_METRIC.MAX_HR].value,
                found[_METRIC.THRESHOLD_HR].value,
                k,
                _highest_counted_hr(found[_METRIC.MAX_HR]),
            ),
        )
    return None


def _load_of(
    inputs: activity_contracts.TrainingLoadInputs,
    effort: activity_streams_contracts.TrainingEffort | None,
    timeline: thresholds_contracts.ThresholdTimeline,
    k: float,
    heart_rate_first: _HeartRateFirst,
) -> training_load_contracts.ActivityLoad:
    """Measure the load of a stand-alone activity or a leg by the first method whose data and thresholds exist.

    The methods run in the order of :func:`_candidates`. When none applies, the load is ``None`` and
    ``missing`` names the thresholds that the methods with data lacked, in method order; a threshold that resolves
    but cannot be used (a threshold heart rate not above the resting one) is not missing.

    Args:
        inputs: What the activity's summary says.
        effort: What its samples say, ``None`` when they say nothing.
        timeline: The athlete's thresholds.
        k: The heart rate stress exponent of the athlete.
        heart_rate_first: The sports the athlete measures by heart rate first.

    Returns:
        The load.
    """
    sport = _sport_of(inputs.activity_type)
    missing: list[_METRIC] = []
    for candidate in _candidates(inputs, effort, sport, k, heart_rate_first):
        load, lacking = _apply(candidate, inputs, sport, timeline)
        if load is not None:
            return load
        missing.extend(metric for metric in lacking if metric not in missing)
    return training_load_contracts.ActivityLoad(None, None, None, None, None, None, tuple(missing))


def _threshold_of(
    metric: _METRIC,
    sport: thresholds_constants.TrainingSport | None,
    day: date,
    timeline: thresholds_contracts.ThresholdTimeline,
) -> thresholds_contracts.ResolvedThreshold | None:
    """Return the threshold an activity is measured against on its day.

    An activity whose sport has no threshold heart rate, or that has no sport, takes the highest one of the sports when
    no threshold heart rate for all sports exists, which gives the lowest load of those their values would give. Each
    sport answers as ``ThresholdTimeline.resolve`` does, so with its earliest value before any is in force. This is
    decided here and not in ``resolve``, whose published answer counts only the values of the sport and for all sports.

    Args:
        metric: The threshold.
        sport: The activity's sport, ``None`` when it has none.
        day: The activity's local date.
        timeline: The athlete's thresholds.

    Returns:
        The threshold as resolved on the day, the first sport's when several are equally high, or ``None``.
    """
    found = timeline.resolve(metric, sport, day)
    if found is not None or metric is not _METRIC.THRESHOLD_HR:
        return found
    of_sports = [
        of_sport
        for each in thresholds_constants.TrainingSport
        if (of_sport := timeline.resolve(metric, each, day)) is not None
    ]
    return max(of_sports, key=lambda threshold: threshold.value, default=None)


def _apply(
    candidate: _Candidate,
    inputs: activity_contracts.TrainingLoadInputs,
    sport: thresholds_constants.TrainingSport | None,
    timeline: thresholds_contracts.ThresholdTimeline,
) -> tuple[training_load_contracts.ActivityLoad | None, list[_METRIC]]:
    """Measure an activity by one method, against the thresholds of its day.

    Args:
        candidate: The method.
        inputs: What the activity's summary says.
        sport: Its sport.
        timeline: The athlete's thresholds.

    Returns:
        The load and no threshold; or no load and the thresholds that do not resolve, none when they resolve but give
        no load.
    """
    resolved = {
        metric: found
        for metric in candidate.metrics
        if (found := _threshold_of(metric, sport, inputs.local_date, timeline)) is not None
    }
    lacking = [metric for metric in candidate.metrics if metric not in resolved]
    if lacking:
        return None, lacking
    result = candidate.compute(resolved)
    if result is None:
        return None, []
    threshold = resolved[candidate.metrics[0]]
    load = training_load_contracts.ActivityLoad(
        load=result[0],
        intensity=result[1],
        method=candidate.method,
        threshold_metric=candidate.metrics[0],
        threshold_value=threshold.value,
        threshold_source=threshold.source,
        missing=(),
    )
    return load, []
