"""End-to-end coverage for the rate-limit wiring.

``backend/conftest.py`` turns the limiter off for the whole run so rate-limited
routes can be exercised directly. That leaves one thing unproven: whether the
tiers are actually attached to the endpoints that need them. A decorator on the
wrong function, at the wrong tier, or missing entirely would pass every other
test in the suite and only be discovered in production.

So this module asserts three things:

* the *manifest* — each sensitive endpoint carries the tier it is supposed to,
  read from the limiter's own registry rather than from the source text;
* the *completeness* of that manifest — every decorated endpoint in the tree is
  listed, so the list cannot silently fall behind the code; and
* the *behaviour* — a route decorated at a tier really does answer ``429`` with
  the RFC 9457 problem document once the cap is passed, with the limiter enabled
  exactly as the application enables it.
"""

import ast
import asyncio
import pathlib
import time
import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from jasil.backends.state_memory import MemoryState
from joserfc import jwt
from joserfc.jwk import OctKey
from limits import parse as parse_limit
from slowapi.errors import RateLimitExceeded

import core.config as core_config
import core.database as core_database
import core.dependencies as core_dependencies
import core.exceptions as core_exceptions
import core.logger as core_logger
import core.rate_limit as core_rate_limit
import modules.activities.activity.public_router as activity_public_router
import modules.activities.activity.router as activity_router
import modules.activities.activity.summary_router as activity_summary_router
import modules.activities.activity_detail.public_router as activity_detail_public_router
import modules.activities.activity_exercise_titles.public_router as activity_exercise_titles_public_router
import modules.activities.activity_ingestion.router as ingestion_router
import modules.activities.activity_laps.public_router as activity_laps_public_router
import modules.activities.activity_media.public_router as activity_media_public_router
import modules.activities.activity_media.router as activity_media_router
import modules.activities.activity_sets.public_router as activity_sets_public_router
import modules.activities.activity_streams.public_router as activity_streams_public_router
import modules.activities.activity_streams.router as activity_streams_router
import modules.activities.activity_thumbnail.public_router as activity_thumbnail_public_router
import modules.activities.activity_workout_steps.public_router as activity_workout_steps_public_router
import modules.auth.account_security.admin_api_keys_router as auth_admin_api_keys_router
import modules.auth.account_security.api_keys_router as auth_api_keys_router
import modules.auth.account_security.devices_router as auth_devices_router
import modules.auth.account_security.identity_links_router as auth_idp_profile_router
import modules.auth.account_security.mfa_router as auth_mfa_profile_router
import modules.auth.account_security.public_router as password_change_router
import modules.auth.account_security.sessions_router as auth_sessions_profile_router
import modules.auth.authentication.public_router as auth_router
import modules.auth.authentication.sso_public_router as sso_public_router
import modules.auth.dependencies as auth_dependencies
import modules.auth.identity_providers.public_router as idp_public_router
import modules.auth.identity_providers.router as identity_providers_router
import modules.auth.onboarding.public_router as onboarding_public_router
import modules.auth.password_reset_tokens.public_router as password_reset_router
import modules.auth.sessions.router as auth_sessions_router
import modules.auth.sign_up_tokens.public_router as sign_up_tokens_router
import modules.coros.router as coros_router
import modules.followers.blocks_router as followers_blocks_router
import modules.followers.router as followers_router
import modules.followers.user_router as followers_user_router
import modules.garmin.router as garmin_router
import modules.gears.gear.router as gear_router
import modules.gears.gear_components.router as gear_components_router
import modules.health.health_dashboard.router as health_dashboard_router
import modules.health.health_fasting.router as health_fasting_router
import modules.health.health_poop.router as health_poop_router
import modules.health.health_sleep.router as health_sleep_router
import modules.health.health_steps.router as health_steps_router
import modules.health.health_targets.router as health_targets_router
import modules.health.health_water.router as health_water_router
import modules.health.health_weight.router as health_weight_router
import modules.jobs.router as jobs_router
import modules.notifications.router as notifications_router
import modules.server_settings.logs_router as server_settings_logs_router
import modules.server_settings.public_router as server_settings_public_router
import modules.server_settings.router as server_settings_router
import modules.strava.constants as strava_constants
import modules.strava.router as strava_router
import modules.strava.sync_state_store as strava_sync_state_store
import modules.users.users.photo_router as users_photo_router
import modules.users.users.router as users_router
import modules.users.users_default_gear.router as users_default_gear_router
import modules.users.users_goals.router as users_goals_router
import modules.users.users_profile.router as users_profile_router
import modules.websocket.router as websocket_router


def _registered_limits(func) -> list[str]:
    """Return the limit strings slowapi recorded for an endpoint.

    slowapi keys its registry by ``module.qualname``, so this reads the same
    entry the middleware consults at request time rather than re-deriving it. The
    stored form is the parsed one (``"10 per 1 minute"``), which is why the
    expected tier is parsed too rather than string-compared.

    Args:
        func: The decorated endpoint function.

    Returns:
        The configured limit strings, empty when the endpoint carries no tier.
    """
    name = f"{func.__module__}.{func.__name__}"
    return [str(limit.limit) for limit in core_rate_limit.limiter._route_limits.get(name, [])]


