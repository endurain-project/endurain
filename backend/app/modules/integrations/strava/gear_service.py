"""Strava gear: syncing the athlete's gear and importing a Strava export's gear and component CSVs."""

import csv
import functools
import os
import tempfile
import uuid
from collections.abc import Callable, Collection
from typing import Protocol

import jasil.audit as jasil_audit
from pydantic import ValidationError
from sqlalchemy.orm import Session
from stravalib.client import Client
from stravalib.strava_model import DetailedGear, SummaryGear

import core.database as core_database
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.text_imports as core_text_imports
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_ingestion.integration_service as activity_ingestion_integration
import modules.gears.gear.integration_service as gears_integration
import modules.gears.gear.schema as gears_schema
import modules.gears.gear_components.integration_service as gear_components_integration
import modules.gears.gear_components.schema as gear_components_schema
import modules.integrations.strava.audit_actions as strava_audit_actions
import modules.integrations.strava.client_service as strava_client_service
import modules.integrations.strava.constants as strava_constants
import modules.integrations.strava.contracts as strava_contracts
import modules.integrations.strava.crud as strava_crud
import modules.integrations.strava.rate_limit_store as strava_rate_limit_store
import modules.integrations.strava.schema as strava_schema
import modules.users.users_default_gear.integration_service as users_default_gear_integration

logger = core_logger.get_logger(__name__)

# The name, brand and model columns of each gear type's CSV in a Strava export.
_CSV_COLUMNS = {
    gears_schema.GearType.BIKE: ("Bike Name", "Bike Brand", "Bike Model"),
    gears_schema.GearType.SHOES: ("Shoe Name", "Shoe Brand", "Shoe Model"),
}

# The column of each gear type's CSV listing the Strava sports the gear is the default for, ``|`` separated.
_SPORT_TYPES_COLUMNS = {
    gears_schema.GearType.BIKE: "Bike Default Sport Types",
    gears_schema.GearType.SHOES: "Shoe Default Sport Types",
}

# The columns of the export's ``components.csv``: the bike, then the component's type, brand and model.
_COMPONENT_COLUMNS = ("Bike Name", "Component Type", "Component Brand", "Component Model")

# Every header above. A file with one of them is in English, so it is never read by the position of its columns.
_ENGLISH_HEADERS = frozenset(
    (*(name for names in _CSV_COLUMNS.values() for name in names), *_SPORT_TYPES_COLUMNS.values(), *_COMPONENT_COLUMNS)
)

# The export file each gear type is imported from, as the audit trail names it.
_IMPORT_TYPES = {
    gears_schema.GearType.BIKE: strava_audit_actions.GearImportType.BIKES,
    gears_schema.GearType.SHOES: strava_audit_actions.GearImportType.SHOES,
}


def _call_strava[ResultT](
    call: Callable[[Client], ResultT | None],
    strava_client: Client,
    description: str,
    client_id: str,
    user_id: uuid.UUID,
    integration: strava_contracts.StravaIntegration,
    rate_limits: strava_rate_limit_store.StravaRateLimitStore,
) -> ResultT:
    """Make one Strava call, turning its failures into domain errors.

    Args:
        call: Makes the Strava call with the client it is given.
        strava_client: A client authenticated as the user.
        description: What is being fetched, for the log and the error.
        client_id: The Strava application (client ID) making the call.
        user_id: The user the call is for.
        integration: The Strava application and link the call is made with.
        rate_limits: The shared Strava rate-limit state.

    Returns:
        What the call returned.

    Raises:
        TooManyRequestsError: When Strava's rate limit is active or was just hit.
        StravaTokenRejectedError: When Strava refused the refresh token or the refreshed access token, so the
            account was unlinked.
        DependencyFailedError: When Strava cannot return the result.
    """
    strava_client_service.raise_if_rate_limit_active(client_id, user_id, rate_limits)
    try:
        result = strava_client_service.call_strava(call, strava_client, user_id, integration, rate_limits)
    except core_exceptions.DomainError:
        raise
    except Exception as err:
        strava_client_service.raise_if_rate_limited(err, client_id, rate_limits)
        raise core_exceptions.DependencyFailedError(f"Not able to fetch {description}") from err
    if result is None:
        raise core_exceptions.DependencyFailedError(f"Not able to fetch {description}")
    return result


