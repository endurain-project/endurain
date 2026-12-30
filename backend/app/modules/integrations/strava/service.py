"""Strava account linking: the OAuth state and the application it carries, unlinking and revoked data."""

import secrets
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import jasil.audit as jasil_audit
import requests
from pydantic import ValidationError
from sqlalchemy.orm import Session

import core.database as core_database
import core.exceptions as core_exceptions
import core.key_rotation as core_key_rotation
import core.logger as core_logger
import modules.activities.activity.integration_service as activity_integration
import modules.auth.identity_providers.constants as identity_providers_constants
import modules.auth.identity_providers.contracts as identity_providers_contracts
import modules.gears.gear.integration_service as gears_integration
import modules.integrations.strava.audit_actions as strava_audit_actions
import modules.integrations.strava.client_service as strava_client_service
import modules.integrations.strava.constants as strava_constants
import modules.integrations.strava.contracts as strava_contracts
import modules.integrations.strava.crud as strava_crud
import modules.integrations.strava.oauth_state_store as strava_oauth_state_store
import modules.integrations.strava.rate_limit_store as strava_rate_limit_store
import modules.integrations.strava.schema as strava_schema
import modules.notifications.integration_service as notifications_integration
import modules.notifications.schema as notifications_schema
import modules.users.users_profile.contracts as users_profile_contracts

logger = core_logger.get_logger(__name__)


def begin_state(
    user_id: uuid.UUID,
    credentials: strava_schema.StravaClientCredentials,
    verify_step_up: identity_providers_contracts.StepUpVerifier,
    oauth_states: strava_oauth_state_store.StravaOAuthStateStore,
    db: Session,
) -> str:
    """Issue the one-time state that correlates the OAuth callback with the user, after the user's step-up.

    The application the user entered is held with the state and stored only when the link completes, together with
    the tokens issued through it, so a sign-in the user abandons changes nothing. The step-up is verified, and
    committed so a spent backup code stays spent, before the state is issued.

    Args:
        user_id: The authenticated user.
        credentials: The Strava application's client id and secret, and the user's step-up.
        verify_step_up: Verifies the step-up for the calling user.
        oauth_states: The one-time OAuth state store.
        db: Database session.

    Returns:
        The opaque state, to be sent to Strava and handed back with the authorization code.

    Raises:
        StepUpFailedError: If the step-up does not verify.
    """
    verify_step_up(credentials.step_up, identity_providers_constants.StepUpAction.STRAVA_CLIENT_SET)
    db.commit()
    state = secrets.token_urlsafe(strava_constants.OAUTH_STATE_BYTES)
    oauth_states.begin(
        user_id,
        state,
        strava_contracts.StravaClient(
            client_id=str(credentials.client_id), client_secret=credentials.client_secret.get_secret_value()
        ),
    )
    logger.debug("Strava state stored", extra=core_logger.context(user_id=user_id))
    return state


def unlink_account(user_id: uuid.UUID, rate_limits: strava_rate_limit_store.StravaRateLimitStore) -> bool:
    """Disconnect the user's Strava account and delete what was imported from it.

    Runs on a worker, never a request. The access token is refreshed first when it has expired or is about
    to, because Strava refuses to deauthorize with an expired one and the app would stay authorized in the
    user's Strava settings. Strava is then asked to revoke the authorization, with no database session
    open. A grant Strava already refused has nothing to revoke, and a refresh or deauthorization that fails
    otherwise is logged: the account is unlinked locally anyway. A rate-limited refresh is the exception, as
    it stops the unlink with nothing changed: the account stays linked, the unlink job waits for the limit, and
    its next run revokes it. The imported activities are deleted in batches, one transaction each, and the gear and the
    unlink then commit together last, so an interrupted unlink still finds the account linked and finishes
    when it runs again.

    Args:
        user_id: The user to unlink.
        rate_limits: The shared Strava rate-limit state.

    Returns:
        True once unlinked, False when Strava was not linked.

    Raises:
        NotFoundError: When the user has no Strava rows.
        TooManyRequestsError: When Strava's rate limit is active, or another process is refreshing the token; the
            sync runner defers the unlink until it clears.
    """
    with core_database.SessionLocal() as db:
        integration = strava_client_service.fetch_integration_and_validate_token(user_id, db)

    if integration is None:
        logger.debug("Strava not linked, nothing to unlink", extra=core_logger.context(user_id=user_id))
        return False

    try:
        strava_client_service.refresh_user_strava_token(user_id, rate_limits)
        with core_database.SessionLocal() as db:
            refreshed = strava_client_service.fetch_integration_and_validate_token(user_id, db)
        if refreshed is not None:
            strava_client_service.create_strava_client(refreshed).deauthorize()
    except strava_client_service.StravaTokenRejectedError:
        logger.info(
            "Strava already revoked the authorization, unlinking locally", extra=core_logger.context(user_id=user_id)
        )
    except (requests.RequestException, core_exceptions.CryptographyError, core_exceptions.DependencyFailedError) as err:
        logger.warning(
            "Strava refused the deauthorization, unlinking locally anyway",
            extra=core_logger.context(user_id=user_id),
            exc_info=err,
        )

    deleted, _ = _delete_strava_data(
        user_id, lambda _db: True, lambda _deleted, db: strava_crud.unlink_strava_account(user_id, db)
    )
    logger.info("Strava unlinked", extra=core_logger.context(user_id=user_id, deleted_activities=deleted))
    return True


