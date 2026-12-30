"""Application logic for reading and editing server settings."""

from datetime import timedelta
from urllib.parse import urlsplit

import jasil.audit as jasil_audit
from sqlalchemy.orm import Session

import core.config as core_config
import core.etag as core_etag
import core.exceptions as core_exceptions
import core.geocoding as core_geocoding
import core.key_rotation as core_key_rotation
import core.logger as core_logger
import core.network as core_network
import modules.auth.identity_providers.constants as identity_providers_constants
import modules.auth.identity_providers.contracts as identity_providers_contracts
import modules.auth.schema as auth_schema
import modules.server_settings.audit_actions as server_settings_audit_actions
import modules.server_settings.change_utils as server_settings_change_utils
import modules.server_settings.constants as server_settings_constants
import modules.server_settings.contracts as server_settings_contracts
import modules.server_settings.crud as server_settings_crud
import modules.server_settings.event_publishers as server_settings_publishers
import modules.server_settings.mail_service as server_settings_mail_service
import modules.server_settings.schema as server_settings_schema
import modules.server_settings.tile_service as server_settings_tile_service

logger = core_logger.get_logger(__name__)


def _to_admin_read(
    server_settings: server_settings_schema.ServerSettingsRead,
) -> server_settings_schema.ServerSettingsAdminRead:
    """Build the admin response: the stored settings without the API keys.

    Args:
        server_settings: Settings as stored.

    Returns:
        The settings with a flag per API key saying whether one is stored, and the
        settings whose change needs the administrator's step-up, whether the log viewer is available and the admin
        console to link to.
    """
    return server_settings_schema.ServerSettingsAdminRead(
        **server_settings.model_dump(exclude=set(server_settings_constants.SECRET_FIELDS)),
        tileserver_api_key_set=bool(server_settings.tileserver_api_key),
        geocoding_api_key_set=bool(server_settings.geocoding_api_key),
        step_up_fields=sorted(server_settings_constants.SECURITY_FIELDS),
        logs_viewer_enabled=core_config.settings.logs_viewer_enabled,
        admin_console_url=core_config.settings.resolved_admin_console_url,
    )


def get_server_settings(db: Session, *, for_update: bool = False) -> server_settings_schema.ServerSettingsRead:
    """Return the server settings as stored (the tile API key stays encrypted).

    Args:
        db: Database session.
        for_update: Lock the row until the transaction ends; for a read that decides a write.

    Returns:
        The server settings.

    Raises:
        ServiceUnavailableError: If the settings row does not exist. The row is
            created by the migrations, so its absence is a broken install, not a
            missing resource.
    """
    server_settings = server_settings_crud.get_server_settings(db, for_update=for_update)
    if server_settings is None:
        raise core_exceptions.ServiceUnavailableError("Server settings are not initialised.")
    return server_settings


def _session_policy(settings: server_settings_schema.ServerSettingsRead) -> server_settings_contracts.SessionPolicy:
    """Build the session policy from the stored settings.

    Args:
        settings: Settings as stored.

    Returns:
        The session policy. The idle timeout is None while it is disabled; the absolute timeout always applies.
    """
    idle_timeout_enabled = settings.session_idle_timeout_enabled
    return server_settings_contracts.SessionPolicy(
        access_token_ttl=timedelta(minutes=settings.access_token_expire_minutes),
        refresh_token_ttl=timedelta(days=settings.refresh_token_expire_days),
        idle_timeout=timedelta(hours=settings.session_idle_timeout_hours) if idle_timeout_enabled else None,
        absolute_timeout=timedelta(hours=settings.session_absolute_timeout_hours),
        api_key_max_lifetime=timedelta(days=settings.api_key_max_lifetime_days),
    )


def get_session_policy(db: Session) -> server_settings_contracts.SessionPolicy:
    """Return how long tokens and sessions live.

    Args:
        db: Database session.

    Returns:
        The session policy. The idle timeout is None while it is disabled; the absolute
        timeout always applies.

    Raises:
        ServiceUnavailableError: If the settings row does not exist.
    """
    return _session_policy(get_server_settings(db))


def get_access_policy(db: Session) -> server_settings_contracts.AccessPolicy:
    """Return what the server decides about a request's credential, from one read of the settings.

    Args:
        db: Database session.

    Returns:
        The session policy and the MFA requirement.

    Raises:
        ServiceUnavailableError: If the settings row does not exist.
    """
    settings = get_server_settings(db)
    return server_settings_contracts.AccessPolicy(
        session=_session_policy(settings), require_mfa=server_settings_contracts.RequireMfa(settings.require_mfa)
    )