def _get_gear(strava_gear_id: str, client: Client) -> DetailedGear | None:
    """Fetch one piece of gear from Strava.

    Args:
        strava_gear_id: Strava's id of the gear.
        client: A client authenticated as the user.

    Returns:
        The gear.
    """
    return client.get_gear(strava_gear_id)


def _strava_gear_id(gear: SummaryGear, user_id: uuid.UUID) -> str:
    """Return the id of a gear piece Strava listed on the athlete.

    stravalib types the id as optional; without it the gear can be neither fetched nor matched to activities.

    Args:
        gear: The gear piece as listed on the athlete.
        user_id: The gear's owner, for the log.

    Returns:
        The gear's Strava id.

    Raises:
        DependencyFailedError: When Strava listed the gear without an id.
    """
    if gear.id is None:
        logger.warning("Strava gear has no id", extra=core_logger.context(user_id=user_id))
        raise core_exceptions.DependencyFailedError("Strava gear has no id")
    return gear.id


#: Activities read per page when matching a user's history to their gear.
_ACTIVITY_PAGE_SIZE = 200


def match_gear_for_activity(
    activity: activity_schema.ActivityRead,
    gears: list[gears_schema.GearRead],
) -> uuid.UUID | None:
    """Return the local gear ID matching this activity's Strava gear, else None."""
    if activity.strava_gear_id is None:
        return None
    for gear in gears:
        if activity.strava_gear_id == gear.strava_gear_id:
            return gear.id
    return None


def set_activities_gear(user_id: uuid.UUID, db: Session) -> int:
    """Stage the assignment of the user's Strava-linked activities to the matching local gear.

    Args:
        user_id: The user whose activities to update.
        db: Database session; the caller commits.

    Returns:
        The number of activities that were given gear.
    """
    gears = gears_integration.get_gear_user(user_id, db)
    if not gears:
        return 0

    # A page at a time, so a long history is never held in memory; only the matched ids are kept.
    gear_assignments: dict[uuid.UUID, list[uuid.UUID]] = {}
    page_number = 1
    while page := activity_integration.list_user_activities_page(
        user_id, db, page_number=page_number, num_records=_ACTIVITY_PAGE_SIZE
    ):
        for activity in page:
            matched_gear_id = match_gear_for_activity(activity, gears)
            if matched_gear_id is not None:
                gear_assignments[activity.id] = [matched_gear_id]
        if len(page) < _ACTIVITY_PAGE_SIZE:
            break
        page_number += 1
    if not gear_assignments:
        return 0

    assigned = activity_integration.assign_activities_gear(user_id, gear_assignments, db)
    logger.debug("Strava activities gear set", extra=core_logger.context(user_id=user_id, count=assigned))
    return assigned


