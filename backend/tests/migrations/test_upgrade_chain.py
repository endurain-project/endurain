"""The real Alembic history, run against an empty database: the v0.22 baseline and the later revisions on top of it."""

from pathlib import Path

import pytest
import sqlalchemy as sa

import migrations.startup as migrations_startup
from tests._helpers import alembic_chain

#: The head of a v0.21.x install, which v2027.1 no longer upgrades from.
_V0_21_HEAD = "e95a7c1d4b36"
_DATA_MIGRATIONS_RETIREMENT_REVISION = "b068c7658534"
_HEAD_REVISION = "8f2a6c1d94b7"
#: The revision before the one that builds ``ix_training_thresholds_user_id``.
_BEFORE_THRESHOLDS = "5e8b2c7d1f40"
_THRESHOLDS_INDEX = "ix_training_thresholds_user_id"
#: The per-activity-type gear columns of ``users_default_gear`` that v2027.1 replaces with a table.
_LEGACY_DEFAULT_GEAR_COLUMNS = (
    "run_gear_id",
    "trail_run_gear_id",
    "virtual_run_gear_id",
    "ride_gear_id",
    "gravel_ride_gear_id",
    "mtb_ride_gear_id",
    "virtual_ride_gear_id",
    "ows_gear_id",
    "walk_gear_id",
    "hike_gear_id",
    "tennis_gear_id",
    "alpine_ski_gear_id",
    "nordic_ski_gear_id",
    "snowboard_gear_id",
    "windsurf_gear_id",
)
#: The data migrations an upgrade of a database without activities ends with: the reprocess executed, with nothing to
#: walk, the track overview backfill executed, with no samples to walk, the thumbnail recolouring executed, with no
#: thumbnail to draw again, the login photo conversion executed, with no login photo set, the activity peaks backfill
#: and the threshold detection executed, with no samples to read, the file compression executed, with no activity, the
#: training efforts backfill executed, with no samples to read, the heart-rate source backfill executed, with no
#: retained file to read, the activity text rewrite executed, with no text to rewrite, the media sizes executed, with
#: no media to size, the workout types executed, with no workout to read, the best efforts backfill executed, with no
#: samples to read, and the pool lengths executed, with no lap swim to read. The v0.22 rows 16 to 18 are retired.
_HEAD_DATA_MIGRATIONS = {
    15: True,
    19: True,
    20: True,
    21: True,
    22: True,
    23: True,
    24: True,
    25: True,
    26: True,
    27: True,
    28: True,
    29: True,
    30: True,
    31: True,
}
#: The data migrations the baseline registers, as the v0.22 revisions left them on a database without activities.
_BASELINE_DATA_MIGRATIONS = {15: True, 16: True, 17: False, 18: True}

