"""The account-limit rules from ``docs/developer-guide/account-limits.md`` that hold across every module.

A limit is a server default, a value of the account's own and a field on the effective limits, and the same few places
must know it. A route that hands out or takes in a user's data either follows named limits or follows none for a stated
reason. These tests fail a limit that is missing from one of its places, and a route nobody decided about.
"""

import dataclasses
import pathlib
import re

import pytest
from pydantic import BaseModel

import modules.server_settings.constants as server_settings_constants
import modules.server_settings.models as server_settings_models
import modules.server_settings.schema as server_settings_schema
import modules.users.users.constants as users_constants
import modules.users.users.contracts as users_contracts
import modules.users.users.models as users_models
import modules.users.users.schema as users_schema
import modules.users.users_profile.schema as users_profile_schema
import modules.users.users_profile.service as users_profile_service
from tests._helpers.routes import MODULES_ROOT, router_functions

_SETUP_GUIDE = pathlib.Path(__file__).resolve().parents[3] / "docs" / "getting-started" / "advanced-setup.md"

_LIMITS = tuple(field.name for field in dataclasses.fields(users_contracts.AccountLimits))

_ACTIVITY = "activity_detail_days"
_HEALTH = "health_detail_days"
_MEDIA = "media_quota_bytes"
_IMPORT = "bulk_import_allowed"

#: Modules and packages whose routes hand out or take in nothing a limit covers, by the start of the router's path.
_OUTSIDE: dict[str, str] = {
    "auth/": "credentials, sessions and sign-in",
    "followers/": "who follows whom",
    "gears/": "gear and its totals",
    "jobs/": "the state of queued work",
    "notifications/": "short messages",
    "server_settings/": "the server's own settings",
    "users/users/": "accounts",
    "users/users_default_gear/": "which gear is preselected",
    "users/users_goals/": "goals, measured on activity totals",
    "users/users_streaks/": "the weekly streak, calculated from the whole history, and its settings",
    "websocket/": "a ticket to connect",
}

#: Why a route follows no limit; the routes below cite these, or say why in their own words.
_SUMMARY = "serves the summary of activities, which stays open"
_CONTENT = "likes, comments and photos stay open"
_CALCULATED = "calculated from the whole history, which a limit does not change"
_SETTING = "a setting or target the user chose"
_ACCOUNT = "the account's own profile and credentials"
_LINK = "links or unlinks an account"
_GEAR = "imports gear, which carries no activities"
_CREATE = "one record, activity or file at a time is accepted, however old"
_DELETE = "a user can always remove their data"
_IMPORT_STATE = "the state of an import that was accepted"