def get_user_gear(user_id: uuid.UUID, rate_limits: strava_rate_limit_store.StravaRateLimitStore) -> bool:
    """Import the user's Strava gear and assign it to their activities.

    Runs on a worker. The Strava round trips happen with no database session open;
    the new gear, the gear-sync preference and the activity assignments are then
    written in one short transaction, so a failed sync leaves nothing half done.

    Args:
        user_id: The user whose gear to import.
        rate_limits: The shared Strava rate-limit state.

    Returns:
        True once synced, False when Strava is not linked or was unlinked while the gear was fetched.

    Raises:
        TooManyRequestsError: When Strava's rate limit is active or was just hit.
        DependencyFailedError: When Strava cannot return the gear, or returns a piece without an id or name.
    """
    strava_client_service.refresh_user_strava_token(user_id, rate_limits)

    with core_database.SessionLocal() as db:
        integration = strava_client_service.fetch_integration_and_validate_token(user_id, db)
    if integration is None:
        logger.debug("Strava not linked, skipping the gear sync", extra=core_logger.context(user_id=user_id))
        return False

    logger.info("Started Strava gear processing", extra=core_logger.context(user_id=user_id))
    client_id = strava_client_service.get_client_id(integration)
    strava_client: Client = strava_client_service.create_strava_client(integration)

    athlete = _call_strava(
        lambda client: client.get_athlete(),
        strava_client,
        "Strava athlete",
        client_id,
        user_id,
        integration,
        rate_limits,
    )
    summaries = [(gears_schema.GearType.BIKE, _strava_gear_id(gear, user_id)) for gear in athlete.bikes or []] + [
        (gears_schema.GearType.SHOES, _strava_gear_id(gear, user_id)) for gear in athlete.shoes or []
    ]

    with core_database.SessionLocal() as db:
        new_summaries = [
            (gear_type, gear_id)
            for gear_type, gear_id in summaries
            if gears_integration.get_gear_by_strava_id(gear_id, user_id, db) is None
        ]

    new_gear = []
    for gear_type, strava_gear_id in new_summaries:
        strava_gear = _call_strava(
            functools.partial(_get_gear, strava_gear_id),
            strava_client,
            "Strava gear",
            client_id,
            user_id,
            integration,
            rate_limits,
        )
        # stravalib types the name as optional too; without it the gear has no nickname to be stored with.
        if strava_gear.name is None:
            logger.warning("Strava gear has no name", extra=core_logger.context(user_id=user_id))
            raise core_exceptions.DependencyFailedError("Strava gear has no name")
        new_gear.append(
            gears_schema.GearCreate(
                brand=strava_gear.brand_name,
                model=strava_gear.model_name,
                nickname=strava_gear.name,
                gear_type=gear_type,
                user_id=user_id,
                active=True,
                strava_gear_id=strava_gear_id,
            )
        )

    with core_database.SessionLocal() as db:
        # The account may have been unlinked while the gear was being fetched
        if not strava_crud.set_strava_sync_gear_if_linked(user_id, True, db):
            logger.info("Strava unlinked during the gear sync", extra=core_logger.context(user_id=user_id))
            return False
        gears_integration.create_multiple_gears(new_gear, user_id, db)
        assigned = set_activities_gear(user_id, db)
        db.commit()

    logger.info(
        "Strava gear processed",
        extra=core_logger.context(user_id=user_id, created=len(new_gear), activities_assigned=assigned),
    )
    return True


def _columns_by_position(
    header: tuple[str, ...], width: int, required: tuple[str, ...], optional: tuple[str, ...]
) -> dict[str, tuple[int, ...]] | None:
    """Name the columns of a gear file in another language, whose headers Strava translates and whose order it keeps.

    Args:
        header: The file's distinct headers.
        width: How many columns the file has.
        required: The English headers of the columns such a file has.
        optional: The English headers of the columns that can follow them.

    Returns:
        The position of each column by its English header, or ``None`` when the file has another number of columns, a
        repeated one or an English header of any gear file.
    """
    names = (*required, *optional)[:width]
    if width < len(required) or not len(header) == len(names) == width or not _ENGLISH_HEADERS.isdisjoint(header):
        return None
    return {name: (position,) for position, name in enumerate(names)}


def _read_csv(path: str, required: tuple[str, ...], kind: str, optional: tuple[str, ...] = ()) -> list[dict[str, str]]:
    """Read a Strava export CSV and check it has the columns it needs.

    Args:
        path: Path of the uploaded CSV.
        required: The column headers the file must have, in the order Strava writes the columns.
        optional: The headers of the columns that can follow them, in order.
        kind: Which export file it is, for the log and the error.

    Returns:
        One dictionary per data row, keyed by column header.

    Raises:
        InvalidInputError: When the file cannot be parsed or lacks the required columns.
    """
    try:
        csv_rows = list(core_text_imports.read_bounded_csv(path))
    except (csv.Error, UnicodeDecodeError) as err:
        logger.debug("Unreadable Strava CSV", extra=core_logger.context(kind=kind), exc_info=err)
        raise core_exceptions.InvalidInputError(f"The Strava {kind} CSV could not be parsed") from err

    if csv_rows and not set(required) <= set(csv_rows[0].headers):
        columns = _columns_by_position(csv_rows[0].headers, len(csv_rows[0].values), required, optional)
        if columns is None:
            logger.debug(
                "Strava import refused: required columns missing",
                extra=core_logger.context(kind=kind, required=required),
            )
            raise core_exceptions.InvalidInputError(f"Invalid file. Required columns not found: {', '.join(required)}")
        csv_rows = [core_text_imports.CsvRow(columns, row.values) for row in csv_rows]
    logger.info("Strava CSV parsed", extra=core_logger.context(kind=kind, row_count=len(csv_rows)))
    return [row.to_dict() for row in csv_rows]