#: The one row a fresh install holds in ``server_settings``: every column default the v0.22 head ends with.
_SERVER_SETTINGS_SEED = {
    "id": 1,
    "public_shareable_links": False,
    "public_shareable_links_user_info": False,
    "login_photo_set": False,
    "num_records_per_page": 25,
    "signup_enabled": False,
    "signup_require_admin_approval": False,
    "signup_require_email_verification": False,
    "sso_enabled": False,
    "local_login_enabled": True,
    "sso_auto_redirect": False,
    "tileserver_url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    "tileserver_attribution": '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    "map_background_color": "#dddddd",
    "password_length_regular_users": 15,
    "password_length_admin_users": 15,
    "tileserver_api_key": None,
    "units": "metric",
    "currency": "euro",
    "tileserver_regenerate_thumbnails_on_change": False,
    "geocoding_service": "nominatim",
    "geocoding_host": None,
    "geocoding_use_https": True,
    "geocoding_rate_limit": 1,
    "geocoding_api_key": None,
    "session_idle_timeout_enabled": True,
    "session_idle_timeout_hours": 72,
    "session_absolute_timeout_hours": 720,
    "access_token_expire_minutes": 15,
    "refresh_token_expire_days": 7,
    "read_notification_retention_days": 90,
    "version": 1,
    "api_key_max_lifetime_days": 365,
    "password_breach_check_enabled": False,
    "signup_sso_enabled": False,
    "require_mfa": "off",
    "activity_file_retention": "forever",
    "activity_file_retention_days": 365,
}
#: v2027.1 adds the audit retention, the legal hold, the retention of the event log and the job history, the scan of
#: the import folders, the path and the API key header of the geocoding service, the storage of photos as WebP, the
#: default limits of an account and the privacy settings a new account starts with.
_HEAD_SERVER_SETTINGS_SEED = {
    **_SERVER_SETTINGS_SEED,
    "audit_retention_days": 90,
    "audit_legal_hold": False,
    "event_log_retention_days": 90,
    "jobs_retention_days": 90,
    "bulk_import_folder_scan_enabled": False,
    "geocoding_path": None,
    "geocoding_api_key_header": None,
    "activity_photos_webp_enabled": False,
    "activity_detail_days": 0,
    "health_detail_days": 0,
    "media_quota_bytes": 0,
    "bulk_import_allowed": True,
    "default_activity_visibility": "private",
    "default_hide_activity_start_time": False,
    "default_hide_activity_location": False,
    "default_hide_activity_map": False,
    "default_hide_activity_hr": False,
    "default_hide_activity_calories": False,
    "default_hide_activity_power": False,
    "default_hide_activity_cadence": False,
    "default_hide_activity_elevation": False,
    "default_hide_activity_speed": False,
    "default_hide_activity_pace": False,
    "default_hide_activity_laps": False,
    "default_hide_activity_workout_sets_steps": False,
    "default_hide_activity_gear": False,
    "default_hide_activity_photos": False,
    "default_discoverable": True,
    "default_goal_completions_shared": False,
    "default_streak_shared": False,
}
_MAIL_SETTINGS_SEED = {
    "id": 1,
    "host": None,
    "port": 587,
    "security": "starttls",
    "username": None,
    "password": None,
    "from_address": None,
    "version": 1,
}


def _scalar(engine, statement: str):
    with engine.connect() as connection:
        return connection.execute(sa.text(statement)).scalar()


def _row(engine, table: str) -> dict:
    with engine.connect() as connection:
        return dict(connection.execute(sa.select(sa.text("*")).select_from(sa.table(table))).mappings().one())


def _migrations_state(engine) -> dict[int, bool]:
    with engine.connect() as connection:
        return {row.id: row.executed for row in connection.execute(sa.text("SELECT id, executed FROM migrations"))}


def _tables(engine) -> set[str]:
    return set(sa.inspect(engine).get_table_names())


def test_a_fresh_install_upgrades_to_head_and_matches_the_models(upgrade_db):
    alembic_chain.upgrade(upgrade_db, "head")

    assert alembic_chain.schema_differences(upgrade_db) == []
    alembic_chain.bootstrap_substrate(upgrade_db)
    assert alembic_chain.schema_differences(upgrade_db) == []
    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == _HEAD_REVISION


