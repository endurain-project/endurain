"""Application logic for training zones.

Owns the commit for the user's own requests, the zones in force for a sport and a day, and the defaults that apply
when the athlete set nothing.

A zone set is the athlete's choice of method and edges for one kind and sport. The zones in force are the athlete's
set for the sport, else (heart rate and power) the set for all sports, else the default. The edges are percentages of
the method's anchor, so they follow the thresholds in force on the day; a method whose anchor is unknown on the day
gives no zones, and never another method's.
"""

import uuid
from dataclasses import dataclass
from datetime import date

from pydantic import ValidationError
from sqlalchemy.orm import Session

import core.etag as core_etag
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.pagination as core_pagination
import modules.training.training_thresholds.constants as training_thresholds_constants
import modules.training.training_thresholds.integration_service as training_thresholds_integration
import modules.training.training_zones.constants as training_zones_constants
import modules.training.training_zones.contracts as training_zones_contracts
import modules.training.training_zones.crud as training_zones_crud
import modules.training.training_zones.edges as training_zones_edges
import modules.training.training_zones.schema as training_zones_schema
import modules.users.users.integration_service as users_integration
import modules.users.users_profile.contracts as users_profile_contracts

logger = core_logger.get_logger(__name__)


@dataclass(frozen=True, kw_only=True)
class _ZonesOfKind:
    """The zones in force for one kind, before they are turned into a response or a contract.

    Attributes:
        method: How the edges are read.
        edges_percent: The edges, in whole percent of the method's anchor.
        zone_set_id: The saved set in force, or ``None`` for a default.
        edges: The edges in the channel's unit, ascending, or ``None`` when an anchor is unknown.
    """

    method: training_zones_constants.ZoneMethod
    edges_percent: tuple[int, ...]
    zone_set_id: uuid.UUID | None
    edges: tuple[float, ...] | None


def _require_not_future(user_id: uuid.UUID, on_date: date | None, db: Session) -> None:
    """Refuse a date after the user's local today.

    Args:
        user_id: The athlete.
        on_date: The date sent, or ``None`` when none was sent.
        db: Database session.

    Raises:
        InvalidInputError: If the date is after the user's local today.
    """
    if on_date is not None and on_date > users_integration.local_today(user_id, db):
        raise core_exceptions.InvalidInputError("Zones cannot be read for a date in the future")


def list_zone_sets(
    user_id: uuid.UUID,
    page: core_pagination.PageParams,
    db: Session,
    kind: training_zones_constants.ZoneKind | None = None,
) -> training_zones_schema.TrainingZoneSetPage:
    """List one page of a user's zone sets, optionally of one kind.

    Args:
        user_id: The user whose sets to list.
        page: The requested window.
        db: Database session.
        kind: Optional filter by kind.

    Returns:
        The page of sets.
    """
    items = training_zones_crud.get_zone_sets_page(user_id, db, kind, limit=page.num_records, offset=page.offset)
    total = training_zones_crud.count_zone_sets(user_id, db, kind)
    return training_zones_schema.TrainingZoneSetPage.build(items, total, page.page_number, page.num_records)


def get_zone_set(user_id: uuid.UUID, zone_set_id: uuid.UUID, db: Session) -> training_zones_schema.TrainingZoneSetRead:
    """Return one of a user's zone sets.

    Args:
        user_id: The user who owns the set.
        zone_set_id: The set to fetch.
        db: Database session.

    Returns:
        The set.

    Raises:
        NotFoundError: If the user has no such set.
    """
    return training_zones_crud.get_zone_set(user_id, zone_set_id, db)


def create_zone_set(
    user_id: uuid.UUID, data: training_zones_schema.TrainingZoneSetCreate, db: Session
) -> training_zones_schema.TrainingZoneSetRead:
    """Save a zone set for a user and commit.

    Args:
        user_id: The user the set belongs to.
        data: The set to save.
        db: Database session.

    Returns:
        The created set.

    Raises:
        ConflictError: If the user already has a set for this kind and sport.
    """
    created = training_zones_crud.create_zone_set(user_id, data, db)
    db.commit()
    logger.info("Training zone set created", extra=core_logger.context(user_id=user_id, zone_set_id=created.id))
    return created


