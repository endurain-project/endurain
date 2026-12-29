"""Linking a Garmin Connect account: the background login or key exchange, the MFA hand-off and the link job.

Owns the dedicated login threads. Unlinking and the sessions a linked account's syncs use live in
:mod:`modules.integrations.garmin.service`.
"""

import time
import uuid
from collections.abc import Callable
from typing import Any

import garminconnect
import jasil.audit as jasil_audit
from pydantic import SecretStr
from sqlalchemy.orm import Session

import core.database as core_database
import core.exceptions as core_exceptions
import core.job_status as core_job_status
import core.logger as core_logger
import core.sync_runner as core_sync_runner
import modules.auth.identity_providers.constants as identity_providers_constants
import modules.auth.identity_providers.contracts as identity_providers_contracts
import modules.auth.schema as auth_schema
import modules.health.health_ingestion.integration_service as health_ingestion_integration
import modules.integrations.garmin.audit_actions as garmin_audit_actions
import modules.integrations.garmin.client_service as garmin_client_service
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.crud as garmin_crud
import modules.integrations.garmin.link_state_store as garmin_link_state_store
import modules.integrations.garmin.mfa_code_store as garmin_mfa_code_store
import modules.integrations.garmin.personal_api_client_service as garmin_personal_api_client_service
import modules.integrations.garmin.schema as garmin_schema
import modules.integrations.garmin.token_utils as garmin_token_utils
import modules.websocket.integration_service as websocket_integration

logger = core_logger.get_logger(__name__)

# Logins run here, not on the request threadpool: one waits up to MFA_WAIT_SECONDS for the
# user's code, and a few users linking at once must not leave the API without worker threads.
_link_pool = core_sync_runner.link_pool("garmin-link")


class _MfaCodeTimeoutError(Exception):
    """No MFA code arrived within ``MFA_WAIT_SECONDS``, so the login is abandoned before Garmin is asked."""


def shutdown_link_pool(*, wait: bool = False) -> None:
    """Stop accepting link attempts and release the login threads.

    Args:
        wait: Whether to wait for logins still running.
    """
    _link_pool.shutdown(wait=wait)


def wait_for_mfa_code(
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    mfa_codes: garmin_mfa_code_store.GarminMFACodeStore,
    link_states: garmin_link_state_store.GarminLinkStateStore,
) -> str:
    """Ask for an MFA code through the shared link state and wait for the user to submit it.

    The prompt is the ``mfa_required`` state the browser polls, so it reaches the user on
    whichever replica answers the poll. The code arrives through the shared code store the
    same way.

    Args:
        user_id: The user linking Garmin Connect.
        job_id: The link job waiting for the code.
        mfa_codes: Shared store the submitted code lands in.
        link_states: Shared store of the link attempt's state.

    Returns:
        The submitted code.

    Raises:
        _MfaCodeTimeoutError: When no code arrived within ``MFA_WAIT_SECONDS``.
    """
    link_states.set_status(user_id, job_id, core_job_status.JobState.RUNNING, mfa_required=True)
    job = link_states.current_job(user_id)
    if job is not None:
        websocket_integration.push_job_changed(user_id, job.id, job.kind)
    for _ in range(garmin_constants.MFA_WAIT_SECONDS):
        code = mfa_codes.get_code(user_id)
        if code is not None:
            link_states.set_status(user_id, job_id, core_job_status.JobState.RUNNING)
            return code
        time.sleep(1)
    raise _MfaCodeTimeoutError


def _verify_link_step_up(
    user_id: uuid.UUID,
    step_up: auth_schema.StepUpVerification,
    verify_step_up: identity_providers_contracts.StepUpVerifier,
    db: Session,
) -> None:
    """Verify the step-up that linking needs and commit it, so a spent backup code stays spent.

    Args:
        user_id: The user linking Garmin Connect.
        step_up: The user's step-up verification.
        verify_step_up: Verifies the step-up for the calling user.
        db: Database session.

    Raises:
        StepUpFailedError: When the step-up does not verify.
    """
    verify_step_up(step_up, identity_providers_constants.StepUpAction.GARMIN_LINK)
    db.commit()
    logger.debug("Garmin Connect link step-up verified", extra=core_logger.context(user_id=user_id))