def parse_gear_csv(path: str, gear_type: gears_schema.GearType) -> list[dict[str, str]]:
    """Read a Strava gear CSV and check it has the columns its gear type needs.

    Args:
        path: Path of the uploaded CSV.
        gear_type: Which export file it is: bikes or shoes.

    Returns:
        One dictionary per data row, keyed by column header.

    Raises:
        InvalidInputError: When the file cannot be parsed or lacks the required columns.
    """
    return _read_csv(path, _CSV_COLUMNS[gear_type], gear_type.name.lower(), (_SPORT_TYPES_COLUMNS[gear_type],))


def parse_components_csv(path: str) -> list[dict[str, str]]:
    """Read a Strava ``components.csv`` and check it has the columns the import needs.

    Args:
        path: Path of the uploaded CSV.

    Returns:
        One dictionary per data row, keyed by column header.

    Raises:
        InvalidInputError: When the file cannot be parsed or lacks the required columns.
    """
    return _read_csv(path, _COMPONENT_COLUMNS, "components")


def name_key(value: str) -> str:
    """Return a name as the import compares it: its whitespace collapsed and its case folded."""
    return " ".join(value.split()).casefold()


def _clean(value: str | None) -> str | None:
    """Strip a CSV cell, mapping a blank one to ``None``."""
    return value.strip() or None if value else None


def _new_gear(
    user_id: uuid.UUID, nickname: str, brand: str | None, model: str | None, gear_type: gears_schema.GearType
) -> gears_schema.GearCreate:
    """Build the active gear one row of a gear CSV describes.

    Args:
        user_id: The user the gear belongs to.
        nickname: The gear's name.
        brand: The gear's brand, if the row has one.
        model: The gear's model, if the row has one.
        gear_type: Bike or shoes.

    Returns:
        The gear to create.

    Raises:
        InvalidInputError: When a value is too long to store.
    """
    try:
        return gears_schema.GearCreate(
            user_id=user_id,
            brand=brand,
            model=model,
            nickname=nickname,
            gear_type=gear_type,
            active=True,
            strava_gear_id=None,
        )
    except ValidationError as err:
        raise core_exceptions.InvalidInputError("A gear name, brand or model in the file is too long to store") from err


def transform_csv_bike_gear_to_schema_gear(
    rows: list[dict[str, str]], user_id: uuid.UUID
) -> list[gears_schema.GearCreate]:
    """Turn parsed bikes CSV rows into gear to create.

    A bike is identified by its name, so the last of several rows with one name wins
    and a row without a name is skipped.

    Args:
        rows: Parsed ``bikes.csv`` rows.
        user_id: The user the bikes belong to.

    Returns:
        The bikes to create.

    Raises:
        InvalidInputError: When a name, brand or model is too long to store.
    """
    name_column, brand_column, model_column = _CSV_COLUMNS[gears_schema.GearType.BIKE]
    by_name = {}
    for row in rows:
        name = _clean(row[name_column])
        if name is None:
            logger.warning("Skipping a bike without a name", extra=core_logger.context(user_id=user_id))
            continue
        by_name[name] = row
    return [
        _new_gear(user_id, name, _clean(row[brand_column]), _clean(row[model_column]), gears_schema.GearType.BIKE)
        for name, row in by_name.items()
    ]


def is_unnamed_shoe(gear: gears_schema.GearRead) -> bool:
    """Tell whether a gear piece is a shoe named as a nameless Strava shoe is on import.

    Args:
        gear: The user's gear piece.

    Returns:
        True when it is a shoe whose nickname is the default name plus a number.
    """
    number = gear.nickname.removeprefix(strava_constants.UNNAMED_SHOE_NICKNAME_PREFIX)
    return (
        gear.gear_type == gears_schema.GearType.SHOES
        and number != gear.nickname
        and number.isascii()
        and number.isdigit()
    )