def _delete_strava_data[T](
    user_id: uuid.UUID, still_wanted: Callable[[Session], bool], finish: Callable[[int, Session], T]
) -> tuple[int, T | None]:
    """Delete the activities and gear imported from Strava, then run ``finish`` in the last transaction.

    The activities go in batches, one transaction each. The gear, the activities a sync stored since the last batch
    and what ``finish`` stages commit together last, under the lock of the user's Strava rows, so an interrupted
    deletion still finds its marker and finishes when it runs again, and nothing a sync stores meanwhile is left.
    Every transaction asks ``still_wanted`` before it deletes anything, and the deletion stops at the first no.

    Args:
        user_id: The user whose Strava data to delete.
        still_wanted: Tells, on the transaction's session, whether the deletion is still wanted; it locks what it
            reads, so the answer holds until that transaction commits.
        finish: Stages the closing changes, given the count of deleted activities, on the session that deletes the
            gear; it must not commit.

    Returns:
        The number of activities deleted, and what ``finish`` returned, or ``None`` when the deletion stopped.
    """
    deleted, completed = _delete_imported_activities(user_id, still_wanted)
    if not completed:
        return deleted, None
    with core_database.SessionLocal() as db:
        # Locked before anything is read, so a sync storing meanwhile commits first and what it stored goes too
        strava_crud.lock_strava_rows(user_id, db)
        if not still_wanted(db):
            return deleted, None
        while late := activity_integration.delete_all_strava_activities(
            user_id, db, limit=strava_constants.UNLINK_DELETE_BATCH_SIZE
        ):
            deleted += late
        gears_integration.delete_all_strava_gear_for_user(user_id, db)
        result = finish(deleted, db)
        db.commit()
    logger.debug("Strava gear deleted with the closing changes", extra=core_logger.context(user_id=user_id))
    return deleted, result


def delete_revoked_data(user_id: uuid.UUID) -> bool:
    """Delete a user's Strava data once the grace period after a revocation has passed.

    Runs on a worker. Nothing is asked of Strava: the access is already gone. The user's own Strava export
    uploads, which carry no Strava activity id, stay, and so do the client id and secret. The revocation mark is
    cleared, the user told and the deletion audited in the transaction that deletes the gear. Every transaction
    first checks, under the lock of the Strava link, that the access is still revoked, so a relink stops the
    deletion and nothing the relinked account imports is deleted.

    Args:
        user_id: The user whose access was revoked.

    Returns:
        True when the data was deleted, False when the user relinked or the grace period has not passed.
    """
    cutoff = datetime.now(UTC) - timedelta(days=strava_constants.REVOKED_DATA_GRACE_DAYS)

    def still_revoked(db: Session) -> bool:
        # A relink clears the revocation, so nothing it imports is deleted and the user is not told
        return strava_crud.lock_strava_link_if_revoked_before(user_id, cutoff, db)

    def finish(deleted_activities: int, db: Session) -> tuple[notifications_schema.NotificationRead, str]:
        strava_crud.clear_strava_revoked_at(user_id, db)
        jasil_audit.stage(
            db,
            strava_audit_actions.DATA_DELETE,
            target_type="user",
            target_id=str(user_id),
            target_owner_id=str(user_id),
            details=strava_audit_actions.DataDeleteDetails(activity_count=deleted_activities),
        )
        return notifications_integration.create_strava_data_deleted_notification(user_id, db)

    deleted, told = _delete_strava_data(user_id, still_revoked, finish)
    if told is None and deleted == 0:
        logger.debug("Strava data not due for deletion", extra=core_logger.context(user_id=user_id))
        return False
    if told is None:
        logger.info(
            "Strava relinked while its revoked data was deleted",
            extra=core_logger.context(user_id=user_id, deleted_activities=deleted),
        )
        return False
    notifications_integration.push_notification(user_id, *told)
    logger.info(
        "Strava data deleted after revocation", extra=core_logger.context(user_id=user_id, deleted_activities=deleted)
    )
    return True