def start_link(
    user_id: uuid.UUID,
    login: garmin_schema.GarminLogin,
    verify_step_up: identity_providers_contracts.StepUpVerifier,
    mfa_codes: garmin_mfa_code_store.GarminMFACodeStore,
    link_states: garmin_link_state_store.GarminLinkStateStore,
    db: Session,
) -> garmin_schema.GarminLinkStatus:
    """Start linking a Garmin Connect account on a dedicated worker thread and return at once.

    The outcome is recorded in the shared link state. The credentials stay in this
    process's memory and are never stored, which is why this is not a durable job. The step-up is verified, and
    committed so a spent backup code stays spent, before the attempt is claimed.

    Args:
        user_id: The user linking Garmin Connect.
        login: The Garmin Connect credentials and the user's step-up.
        verify_step_up: Verifies the step-up for the calling user.
        mfa_codes: Shared store the submitted MFA code lands in.
        link_states: Shared store of the link attempt's state.
        db: Database session.

    Returns:
        The attempt's initial status.

    Raises:
        StepUpFailedError: When the step-up does not verify.
        ConflictError: When an attempt for this user is already running.
        PoolFullError: When every login thread of this process is busy.
    """
    _verify_link_step_up(user_id, login.step_up, verify_step_up, db)
    # Checked before the attempt is recorded, so a refused login leaves no pending state to poll.
    _link_pool.require_capacity()
    job = core_sync_runner.start_claimed(
        lambda: link_states.begin(user_id, conflict="A Garmin Connect link is already in progress"),
        lambda job: _link_pool.submit(
            link_garminconnect,
            user_id,
            job.id,
            login.username,
            login.password.get_secret_value(),
            mfa_codes,
            link_states,
            login.is_cn,
        ),
        lambda job: link_states.release(user_id),
    )
    return garmin_schema.GarminLinkStatus.model_validate({**job.envelope(), "status": core_job_status.JobState.RUNNING})


def start_api_key_link(
    user_id: uuid.UUID,
    link: garmin_schema.GarminApiKeyLink,
    verify_step_up: identity_providers_contracts.StepUpVerifier,
    link_states: garmin_link_state_store.GarminLinkStateStore,
    db: Session,
) -> garmin_schema.GarminLinkStatus:
    """Start linking a Garmin Connect account with a personal API key on a dedicated worker thread and return at once.

    The outcome is recorded in the shared link state. The key stays in this process's memory until it is
    stored encrypted, which is why this is not a durable job. The step-up is verified, and committed so a spent
    backup code stays spent, before the attempt is claimed.

    Args:
        user_id: The user linking Garmin Connect.
        link: The personal API key, its region and the user's step-up.
        verify_step_up: Verifies the step-up for the calling user.
        link_states: Shared store of the link attempt's state.
        db: Database session.

    Returns:
        The attempt's initial status.

    Raises:
        StepUpFailedError: When the step-up does not verify.
        ConflictError: When an attempt for this user is already running.
        PoolFullError: When every login thread of this process is busy.
    """
    _verify_link_step_up(user_id, link.step_up, verify_step_up, db)
    # Checked before the attempt is recorded, so a refused link leaves no pending state to poll.
    _link_pool.require_capacity()
    job = core_sync_runner.start_claimed(
        lambda: link_states.begin(user_id, conflict="A Garmin Connect link is already in progress"),
        lambda job: _link_pool.submit(link_with_api_key, user_id, job.id, link.api_key, link_states, link.is_cn),
        lambda job: link_states.release(user_id),
    )
    return garmin_schema.GarminLinkStatus.model_validate({**job.envelope(), "status": core_job_status.JobState.RUNNING})