# Every endpoint carrying a tier, with the tier it must carry. This is not an
# opt-in list: ``test_every_decorated_endpoint_is_in_the_manifest`` walks the
# source tree and fails when a decorated route is missing from it, so a new
# sensitive endpoint cannot be added without also being asserted here.
_TIERED_ENDPOINTS = [
    pytest.param(auth_router.login_for_access_token, core_rate_limit.SENSITIVE, id="login"),
    pytest.param(auth_router.verify_mfa_and_login, core_rate_limit.SENSITIVE, id="mfa-verify"),
    pytest.param(password_change_router.complete_password_change, core_rate_limit.SENSITIVE, id="password-change"),
    pytest.param(jobs_router.read_job, core_rate_limit.JOB_POLL, id="job-poll"),
    pytest.param(auth_router.refresh_token, core_rate_limit.WRITE, id="token-refresh"),
    pytest.param(auth_router.logout, core_rate_limit.WRITE, id="logout"),
    pytest.param(onboarding_public_router.complete_onboarding, core_rate_limit.SENSITIVE, id="onboarding-complete"),
    pytest.param(sign_up_tokens_router.signup, core_rate_limit.SENSITIVE, id="signup"),
    pytest.param(sign_up_tokens_router.confirm_sign_up, core_rate_limit.SENSITIVE, id="confirm-sign-up"),
    pytest.param(sign_up_tokens_router.confirm_email_change, core_rate_limit.SENSITIVE, id="confirm-email-change"),
    pytest.param(sign_up_tokens_router.cancel_email_change, core_rate_limit.SENSITIVE, id="cancel-email-change"),
    pytest.param(
        sign_up_tokens_router.resend_verification_email, core_rate_limit.SENSITIVE, id="resend-sign-up-verification"
    ),
    pytest.param(
        password_reset_router.request_password_reset,
        core_rate_limit.SENSITIVE,
        id="password-reset-request",
    ),
    pytest.param(
        password_reset_router.confirm_password_reset,
        core_rate_limit.SENSITIVE,
        id="password-reset-confirm",
    ),
    pytest.param(
        password_reset_router.validate_password_reset_token,
        core_rate_limit.SENSITIVE,
        id="password-reset-validate",
    ),
    pytest.param(server_settings_router.send_test_email, core_rate_limit.SENSITIVE, id="server-settings-test-email"),
    pytest.param(server_settings_router.edit_server_settings, core_rate_limit.WRITE, id="server-settings-edit"),
    pytest.param(server_settings_router.edit_mail_settings, core_rate_limit.WRITE, id="server-settings-edit-mail"),
    pytest.param(server_settings_router.put_login_photo, core_rate_limit.UPLOAD, id="server-settings-upload-login"),
    pytest.param(server_settings_router.delete_login_photo, core_rate_limit.WRITE, id="server-settings-delete-login"),
    pytest.param(server_settings_logs_router.clear_logs, core_rate_limit.WRITE, id="server-settings-clear-logs"),
    pytest.param(idp_public_router.initiate_login, core_rate_limit.SENSITIVE, id="oidc-initiate"),
    pytest.param(idp_public_router.start_link_in_browser, core_rate_limit.SENSITIVE, id="oidc-link-in-browser"),
    pytest.param(idp_public_router.handle_callback, core_rate_limit.SENSITIVE, id="oidc-callback"),
    # The provider's own bucket: a burst of logouts after a sign-out at the provider must not be throttled away.
    pytest.param(idp_public_router.backchannel_logout, core_rate_limit.DEFAULT, id="oidc-backchannel-logout"),
    pytest.param(
        sso_public_router.exchange_tokens_for_session,
        core_rate_limit.SENSITIVE,
        id="oidc-token-exchange",
    ),
    pytest.param(identity_providers_router.create_identity_provider, core_rate_limit.WRITE, id="idp-create"),
    pytest.param(identity_providers_router.update_identity_provider, core_rate_limit.WRITE, id="idp-update"),
    pytest.param(identity_providers_router.delete_identity_provider, core_rate_limit.WRITE, id="idp-delete"),
    pytest.param(identity_providers_router.put_identity_provider_icon, core_rate_limit.UPLOAD, id="idp-upload-icon"),
    pytest.param(identity_providers_router.delete_identity_provider_icon, core_rate_limit.WRITE, id="idp-delete-icon"),
    pytest.param(
        auth_idp_profile_router.start_idp_link,
        core_rate_limit.SENSITIVE,
        id="sso-link-start",
    ),
    pytest.param(
        auth_mfa_profile_router.generate_mfa_backup_codes,
        core_rate_limit.SENSITIVE,
        id="mfa-backup-codes",
    ),
    pytest.param(auth_api_keys_router.create_user_api_key, core_rate_limit.SENSITIVE, id="api-key-create"),
    pytest.param(auth_api_keys_router.revoke_user_api_key, core_rate_limit.SENSITIVE, id="api-key-revoke"),
    pytest.param(auth_api_keys_router.delete_user_api_key, core_rate_limit.SENSITIVE, id="api-key-delete"),
    pytest.param(auth_devices_router.forget_user_device, core_rate_limit.SENSITIVE, id="device-forget"),
    pytest.param(auth_devices_router.forget_all_user_devices, core_rate_limit.SENSITIVE, id="devices-forget-all"),
    pytest.param(auth_devices_router.forget_other_user_devices, core_rate_limit.SENSITIVE, id="devices-forget-others"),
    pytest.param(
        auth_admin_api_keys_router.read_api_keys_user, core_rate_limit.EXPENSIVE_READ, id="admin-api-keys-read"
    ),
    pytest.param(auth_admin_api_keys_router.revoke_api_key_user, core_rate_limit.SENSITIVE, id="admin-api-key-revoke"),
    pytest.param(
        auth_admin_api_keys_router.revoke_api_keys_user, core_rate_limit.SENSITIVE, id="admin-api-keys-revoke"
    ),
    pytest.param(
        auth_idp_profile_router.start_idp_step_up,
        core_rate_limit.SENSITIVE,
        id="sso-step-up-start",
    ),
    pytest.param(
        auth_idp_profile_router.delete_my_identity_provider,
        core_rate_limit.SENSITIVE,
        id="sso-unlink",
    ),
    pytest.param(users_router.create_user, core_rate_limit.SENSITIVE, id="user-create"),
    pytest.param(users_router.put_user_image, core_rate_limit.UPLOAD, id="user-image-upload"),
    pytest.param(users_router.edit_user, core_rate_limit.WRITE, id="user-edit"),
    pytest.param(users_router.approve_user, core_rate_limit.WRITE, id="user-approve"),
    pytest.param(users_router.edit_user_password, core_rate_limit.SENSITIVE, id="user-password-reset"),
    pytest.param(users_router.reset_user_mfa, core_rate_limit.SENSITIVE, id="user-mfa-reset"),
    pytest.param(
        users_router.require_user_password_change, core_rate_limit.SENSITIVE, id="user-password-change-require"
    ),
    pytest.param(users_router.delete_user_photo, core_rate_limit.WRITE, id="user-photo-delete"),
    pytest.param(users_router.delete_user, core_rate_limit.SENSITIVE, id="user-delete"),
    pytest.param(users_router.delete_user_identity_provider, core_rate_limit.WRITE, id="user-idp-unlink"),
    pytest.param(users_profile_router.put_profile_image, core_rate_limit.UPLOAD, id="profile-image-upload"),
    pytest.param(users_profile_router.edit_profile, core_rate_limit.WRITE, id="profile-edit"),
    pytest.param(users_profile_router.edit_profile_email, core_rate_limit.SENSITIVE, id="profile-email-change"),
    pytest.param(users_profile_router.edit_profile_username, core_rate_limit.SENSITIVE, id="profile-username-change"),
    pytest.param(
        users_profile_router.resend_profile_email_change, core_rate_limit.SENSITIVE, id="profile-email-change-resend"
    ),
    pytest.param(
        users_profile_router.cancel_profile_email_change, core_rate_limit.WRITE, id="profile-email-change-cancel"
    ),
    pytest.param(users_profile_router.export_profile_data, core_rate_limit.SENSITIVE, id="profile-export"),
    pytest.param(users_profile_router.download_profile_export, core_rate_limit.SENSITIVE, id="profile-export-download"),
    pytest.param(users_profile_router.edit_profile_privacy_settings, core_rate_limit.WRITE, id="profile-privacy-edit"),
    pytest.param(users_profile_router.edit_profile_password, core_rate_limit.SENSITIVE, id="profile-password-change"),
    pytest.param(users_profile_router.delete_profile_photo, core_rate_limit.WRITE, id="profile-photo-delete"),
    pytest.param(
        auth_sessions_profile_router.revoke_profile_sessions,
        core_rate_limit.WRITE,
        id="profile-sessions-revoke",
    ),
    pytest.param(
        auth_sessions_profile_router.delete_profile_session, core_rate_limit.WRITE, id="profile-session-delete"
    ),
    pytest.param(auth_sessions_router.read_sessions_user, core_rate_limit.EXPENSIVE_READ, id="admin-sessions-read"),
    pytest.param(auth_sessions_router.revoke_session_user, core_rate_limit.WRITE, id="admin-session-revoke"),
    pytest.param(auth_sessions_router.revoke_sessions_user, core_rate_limit.WRITE, id="admin-sessions-revoke"),
    pytest.param(users_profile_router.import_profile_data, core_rate_limit.UPLOAD, id="profile-import"),
    pytest.param(users_profile_router.delete_my_account, core_rate_limit.SENSITIVE, id="profile-account-delete"),
    pytest.param(auth_mfa_profile_router.setup_mfa, core_rate_limit.SENSITIVE, id="mfa-setup"),
    pytest.param(auth_mfa_profile_router.enable_mfa, core_rate_limit.SENSITIVE, id="mfa-enable"),
    pytest.param(auth_mfa_profile_router.disable_mfa, core_rate_limit.SENSITIVE, id="mfa-disable"),
    pytest.param(users_goals_router.create_user_goal, core_rate_limit.WRITE, id="goal-create"),
    pytest.param(users_goals_router.update_user_goal, core_rate_limit.WRITE, id="goal-update"),
    pytest.param(users_goals_router.delete_user_goal, core_rate_limit.WRITE, id="goal-delete"),
    pytest.param(users_default_gear_router.edit_user_default_gear, core_rate_limit.WRITE, id="default-gear-edit"),
    pytest.param(
        ingestion_router.create_activity_with_uploaded_file,
        core_rate_limit.UPLOAD,
        id="activity-upload",
    ),
    pytest.param(
        ingestion_router.create_bulk_import_from_archive,
        core_rate_limit.UPLOAD,
        id="activity-bulk-import-archive",
    ),
    pytest.param(
        ingestion_router.create_bulk_import_from_folder,
        core_rate_limit.UPLOAD,
        id="activity-bulk-import-folder",
    ),
    pytest.param(strava_router.import_gear_from_strava_export, core_rate_limit.UPLOAD, id="strava-import-gear"),
    pytest.param(strava_router.strava_link, core_rate_limit.WRITE, id="strava-link"),
    pytest.param(strava_router.strava_set_user_client, core_rate_limit.WRITE, id="strava-set-client"),
    pytest.param(strava_router.strava_begin_state, core_rate_limit.WRITE, id="strava-begin-state"),
    pytest.param(strava_router.strava_retrieve_gear, core_rate_limit.PROVIDER_SYNC, id="strava-retrieve-gear"),
    pytest.param(strava_router.strava_unlink, core_rate_limit.WRITE, id="strava-unlink"),
    pytest.param(ingestion_router.refresh_activities, core_rate_limit.PROVIDER_SYNC, id="provider-refresh"),
    pytest.param(
        strava_router.strava_retrieve_activities_days, core_rate_limit.PROVIDER_SYNC, id="strava-retrieve-activities"
    ),
    pytest.param(
        garmin_router.garminconnect_retrieve_activities_days,
        core_rate_limit.PROVIDER_SYNC,
        id="garmin-retrieve-activities",
    ),
    pytest.param(garmin_router.garminconnect_retrieve_gear, core_rate_limit.PROVIDER_SYNC, id="garmin-retrieve-gear"),
    pytest.param(
        garmin_router.garminconnect_retrieve_health_days, core_rate_limit.PROVIDER_SYNC, id="garmin-retrieve-health"
    ),
    pytest.param(garmin_router.garminconnect_link, core_rate_limit.SENSITIVE, id="garmin-link"),
    pytest.param(garmin_router.garminconnect_mfa_code, core_rate_limit.SENSITIVE, id="garmin-mfa"),
    pytest.param(garmin_router.garminconnect_unlink, core_rate_limit.WRITE, id="garmin-unlink"),
    pytest.param(coros_router.coros_authorize, core_rate_limit.SENSITIVE, id="coros-authorize"),
    pytest.param(coros_router.coros_link, core_rate_limit.SENSITIVE, id="coros-link"),
    pytest.param(coros_router.coros_sync, core_rate_limit.PROVIDER_SYNC, id="coros-sync"),
    pytest.param(coros_router.coros_unlink, core_rate_limit.WRITE, id="coros-unlink"),
    pytest.param(activity_media_router.create_activity_media, core_rate_limit.UPLOAD, id="media-upload"),
    pytest.param(activity_media_router.delete_activity_media, core_rate_limit.WRITE, id="media-delete"),
    pytest.param(activity_router.edit_activity, core_rate_limit.WRITE, id="activity-edit"),
    pytest.param(activity_router.edit_activities, core_rate_limit.WRITE, id="activity-bulk-edit"),
    pytest.param(activity_router.delete_activity, core_rate_limit.WRITE, id="activity-delete"),
    pytest.param(websocket_router.issue_ws_ticket, core_rate_limit.WRITE, id="websocket-ticket"),
    pytest.param(followers_user_router.follow_user, core_rate_limit.WRITE, id="follow-user"),
    pytest.param(followers_router.accept_follow_request, core_rate_limit.WRITE, id="accept-follow-request"),
    pytest.param(followers_router.reject_follow_request, core_rate_limit.WRITE, id="reject-follow-request"),
    pytest.param(followers_user_router.delete_follow_relationship, core_rate_limit.WRITE, id="unfollow"),
    pytest.param(followers_blocks_router.block_user, core_rate_limit.WRITE, id="block-user"),
    pytest.param(followers_blocks_router.unblock_user, core_rate_limit.WRITE, id="unblock-user"),
    pytest.param(health_fasting_router.create_health_fasting, core_rate_limit.WRITE, id="health-fasting-create"),
    pytest.param(health_fasting_router.edit_health_fasting, core_rate_limit.WRITE, id="health-fasting-edit"),
    pytest.param(health_fasting_router.complete_health_fasting, core_rate_limit.WRITE, id="health-fasting-complete"),
    pytest.param(health_fasting_router.delete_health_fasting, core_rate_limit.WRITE, id="health-fasting-delete"),
    pytest.param(health_poop_router.create_health_poop, core_rate_limit.WRITE, id="health-poop-create"),
    pytest.param(health_poop_router.edit_health_poop, core_rate_limit.WRITE, id="health-poop-edit"),
    pytest.param(health_poop_router.delete_health_poop, core_rate_limit.WRITE, id="health-poop-delete"),
    pytest.param(health_sleep_router.create_health_sleep, core_rate_limit.WRITE, id="health-sleep-create"),
    pytest.param(health_sleep_router.edit_health_sleep, core_rate_limit.WRITE, id="health-sleep-edit"),
    pytest.param(health_sleep_router.delete_health_sleep, core_rate_limit.WRITE, id="health-sleep-delete"),
    pytest.param(health_steps_router.create_health_steps, core_rate_limit.WRITE, id="health-steps-create"),
    pytest.param(health_steps_router.edit_health_steps, core_rate_limit.WRITE, id="health-steps-edit"),
    pytest.param(health_steps_router.delete_health_steps, core_rate_limit.WRITE, id="health-steps-delete"),
    pytest.param(health_targets_router.update_health_targets, core_rate_limit.WRITE, id="health-targets-update"),
    pytest.param(health_water_router.create_health_water, core_rate_limit.WRITE, id="health-water-create"),
    pytest.param(health_water_router.edit_health_water, core_rate_limit.WRITE, id="health-water-edit"),
    pytest.param(health_water_router.delete_health_water, core_rate_limit.WRITE, id="health-water-delete"),
    pytest.param(health_weight_router.create_health_weight, core_rate_limit.WRITE, id="health-weight-create"),
    pytest.param(health_weight_router.edit_health_weight, core_rate_limit.WRITE, id="health-weight-edit"),
    pytest.param(health_weight_router.delete_health_weight, core_rate_limit.WRITE, id="health-weight-delete"),
    pytest.param(gear_router.create_gear, core_rate_limit.WRITE, id="gear-create"),
    pytest.param(gear_router.edit_gear, core_rate_limit.WRITE, id="gear-edit"),
    pytest.param(gear_router.delete_gear, core_rate_limit.WRITE, id="gear-delete"),
    pytest.param(gear_components_router.create_gear_component, core_rate_limit.WRITE, id="gear-component-create"),
    pytest.param(gear_components_router.edit_gear_component, core_rate_limit.WRITE, id="gear-component-edit"),
    pytest.param(gear_components_router.delete_component_gear, core_rate_limit.WRITE, id="gear-component-delete"),
    pytest.param(notifications_router.mark_notification_as_read, core_rate_limit.WRITE, id="notification-mark-read"),
    pytest.param(
        notifications_router.mark_notifications_as_read, core_rate_limit.WRITE, id="notification-mark-read-many"
    ),
    pytest.param(notifications_router.delete_notification, core_rate_limit.WRITE, id="notification-delete"),
    pytest.param(
        activity_summary_router.read_activity_summary, core_rate_limit.EXPENSIVE_READ, id="activity-summary-read"
    ),
    pytest.param(
        activity_streams_router.list_activity_streams, core_rate_limit.EXPENSIVE_READ, id="activity-streams-list"
    ),
    pytest.param(
        activity_streams_router.read_activity_stream, core_rate_limit.EXPENSIVE_READ, id="activity-stream-read"
    ),
    pytest.param(
        activity_streams_public_router.list_public_activity_streams,
        core_rate_limit.EXPENSIVE_PUBLIC_READ,
        id="public-activity-streams-list",
    ),
    pytest.param(
        activity_streams_public_router.read_public_activity_stream,
        core_rate_limit.EXPENSIVE_PUBLIC_READ,
        id="public-activity-stream-read",
    ),
    pytest.param(
        health_dashboard_router.read_health_daily_stats, core_rate_limit.EXPENSIVE_READ, id="health-dashboard"
    ),
    pytest.param(users_goals_router.get_user_goals_results, core_rate_limit.EXPENSIVE_READ, id="goals-results"),
    pytest.param(activity_public_router.read_public_activity, core_rate_limit.PUBLIC_READ, id="public-activity"),
    pytest.param(activity_laps_public_router.list_public_activity_laps, core_rate_limit.PUBLIC_READ, id="public-laps"),
    pytest.param(
        activity_detail_public_router.read_public_activity_detail,
        core_rate_limit.PUBLIC_READ,
        id="public-activity-detail",
    ),
    pytest.param(activity_sets_public_router.list_public_activity_sets, core_rate_limit.PUBLIC_READ, id="public-sets"),
    pytest.param(
        activity_workout_steps_public_router.list_public_activity_workout_steps,
        core_rate_limit.PUBLIC_READ,
        id="public-workout-steps",
    ),
    pytest.param(
        activity_exercise_titles_public_router.list_public_activity_exercise_titles,
        core_rate_limit.PUBLIC_READ,
        id="public-exercise-titles",
    ),
    pytest.param(
        activity_media_public_router.read_activity_media_file, core_rate_limit.PUBLIC_READ, id="public-media-blob"
    ),
    pytest.param(
        activity_thumbnail_public_router.read_activity_thumbnail, core_rate_limit.PUBLIC_READ, id="public-thumbnail"
    ),
    pytest.param(onboarding_public_router.read_onboarding_status, core_rate_limit.PUBLIC_READ, id="onboarding-status"),
    pytest.param(users_photo_router.read_user_photo, core_rate_limit.PUBLIC_READ, id="user-photo"),
    pytest.param(
        server_settings_public_router.read_public_server_settings,
        core_rate_limit.PUBLIC_READ,
        id="public-server-settings",
    ),
    pytest.param(
        server_settings_public_router.list_tile_maps_templates, core_rate_limit.PUBLIC_READ, id="public-tile-templates"
    ),
    pytest.param(server_settings_public_router.read_login_photo, core_rate_limit.PUBLIC_READ, id="public-login-photo"),
    pytest.param(idp_public_router.read_identity_provider_icon, core_rate_limit.PUBLIC_READ, id="public-idp-icon"),
]