def get_server_settings_for_public(db: Session) -> server_settings_schema.ServerSettingsReadPublic:
    """Return the subset of server settings that is safe to expose unauthenticated.

    Args:
        db: Database session.

    Returns:
        The public settings, with the configured SSO redirect schemes, account links and whether mail is configured.

    Raises:
        ServiceUnavailableError: If the settings row does not exist.
    """
    server_settings = get_server_settings(db)
    public_fields = server_settings.model_dump(
        include=set(server_settings_schema.ServerSettingsReadPublic.model_fields)
    )
    return server_settings_schema.ServerSettingsReadPublic(
        **public_fields,
        allowed_redirect_uris=sorted(core_config.settings.ALLOWED_REDIRECT_URIS),
        mail_configured=server_settings_mail_service.is_mail_configured(db),
        account_portal_links=core_config.settings.resolved_account_portal_links,
    )


def get_server_settings_for_admin(db: Session) -> server_settings_schema.ServerSettingsAdminRead:
    """Return the server settings for an admin to view, without the tile API key.

    Args:
        db: Database session.

    Returns:
        The server settings, with a flag saying whether a tile API key is stored.

    Raises:
        ServiceUnavailableError: If the settings row does not exist.
    """
    return _to_admin_read(get_server_settings(db))


def get_allowed_tile_domains(db: Session) -> list[str]:
    """Return the tile domains the CSP ``img-src`` directive allows.

    Args:
        db: Database session.

    Returns:
        The built-in provider domains plus the configured custom tile server's domain.
        Only the built-in ones when the settings row does not exist.
    """
    try:
        server_settings = get_server_settings(db)
    except core_exceptions.ServiceUnavailableError:
        logger.warning("Server settings row is missing; allowing only the built-in tile domains")
        return server_settings_constants.DEFAULT_ALLOWED_TILE_DOMAINS.copy()
    return server_settings_tile_service.allowed_tile_domains_for_url(server_settings.tileserver_url)


def _geocoding_server(settings: server_settings_schema.ServerSettingsRead) -> tuple[str, ...]:
    """Return what identifies the server the geocoding requests, and with them the API key, go to."""
    service = core_geocoding.GeocodingService(settings.geocoding_service)
    if service == core_geocoding.GeocodingService.GEOCODE:
        return (service.value,)
    host = settings.geocoding_host or core_geocoding.DEFAULT_HOSTS[service]
    return (service.value, host, settings.geocoding_path or "")


def _check_geocoding_key(
    attributes: server_settings_schema.ServerSettingsEdit,
    current: server_settings_schema.ServerSettingsRead,
) -> None:
    """Refuse geocoding settings that lack an API key they need, or would send one where it must not go.

    A stored key belongs to the server it was entered for, so a change of server needs it entered again or removed.
    A Nominatim or Photon service that names no header is sent no key, so one stored beside it may be another
    service's: naming a header needs the key entered again too.

    Args:
        attributes: The request body.
        current: The settings as stored.

    Raises:
        InvalidInputError: If geocode.maps.co has no API key, a stored key would go to a server it was not entered
            for, a new key has no header to be sent in, or a key would be sent over plain HTTP.
    """
    wanted = current.model_copy(update=attributes.model_dump(exclude_unset=True))
    is_geocode = core_geocoding.GeocodingService(wanted.geocoding_service) == core_geocoding.GeocodingService.GEOCODE
    if not wanted.geocoding_api_key:
        if is_geocode:
            raise core_exceptions.InvalidInputError("geocode.maps.co needs an API key")
        return
    key_sent = server_settings_constants.GEOCODING_API_KEY_FIELD in attributes.model_fields_set
    starts_sending = not is_geocode and wanted.geocoding_api_key_header and not current.geocoding_api_key_header
    if not key_sent and (starts_sending or _geocoding_server(wanted) != _geocoding_server(current)):
        raise core_exceptions.InvalidInputError(
            "The stored geocoding API key was not entered for these settings; enter the API key again or remove it"
        )
    if is_geocode:
        return
    if key_sent and not wanted.geocoding_api_key_header:
        raise core_exceptions.InvalidInputError("The geocoding API key needs the name of the header it is sent in")
    if wanted.geocoding_api_key_header and not wanted.geocoding_use_https:
        raise core_exceptions.InvalidInputError("The geocoding API key can only be sent over HTTPS")