def test_the_baseline_differs_from_the_models_only_where_later_releases_change_the_schema_and_makes_no_substrate_table(
    upgrade_db,
):
    alembic_chain.upgrade(upgrade_db, alembic_chain.V0_22_HEAD)

    differences = alembic_chain.schema_differences(upgrade_db)
    # A table, index or foreign key difference is a tuple; a column difference is a list of the column's changes.
    tables = {(entry[0], entry[1].name) for entry in differences if isinstance(entry, tuple) and "table" in entry[0]}
    indexes = {(entry[0], entry[1].name) for entry in differences if isinstance(entry, tuple) and "index" in entry[0]}
    foreign_keys = {
        (entry[0], entry[1].name) for entry in differences if isinstance(entry, tuple) and entry[0].endswith("_fk")
    }
    added = {
        (entry[0], entry[2], entry[3].name)
        for entry in differences
        if isinstance(entry, tuple) and entry[0] == "add_column"
    }
    removed = {
        (entry[0], entry[2], entry[3].name)
        for entry in differences
        if isinstance(entry, tuple) and entry[0] == "remove_column"
    }
    columns = [
        (change[0], change[2], change[3], str(change[5]), str(change[6]))
        for entry in differences
        if isinstance(entry, list)
        for change in entry
    ]
    assert tables == {
        # v2027.1 moves ``users_integrations`` into the provider tables.
        ("remove_table", "users_integrations"),
        ("add_table", "strava_clients"),
        ("add_table", "strava_links"),
        ("add_table", "garmin_links"),
        # v2027.1 moves the gear of activities and of default gear settings to their own tables.
        ("add_table", "activity_gears"),
        ("add_table", "users_default_gear_assignments"),
        # v2027.1 adds the training thresholds, the training zone sets and the activity peaks.
        ("add_table", "training_thresholds"),
        ("add_table", "training_zone_sets"),
        ("add_table", "activity_peaks"),
        # v2027.1 adds the blobs a file compression replaced.
        ("add_table", "activity_file_replaced_blobs"),
        ("add_table", "activity_media_replaced_blobs"),
        # v2027.1 retires the lost Strava copies and drops the waypoint streams.
        ("remove_table", "migration_lost_strava_copies"),
        ("remove_table", "activities_streams"),
        # v2027.1 adds the training efforts of activities, and the training load settings and daily loads of users.
        ("add_table", "training_activity_efforts"),
        ("add_table", "training_load_settings"),
        ("add_table", "training_load_days"),
        ("add_table", "training_load_computations"),
        # v2027.1 records what each bulk import touched.
        ("add_table", "activity_ingestion_job_items"),
        # v2027.1 adds the sources of a user's health data and their order per metric.
        ("add_table", "health_data_sources"),
        ("add_table", "health_source_priorities"),
        # v2027.1 adds the climbs of climbing activities.
        ("add_table", "activity_climbs"),
        # v2027.1 adds the best efforts of activities.
        ("add_table", "activity_best_efforts"),
        # v2027.1 adds the pool lengths of lap swims.
        ("add_table", "activity_lengths"),
        # v2027.1 adds the weekly streak settings.
        ("add_table", "users_streak_settings"),
    }
    assert indexes == {
        ("remove_index", "ix_users_integrations_user_id"),
        ("add_index", "ix_strava_clients_user_id"),
        ("add_index", "ix_strava_links_user_id"),
        ("add_index", "ix_garmin_links_user_id"),
        ("remove_index", "ix_activities_gear_id"),
        ("add_index", "ix_activity_gears_gear_id_activity_id"),
        ("add_index", "ix_users_default_gear_assignments_gear_id"),
        *(("remove_index", f"ix_users_default_gear_{column}") for column in _LEGACY_DEFAULT_GEAR_COLUMNS),
        ("add_index", "ix_training_thresholds_user_id"),
        ("add_index", "ix_training_thresholds_activity_id"),
        ("add_index", "uq_training_thresholds_sport"),
        ("add_index", "uq_training_thresholds_all_sports"),
        ("add_index", "ix_training_zone_sets_user_id"),
        ("add_index", "uq_training_zone_sets_sport"),
        ("add_index", "uq_training_zone_sets_all_sports"),
        # v2027.1 allows one open date-range refresh per user and provider.
        ("add_index", "uq_activity_ingestion_jobs_user_provider_open_range_refresh"),
        ("add_index", "ix_activity_ingestion_job_items_job_id_id"),
        ("add_index", "ix_activity_file_replaced_blobs_replaced_at"),
        ("add_index", "ix_activity_media_replaced_blobs_replaced_at"),
        # v2027.1 adds the manual activity sources.
        ("add_index", "uq_activity_sources_manual"),
        ("add_index", "uq_activity_sources_primary"),
        # v2027.1 drops the waypoint streams, the legacy idempotency key and the legacy provider id columns.
        ("remove_index", "ix_activities_streams_activity_id"),
        ("remove_index", "uq_activities_user_dedup_key"),
        ("remove_index", "ix_activities_user_id_strava_activity_id"),
        # v2027.1 adds the training efforts of activities and the training load settings.
        ("add_index", "ix_training_activity_efforts_user_id"),
        ("add_index", "ix_training_load_settings_user_id"),
        # v2027.1 adds the sources of a user's health data and gives each steps, weight, water and sleep row one.
        ("add_index", "ix_health_data_sources_user_id"),
        ("add_index", "ix_health_data_sources_user_updated_at_id"),
        ("add_index", "uq_health_data_sources_user_manual"),
        ("add_index", "uq_health_data_sources_user_provider"),
        ("add_index", "uq_health_data_sources_user_app_origin"),
        ("add_index", "uq_health_data_sources_api_key_origin"),
        ("add_index", "ix_health_source_priorities_user_updated_at_id"),
        ("add_index", "ix_health_steps_data_source_id"),
        ("add_index", "ix_health_weight_data_source_id"),
        ("add_index", "ix_health_water_data_source_id"),
        ("add_index", "ix_health_sleep_data_source_id"),
        # v2027.1 adds the climbs of climbing activities.
        ("add_index", "ix_activity_climbs_activity_id"),
        # v2027.1 adds the pool lengths of lap swims.
        ("add_index", "ix_activity_lengths_activity_id"),
        # v2027.1 adds the weekly streak settings.
        ("add_index", "ix_users_streak_settings_user_id"),
    }
    # The gear columns that v2027.1 replaces with tables reference ``gear``; a health row references its data source.
    assert foreign_keys == {
        ("add_fk", None),
        ("remove_fk", "activities_gear_id_fkey"),
        *(("remove_fk", f"users_default_gear_{column}_fkey") for column in _LEGACY_DEFAULT_GEAR_COLUMNS),
    }
    # v2027.1 adds the list of Garmin gear ids, the deferral count of an ingestion job, the track overview, when the
    # samples were stored, the heart-rate source, the pool, length count and stroke of a lap swim, the audit retention
    # with its legal hold, the retention of the event log and the job history, the data source of a steps, weight,
    # water or sleep row, and the overnight HRV values, the skin temperature and the origin of the score of a sleep row.
    assert added == {
        ("add_column", "activities", "garminconnect_gear_ids"),
        ("add_column", "activity_ingestion_jobs", "deferrals_without_progress"),
        # v2027.1 records which app a session, an upload and an activity came from.
        ("add_column", "users_sessions", "app_id"),
        ("add_column", "users_sessions", "app_name"),
        *(
            ("add_column", table, column)
            for table in ("activity_sources", "activity_ingestion_jobs")
            for column in ("app_id", "app_name", "origin_app", "origin_name")
        ),
        ("add_column", "activity_sources", "is_primary"),
        ("add_column", "oauth_states", "app_id"),
        ("add_column", "oauth_states", "app_name"),
        ("add_column", "activity_ingestion_jobs", "files_skipped"),
        ("add_column", "activity_ingestion_jobs", "files_left_out"),
        ("add_column", "activity_ingestion_jobs", "rows_unmatched"),
        ("add_column", "activity_ingestion_jobs", "failed_files"),
        ("add_column", "activity_ingestion_jobs", "gear_created"),
        ("add_column", "activity_ingestion_jobs", "gear_skipped"),
        ("add_column", "activity_ingestion_jobs", "components_created"),
        ("add_column", "activity_ingestion_jobs", "components_skipped"),
        ("add_column", "activity_ingestion_jobs", "health_records"),
        ("add_column", "activity_samples", "track_overview"),
        ("add_column", "activity_samples", "stored_at"),
        ("add_column", "activities", "heart_rate_source"),
        ("add_column", "activities", "pool_length"),
        ("add_column", "activities", "pool_length_unit"),
        ("add_column", "activities", "length_count"),
        ("add_column", "activities", "swim_stroke"),
        ("add_column", "activities", "hide_photos"),
        ("add_column", "activities", "excluded_from_thresholds"),
        ("add_column", "activities", "trim_start_ms"),
        ("add_column", "activities", "trim_end_ms"),
        ("add_column", "server_settings", "audit_retention_days"),
        ("add_column", "server_settings", "audit_legal_hold"),
        ("add_column", "server_settings", "event_log_retention_days"),
        ("add_column", "server_settings", "jobs_retention_days"),
        ("add_column", "server_settings", "bulk_import_folder_scan_enabled"),
        ("add_column", "server_settings", "geocoding_path"),
        ("add_column", "server_settings", "geocoding_api_key_header"),
        ("add_column", "server_settings", "activity_photos_webp_enabled"),
        ("add_column", "activity_media", "webp_unsupported"),
        ("add_column", "activity_media", "size_bytes"),
        ("add_column", "activity_media", "latitude"),
        ("add_column", "activity_media", "longitude"),
        ("add_column", "activity_media", "taken_at"),
        ("add_column", "server_settings", "activity_detail_days"),
        ("add_column", "server_settings", "health_detail_days"),
        ("add_column", "server_settings", "media_quota_bytes"),
        ("add_column", "server_settings", "bulk_import_allowed"),
        ("add_column", "server_settings", "default_activity_visibility"),
        ("add_column", "server_settings", "default_hide_activity_start_time"),
        ("add_column", "server_settings", "default_hide_activity_location"),
        ("add_column", "server_settings", "default_hide_activity_map"),
        ("add_column", "server_settings", "default_hide_activity_hr"),
        ("add_column", "server_settings", "default_hide_activity_calories"),
        ("add_column", "server_settings", "default_hide_activity_power"),
        ("add_column", "server_settings", "default_hide_activity_cadence"),
        ("add_column", "server_settings", "default_hide_activity_elevation"),
        ("add_column", "server_settings", "default_hide_activity_speed"),
        ("add_column", "server_settings", "default_hide_activity_pace"),
        ("add_column", "server_settings", "default_hide_activity_laps"),
        ("add_column", "server_settings", "default_hide_activity_workout_sets_steps"),
        ("add_column", "server_settings", "default_hide_activity_gear"),
        ("add_column", "server_settings", "default_hide_activity_photos"),
        ("add_column", "server_settings", "default_discoverable"),
        ("add_column", "server_settings", "default_goal_completions_shared"),
        ("add_column", "server_settings", "default_streak_shared"),
        ("add_column", "users", "activity_detail_days"),
        ("add_column", "users", "health_detail_days"),
        ("add_column", "users", "media_quota_bytes"),
        ("add_column", "users", "bulk_import_allowed"),
        ("add_column", "users", "date_format"),
        ("add_column", "users", "time_format"),
        ("add_column", "users_privacy_settings", "goal_completions_shared"),
        ("add_column", "users_privacy_settings", "streak_shared"),
        ("add_column", "users_privacy_settings", "hide_activity_photos"),
        ("add_column", "health_steps", "data_source_id"),
        ("add_column", "health_weight", "data_source_id"),
        ("add_column", "health_water", "data_source_id"),
        ("add_column", "health_sleep", "data_source_id"),
        ("add_column", "health_sleep", "overnight_hrv_ms"),
        ("add_column", "health_sleep", "overnight_hrv_sdnn_ms"),
        ("add_column", "health_sleep", "avg_skin_temp_celsius"),
        ("add_column", "health_sleep", "sleep_score_origin"),
    }
    # v2027.1 drops the gear columns, the max heart rate, the legacy idempotency key and the legacy provider id columns.
    assert removed == {
        ("remove_column", "users", "max_heart_rate"),
        ("remove_column", "activities", "gear_id"),
        ("remove_column", "activities", "garminconnect_gear_id"),
        ("remove_column", "activities", "dedup_key"),
        ("remove_column", "activities", "strava_activity_id"),
        ("remove_column", "activities", "garminconnect_activity_id"),
        *(("remove_column", "users_default_gear", column) for column in _LEGACY_DEFAULT_GEAR_COLUMNS),
    }
    assert columns == [
        (
            "modify_comment",
            "activity_ingestion_jobs",
            "cursor",
            "Last archive member a bulk import handled; the next batch resumes after it",
            "Where the job resumes: the last archive member a bulk import handled, or the ISO datetime "
            "the next chunk of a refresh's window starts at",
        ),
        (
            "modify_comment",
            "activity_sources",
            "kind",
            "file, garmin, strava or unknown",
            "file, garmin, strava, unknown or manual",
        ),
        (
            "modify_comment",
            "activity_sources",
            "session_start",
            "Start of the recording in whole seconds; null for a whole file, a Strava activity and an unknown source",
            "Start of the recording in whole seconds; null for a whole file, a Strava activity, an unknown source "
            "and a manual one",
        ),
        (
            "modify_comment",
            "activity_sources",
            "precedence",
            "2 device file or unknown, 1 generic file, 0 Strava API; the higher is the better record",
            "2 device file or unknown, 1 generic file, 0 Strava API, -1 manual; the higher is the better record",
        ),
        (
            "modify_comment",
            "activity_sources",
            "channel",
            "How the source reached the activity: upload, bulk_import, strava_sync or garmin_sync; null when not known",
            "How the source reached the activity: upload, bulk_import, strava_sync, garmin_sync or manual; null when "
            "not known",
        ),
        (
            "modify_comment",
            "gear",
            "gear_type",
            "Gear type (1 - bike, 2 - shoes, 3 - wetsuit, 4 - racquet, 5 - skis, 6 - snowboard, 7 - windsurf, "
            "8 - water sports board)",
            "Gear type (1 - bike, 2 - shoes, 3 - wetsuit, 4 - racquet, 5 - skis, 6 - snowboard, 7 - windsurf, "
            "8 - water sports board, 9 - treadmill, 10 - bike trainer)",
        ),
        ("modify_type", "health_sleep", "sleep_start_time_local", "TIMESTAMP", "DATETIME"),
        (
            "modify_comment",
            "health_sleep",
            "sleep_start_time_local",
            "Start time of sleep in local time",
            "Clock time the sleep started at, where the person slept",
        ),
        ("modify_type", "health_sleep", "sleep_end_time_local", "TIMESTAMP", "DATETIME"),
        (
            "modify_comment",
            "health_sleep",
            "sleep_end_time_local",
            "End time of sleep in local time",
            "Clock time the sleep ended at, where the person slept",
        ),
        ("modify_type", "health_sleep", "avg_spo2_percent", "INTEGER", "NUMERIC(4, 1)"),
        ("modify_type", "health_sleep", "avg_respiration", "INTEGER", "NUMERIC(4, 1)"),
        ("modify_type", "health_sleep", "lowest_respiration", "INTEGER", "NUMERIC(4, 1)"),
        ("modify_type", "health_sleep", "highest_respiration", "INTEGER", "NUMERIC(4, 1)"),
    ]
    assert not {name for name in _tables(upgrade_db) if name.startswith("jasil_")}
    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == alembic_chain.V0_22_HEAD