@pytest.mark.parametrize(("endpoint", "expected_tier"), _TIERED_ENDPOINTS)
def test_the_endpoint_carries_its_tier(endpoint, expected_tier):
    """A missing or mistyped decorator is invisible to every other test."""
    assert str(parse_limit(expected_tier)) in _registered_limits(endpoint)


_APP_ROOT = pathlib.Path("app")


def _decorated_endpoints() -> set[str]:
    """Return every endpoint decorated with a rate-limit tier, from the source.

    Read off the AST rather than the limiter registry: the registry only holds
    what the current test session happened to import, so a decorated route in an
    unimported module would look like it does not exist. The filesystem cannot
    be under-imported.

    Returns:
        Dotted ``module.function`` names, keyed the way slowapi keys its registry.
    """
    found: set[str] = set()
    for path in sorted(_APP_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        module = ".".join(path.relative_to(_APP_ROOT).with_suffix("").parts)
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Call) and ast.unparse(decorator.func).endswith("limiter.limit"):
                    found.add(f"{module}.{node.name}")
    return found


def test_every_decorated_endpoint_is_in_the_manifest():
    """The manifest cannot fall behind the code.

    A hand-maintained list of sensitive routes is only as good as the last person
    who remembered to append to it, and this one had already drifted: ``signup``,
    ``confirm_sign_up`` and the MFA backup-code route were all rate-limited in the
    application and absent here, so deleting their decorators would have broken
    no test. Deriving the expected set from the source makes the omission the
    failure instead of the silence.
    """
    listed = {f"{param.values[0].__module__}.{param.values[0].__name__}" for param in _TIERED_ENDPOINTS}

    assert _decorated_endpoints() - listed == set(), (
        "Rate-limited endpoint(s) missing from _TIERED_ENDPOINTS. Add each one "
        "with the tier it must carry, so removing its decorator fails a test."
    )