def link_garminconnect(
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    email: str,
    password: str,
    mfa_codes: garmin_mfa_code_store.GarminMFACodeStore,
    link_states: garmin_link_state_store.GarminLinkStateStore,
    is_cn: bool = False,
) -> None:
    """Log in to Garmin Connect, store the token and record the outcome in the link state.

    Blocking; call it through :func:`start_link`. It never raises: every outcome, including a
    failure, ends as the recorded state.

    Args:
        user_id: The user linking Garmin Connect.
        job_id: The link job this run records its state against.
        email: Garmin Connect username.
        password: Garmin Connect password.
        mfa_codes: Shared store the submitted MFA code lands in.
        link_states: Shared store of the link attempt's state.
        is_cn: Whether to authenticate against Garmin's China region.
    """
    # A code left by an earlier attempt must not answer this one's prompt.
    mfa_codes.delete_code(user_id)
    mfa_prompted = False
    mfa_timed_out = False

    def prompt_mfa() -> str:
        """Mark the login as prompted and wait for the user's MFA code.

        Returns:
            The submitted code.

        Raises:
            _MfaCodeTimeoutError: When none arrived in time; the library's login may rewrap it, so the
                timeout is also flagged for :func:`link_garminconnect`.
        """
        nonlocal mfa_prompted, mfa_timed_out
        mfa_prompted = True
        try:
            return wait_for_mfa_code(user_id, job_id, mfa_codes, link_states)
        except _MfaCodeTimeoutError:
            mfa_timed_out = True
            raise

    def log_in() -> dict[str, Any]:
        """Log in with the username and password.

        Returns:
            The token to store.

        Raises:
            GarminConnectAuthenticationError: When Garmin Connect refuses the login or returns no token.
        """
        # The library's constructor exposes no timeout, so every call this client makes is bounded by the
        # library's own default (15s in its transport) rather than a setting here — unlike Strava's explicit
        # _TimeoutSession. A library upgrade that changed the default would silently change the bound.
        garmin = garminconnect.Garmin(email=email, password=password, is_cn=is_cn, prompt_mfa=prompt_mfa)
        garmin.login()
        if not garmin.client.di_token:
            raise garminconnect.GarminConnectAuthenticationError("Garmin Connect returned no token")
        return garmin_token_utils.serialize_garmin_token(garmin.client, is_cn)

    def refusal(err: Exception) -> garmin_constants.LinkFailure | None:
        """Name why the login was refused.

        Args:
            err: What the login raised.

        Returns:
            The reason, or ``None`` when the error is not a refusal.
        """
        if isinstance(err, garminconnect.GarminConnectAuthenticationError):
            # The library raises this for a refused password and for a refused MFA code alike.
            return (
                garmin_constants.LinkFailure.INCORRECT_MFA
                if mfa_prompted
                else garmin_constants.LinkFailure.INVALID_CREDENTIALS
            )
        if isinstance(err, garminconnect.GarminConnectTooManyRequestsError):
            return garmin_constants.LinkFailure.TOO_MANY_REQUESTS
        if mfa_timed_out:
            # The library rewraps the timeout, so it is told apart by the flag. Recorded as an incorrect
            # code, the reason that covers a code that did not arrive in time.
            return garmin_constants.LinkFailure.INCORRECT_MFA
        return None

    try:
        _link_and_record(user_id, job_id, link_states, garmin_constants.GarminLinkMethod.PASSWORD, log_in, refusal)
    finally:
        mfa_codes.delete_code(user_id)


def link_with_api_key(
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    api_key: SecretStr,
    link_states: garmin_link_state_store.GarminLinkStateStore,
    is_cn: bool,
) -> None:
    """Exchange a personal API key with Garmin Connect, store it and record the outcome in the link state.

    The exchange is the only check of the key. Blocking; call it through :func:`start_api_key_link`. It never raises:
    every outcome, including a failure, ends as the recorded state.

    Args:
        user_id: The user linking Garmin Connect.
        job_id: The link job this run records its state against.
        api_key: The personal API key.
        link_states: Shared store of the link attempt's state.
        is_cn: Whether the account is on Garmin's China region.
    """

    def exchange_key() -> dict[str, Any]:
        """Exchange the key once, closing the client's connections whatever the outcome.

        Returns:
            The token to store.

        Raises:
            GarminAuthRejectedError: When Garmin Connect refuses the key.
            GarminRateLimitedError: When Garmin Connect rate limits the account.
        """
        with garmin_personal_api_client_service.PersonalApiClient(api_key.get_secret_value(), is_cn) as client:
            client.exchange_key()
        return garmin_token_utils.serialize_personal_api_key(api_key.get_secret_value(), is_cn)

    def refusal(err: Exception) -> garmin_constants.LinkFailure | None:
        """Name why the key was refused.

        Args:
            err: What the exchange raised.

        Returns:
            The reason, or ``None`` when the error is not a refusal.
        """
        if isinstance(err, garmin_client_service.GarminAuthRejectedError):
            return garmin_constants.LinkFailure.INVALID_API_KEY
        if isinstance(err, garmin_client_service.GarminRateLimitedError):
            return garmin_constants.LinkFailure.TOO_MANY_REQUESTS
        return None

    _link_and_record(
        user_id, job_id, link_states, garmin_constants.GarminLinkMethod.PERSONAL_API_KEY, exchange_key, refusal
    )