def replace_zone_set(
    user_id: uuid.UUID,
    zone_set_id: uuid.UUID,
    data: training_zones_schema.TrainingZoneSetReplace,
    db: Session,
    *,
    if_match: str,
) -> training_zones_schema.TrainingZoneSetRead:
    """Replace the method and edges of a user's zone set and commit.

    The precondition is checked before the body is validated, so a stale ``If-Match`` answers 412 whatever the
    body holds. The body is validated against the stored kind and sport, which a replacement cannot change.

    Args:
        user_id: The user who owns the set.
        zone_set_id: The set to replace.
        data: The method and edges the set takes.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The replaced set.

    Raises:
        NotFoundError: If the user has no such set.
        PreconditionFailedError: If the set changed since the client read it.
        InvalidInputError: If the method or edges do not fit the set's kind and sport.
    """
    stored = training_zones_crud.get_zone_set(user_id, zone_set_id, db)
    core_etag.require_if_match(if_match, stored.version, "training zone set")
    try:
        training_zones_schema.check_zone_set(stored.kind, stored.sport, data.method, data.edges_percent)
    except ValueError as err:
        raise core_exceptions.InvalidInputError(str(err)) from err
    with core_etag.refuse_stale_write(
        db,
        "training zone set",
        lambda: training_zones_crud.zone_set_exists(user_id, zone_set_id, db),
        "Training zone set not found",
    ):
        replaced = training_zones_crud.replace_zone_set(user_id, zone_set_id, data, db, if_match=if_match)
        db.commit()
    logger.info("Training zone set replaced", extra=core_logger.context(user_id=user_id, zone_set_id=zone_set_id))
    return replaced


def delete_zone_set(user_id: uuid.UUID, zone_set_id: uuid.UUID, db: Session, *, if_match: str) -> None:
    """Delete a user's zone set, so the default applies again, and commit.

    Args:
        user_id: The user who owns the set.
        zone_set_id: The set to delete.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Raises:
        NotFoundError: If the user has no such set.
        PreconditionFailedError: If the set changed since the client read it.
    """
    with core_etag.refuse_stale_write(
        db,
        "training zone set",
        lambda: training_zones_crud.zone_set_exists(user_id, zone_set_id, db),
        "Training zone set not found",
    ):
        training_zones_crud.delete_zone_set(user_id, zone_set_id, db, if_match=if_match)
        db.commit()
    logger.info("Training zone set deleted", extra=core_logger.context(user_id=user_id, zone_set_id=zone_set_id))


def default_zone_set(
    kind: training_zones_constants.ZoneKind, sport: training_thresholds_constants.TrainingSport | None
) -> tuple[training_zones_constants.ZoneMethod, tuple[int, ...]] | None:
    """Return the zones that apply to a kind and sport when the athlete set nothing.

    Each kind lists its defaults with the sports they apply to, and the one whose sports contain the sport is
    returned: heart rate has one for every sport and for all sports, power has Coggan's for cycling and Stryd's for
    running, and pace has one for running. Any other sport, and all sports for power and pace, has none.

    Args:
        kind: What the zones divide.
        sport: The sport, or ``None`` for all sports.

    Returns:
        The method and its edges in whole percent, or ``None`` when there is no default.
    """
    for default in training_zones_constants.DEFAULT_ZONES[kind]:
        if sport in default.sports:
            return default.method, default.edges_percent
    return None


def _zones_of_kind(
    user_id: uuid.UUID,
    kind: training_zones_constants.ZoneKind,
    sport: training_thresholds_constants.TrainingSport | None,
    on_date: date,
    db: Session,
) -> _ZonesOfKind | None:
    """Resolve the zones in force for one kind: the athlete's set or the default, and its anchors on the day.

    Only the thresholds the method reads are looked up, and a method whose anchor is unknown gets no edges: it
    never falls back to another method.

    Args:
        user_id: The athlete.
        kind: What the zones divide.
        sport: The sport, or ``None`` for all sports.
        on_date: The local date the thresholds are read on.
        db: Database session.

    Returns:
        The zones, or ``None`` when no set and no default applies.
    """
    stored = training_zones_crud.resolve_zone_set(user_id, kind, sport, db)
    if stored is not None:
        method, edges_percent, zone_set_id = stored.method, tuple(stored.edges_percent), stored.id
    else:
        default = default_zone_set(kind, sport)
        if default is None:
            return None
        (method, edges_percent), zone_set_id = default, None
    anchors: dict[training_thresholds_constants.ThresholdMetric, float | None] = {}
    for metric in training_zones_constants.ANCHORS_BY_METHOD[method]:
        resolved = training_thresholds_integration.effective_threshold(user_id, metric, sport, on_date, db)
        anchors[metric] = resolved.value if resolved is not None else None
    return _ZonesOfKind(
        method=method,
        edges_percent=edges_percent,
        zone_set_id=zone_set_id,
        edges=training_zones_edges.absolute_edges(method, edges_percent, anchors),
    )