@pytest.fixture
def enabled_limiter() -> Iterator[None]:
    """Re-enable the limiter (and clear its buckets) for one test."""
    core_rate_limit.limiter.enabled = True
    core_rate_limit.limiter.reset()
    try:
        yield
    finally:
        core_rate_limit.limiter.reset()
        core_rate_limit.limiter.enabled = False


def _app_with(tier: str, probe_name: str) -> FastAPI:
    """Build a one-route app wired exactly as ``main.create_app`` wires the limiter.

    Args:
        tier: The tier constant to decorate the probe route with.
        probe_name: A name unique to this app. slowapi keys its registry by
            ``module.funcname``, so two probes sharing a name would stack their
            limits and the tightest one would silently win.

    Returns:
        The configured app.
    """
    app = FastAPI()
    app.state.limiter = core_rate_limit.limiter
    core_exceptions.register_sync_handler(app, RateLimitExceeded, core_rate_limit.rate_limit_exceeded_handler)
    app.add_middleware(core_rate_limit.RateLimitMiddleware)

    def probe(request: Request) -> dict[str, bool]:
        return {"ok": True}

    probe.__name__ = probe_name
    app.post("/probe")(core_rate_limit.limiter.limit(tier)(probe))
    return app


def _burst(client: TestClient, token: str, count: int) -> list[int]:
    return [client.post("/probe", headers={"Authorization": f"Bearer {token}"}).status_code for _ in range(count)]