def _free_name(base: str, taken: set[str]) -> str:
    """Return ``base``, or ``base`` with the first number from 2 that makes it a name nobody has.

    Args:
        base: The wanted name.
        taken: The casefolded names that are not free.

    Returns:
        A name whose casefolded form is not in ``taken``.
    """
    name = base
    number = 1
    while name.casefold() in taken:
        number += 1
        name = f"{base} ({number})"
    return name


def transform_csv_shoe_gear_to_schema_gear(
    rows: list[dict[str, str]], user_id: uuid.UUID
) -> list[gears_schema.GearCreate]:
    """Turn parsed shoes CSV rows into gear to create.

    Strava allows nameless shoes and Endurain does not. A nameless shoe is named after its brand and model, with
    " (2)", " (3)" and so on when a named shoe of the file or an earlier nameless one has that name (whatever its
    case). One with neither brand nor model gets the default name plus the next number the file leaves free. The
    names follow from the file alone, so importing it again names each shoe as before and it is skipped as one the
    user has.

    Args:
        rows: Parsed ``shoes.csv`` rows.
        user_id: The user the shoes belong to.

    Returns:
        The shoes to create.

    Raises:
        InvalidInputError: When a name, brand or model is too long to store.
    """
    name_column, brand_column, model_column = _CSV_COLUMNS[gears_schema.GearType.SHOES]
    taken = {name.casefold() for row in rows if (name := _clean(row[name_column])) is not None}
    next_number = 1
    renamed = 0
    shoes = []
    for row in rows:
        name = _clean(row[name_column])
        brand = _clean(row[brand_column])
        model = _clean(row[model_column])
        if name is None:
            if base := " ".join(f"{brand or ''} {model or ''}".split()):
                name = _free_name(base, taken)
            else:
                while f"{strava_constants.UNNAMED_SHOE_NICKNAME_PREFIX}{next_number}".casefold() in taken:
                    next_number += 1
                name = f"{strava_constants.UNNAMED_SHOE_NICKNAME_PREFIX}{next_number}"
            taken.add(name.casefold())
            renamed += 1
            logger.debug("Shoe name was blank, it has been renamed", extra=core_logger.context(nickname=name))
        shoes.append(_new_gear(user_id, name, brand, model, gears_schema.GearType.SHOES))
    if renamed:
        logger.info("Nameless Strava shoes were renamed", extra=core_logger.context(count=renamed))
    return shoes


def _row_nicknames(
    rows: list[dict[str, str]], gears: list[gears_schema.GearCreate], gear_type: gears_schema.GearType
) -> list[str | None]:
    """Return the nickname each CSV row's gear is stored under, as the transform of its gear type named it.

    Args:
        rows: Parsed gear CSV rows.
        gears: The gear the transform made of the rows.
        gear_type: Which export file the rows are from.

    Returns:
        One nickname per row; None for a bike row without a name, which has no gear.
    """
    if gear_type == gears_schema.GearType.BIKE:
        return [_clean(row[_CSV_COLUMNS[gear_type][0]]) for row in rows]
    # A shoe is made of every row, in order.
    return [gear.nickname for gear in gears]


def _sport_claims(
    rows: list[dict[str, str]], nicknames: list[str | None], gear_type: gears_schema.GearType
) -> dict[activity_constants.ActivityType, set[str]]:
    """Collect the activity types each gear of a gear CSV claims as its default.

    Rows naming one gear (whatever its case) pool their claims. A sport Endurain has no activity type for, and an
    activity type that does not take the gear type, are left out and counted in the log.

    Args:
        rows: Parsed gear CSV rows.
        nicknames: The nickname each row's gear is stored under.
        gear_type: Which export file the rows are from.

    Returns:
        The casefolded nicknames of the gear claiming each activity type.
    """
    claims: dict[activity_constants.ActivityType, set[str]] = {}
    unknown = 0
    refused = 0
    for row, nickname in zip(rows, nicknames, strict=True):
        if nickname is None:
            continue
        for sport in (row.get(_SPORT_TYPES_COLUMNS[gear_type]) or "").split("|"):
            if not sport.strip():
                continue
            activity_type = strava_constants.activity_type_for_sport_name(sport)
            if activity_type is None:
                unknown += 1
            elif gear_type not in activity_constants.GEAR_TYPES_BY_ACTIVITY_TYPE.get(activity_type, frozenset()):
                refused += 1
            else:
                claims.setdefault(activity_type, set()).add(nickname.casefold())
    if unknown or refused:
        logger.debug(
            "Strava default sports left out", extra=core_logger.context(unknown=unknown, not_taking_gear=refused)
        )
    return claims