def test_a_fresh_install_holds_exactly_the_seed_rows(upgrade_db):
    alembic_chain.upgrade(upgrade_db, "head")

    counts = {name: count for name, count in alembic_chain.row_counts(upgrade_db).items() if count}
    assert counts == {"mail_settings": 1, "migrations": len(_HEAD_DATA_MIGRATIONS), "server_settings": 1}
    assert _row(upgrade_db, "server_settings") == _HEAD_SERVER_SETTINGS_SEED
    assert _row(upgrade_db, "mail_settings") == _MAIL_SETTINGS_SEED
    assert _migrations_state(upgrade_db) == _HEAD_DATA_MIGRATIONS


def test_the_baseline_seeds_the_rows_a_v0_22_install_has_before_the_v2027_1_revisions_run(upgrade_db):
    alembic_chain.upgrade(upgrade_db, alembic_chain.V0_22_HEAD)

    assert _migrations_state(upgrade_db) == _BASELINE_DATA_MIGRATIONS
    assert _row(upgrade_db, "server_settings") == _SERVER_SETTINGS_SEED
    assert _row(upgrade_db, "mail_settings") == _MAIL_SETTINGS_SEED


def test_each_revision_commits_on_its_own_so_a_failure_rolls_back_only_the_revision_that_failed(upgrade_db):
    # A single transaction would hold the ACCESS EXCLUSIVE lock an early revision takes on ``activities`` until the
    # last revision commits.
    alembic_chain.upgrade(upgrade_db, alembic_chain.V0_22_HEAD)

    @sa.event.listens_for(upgrade_db, "before_cursor_execute")
    def fail_the_thresholds_index(_connection, _cursor, statement, *_args):
        if statement.startswith(f"CREATE INDEX {_THRESHOLDS_INDEX}"):
            raise RuntimeError("the index build failed")

    with pytest.raises(RuntimeError, match="the index build failed"):
        alembic_chain.upgrade(upgrade_db, "head")

    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == _BEFORE_THRESHOLDS
    assert "activity_gears" in _tables(upgrade_db)
    assert "training_thresholds" not in _tables(upgrade_db)