#: Routes and the limits they follow.
_LIMITED_ROUTES: dict[tuple[str, str], tuple[str, ...]] = {
    ("activities/activity_detail/public_router.py", "read_public_activity_detail"): (_ACTIVITY,),
    ("activities/activity_best_efforts/router.py", "list_activity_best_efforts"): (_ACTIVITY,),
    ("activities/activity_best_efforts/user_router.py", "list_user_best_efforts"): (_ACTIVITY,),
    ("activities/activity_detail/router.py", "read_activity_detail"): (_ACTIVITY,),
    ("activities/activity_export/router.py", "download_activity_file"): (_ACTIVITY,),
    ("activities/activity_export/router.py", "export_activity_file"): (_ACTIVITY,),
    ("activities/activity_ingestion/router.py", "create_bulk_import_from_archive"): (_IMPORT, _MEDIA),
    ("activities/activity_ingestion/router.py", "create_bulk_import_from_folder"): (_IMPORT, _MEDIA),
    ("activities/activity_ingestion/router.py", "refresh_activities"): (_IMPORT, _ACTIVITY),
    ("activities/activity_ingestion/router.py", "preview_trim_activity"): (_ACTIVITY,),
    ("activities/activity_ingestion/router.py", "trim_activity"): (_ACTIVITY,),
    ("activities/activity_laps/public_router.py", "list_public_activity_laps"): (_ACTIVITY,),
    ("activities/activity_laps/router.py", "list_activity_laps"): (_ACTIVITY,),
    ("activities/activity_lengths/public_router.py", "list_public_activity_lengths"): (_ACTIVITY,),
    ("activities/activity_lengths/router.py", "list_activity_lengths"): (_ACTIVITY,),
    ("activities/activity_media/router.py", "create_activity_media"): (_MEDIA, _ACTIVITY),
    ("activities/activity_media/router.py", "list_activity_media"): (_ACTIVITY,),
    ("activities/activity_media/shared_public_router.py", "list_public_activity_media"): (_ACTIVITY,),
    ("activities/activity_climbs/public_router.py", "list_public_activity_climbs"): (_ACTIVITY,),
    ("activities/activity_climbs/router.py", "list_activity_climbs"): (_ACTIVITY,),
    ("activities/activity_sets/public_router.py", "list_public_activity_sets"): (_ACTIVITY,),
    ("activities/activity_sets/router.py", "list_activity_sets"): (_ACTIVITY,),
    ("activities/activity_streams/public_router.py", "read_public_activity_streams"): (_ACTIVITY,),
    ("activities/activity_streams/router.py", "read_activity_streams"): (_ACTIVITY,),
    ("activities/activity_streams/track_router.py", "list_activity_tracks"): (_ACTIVITY,),
    ("activities/activity_workout_steps/public_router.py", "list_public_activity_workout_steps"): (_ACTIVITY,),
    ("activities/activity_workout_steps/router.py", "list_activity_workout_steps"): (_ACTIVITY,),
    ("integrations/garmin/router.py", "garminconnect_retrieve_activities_days"): (_IMPORT, _ACTIVITY),
    ("integrations/garmin/router.py", "garminconnect_retrieve_health_days"): (_IMPORT, _HEALTH),
    ("health/health_dashboard/router.py", "read_health_daily_stats"): (_HEALTH,),
    ("health/health_fasting/router.py", "complete_health_fasting"): (_HEALTH,),
    ("health/health_fasting/router.py", "edit_health_fasting"): (_HEALTH,),
    ("health/health_fasting/router.py", "read_health_fasting_all_pagination"): (_HEALTH,),
    ("health/health_fasting/router.py", "read_health_fasting_by_id"): (_HEALTH,),
    ("health/health_ingestion/router.py", "import_health"): (_IMPORT, _HEALTH),
    ("health/health_poop/router.py", "edit_health_poop"): (_HEALTH,),
    ("health/health_poop/router.py", "read_health_poop_all_pagination"): (_HEALTH,),
    ("health/health_poop/router.py", "read_health_poop_by_id"): (_HEALTH,),
    ("health/health_poop/router.py", "read_health_poop_chart"): (_HEALTH,),
    ("health/health_sleep/router.py", "edit_health_sleep"): (_HEALTH,),
    ("health/health_sleep/router.py", "read_health_sleep_all_pagination"): (_HEALTH,),
    ("health/health_sleep/router.py", "read_health_sleep_by_id"): (_HEALTH,),
    ("health/health_sleep/router.py", "read_health_sleep_chart"): (_HEALTH,),
    ("health/health_sleep/router.py", "read_health_sleep_days"): (_HEALTH,),
    ("health/health_sleep/router.py", "read_health_sleep_overnight_hrv_chart"): (_HEALTH,),
    ("health/health_sleep/router.py", "read_health_sleep_resting_heart_rate_chart"): (_HEALTH,),
    ("health/health_steps/router.py", "edit_health_steps"): (_HEALTH,),
    ("health/health_steps/router.py", "read_health_steps_all_pagination"): (_HEALTH,),
    ("health/health_steps/router.py", "read_health_steps_by_id"): (_HEALTH,),
    ("health/health_steps/router.py", "read_health_steps_chart"): (_HEALTH,),
    ("health/health_steps/router.py", "read_health_steps_days"): (_HEALTH,),
    ("health/health_water/router.py", "edit_health_water"): (_HEALTH,),
    ("health/health_water/router.py", "read_health_water_all_pagination"): (_HEALTH,),
    ("health/health_water/router.py", "read_health_water_by_id"): (_HEALTH,),
    ("health/health_water/router.py", "read_health_water_chart"): (_HEALTH,),
    ("health/health_water/router.py", "read_health_water_days"): (_HEALTH,),
    ("health/health_weight/router.py", "edit_health_weight"): (_HEALTH,),
    ("health/health_weight/router.py", "read_health_weight_all_pagination"): (_HEALTH,),
    ("health/health_weight/router.py", "read_health_weight_by_id"): (_HEALTH,),
    ("health/health_weight/router.py", "read_health_weight_chart"): (_HEALTH,),
    ("health/health_weight/router.py", "read_health_weight_days"): (_HEALTH,),
    ("integrations/strava/router.py", "strava_retrieve_activities_days"): (_IMPORT, _ACTIVITY),
    ("sync/router.py", "read_sync"): (_HEALTH,),
    ("training/training_load/router.py", "get_activity_training_load"): (_ACTIVITY,),
    ("training/training_load/router.py", "get_training_load_series"): (_ACTIVITY,),
    ("training/training_load/router.py", "list_activity_training_loads"): (_ACTIVITY,),
    ("users/users_profile/router.py", "import_profile_data"): (_IMPORT, _MEDIA),
}