def zones_in_force(
    user_id: uuid.UUID,
    sport: training_thresholds_constants.TrainingSport | None,
    on_date: date,
    db: Session,
) -> training_zones_contracts.ZonesInForce:
    """Return the zones in force for the athlete, a sport and a day, as absolute edges.

    Args:
        user_id: The athlete.
        sport: The sport, or ``None`` for all sports.
        on_date: The local date, such as the day of an activity.
        db: Database session.

    Returns:
        Per kind, the method and edges, or ``None`` when there are none: no set and no default applies, or a
        threshold the method needs is unknown on the day.
    """
    scales: dict[str, training_zones_contracts.ZoneScale | None] = {}
    for kind in training_zones_constants.ZoneKind:
        zones = _zones_of_kind(user_id, kind, sport, on_date, db)
        scales[kind.value] = (
            training_zones_contracts.ZoneScale(method=zones.method, edges=zones.edges)
            if zones is not None and zones.edges is not None
            else None
        )
    return training_zones_contracts.ZonesInForce(**scales)


def effective_zones(
    user_id: uuid.UUID,
    sport: training_thresholds_constants.TrainingSport | None,
    on_date: date | None,
    db: Session,
) -> training_zones_schema.TrainingZonesEffectiveRead:
    """Return every kind of zones in force for the athlete on a date and sport.

    Args:
        user_id: The athlete.
        sport: The sport, or ``None`` for all sports.
        on_date: The local date; the athlete's today when ``None``.
        db: Database session.

    Returns:
        One entry per kind: null when no set and no default applies, otherwise the method and edges, with the
        absolute edges null when a threshold the method needs is unknown on the date.

    Raises:
        InvalidInputError: If the date is after the athlete's local today.
    """
    _require_not_future(user_id, on_date, db)
    day = on_date or users_integration.local_today(user_id, db)
    reads: dict[str, training_zones_schema.EffectiveZonesRead | None] = {}
    for kind in training_zones_constants.ZoneKind:
        zones = _zones_of_kind(user_id, kind, sport, day, db)
        reads[kind.value] = (
            training_zones_schema.EffectiveZonesRead(
                method=zones.method,
                edges_percent=list(zones.edges_percent),
                is_default=zones.zone_set_id is None,
                zone_set_id=zones.zone_set_id,
                edges=list(zones.edges) if zones.edges is not None else None,
            )
            if zones is not None
            else None
        )
    return training_zones_schema.TrainingZonesEffectiveRead(date=day, sport=sport, **reads)


def export_profile_section(ctx: users_profile_contracts.ProfileExportContext) -> None:
    """Write the athlete's zone sets to the profile archive.

    Args:
        ctx: The export context.
    """
    ctx.archive.write_json(
        training_zones_constants.PROFILE_ARCHIVE_PATH,
        training_zones_crud.list_zone_sets(ctx.user_id, ctx.db),
    )


def restore_profile_section(ctx: users_profile_contracts.ProfileImportContext) -> None:
    """Stage the zone sets of a profile archive.

    A record the API would refuse, or a duplicate of a set the account has, is skipped. The import's time limit is
    checked before each record, as an archive may hold any number of them.

    Args:
        ctx: The import context.

    Raises:
        ImportTimeoutError: If the import runs out of time.
    """
    records = ctx.archive.load_json(training_zones_constants.PROFILE_ARCHIVE_PATH)
    staged = 0
    editable = training_zones_schema.TrainingZoneSetCreate.model_fields
    for archived in records:
        ctx.check_timeout()
        fields = {key: value for key, value in archived.items() if key in editable}
        try:
            zone_set = training_zones_schema.TrainingZoneSetCreate.model_validate(fields)
        except ValidationError:
            logger.warning("Skipped an invalid training zone set")
            continue
        try:
            with ctx.db.begin_nested():
                training_zones_crud.create_zone_set(ctx.user_id, zone_set, ctx.db)
        except core_exceptions.ConflictError:
            logger.warning("Skipped a training zone set the account already has")
            continue
        staged += 1
    ctx.counts[training_zones_constants.PROFILE_SECTION_KEY] = staged
    logger.debug("Imported training zone sets", extra=core_logger.context(count=staged))