@pytest.mark.parametrize(
    ("tier", "cap"),
    [
        (core_rate_limit.SENSITIVE, 10),
        (core_rate_limit.UPLOAD, 20),
        (core_rate_limit.PROVIDER_SYNC, 6),
    ],
    ids=["sensitive", "upload", "provider-sync"],
)
def test_a_tier_actually_refuses_past_its_cap(enabled_limiter, tier, cap):
    """Proves the tier constants bound real traffic, not just that they parse."""
    client = TestClient(_app_with(tier, f"probe_cap_{cap}"))

    statuses = _burst(client, f"token-cap-{cap}", cap + 1)

    assert statuses[:cap] == [200] * cap
    assert statuses[cap] == 429


def test_the_refusal_is_a_problem_document_with_retry_after(enabled_limiter):
    """Clients back off on ``Retry-After``; a bare 429 body would not tell them how long."""
    client = TestClient(_app_with(core_rate_limit.PROVIDER_SYNC, "probe_problem_doc"))

    statuses = _burst(client, "token-problem-doc", 7)
    assert statuses[-1] == 429

    refused = client.post("/probe", headers={"Authorization": "Bearer token-problem-doc"})
    assert refused.status_code == 429
    assert refused.headers["content-type"].startswith("application/problem+json")
    assert refused.json()["title"] == "Too Many Requests"
    assert "Retry-After" in refused.headers