def _stage_default_gear(
    claims: dict[activity_constants.ActivityType, set[str]],
    gear_type: gears_schema.GearType,
    user_id: uuid.UUID,
    db: Session,
) -> int:
    """Stage the claimed activity types' default gear where it is empty.

    An activity type claimed by two gears is given to neither. The gear is the user's gear of the type the claim's
    nickname names, whether the import created it or the user already had it.

    Args:
        claims: The casefolded nicknames of the gear claiming each activity type.
        gear_type: The gear type of the claiming gear.
        user_id: The user the gear belongs to.
        db: Database session.

    Returns:
        How many default gear assignments were added.
    """
    gear_ids = {
        gear.nickname.casefold(): gear.id
        for gear in gears_integration.get_gear_user(user_id, db)
        if gear.gear_type == gear_type
    }
    ambiguous = [activity_type for activity_type, nicknames in claims.items() if len(nicknames) > 1]
    if ambiguous:
        logger.info(
            "Strava gear claimed one activity type twice, no default set",
            extra=core_logger.context(
                gear_type=gear_type, count=len(ambiguous), activity_types=sorted(t.value for t in ambiguous)
            ),
        )
    proposed = [
        (activity_type, gear_ids[next(iter(nicknames))])
        for activity_type, nicknames in claims.items()
        if len(nicknames) == 1 and next(iter(nicknames)) in gear_ids
    ]
    return users_default_gear_integration.fill_default_gear(proposed, user_id, db)


class GearCsvSaver(Protocol):
    """Callable that streams the request's gear CSV to local disk, capped on bytes."""

    def __call__(self, *, upload_dir: str, filename: str) -> str:
        """Save the upload as ``upload_dir/filename``.

        The router binds the request's file and the size cap to the shared upload writer, so nothing below the
        router handles the transport's file object.

        Args:
            upload_dir: Trusted destination directory.
            filename: Server-generated filename within ``upload_dir``.

        Returns:
            Absolute filesystem path of the saved file.
        """
        ...


def _save_gear_csv(save_csv: GearCsvSaver) -> tuple[tempfile.TemporaryDirectory[str], str]:
    """Stream an uploaded gear CSV to a private temp directory.

    Args:
        save_csv: Saves the uploaded CSV into the directory it is given.

    Returns:
        The temp directory (the caller closes it) and the saved file's path.
    """
    work_dir = tempfile.TemporaryDirectory(prefix="strava-gear-")
    try:
        path = save_csv(upload_dir=work_dir.name, filename="gear.csv")
    except BaseException:
        work_dir.cleanup()
        raise
    return work_dir, path


def _stage_gear_import(
    rows: list[dict[str, str]], user_id: uuid.UUID, gear_type: gears_schema.GearType, db: Session
) -> tuple[strava_schema.StravaGearImportResult, list[uuid.UUID], int]:
    """Stage the bikes or shoes of a gear CSV, their default sports and the audit row; the caller commits.

    Args:
        rows: Parsed gear CSV rows.
        user_id: The user the gear belongs to.
        gear_type: Which export file the rows are from: bikes or shoes.
        db: Database session.

    Returns:
        How many gear entries were created and how many rows created none, the ids of the gear created, and how
        many default gear assignments were added.
    """
    if gear_type == gears_schema.GearType.BIKE:
        gears = transform_csv_bike_gear_to_schema_gear(rows, user_id)
    else:
        gears = transform_csv_shoe_gear_to_schema_gear(rows, user_id)
    created = gears_integration.create_multiple_gears(gears, user_id, db)
    defaults = _stage_default_gear(
        _sport_claims(rows, _row_nicknames(rows, gears, gear_type), gear_type), gear_type, user_id, db
    )
    result = strava_schema.StravaGearImportResult(imported=len(created), skipped=len(rows) - len(created))
    if result.imported:
        jasil_audit.stage(
            db,
            strava_audit_actions.GEAR_IMPORT,
            target_type="user",
            target_id=str(user_id),
            target_owner_id=str(user_id),
            details=strava_audit_actions.GearImportDetails(
                gear_type=_IMPORT_TYPES[gear_type], count=result.imported, skipped=result.skipped
            ),
        )
    return result, created, defaults