def test_a_revision_runs_past_the_statement_timeout_of_the_connection_and_leaves_it_in_place(upgrade_db):
    # DB_STATEMENT_TIMEOUT_SECONDS reaches every pooled connection as a startup option, the one Alembic runs on too.
    # The timeout also bounds the dialect's own queries when the engine first connects, so it leaves them room on a
    # busy database; the slowed revision statement runs twice as long.
    engine = sa.create_engine(upgrade_db.url, connect_args={"options": "-c statement_timeout=500ms"})
    alembic_chain.upgrade(engine, alembic_chain.V0_22_HEAD)

    @sa.event.listens_for(engine, "before_cursor_execute")
    def slow_the_thresholds_index(_connection, cursor, statement, *_args):
        if statement.startswith(f"CREATE INDEX {_THRESHOLDS_INDEX}"):
            cursor.execute("SELECT pg_sleep(1)")

    try:
        with engine.connect() as connection:
            alembic_chain.command.upgrade(alembic_chain.alembic_config(connection), "head")
            timeout = connection.exec_driver_sql("SHOW statement_timeout").scalar_one()
    finally:
        engine.dispose()

    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == _HEAD_REVISION
    assert timeout == "500ms"


def test_startup_refuses_a_v0_21_database_before_any_revision_runs(upgrade_db, monkeypatch):
    with upgrade_db.begin() as connection:
        connection.execute(sa.text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        connection.execute(sa.text("INSERT INTO alembic_version VALUES (:revision)"), {"revision": _V0_21_HEAD})
    monkeypatch.setattr(migrations_startup, "engine", upgrade_db)
    monkeypatch.chdir(Path(__file__).resolve().parents[2] / "app")

    with pytest.raises(RuntimeError, match=r"upgrades only from v0\.22\.x"):
        migrations_startup.run_alembic_upgrade()

    assert _tables(upgrade_db) == {"alembic_version"}
    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == _V0_21_HEAD


def test_the_v0_22_data_migration_retirement_is_irreversible_and_drops_the_lost_strava_copies(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _DATA_MIGRATIONS_RETIREMENT_REVISION)
    assert _scalar(upgrade_db, "SELECT to_regclass('migration_lost_strava_copies')") is None

    with pytest.raises(NotImplementedError, match="restore the database from the backup"):
        alembic_chain.downgrade(upgrade_db, "d4b8a1e7c935")

    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == _DATA_MIGRATIONS_RETIREMENT_REVISION


def test_the_legacy_activity_storage_is_dropped_and_its_downgrade_adds_it_back_empty(upgrade_db):
    legacy_columns = (
        "SELECT count(*) FROM information_schema.columns WHERE table_name = 'activities' "
        "AND column_name IN ('dedup_key', 'strava_activity_id', 'garminconnect_activity_id')"
    )
    alembic_chain.upgrade(upgrade_db, "head")
    assert _scalar(upgrade_db, "SELECT to_regclass('activities_streams')") is None
    assert _scalar(upgrade_db, legacy_columns) == 0

    alembic_chain.downgrade(upgrade_db, _DATA_MIGRATIONS_RETIREMENT_REVISION)

    assert _scalar(upgrade_db, "SELECT count(*) FROM activities_streams") == 0
    assert _scalar(upgrade_db, legacy_columns) == 3
    assert _scalar(upgrade_db, "SELECT to_regclass('uq_activities_user_dedup_key')") is not None
    assert _scalar(upgrade_db, "SELECT to_regclass('ix_activities_user_id_strava_activity_id')") is not None
    alembic_chain.upgrade(upgrade_db, "head")
    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == _HEAD_REVISION


def test_the_baseline_cannot_be_downgraded(upgrade_db):
    alembic_chain.upgrade(upgrade_db, alembic_chain.V0_22_HEAD)

    with pytest.raises(NotImplementedError, match="restore the database from a backup"):
        alembic_chain.downgrade(upgrade_db, "base")

    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == alembic_chain.V0_22_HEAD