def test_buckets_are_per_caller_not_global(enabled_limiter, monkeypatch):
    """One user exhausting a tier must not lock everyone else out.

    The limiter only buckets by token when the signature verifies, so the callers
    carry real tokens signed with a key the limiter is pointed at.
    """
    key = OctKey.import_key("rate-limit-test-secret-key-min-32-chars")
    monkeypatch.setattr(core_rate_limit, "_jwt_verification_key", lambda: key)
    noisy, quiet = (
        jwt.encode({"alg": "HS256", "typ": "at+jwt"}, {"sub": sub, "exp": int(time.time()) + 300}, key)
        for sub in ("noisy", "quiet")
    )
    client = TestClient(_app_with(core_rate_limit.PROVIDER_SYNC, "probe_per_caller"))

    assert _burst(client, noisy, 7)[-1] == 429
    assert _burst(client, quiet, 1) == [200]


@pytest.fixture(scope="module")
def real_app() -> FastAPI:
    """Build the real application, skipping the startup pre-flight checks."""
    with (
        patch.object(core_config, "check_deprecated_env_vars"),
        patch.object(core_config, "check_required_env_vars"),
        patch.object(core_config, "warn_unsafe_settings"),
        patch.object(core_config, "check_required_dirs"),
        patch.object(core_logger, "setup_main_logger"),
    ):
        import main as main_module

        return main_module.create_app()