def _delete_imported_activities(user_id: uuid.UUID, still_wanted: Callable[[Session], bool]) -> tuple[int, bool]:
    """Delete the activities imported from Strava, one batch per transaction.

    Args:
        user_id: The user to clear.
        still_wanted: Asked first in every batch's transaction; a no stops the deletion before that batch.

    Returns:
        The number of activities deleted, and whether every one went.
    """
    total = 0
    while True:
        with core_database.SessionLocal() as db:
            if not still_wanted(db):
                return total, False
            deleted = activity_integration.delete_all_strava_activities(
                user_id, db, limit=strava_constants.UNLINK_DELETE_BATCH_SIZE
            )
            db.commit()
        total += deleted
        logger.debug(
            "Strava activities deleted in a batch", extra=core_logger.context(user_id=user_id, deleted=deleted)
        )
        if deleted < strava_constants.UNLINK_DELETE_BATCH_SIZE:
            return total, True


def revoked_user_ids_due(after_id: uuid.UUID | None, limit: int) -> list[uuid.UUID]:
    """Page through the users whose Strava data is due for deletion, in a short session of its own.

    Args:
        after_id: Return only users with an id greater than this.
        limit: Maximum number of user ids to return.

    Returns:
        The user ids whose access was revoked longer ago than the grace period, ascending.
    """
    cutoff = datetime.now(UTC) - timedelta(days=strava_constants.REVOKED_DATA_GRACE_DAYS)
    with core_database.SessionLocal() as db:
        return strava_crud.list_user_ids_with_strava_revoked_before(cutoff, after_id, limit, db)


def linked_user_ids(after_id: uuid.UUID | None, limit: int) -> list[uuid.UUID]:
    """Page through the users who have linked Strava, in a short session of its own.

    Args:
        after_id: Return only users with an id greater than this.
        limit: Maximum number of user ids to return.

    Returns:
        The linked user ids, ascending.
    """
    with core_database.SessionLocal() as db:
        return strava_crud.list_user_ids_with_strava_linked(after_id, limit, db)


def reencrypt_stored_secrets(db: Session) -> None:
    """Re-encrypt the Strava applications and tokens under the first FERNET_KEY; does nothing while one key is set.

    Args:
        db: SQLAlchemy database session.
    """
    core_key_rotation.reencrypt_in_batches(
        "strava_clients",
        lambda after_id, limit: strava_crud.stage_reencrypt_batch_strava_clients(after_id, limit, db),
        db,
    )
    core_key_rotation.reencrypt_in_batches(
        "strava_links",
        lambda after_id, limit: strava_crud.stage_reencrypt_batch_strava_links(after_id, limit, db),
        db,
    )


def export_profile_records(user_id: uuid.UUID, db: Session) -> list[strava_schema.StravaProfileSettings]:
    """List the user's Strava settings for a profile export: the gear sync setting, never a token or credential.

    Args:
        user_id: The exporting user.
        db: Database session.

    Returns:
        The one settings record, or none when the user has no Strava rows.
    """
    integration = strava_crud.get_strava_integration(user_id, db)
    return [strava_schema.StravaProfileSettings(sync_gear=integration.sync_gear)] if integration is not None else []


def restore_profile_records(
    records: list[dict[str, Any]], user_id: uuid.UUID, ids: users_profile_contracts.ProfileIdMaps, db: Session
) -> int:
    """Stage the Strava gear sync setting a profile archive carries for the importing user.

    Only the setting is read: tokens and the application belong to the account that linked them, so a crafted
    archive cannot plant them on the importing account.
    The setting lives with the link, which an unlink clears with it, so an account that is not linked takes none.

    Args:
        records: The archived settings records.
        user_id: The importing user.
        ids: The ids restored by earlier sections; the settings read none.
        db: Database session.

    Returns:
        1 when the setting was staged, 0 when the archive holds none or an invalid one, or Strava is not linked.

    Raises:
        NotFoundError: If the user has no Strava link row.
    """
    value = records[0].get("sync_gear") if records else None
    if value is None:
        return 0
    try:
        settings = strava_schema.StravaProfileSettings(sync_gear=value)
    except ValidationError:
        logger.warning("Skipped invalid Strava settings in a profile import")
        return 0
    if not strava_crud.set_strava_sync_gear_if_linked(user_id, settings.sync_gear, db):
        logger.info("Skipped the Strava gear sync setting of a profile import: Strava is not linked")
        return 0
    return 1