def _tile_server(tile_url: str) -> tuple[str, str]:
    """Return the scheme and host of a tile URL template: the server the requests, and with them the API key, go to."""
    parts = urlsplit(tile_url.lower())
    return (parts.scheme, parts.netloc)


def _check_tile_key(
    attributes: server_settings_schema.ServerSettingsEdit,
    current: server_settings_schema.ServerSettingsRead,
) -> None:
    """Refuse a change of tile server that would send it the API key stored for another.

    A stored key belongs to the server it was entered for, so a change of server needs it entered again or removed.

    Args:
        attributes: The request body.
        current: The settings as stored.

    Raises:
        InvalidInputError: If a stored key would go to a server it was not entered for.
    """
    if not current.tileserver_api_key or server_settings_constants.API_KEY_FIELD in attributes.model_fields_set:
        return
    if _tile_server(attributes.tileserver_url) != _tile_server(current.tileserver_url):
        raise core_exceptions.InvalidInputError(
            "The stored tile API key was not entered for this server; enter the API key again or remove it"
        )


def _reject_unsafe_geocoding_host(attributes: server_settings_schema.ServerSettingsEdit) -> None:
    """Refuse a self-hosted geocoding host the server must not dial.

    Resolves DNS, so callers run it without holding the settings row lock.

    Args:
        attributes: The request body.

    Raises:
        InvalidInputError: If the host is one the server must not dial.
    """
    service = core_geocoding.GeocodingService(attributes.geocoding_service)
    if service == core_geocoding.GeocodingService.GEOCODE:
        return
    scheme = "https" if attributes.geocoding_use_https else "http"
    host = attributes.geocoding_host or core_geocoding.DEFAULT_HOSTS[service]
    reason = core_network.url_rejection_reason(f"{scheme}://{host}/reverse", purpose="reverse_geocoding")
    if reason is not None:
        logger.warning("Refused a geocoding host", extra=core_logger.context(reason=reason))
        raise core_exceptions.InvalidInputError(
            f"Geocoding host {reason}; add it to SSRF_ALLOWED_HOSTS for a self-hosted instance"
        )


def get_geocoding_config(db: Session) -> core_geocoding.GeocodingConfig | None:
    """Return the reverse-geocoding configuration, ready to use.

    Args:
        db: Database session.

    Returns:
        The configuration with the API key decrypted, or None when the settings row is missing.

    Raises:
        ServiceUnavailableError: When the stored API key cannot be decrypted.
    """
    row = server_settings_crud.get_server_settings(db)
    if row is None:
        logger.warning("Server settings are unavailable; geocoding is disabled")
        return None
    return core_geocoding.GeocodingConfig(
        service=core_geocoding.GeocodingService(row.geocoding_service),
        host=row.geocoding_host,
        path=row.geocoding_path,
        use_https=row.geocoding_use_https,
        rate_limit=row.geocoding_rate_limit,
        api_key=server_settings_change_utils.decrypt_secret(
            row.geocoding_api_key, server_settings_constants.GEOCODING_API_KEY_LABEL
        ),
        api_key_header=row.geocoding_api_key_header,
    )