def import_gear(
    save_csv: GearCsvSaver, user_id: uuid.UUID, gear_type: gears_schema.GearType, db: Session
) -> strava_schema.StravaGearImportResult:
    """Create the bikes or shoes listed in an uploaded Strava gear CSV.

    The import is audited when it created gear. Each gear becomes the default gear of the activity types its row's
    ``Default Sport Types`` lists, where that type has no default gear of the gear type yet; an activity type two
    gears list is given to neither.

    Args:
        save_csv: Saves the uploaded CSV into the directory it is given.
        user_id: The user the gear belongs to.
        gear_type: Which export file it is: bikes or shoes.
        db: Database session.

    Returns:
        How many gear entries were created, and how many rows of the file created none.

    Raises:
        InvalidInputError: When the file cannot be parsed or lacks the required columns.
    """
    work_dir, path = _save_gear_csv(save_csv)
    try:
        result, _gear_ids, defaults = _stage_gear_import(parse_gear_csv(path, gear_type), user_id, gear_type, db)
        db.commit()
        logger.info(
            "Strava gear import complete",
            extra=core_logger.context(
                gear_type=gear_type, count=result.imported, skipped=result.skipped, defaults=defaults
            ),
        )
        return result
    finally:
        work_dir.cleanup()


def transform_csv_components_to_schema_components(
    rows: list[dict[str, str]], user_id: uuid.UUID, db: Session
) -> list[gear_components_schema.GearComponentCreate]:
    """Turn parsed components CSV rows into the components to create.

    A row is left out when its bike is not one of the user's bikes (or two bikes answer to that name), when
    Endurain has no equivalent of its component type, or when a value is too long to store.

    Args:
        rows: Parsed ``components.csv`` rows.
        user_id: The user the components belong to.
        db: Database session.

    Returns:
        The components to create, in the file's order.
    """
    bike_column, type_column, brand_column, model_column = _COMPONENT_COLUMNS
    bikes: dict[str, list[uuid.UUID]] = {}
    for gear in gears_integration.get_gear_user(user_id, db):
        if gear.gear_type == gears_schema.GearType.BIKE:
            bikes.setdefault(name_key(gear.nickname), []).append(gear.id)
    components = []
    for row in rows:
        bike_ids = bikes.get(name_key(row[bike_column]), [])
        component_type = strava_constants.COMPONENT_TYPES_BY_STRAVA_NAME.get(name_key(row[type_column]))
        if len(bike_ids) != 1 or component_type is None:
            logger.debug(
                "Skipping a Strava component",
                extra=core_logger.context(bikes_named=len(bike_ids), type_known=component_type is not None),
            )
            continue
        try:
            components.append(
                gear_components_schema.GearComponentCreate(
                    gear_id=bike_ids[0],
                    type=component_type,
                    brand=row[brand_column].strip(),
                    model=row[model_column].strip(),
                    active=True,
                )
            )
        except ValidationError:
            logger.debug("Skipping a Strava component with a value too long to store")
    return components


def _stage_components_import(
    rows: list[dict[str, str]], user_id: uuid.UUID, db: Session
) -> tuple[strava_schema.StravaComponentImportResult, list[uuid.UUID]]:
    """Stage the bike components of a ``components.csv`` and the audit row; the caller commits.

    Args:
        rows: Parsed ``components.csv`` rows.
        user_id: The user the components belong to.
        db: Database session.

    Returns:
        How many components were created and how many rows created none, and the ids of the components created.
    """
    components = transform_csv_components_to_schema_components(rows, user_id, db)
    created = gear_components_integration.stage_imported_components(components, user_id, db)
    result = strava_schema.StravaComponentImportResult(imported=len(created), skipped=len(rows) - len(created))
    if result.imported:
        jasil_audit.stage(
            db,
            strava_audit_actions.COMPONENTS_IMPORT,
            target_type="user",
            target_id=str(user_id),
            target_owner_id=str(user_id),
            details=strava_audit_actions.ComponentsImportDetails(count=result.imported, skipped=result.skipped),
        )
    return result, created