#: Routes that follow no limit, and why.
_OPEN_ROUTES: dict[tuple[str, str], str] = {
    ("activities/activity/public_router.py", "list_public_activity_legs"): _SUMMARY,
    ("activities/activity/public_router.py", "read_public_activity"): _SUMMARY,
    ("activities/activity/router.py", "delete_activity"): _DELETE,
    ("activities/activity/router.py", "edit_activities"): _SUMMARY,
    ("activities/activity/router.py", "edit_activity"): _SUMMARY,
    ("activities/activity/router.py", "list_activity_legs"): _SUMMARY,
    ("activities/activity/router.py", "list_activity_types"): _SUMMARY,
    ("activities/activity/router.py", "list_feed"): _SUMMARY,
    ("activities/activity/router.py", "list_own_activities"): _SUMMARY,
    ("activities/activity/router.py", "read_activity"): _SUMMARY,
    ("activities/activity/summary_router.py", "read_activity_summary"): _SUMMARY,
    ("activities/activity/user_router.py", "list_user_activities"): _SUMMARY,
    ("activities/activity/user_router.py", "read_user_activity_stats"): _SUMMARY,
    ("activities/activity_best_efforts/user_router.py", "read_user_records"): _CALCULATED,
    ("activities/activity_detail/public_router.py", "read_public_activity_owner_photo"): _ACCOUNT,
    ("activities/activity_ingestion/router.py", "create_activity_with_uploaded_file"): _CREATE,
    ("activities/activity_ingestion/router.py", "create_manual_activity"): _CREATE,
    ("activities/activity_ingestion/router.py", "list_bulk_import_items"): _IMPORT_STATE,
    ("activities/activity_ingestion/router.py", "read_bulk_import"): _IMPORT_STATE,
    ("activities/activity_ingestion/router.py", "undo_bulk_import"): _DELETE,
    ("activities/activity_media/public_router.py", "read_activity_media_file"): _CONTENT,
    ("activities/activity_media/router.py", "delete_activity_media"): _DELETE,
    ("activities/activity_social/admin_comments_router.py", "delete_activity_comment_user"): _CONTENT,
    ("activities/activity_social/admin_comments_router.py", "list_activity_comments_user"): _CONTENT,
    ("activities/activity_social/router.py", "create_activity_like"): _CONTENT,
    ("activities/activity_social/router.py", "delete_activity_comment"): _CONTENT,
    ("activities/activity_social/router.py", "delete_activity_like"): _CONTENT,
    ("activities/activity_social/router.py", "list_activity_comments"): _CONTENT,
    ("activities/activity_social/router.py", "list_activity_likes"): _CONTENT,
    ("activities/activity_social/router.py", "post_activity_comment"): _CONTENT,
    ("activities/activity_social/router.py", "read_activity_comment"): _CONTENT,
    ("activities/activity_social/router.py", "read_activity_like"): _CONTENT,
    ("activities/activity_streams/heatmap_router.py", "read_activity_heatmap"): (
        "its cells are too coarse to give a route back"
    ),
    ("activities/activity_thumbnail/public_router.py", "read_activity_thumbnail"): (
        "a small picture, too coarse to give a route back"
    ),
    ("integrations/garmin/router.py", "garminconnect_link"): _LINK,
    ("integrations/garmin/router.py", "garminconnect_link_api_key"): _LINK,
    ("integrations/garmin/router.py", "garminconnect_mfa_code"): _LINK,
    ("integrations/garmin/router.py", "garminconnect_refetch_activity_file"): (
        "stores the file of one activity again; downloading it follows the limit"
    ),
    ("integrations/garmin/router.py", "garminconnect_retrieve_gear"): _GEAR,
    ("integrations/garmin/router.py", "garminconnect_unlink"): _LINK,
    ("health/health_data_sources/router.py", "edit_health_data_source"): _SETTING,
    ("health/health_data_sources/router.py", "get_health_data_source"): _SETTING,
    ("health/health_data_sources/router.py", "get_health_source_priority"): _SETTING,
    ("health/health_data_sources/router.py", "list_health_data_sources"): _SETTING,
    ("health/health_data_sources/router.py", "list_health_source_priorities"): _SETTING,
    ("health/health_data_sources/router.py", "replace_health_source_priority"): _SETTING,
    ("health/health_fasting/router.py", "create_health_fasting"): _CREATE,
    ("health/health_fasting/router.py", "delete_health_fasting"): _DELETE,
    ("health/health_fasting/router.py", "read_active_fasting"): "a fast in progress is always served",
    ("health/health_fasting/router.py", "read_fasting_stats"): _CALCULATED,
    ("health/health_poop/router.py", "create_health_poop"): _CREATE,
    ("health/health_poop/router.py", "delete_health_poop"): _DELETE,
    ("health/health_sleep/router.py", "create_health_sleep"): _CREATE,
    ("health/health_sleep/router.py", "delete_health_sleep"): _DELETE,
    ("health/health_steps/router.py", "create_health_steps"): _CREATE,
    ("health/health_steps/router.py", "delete_health_steps"): _DELETE,
    ("health/health_targets/router.py", "read_health_targets_all"): _SETTING,
    ("health/health_targets/router.py", "update_health_targets"): _SETTING,
    ("health/health_water/router.py", "create_health_water"): _CREATE,
    ("health/health_water/router.py", "delete_health_water"): _DELETE,
    ("health/health_weight/router.py", "create_health_weight"): _CREATE,
    ("health/health_weight/router.py", "delete_health_weight"): _DELETE,
    ("integrations/strava/router.py", "import_components_from_strava_export"): _GEAR,
    ("integrations/strava/router.py", "import_gear_from_strava_export"): _GEAR,
    ("integrations/strava/router.py", "strava_begin_state"): _LINK,
    ("integrations/strava/router.py", "strava_link"): _LINK,
    ("integrations/strava/router.py", "strava_retrieve_gear"): _GEAR,
    ("integrations/strava/router.py", "strava_unlink"): _LINK,
    ("training/training_load/router.py", "get_training_load_settings"): _SETTING,
    ("training/training_load/router.py", "update_training_load_settings"): _SETTING,
    ("training/training_thresholds/router.py", "create_training_threshold"): _SETTING,
    ("training/training_thresholds/router.py", "delete_training_threshold"): _DELETE,
    ("training/training_thresholds/router.py", "edit_training_threshold"): _SETTING,
    ("training/training_thresholds/router.py", "get_effective_training_thresholds"): _CALCULATED,
    ("training/training_thresholds/router.py", "get_training_threshold"): _CALCULATED,
    ("training/training_thresholds/router.py", "list_training_thresholds"): _CALCULATED,
    ("training/training_zones/router.py", "create_training_zone_set"): _SETTING,
    ("training/training_zones/router.py", "delete_training_zone_set"): _DELETE,
    ("training/training_zones/router.py", "get_effective_training_zones"): _CALCULATED,
    ("training/training_zones/router.py", "get_training_zone_set"): _SETTING,
    ("training/training_zones/router.py", "list_training_zone_sets"): _SETTING,
    ("training/training_zones/router.py", "replace_training_zone_set"): _SETTING,
    ("users/users_profile/overview_router.py", "read_user_profile_overview"): _ACCOUNT,
    ("users/users_profile/router.py", "cancel_profile_email_change"): _ACCOUNT,
    ("users/users_profile/router.py", "delete_my_account"): _DELETE,
    ("users/users_profile/router.py", "delete_profile_photo"): _DELETE,
    ("users/users_profile/router.py", "download_profile_export"): "a user can always take all of their data out",
    ("users/users_profile/router.py", "edit_profile"): _ACCOUNT,
    ("users/users_profile/router.py", "edit_profile_email"): _ACCOUNT,
    ("users/users_profile/router.py", "edit_profile_password"): _ACCOUNT,
    ("users/users_profile/router.py", "edit_profile_privacy_settings"): _ACCOUNT,
    ("users/users_profile/router.py", "edit_profile_username"): _ACCOUNT,
    ("users/users_profile/router.py", "export_profile_data"): "a user can always take all of their data out",
    ("users/users_profile/router.py", "put_profile_image"): "one small picture per account",
    ("users/users_profile/router.py", "read_limits"): "tells the user which limits apply",
    ("users/users_profile/router.py", "read_profile_privacy_settings"): _ACCOUNT,
    ("users/users_profile/router.py", "read_users_me"): _ACCOUNT,
    ("users/users_profile/router.py", "resend_profile_email_change"): _ACCOUNT,
}