def edit_server_settings(
    attributes: server_settings_schema.ServerSettingsEdit,
    step_up: auth_schema.StepUpVerification | None,
    verify_step_up: identity_providers_contracts.StepUpVerifier,
    db: Session,
    *,
    if_match: str,
) -> server_settings_schema.ServerSettingsAdminRead:
    """Persist settings and publish what other modules react to: a new tile source, and photos stored as WebP.

    The checks that resolve DNS run before the settings row is locked, so a slow
    resolver never holds the lock. The row is then locked for the rest of the edit, so
    two concurrent saves apply one after the other, each compared against what the
    previous one stored. Only fields whose value differs from the stored one count as
    changed: a client that sends the whole record on every save does not trigger a
    tile-settings event, a thumbnail regeneration or a DNS lookup for settings it did
    not touch.

    The storage of activity photos as WebP is refused a switch back off, before the step-up is asked for: the photos
    already converted cannot be restored.

    A change to a security-relevant setting (``SECURITY_FIELDS``) needs the administrator's step-up, verified
    once the ``If-Match`` precondition holds, so the compared values are the stored ones, and before any other
    check or write. A missing step-up is verified as empty credentials, so it counts as a failed attempt.

    Args:
        attributes: The settings to apply.
        step_up: The administrator's step-up verification; verified as empty credentials when missing.
        verify_step_up: Verifies the step-up for the calling administrator.
        db: Database session.
        if_match: The ``If-Match`` precondition.

    Returns:
        The updated settings, as an admin read returns them.

    Raises:
        StepUpFailedError: If a security-relevant setting changes and the step-up does not verify.
        InvalidInputError: If the tile server URL or the geocoding host cannot be dialled safely, the stored tile API
            key would go to another server, or the geocoding API key is missing or would be sent where it must not go.
        ConflictError: If the storage of activity photos as WebP is switched off.
        PreconditionFailedError: If the settings changed since the client read them.
        ServiceUnavailableError: If the settings row does not exist.
    """
    snapshot = get_server_settings(db)
    core_etag.require_if_match(if_match, snapshot.version, "server settings")
    snapshot_changes = server_settings_change_utils.changed_fields(
        attributes, snapshot, server_settings_constants.SECRET_FIELDS
    )
    # The row can only change with its version, so the check holds for the row locked below.
    if (
        server_settings_constants.ACTIVITY_PHOTOS_WEBP_FIELD in snapshot_changes
        and snapshot.activity_photos_webp_enabled
    ):
        raise core_exceptions.ConflictError("Storing activity photos as WebP cannot be switched off")
    # End the transaction the reads above opened: the network checks below must not pin a connection snapshot.
    if snapshot_changes & server_settings_constants.SECURITY_FIELDS:
        verify_step_up(
            step_up or auth_schema.StepUpVerification(),
            identity_providers_constants.StepUpAction.ADMIN_SERVER_SETTINGS_EDIT,
        )
        # A verified step-up staged the use of a backup code and its audit row; commit them so the code is spent.
        db.commit()
    else:
        db.rollback()
    if "tileserver_url" in snapshot_changes:
        server_settings_tile_service.reject_unsafe_tileserver(attributes.tileserver_url)
    if snapshot_changes & server_settings_constants.GEOCODING_FIELDS:
        _reject_unsafe_geocoding_host(attributes)

    current = get_server_settings(db, for_update=True)
    core_etag.require_if_match(if_match, current.version, "server settings")
    changed_fields = server_settings_change_utils.changed_fields(
        attributes, current, server_settings_constants.SECRET_FIELDS
    )
    if not changed_fields:
        db.rollback()
        return _to_admin_read(current)

    if "tileserver_url" in changed_fields:
        _check_tile_key(attributes, current)
    if changed_fields & server_settings_constants.GEOCODING_FIELDS:
        _check_geocoding_key(attributes, current)
    # An unchanged key keeps its stored token instead of being re-encrypted.
    stored_secrets = {
        field: server_settings_change_utils.encrypt_secret(getattr(attributes, field))
        if field in changed_fields
        else getattr(current, field)
        for field in server_settings_constants.SECRET_FIELDS
        if field in attributes.model_fields_set
    }
    attributes = attributes.model_copy(update=stored_secrets)

    updated = server_settings_crud.edit_server_settings(attributes, db)
    jasil_audit.stage(
        db,
        server_settings_audit_actions.SETTINGS_UPDATE,
        details=server_settings_audit_actions.SettingsChangeDetails(changed_fields=sorted(changed_fields)),
    )
    if server_settings_constants.ACTIVITY_PHOTOS_WEBP_FIELD in changed_fields:
        server_settings_publishers.publish_activity_photos_webp_enabled(db)
    changed_map_fields = changed_fields & server_settings_constants.MAP_FIELDS
    if changed_map_fields:
        server_settings_publishers.publish_tile_settings_changed(
            changed_map_fields,
            db,
            commit=db.commit,
            regenerate_thumbnails=updated.tileserver_regenerate_thumbnails_on_change,
        )
    else:
        db.commit()
    logger.info("Server settings updated", extra=core_logger.context(changed_fields=sorted(changed_fields)))
    return _to_admin_read(updated)


def reencrypt_stored_secrets(db: Session) -> None:
    """Re-encrypt this module's stored secrets under the first FERNET_KEY; does nothing while one key is configured.

    Args:
        db: SQLAlchemy database session.
    """
    core_key_rotation.reencrypt_in_batches(
        "server_settings",
        lambda after_id, limit: server_settings_crud.stage_reencrypt_batch_settings(after_id, limit, db),
        db,
    )
    core_key_rotation.reencrypt_in_batches(
        "mail_settings",
        lambda after_id, limit: server_settings_crud.stage_reencrypt_batch_mail(after_id, limit, db),
        db,
    )
