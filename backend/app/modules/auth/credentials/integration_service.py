"""Credential operations used by authentication peers."""

import uuid

from sqlalchemy import Select
from sqlalchemy.orm import Session

import modules.auth.credentials.contracts as credentials_contracts
import modules.auth.credentials.crud as credentials_crud
import modules.auth.credentials.password_hasher as credentials_password_hasher
import modules.auth.credentials.service as credentials_service
import modules.server_settings.schema as server_settings_schema

PasswordHasher = credentials_password_hasher.PasswordHasher


def get_credential(user_id: uuid.UUID, db: Session) -> credentials_contracts.CredentialRead | None:
    """Return the user's local credential DTO."""
    return credentials_service.get_credential(user_id, db)


def is_password_change_required(user_id: uuid.UUID, db: Session) -> bool:
    """Return whether a user's password was set by an administrator and must be replaced at the next sign-in."""
    return credentials_service.is_password_change_required(user_id, db)


def get_password_hash(user_id: uuid.UUID, db: Session) -> str | None:
    """Return a user's stored local password hash."""
    return credentials_service.get_password_hash(user_id, db)


def has_local_password(user_id: uuid.UUID, db: Session) -> bool:
    """Return whether a user has a local password."""
    return credentials_service.has_local_password(user_id, db)


def set_local_password_hash(user_id: uuid.UUID, password_hash: str, db: Session, *, change_required: bool) -> None:
    """Stage a user's local password hash and whether its owner must replace the password at the next sign-in."""
    credentials_service.set_local_password_hash(user_id, password_hash, db, change_required=change_required)


def replace_verified_hash(user_id: uuid.UUID, verified_hash: str, password_hash: str, db: Session) -> None:
    """Stage a new hash of a password that was just verified, unless another password was set since."""
    credentials_service.replace_verified_hash(user_id, verified_hash, password_hash, db)


def require_password_change(user_id: uuid.UUID, db: Session) -> None:
    """Stage the requirement that a user replace their password at the next sign-in, keeping the current one."""
    credentials_service.require_password_change(user_id, db)


def generate_password_for_access_type(
    server_settings: server_settings_schema.ServerSettingsRead, access_type: str
) -> str:
    """Generate a random password of letters and digits that meets the server's minimum length for an account type."""
    return credentials_service.generate_password_for_access_type(server_settings, access_type)


def validate_and_hash_password_for_user(
    server_settings: server_settings_schema.ServerSettingsRead,
    access_type: str,
    password: str,
    db: Session,
    *,
    username: str,
    email: str,
) -> str:
    """Validate a password against the account's policy, username and email, and return its hash."""
    return credentials_service.validate_and_hash_password_for_user(
        server_settings, access_type, password, username=username, email=email
    )


def reject_breached_password(
    server_settings: server_settings_schema.ServerSettingsRead, password: str, db: Session
) -> None:
    """Refuse a known-breached password when the check is on; ends the open transaction before the network call."""
    credentials_service.reject_breached_password(server_settings, password, db)


def ensure_password_differs_from_current(user_id: uuid.UUID, new_password: str, db: Session) -> None:
    """Refuse a new password that is the user's current one."""
    credentials_service.ensure_password_differs_from_current(user_id, new_password, db)


def verify_and_update_password(
    password: str, stored_hash: str, password_hasher: credentials_password_hasher.PasswordHasher
) -> tuple[bool, str | None]:
    """Verify a typed password against its stored hash; a replacement hash is returned when it should be updated."""
    return credentials_service.verify_and_update_password(password, stored_hash, password_hasher)


def allows_password_sign_in(server_settings: server_settings_schema.ServerSettingsRead, access_type: str) -> bool:
    """Return whether an account type may sign in with a local password under the server's settings."""
    return credentials_service.allows_password_sign_in(server_settings, access_type)


def get_password_hasher() -> credentials_password_hasher.PasswordHasher:
    """Return the configured password hasher."""
    return credentials_password_hasher.get_password_hasher()


def select_credentialed_user_ids() -> Select[uuid.UUID]:
    """Return a query for the ids of the users who have a local credential, for a caller to filter with."""
    return credentials_crud.select_credentialed_user_ids()
