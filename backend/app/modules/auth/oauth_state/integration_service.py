"""OAuth-state operations exposed to auth peers."""

import uuid

from sqlalchemy.orm import Session

import modules.auth.oauth_state.constants as oauth_state_constants
import modules.auth.oauth_state.crud as oauth_state_crud
import modules.auth.oauth_state.schema as oauth_state_schema
import modules.auth.oauth_state.service as oauth_state_service
import modules.auth.oauth_state.utils as oauth_state_utils


def create_oauth_state(
    state_id: str,
    nonce: str,
    client_type: str,
    ip_address: str | None,
    db: Session,
    *,
    idp_id: uuid.UUID | None = None,
    redirect_path: str | None = None,
    code_challenge: str | None = None,
    code_challenge_method: str | None = None,
    user_id: uuid.UUID | None = None,
    browser_binding_hash: str | None = None,
    idp_code_verifier: str | None = None,
    purpose: oauth_state_constants.OAuthStatePurpose,
    session_id: uuid.UUID | None = None,
    action: str | None = None,
    ends_other_sessions: bool = False,
    security_generation: int | None = None,
    app_id: str | None = None,
    app_name: str | None = None,
) -> oauth_state_schema.OAuthStateRead:
    """Stage an OAuth-state row, its nonce and PKCE verifier stored encrypted."""
    return oauth_state_service.create_oauth_state(
        state_id,
        nonce,
        client_type,
        ip_address,
        db,
        idp_id=idp_id,
        redirect_path=redirect_path,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        user_id=user_id,
        browser_binding_hash=browser_binding_hash,
        idp_code_verifier=idp_code_verifier,
        purpose=purpose,
        session_id=session_id,
        action=action,
        ends_other_sessions=ends_other_sessions,
        security_generation=security_generation,
        app_id=app_id,
        app_name=app_name,
    )


def get_oauth_state_by_id_and_not_used(state_id: str, db: Session) -> oauth_state_schema.OAuthStateRead | None:
    """Return an unused, unexpired OAuth state."""
    return oauth_state_service.get_oauth_state_by_id_and_not_used(state_id, db)


def get_oauth_state_by_id_not_expired(state_id: str, db: Session) -> oauth_state_schema.OAuthStateRead | None:
    """Return an unexpired OAuth state."""
    return oauth_state_service.get_oauth_state_by_id_not_expired(state_id, db)


def mark_oauth_state_used(state_id: str, db: Session) -> bool:
    """Stage an OAuth-state claim."""
    return oauth_state_crud.mark_oauth_state_used(state_id, db)


def stamp_security_generation(state_id: str, generation: int, db: Session) -> bool:
    """Stage the account security generation a login flow is redeemed under; False when no state matched."""
    return oauth_state_crud.stamp_security_generation(state_id, generation, db)


def delete_oauth_state(oauth_state_id: str, db: Session) -> int:
    """Stage OAuth-state deletion."""
    return oauth_state_crud.delete_oauth_state(oauth_state_id, db)


def delete_oauth_states(oauth_state_ids: list[str], db: Session) -> int:
    """Stage deletion of several OAuth states."""
    return oauth_state_crud.delete_oauth_states(oauth_state_ids, db)


def create_state_id_and_nonce() -> tuple[str, str]:
    """Generate random state and nonce values."""
    return oauth_state_utils.create_state_id_and_nonce()