def _routes() -> set[tuple[str, str]]:
    """Return ``(router file, handler)`` for every route of every module."""
    return {(path.relative_to(MODULES_ROOT).as_posix(), function.name) for path, function in router_functions()}


def _is_outside(router: str) -> bool:
    """Return whether a router file belongs to an area that no limit covers."""
    return router.startswith(tuple(_OUTSIDE))


class TestRouteCoverage:
    """Every route was decided: it follows named limits, or none for a stated reason.

    The tables cannot see whether the service really applies the limit; each module's own tests do.
    """

    def test_every_route_is_classified(self):
        unclassified = sorted(
            f"{router}::{handler}"
            for router, handler in _routes()
            if (router, handler) not in _LIMITED_ROUTES
            and (router, handler) not in _OPEN_ROUTES
            and not _is_outside(router)
        )

        assert not unclassified, (
            "Add these routes to _LIMITED_ROUTES with the limits they follow, or to _OPEN_ROUTES with why they follow "
            "none (docs/developer-guide/account-limits.md):\n  " + "\n  ".join(unclassified)
        )

    def test_every_entry_names_a_route_once(self):
        routes = _routes()
        entries = [*_LIMITED_ROUTES, *_OPEN_ROUTES]
        stale = sorted(f"{router}::{handler}" for router, handler in entries if (router, handler) not in routes)
        stale += sorted(area for area in _OUTSIDE if not any(router.startswith(area) for router, _ in routes))
        twice = sorted(
            f"{router}::{handler}"
            for router, handler in entries
            if _is_outside(router) or ((router, handler) in _LIMITED_ROUTES and (router, handler) in _OPEN_ROUTES)
        )

        assert not stale, f"These entries name no route any more: {stale}"
        assert not twice, f"These routes are classified more than once: {twice}"

    def test_the_routes_name_every_limit_and_no_other(self):
        named = {limit for limits in _LIMITED_ROUTES.values() for limit in limits}
        empty = sorted(f"{router}::{handler}" for (router, handler), limits in _LIMITED_ROUTES.items() if not limits)

        assert named == set(_LIMITS), "Every limit of AccountLimits is followed by a route, and only those are named"
        assert not empty, f"A limited route names at least one limit: {empty}"


