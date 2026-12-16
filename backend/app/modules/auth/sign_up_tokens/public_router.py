"""Unauthenticated sign-up and email-verification endpoints."""

from fastapi import APIRouter, Request, status

import core.dependencies as core_dependencies
import core.rate_limit as core_rate_limit
import modules.auth.sign_up_tokens.schema as sign_up_schema
import modules.auth.sign_up_tokens.service as sign_up_service
import modules.users.users.schema as users_schema

router = APIRouter()


@router.post(
    "/sign-up/request",
    response_model=sign_up_schema.SignUpRead,
    responses={
        400: {
            "description": "A password was sent while the email address is verified first, or none was sent while "
            "it is not (the `password-required` problem type)."
        },
        403: {"description": "Sign-up is not enabled on this server."},
    },
)
@core_rate_limit.limiter.limit(core_rate_limit.SENSITIVE, key_func=core_rate_limit.client_network_key)
def signup(
    request: Request,
    user: users_schema.UserSignup,
    state: core_dependencies.PlatformState,
    db: core_dependencies.DbSession,
) -> sign_up_schema.SignUpRead:
    """Create an account using the configured sign-up policy."""
    return sign_up_service.signup(user, state, db)


@router.post(
    "/email-change/cancel",
    response_model=sign_up_schema.EmailChangeCancelRead,
    responses={
        400: {
            "description": "The token is malformed, more than seven days old, or names a change that was already "
            "reverted."
        },
    },
)
@core_rate_limit.limiter.limit(core_rate_limit.SENSITIVE, key_func=core_rate_limit.client_network_key)
def cancel_email_change(
    request: Request,
    cancel_data: sign_up_schema.EmailChangeCancel,
    db: core_dependencies.DbSession,
) -> sign_up_schema.EmailChangeCancelRead:
    """Report an email change as not made by its owner, with the link emailed to the account's address.

    The link works once, for seven days after the change was requested, whether the change was confirmed, is still
    pending, was replaced by a later request or expired unconfirmed. Using it reverts the change and every later change
    of the account still inside its window, and voids any pending one. When one of them was confirmed, the address the
    link was mailed to is put back unless another account holds it now. Every session of the account ends, and its API
    keys and unused password-reset links are revoked, either way. The answer says whether any change of the run had
    been confirmed and whether the previous address was restored.
    """
    return sign_up_service.cancel_email_change(cancel_data.token, db)


@router.post(
    "/sign-up/confirm",
    response_model=sign_up_schema.SignUpRead,
    responses={
        400: {
            "description": "The token is unknown, used, expired or not a sign-up token, or the account takes no "
            "password from a link."
        },
        403: {
            "description": "Sign-up is not enabled on this server (the `permission-denied` problem type), or the "
            "sign-up is confirmed while email verification is turned off on this server (the "
            "`email-verification-disabled` problem type)."
        },
    },
)
@core_rate_limit.limiter.limit(core_rate_limit.SENSITIVE, key_func=core_rate_limit.client_network_key)
def confirm_sign_up(
    request: Request,
    confirm_data: sign_up_schema.SignUpConfirm,
    db: core_dependencies.DbSession,
) -> sign_up_schema.SignUpRead:
    """Confirm a sign-up with the token of its emailed link and choose the account's password.

    Refused while sign-up is turned off when the token belongs to a pending sign-up, which stays pending and keeps
    its link; an account an administrator activated without a password can still choose one.
    """
    return sign_up_service.confirm_sign_up(confirm_data.token, confirm_data.password, db)


@router.post(
    "/email-change/confirm",
    response_model=None,
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        400: {
            "description": "The token is unknown, used, expired or not an email-change token, or the change was "
            "requested before a security change of the account."
        },
        409: {"description": "Another account holds the new address now."},
    },
)
@core_rate_limit.limiter.limit(core_rate_limit.SENSITIVE, key_func=core_rate_limit.client_network_key)
def confirm_email_change(
    request: Request,
    confirm_data: sign_up_schema.EmailChangeConfirm,
    db: core_dependencies.DbSession,
) -> None:
    """Confirm an email change with the token of the link emailed to the new address."""
    sign_up_service.confirm_email_change(confirm_data.token, db)


@router.post(
    "/sign-up/resend",
    response_model=sign_up_schema.SignUpRead,
    responses={403: {"description": "Sign-up is not enabled on this server (the `permission-denied` problem type)."}},
)
@core_rate_limit.limiter.limit(core_rate_limit.SENSITIVE, key_func=core_rate_limit.client_network_key)
def resend_verification_email(
    request: Request,
    resend_data: sign_up_schema.SignUpResend,
    state: core_dependencies.PlatformState,
    db: core_dependencies.DbSession,
) -> sign_up_schema.SignUpRead:
    """Send a sign-up's verification email again; the answer is the same whether or not the address is registered.

    Refused while sign-up is turned off, whatever the address.
    """
    return sign_up_service.resend_sign_up_verification_email(resend_data.email, state, db)