def import_components(
    save_csv: GearCsvSaver, user_id: uuid.UUID, db: Session
) -> strava_schema.StravaComponentImportResult:
    """Create the bike components listed in an uploaded Strava ``components.csv``.

    Each goes onto the user's bike its row names. The file has no purchase date, so a component is dated the day it
    is imported. The import is audited when it created components.

    Args:
        save_csv: Saves the uploaded CSV into the directory it is given.
        user_id: The user the components belong to.
        db: Database session.

    Returns:
        How many components were created, and how many rows of the file created none.

    Raises:
        InvalidInputError: When the file cannot be parsed or lacks the required columns.
    """
    work_dir, path = _save_gear_csv(save_csv)
    try:
        result, _component_ids = _stage_components_import(parse_components_csv(path), user_id, db)
        db.commit()
        logger.info(
            "Strava components import complete",
            extra=core_logger.context(count=result.imported, skipped=result.skipped),
        )
        return result
    finally:
        work_dir.cleanup()


def _save_export_member(
    name: str, read_member: activity_ingestion_integration.ArchiveMemberReader, work_dir: str
) -> str | None:
    """Write one gear file of an export's archive to disk.

    Args:
        name: The member's name, one of the fixed gear file names.
        read_member: Reads a member of the archive by name.
        work_dir: Trusted destination directory.

    Returns:
        The saved file's path, or ``None`` when the export has no such file.

    Raises:
        InvalidInputError: When the member is damaged, unsupported or encrypted.
        PayloadTooLargeError: When it is over the gear file size cap.
    """
    try:
        content = read_member(name, strava_constants.GEAR_CSV_MAX_BYTES)
    except activity_ingestion_integration.UNREADABLE_MEMBER_ERRORS as err:
        raise core_exceptions.InvalidInputError(f"The export's {name} could not be read") from err
    if content is None:
        return None
    path = os.path.join(work_dir, name)
    with open(path, "wb") as handle:
        handle.write(content)
    return path


def import_export_gear(
    user_id: uuid.UUID,
    read_member: activity_ingestion_integration.ArchiveMemberReader,
    _member_names: Collection[str],
    db: Session,
) -> activity_ingestion_integration.ImportedGear:
    """Stage the bikes, shoes and bike components a Strava export lists; the caller commits.

    Each of ``bikes.csv``, ``shoes.csv`` and ``components.csv`` is optional and imported as its upload is. The
    components come last, as each goes onto a bike its row names.

    Args:
        user_id: The importing user.
        read_member: Reads a member of the archive by name.
        _member_names: The archive's member names; the gear files' names are fixed, so they are not needed.
        db: Database session.

    Returns:
        The gear and components created and skipped; zeros for a file the export does not have.

    Raises:
        InvalidInputError: When a gear file cannot be read, lacks the required columns or holds a value too long
            to store.
        PayloadTooLargeError: When a gear file is over the size or row cap.
    """
    gear_files = (
        (strava_constants.BULK_IMPORT_BIKES_FILE, gears_schema.GearType.BIKE),
        (strava_constants.BULK_IMPORT_SHOES_FILE, gears_schema.GearType.SHOES),
    )
    gear_ids: list[uuid.UUID] = []
    component_ids: list[uuid.UUID] = []
    gear_skipped = components_skipped = 0
    with tempfile.TemporaryDirectory(prefix="strava-export-gear-") as work_dir:
        for name, gear_type in gear_files:
            if (path := _save_export_member(name, read_member, work_dir)) is None:
                continue
            result, created, _defaults = _stage_gear_import(parse_gear_csv(path, gear_type), user_id, gear_type, db)
            gear_ids.extend(created)
            gear_skipped += result.skipped
        components_file = strava_constants.BULK_IMPORT_COMPONENTS_FILE
        if (path := _save_export_member(components_file, read_member, work_dir)) is not None:
            components, component_ids = _stage_components_import(parse_components_csv(path), user_id, db)
            components_skipped = components.skipped
    return activity_ingestion_integration.ImportedGear(
        gear_ids=gear_ids,
        gear_skipped=gear_skipped,
        component_ids=component_ids,
        components_skipped=components_skipped,
    )