def _statuses(client: TestClient, path: str, count: int) -> list[int]:
    return [client.get(path).status_code for _ in range(count)]


def test_the_default_limit_applies_to_an_undecorated_route(enabled_limiter, real_app):
    """The default tier reaches routes that carry no decorator, through the application's included routers."""
    client = TestClient(real_app)

    statuses = _statuses(client, f"{core_config.ROOT_PATH}/about", 121)

    assert statuses[:120] == [200] * 120
    assert statuses[120] == 429


def test_a_head_request_counts_against_the_default_limit(enabled_limiter, real_app):
    """A HEAD request is served as the GET of its route, so it spends the same default limit as that GET."""
    client = TestClient(real_app)

    statuses = [client.head(f"{core_config.ROOT_PATH}/about").status_code for _ in range(121)]

    assert statuses[:120] == [200] * 120
    assert statuses[120] == 429


def test_a_decorated_route_counts_only_its_own_limit(enabled_limiter, real_app):
    """A route with its own tier is checked by its decorator alone, so the default does not count it again.

    The tier here equals the default, so a request counted by both would share one bucket and refuse at the 61st.
    """
    client = TestClient(real_app)

    statuses = _statuses(client, f"{core_config.ROOT_PATH}/public/server-settings/tile-maps-templates", 121)

    assert statuses[:120] == [200] * 120
    assert statuses[120] == 429


def test_frontend_files_do_not_count_against_the_default_limit(enabled_limiter, real_app):
    """The SPA fallback serves every frontend file, so a page load must never meet the default cap."""
    client = TestClient(real_app)

    statuses = _statuses(client, "/assets/app.js", 121)

    assert 429 not in statuses
    assert set(statuses) <= {200, 404}


def test_unknown_api_paths_still_count_against_the_default_limit(enabled_limiter, real_app):
    """An unknown API path reaches the same fallback, so it stays limited to keep probing bounded."""
    client = TestClient(real_app)

    statuses = _statuses(client, f"{core_config.ROOT_PATH}/no-such-route", 121)

    assert 429 not in statuses[:120]
    assert statuses[120] == 429


def test_unknown_well_known_paths_still_count_against_the_default_limit(enabled_limiter, real_app):
    """``.well-known`` has no frontend file either, so it is limited like an unknown API path."""
    client = TestClient(real_app)

    statuses = _statuses(client, "/.well-known/no-such-file", 121)

    assert statuses[120] == 429


@pytest.fixture
def running_job(real_app, mock_db) -> Iterator[str]:
    """Sign every request of the real application in as the owner of one running job, and yield the job's path.

    The job is a Strava gear sync kept in an in-memory state store, and the database session is a mock, so polling
    it runs the real route and service end to end without reaching a database.
    """
    state = MemoryState()
    user_id = uuid.uuid4()
    job = strava_sync_state_store.StravaSyncStateStore(state).begin(
        user_id, strava_constants.SyncKind.GEAR, conflict="A Strava gear sync is already in progress"
    )
    overrides = {
        auth_dependencies.get_principal: lambda: SimpleNamespace(user_id=user_id, scopes=frozenset({"gears:write"})),
        core_dependencies.get_platform_state: lambda: state,
        core_database.get_db: lambda: mock_db,
    }
    real_app.dependency_overrides.update(overrides)
    try:
        yield f"{core_config.ROOT_PATH}/jobs/{job.id}"
    finally:
        for dependency in overrides:
            real_app.dependency_overrides.pop(dependency)