@pytest.mark.parametrize("limit", _LIMITS)
class TestEveryPlaceKnowsTheLimit:
    """A limit is in every place of "Adding a limit" in the guide that can be read without a request."""

    def test_the_server_default_is_never_null_and_an_accounts_own_value_may_be(self, limit):
        default = server_settings_models.ServerSettings.__table__.columns[limit]
        own = users_models.Users.__table__.columns[limit]

        assert not default.nullable
        assert default.server_default is not None, "An existing installation needs a value: no limit"
        assert own.nullable, "NULL follows the server default"
        assert own.server_default is None

    def test_a_server_default_needs_a_step_up_and_may_be_omitted(self, limit):
        assert limit in server_settings_constants.SECURITY_FIELDS
        assert not server_settings_schema.ServerSettingsEditRequest.model_fields[limit].is_required()
        assert limit in server_settings_schema.ServerSettingsAdminRead.model_fields

    def test_an_administrator_reads_and_edits_it_and_null_clears_it(self, limit):
        assert limit in users_schema.UserRead.model_fields
        assert users_schema.UserAdminEdit.model_validate({limit: None}).model_dump(exclude_unset=True) == {limit: None}

    def test_the_user_reads_the_limit_that_applies(self, limit):
        assert limit in users_profile_schema.AccountLimitsRead.model_fields

    @pytest.mark.parametrize(
        "schema",
        [users_schema.ProfileUpdate, users_schema.UserPublicRead, server_settings_schema.ServerSettingsReadPublic],
    )
    def test_nobody_else_edits_or_reads_it(self, limit, schema: type[BaseModel]):
        assert limit not in schema.model_fields

    def test_a_profile_export_or_import_does_not_carry_it(self, limit):
        assert limit in users_profile_service._NON_EXPORTED_USER_FIELDS
        assert limit not in users_constants.PROFILE_SELF_SERVICE_FIELDS

    def test_the_setup_guide_lists_it(self, limit):
        text = _SETUP_GUIDE.read_text()
        section = text[text.index("## Account limits") :].split("\n## ")[0]

        assert re.search(rf"^\| `{limit}` \|", section, re.M), "Add it to the table in docs/getting-started"