def _link_and_record(
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    link_states: garmin_link_state_store.GarminLinkStateStore,
    method: garmin_constants.GarminLinkMethod,
    log_in: Callable[[], dict[str, Any]],
    refusal: Callable[[Exception], garmin_constants.LinkFailure | None],
) -> None:
    """Sign in to Garmin Connect, store the token with its audit row and record the outcome in the link state.

    A linked account's recent health history is queued at once.

    The sign-in runs with no database session open. A personal API key link switches gear sync off, as the key reaches
    no gear; a username and password link leaves the setting as it is. It never raises: a refusal is recorded with its
    reason and audited with it and the method, any other failure is logged and recorded as internal.

    Args:
        user_id: The user linking Garmin Connect.
        job_id: The link job this run records its state against.
        link_states: Shared store of the link attempt's state.
        method: How the account is being linked.
        log_in: Signs in to Garmin Connect and returns the token to store.
        refusal: Names why Garmin Connect refused the link from what ``log_in`` raised, or ``None`` when it is not a
            refusal.
    """
    try:
        token = log_in()
        with core_database.SessionLocal() as db:
            garmin_crud.link_garminconnect_account(
                user_id,
                token,
                db,
                sync_gear=False if method is garmin_constants.GarminLinkMethod.PERSONAL_API_KEY else None,
            )
            jasil_audit.stage(
                db,
                garmin_audit_actions.ACCOUNT_LINK,
                target_type="user",
                target_id=str(user_id),
                target_owner_id=str(user_id),
                details=garmin_audit_actions.LinkFailureDetails(method=method),
            )
            db.commit()
    except Exception as err:
        reason = refusal(err)
        if reason is None:
            logger.error(
                "Internal error while linking Garmin Connect",
                exc_info=err,
                extra=core_logger.context(user_id=user_id),
            )
            link_states.set_status(
                user_id, job_id, core_job_status.JobState.FAILED, garmin_constants.LinkFailure.INTERNAL
            )
            return
        logger.warning(
            "Garmin Connect refused the link attempt",
            exc_info=err,
            extra=core_logger.context(user_id=user_id, reason=reason),
        )
        link_states.set_status(user_id, job_id, core_job_status.JobState.FAILED, reason)
        _record_refused_link(user_id, garmin_audit_actions.LinkFailureReason(reason), method)
    else:
        link_states.set_status(user_id, job_id, core_job_status.JobState.SUCCEEDED)
        health_ingestion_integration.request_first_sync(garmin_constants.PROVIDER_NAME, user_id)


def _record_refused_link(
    user_id: uuid.UUID, reason: garmin_audit_actions.LinkFailureReason, method: garmin_constants.GarminLinkMethod
) -> None:
    """Record that Garmin Connect refused the link.

    Args:
        user_id: The user linking Garmin Connect.
        reason: Why Garmin Connect refused it.
        method: How the account was being linked.
    """
    jasil_audit.record_detached(
        garmin_audit_actions.ACCOUNT_LINK,
        outcome=jasil_audit.Outcome.FAILURE,
        target_type="user",
        target_id=str(user_id),
        target_owner_id=str(user_id),
        details=garmin_audit_actions.LinkFailureDetails(reason=reason, method=method),
    )


def submit_mfa_code(
    user_id: uuid.UUID,
    mfa_code: str,
    mfa_codes: garmin_mfa_code_store.GarminMFACodeStore,
    link_states: garmin_link_state_store.GarminLinkStateStore,
) -> None:
    """Hand the user's MFA code to the login waiting for it.

    Args:
        user_id: The user linking Garmin Connect.
        mfa_code: The code the user entered.
        mfa_codes: Shared store the code lands in.
        link_states: Shared store of the link attempt's state.

    Raises:
        ConflictError: When no login is waiting for a code.
    """
    state = link_states.get(user_id)
    if state is None or not state.mfa_required:
        raise core_exceptions.ConflictError("No Garmin Connect login is waiting for an MFA code")
    mfa_codes.add_code(user_id, mfa_code)