def test_job_polling_has_its_own_tier(enabled_limiter, real_app, running_job):
    """Polling a job every second or two outruns the default, so ``GET /jobs/{id}`` takes the JOB_POLL tier.

    The tier is counted once the caller is authenticated, so the owner of a running job polls it: every poll is
    served until the tier's cap is passed, and the next one is refused.
    """
    cap = parse_limit(core_rate_limit.JOB_POLL).amount
    assert cap > 121
    client = TestClient(real_app)

    statuses = _statuses(client, running_job, cap + 1)

    assert statuses[:cap] == [200] * cap
    assert statuses[cap] == 429


def _refused_polls(client: TestClient, count: int) -> list[int]:
    """Poll a job with a token no one signed, which the authentication layer refuses."""
    path = f"{core_config.ROOT_PATH}/jobs/{uuid.uuid4()}"
    return [client.get(path, headers={"Authorization": "Bearer not-a-token"}).status_code for _ in range(count)]


def test_refused_requests_to_a_decorated_route_count_against_the_default_limit(enabled_limiter, real_app):
    """A flood the authentication layer refuses is capped like one against an undecorated route."""
    client = TestClient(real_app, raise_server_exceptions=False)

    statuses = _refused_polls(client, 121)

    assert statuses[:120] == [401] * 120
    assert statuses[120] == 429


def test_the_refusal_answer_carries_the_back_off_headers(enabled_limiter, real_app):
    """The 429 for a spent refusal budget tells the client how long to wait, as every other 429 does."""
    client = TestClient(real_app, raise_server_exceptions=False)
    _refused_polls(client, 120)

    refused = client.get(f"{core_config.ROOT_PATH}/jobs/{uuid.uuid4()}", headers={"Authorization": "Bearer nope"})

    assert refused.status_code == 429
    assert refused.headers["content-type"].startswith("application/problem+json")
    assert 1 <= int(refused.headers["Retry-After"]) <= 60
    assert refused.headers["X-RateLimit-Limit"] == "120"
    assert refused.headers["X-RateLimit-Remaining"] == "0"


def test_a_spent_refusal_budget_refuses_later_requests_to_decorated_routes(enabled_limiter, real_app, running_job):
    """Once the budget is spent the client is answered 429 on the route until the window resets.

    The request after the flood is one the route would serve, so only the spent budget can refuse it.
    """
    client = TestClient(real_app, raise_server_exceptions=False)
    owner = real_app.dependency_overrides.pop(auth_dependencies.get_principal)
    try:
        _refused_polls(client, 120)
    finally:
        real_app.dependency_overrides[auth_dependencies.get_principal] = owner

    assert client.get(running_job).status_code == 429


def test_valid_requests_are_not_counted_against_the_default_limit(enabled_limiter, real_app, running_job):
    """Requests the route accepts keep to the route's own limit, so more than the default's worth are served."""
    client = TestClient(real_app)

    statuses = _statuses(client, running_job, 130)

    assert statuses == [200] * 130


def test_refused_requests_are_counted_once(enabled_limiter, real_app):
    """A refused request spends one unit of the refusal budget, not two."""
    client = TestClient(real_app, raise_server_exceptions=False)

    statuses = _refused_polls(client, 120)

    assert 429 not in statuses


def test_the_refusal_budget_is_kept_per_route_not_per_url(enabled_limiter, real_app):
    """A flood that varies the path parameters of a route still spends one budget."""
    client = TestClient(real_app, raise_server_exceptions=False)
    headers = {"Authorization": "Bearer not-a-token"}

    statuses = [
        client.get(f"{core_config.ROOT_PATH}/jobs/{uuid.uuid4()}", headers=headers).status_code for _ in range(121)
    ]

    assert statuses[:120] == [401] * 120
    assert statuses[120] == 429


def test_the_refusal_answer_reads_the_window_off_the_event_loop(enabled_limiter, real_app, monkeypatch):
    """The 429 for a spent refusal budget asks the shared store for the reset time, which must not stall the loop."""
    client = TestClient(real_app, raise_server_exceptions=False)
    _refused_polls(client, 120)
    on_loop: list[bool] = []
    original = core_rate_limit.limiter.limiter.get_window_stats

    def recording(*args, **kwargs):
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        return original(*args, **kwargs)

    monkeypatch.setattr(core_rate_limit.limiter.limiter, "get_window_stats", recording)

    refused = client.get(f"{core_config.ROOT_PATH}/jobs/{uuid.uuid4()}", headers={"Authorization": "Bearer nope"})

    assert refused.status_code == 429
    assert on_loop == [False]
