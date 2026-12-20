"""The real Alembic history, run against an empty database: the v0.21 baseline and the later revisions on top of it."""

import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa

import migrations.startup as migrations_startup
from tests._helpers import alembic_chain

_RETIREMENT_REVISION = "50ac9225ce4f"
_DATA_MIGRATIONS_RETIREMENT_REVISION = "b068c7658534"
_HEAD_REVISION = "94c6d99533e0"
#: The revision before the one that builds ``ix_activities_user_id_start_time``.
_BEFORE_START_TIME_INDEX = "9e3b7a2c5d18"
_START_TIME_INDEX = "ix_activities_user_id_start_time"
#: The per-activity-type gear columns of ``users_default_gear`` that v0.23 replaces with a table.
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
#: and the threshold detection executed, with no samples to read, and the file compression executed, with no activity.
#: The v0.22 rows 16 to 18 are retired.
_HEAD_DATA_MIGRATIONS = {
    15: True,
    19: True,
    20: True,
    21: True,
    22: True,
    23: True,
    24: True,
}
_DATA_MIGRATIONS = (11, 12, 13, 14)
_SUBSTRATE_TABLES = ("event_log", "event_outbox", "processing_jobs", "job_attempts", "job_workers")

#: The one row a fresh install holds in ``server_settings``: every column default the v0.21 head ends with.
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
}
#: The same row at the head: a fresh install keeps the original activity files forever.
_HEAD_SERVER_SETTINGS_SEED = _SERVER_SETTINGS_SEED | {
    "activity_file_retention": "forever",
    "activity_file_retention_days": 365,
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


def _insert_user(engine) -> None:
    """Add one user, the minimum that makes the v0.22 gate treat the database as an install in use."""
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, 'Ada', 'ada', 'ada@example.com', 'us', true, false, true, 'female', 'admin', "
                "'monday', 'metric', 'euro')"
            ),
            {"id": uuid.uuid4()},
        )


def _set_data_migrations(engine, executed: dict[int, bool]) -> None:
    """Record data migrations 11 to 14 as a v0.21.x install holds them, ``executed`` giving each one's state."""
    with engine.begin() as connection:
        for migration_id, done in executed.items():
            connection.execute(
                sa.text(
                    "INSERT INTO migrations (id, name, description, executed) VALUES (:id, 'v0.21.0', 'test', :done)"
                ),
                {"id": migration_id, "done": done},
            )


def test_a_fresh_install_upgrades_to_head_and_matches_the_models(upgrade_db):
    alembic_chain.upgrade(upgrade_db, "head")

    assert alembic_chain.schema_differences(upgrade_db) == []
    alembic_chain.bootstrap_substrate(upgrade_db)
    assert alembic_chain.schema_differences(upgrade_db) == []
    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == _HEAD_REVISION


def test_the_baseline_differs_from_the_models_only_where_later_releases_change_the_schema_and_makes_no_substrate_table(
    upgrade_db,
):
    alembic_chain.upgrade(upgrade_db, alembic_chain.V0_21_HEAD)

    differences = alembic_chain.schema_differences(upgrade_db)
    # An index difference is a tuple; a column difference is a list of the column's changes.
    indexes = {(entry[0], entry[1].name) for entry in differences if isinstance(entry, tuple) and "index" in entry[0]}
    added = {
        (entry[0], entry[2], getattr(entry[3], "name", None))
        for entry in differences
        if isinstance(entry, tuple) and entry[0] == "add_column"
    }
    removed = {
        (entry[0], entry[2], entry[3].name)
        for entry in differences
        if isinstance(entry, tuple) and entry[0] == "remove_column"
    }
    foreign_keys = [entry[0] for entry in differences if isinstance(entry, tuple) and entry[0] == "add_fk"]
    columns = [
        (change[0], change[2], change[3], change[5], change[6])
        for entry in differences
        if isinstance(entry, list)
        for change in entry
    ]
    # The baseline's nickname index is ``lower(nickname)``, its workout step duration type is required, and its
    # speed columns are commented as seconds per meter, and its is_hidden comment names duplicate review.
    assert indexes == {
        ("remove_index", "uq_gear_user_nickname"),
        ("add_index", "uq_gear_user_nickname"),
        ("add_index", "ix_activities_user_id_parent_activity_id"),
        ("add_index", "ix_activities_parent_activity_id"),
        ("add_index", "ix_activities_analysis_version_id"),
        ("add_index", "ix_activities_file_id"),
        ("add_index", "ix_activity_files_user_id"),
        ("add_index", "uq_activity_files_user_sha256_live"),
        ("add_index", "ix_activity_files_state_updated_at"),
        ("add_index", "uq_activity_sources_external"),
        ("add_index", "uq_activity_sources_file"),
        ("add_index", "ix_activity_sources_activity_id_kind"),
        ("add_index", "uq_activity_sources_unknown"),
        ("add_index", "ix_activities_user_id_start_time"),
        ("add_index", "ix_activity_files_attached_created_at"),
        ("add_index", "ix_activity_deletions_with_file_deleted_at_id"),
        ("add_index", "ix_activity_likes_activity_created"),
        ("add_index", "ix_activity_likes_owner_user"),
        ("add_index", "ix_activity_likes_user_id"),
        ("add_index", "ix_activity_comments_activity_created"),
        ("add_index", "ix_activity_comments_owner_user"),
        ("add_index", "ix_activity_comments_user_id"),
        # v0.23 moves ``users_integrations`` into the provider tables.
        ("remove_index", "ix_users_integrations_user_id"),
        ("add_index", "ix_strava_clients_user_id"),
        ("add_index", "ix_strava_links_user_id"),
        ("add_index", "ix_garmin_links_user_id"),
        # v0.23 moves the gear of activities and of default gear settings to their own tables.
        ("remove_index", "ix_activities_gear_id"),
        ("add_index", "ix_activity_gears_gear_id_activity_id"),
        ("add_index", "ix_users_default_gear_assignments_gear_id"),
        *(("remove_index", f"ix_users_default_gear_{column}") for column in _LEGACY_DEFAULT_GEAR_COLUMNS),
        # v0.23 adds the training thresholds.
        ("add_index", "ix_training_thresholds_user_id"),
        ("add_index", "ix_training_thresholds_activity_id"),
        ("add_index", "uq_training_thresholds_sport"),
        ("add_index", "uq_training_thresholds_all_sports"),
        # v0.23 adds the training zone sets.
        ("add_index", "ix_training_zone_sets_user_id"),
        ("add_index", "uq_training_zone_sets_sport"),
        ("add_index", "uq_training_zone_sets_all_sports"),
        # v0.23 allows one open date-range refresh per user and provider.
        ("add_index", "uq_activity_ingestion_jobs_user_provider_open_range_refresh"),
        # v0.23 adds the blobs a file compression replaced.
        ("add_index", "ix_activity_file_replaced_blobs_replaced_at"),
        # v0.23 adds the manual activity sources.
        ("add_index", "uq_activity_sources_manual"),
        # v0.23 drops the old waypoint streams, the legacy idempotency key and the legacy provider id columns.
        ("remove_index", "ix_activities_streams_activity_id"),
        ("remove_index", "uq_activities_user_dedup_key"),
        ("remove_index", "ix_activities_user_id_strava_activity_id"),
    }
    # The baseline has no multisport parent column, nor the key on it, no analysis version, no retained files, no
    # retention setting for them, no workout step name, no ingestion job claim token or deferral count and no list of
    # Garmin gear ids.
    assert added == {
        ("add_column", "activities", "parent_activity_id"),
        ("add_column", "activities", "analysis_version"),
        ("add_column", "activities", "start_latitude"),
        ("add_column", "activities", "start_longitude"),
        ("add_column", "activities", "file_id"),
        ("add_column", "activities", "calories_method"),
        ("add_column", "activities", "hide_calories"),
        ("add_column", "users_privacy_settings", "hide_activity_calories"),
        ("add_column", "activity_deletions", "file_id"),
        ("add_column", "activity_workout_steps", "name"),
        ("add_column", "activity_ingestion_jobs", "claim_token"),
        ("add_column", "activity_ingestion_jobs", "deferrals_without_progress"),
        ("add_column", "server_settings", "activity_file_retention"),
        ("add_column", "server_settings", "activity_file_retention_days"),
        ("add_column", "activities", "garminconnect_gear_ids"),
    }
    # The baseline still holds the import record that v0.22 drops, and the gear columns, the max heart rate, the
    # legacy idempotency key and the legacy provider id columns that v0.23 drops.
    assert removed == {
        ("remove_column", "activities", "import_info"),
        ("remove_column", "activities", "dedup_key"),
        ("remove_column", "activities", "strava_activity_id"),
        ("remove_column", "activities", "garminconnect_activity_id"),
        ("remove_column", "users", "max_heart_rate"),
        ("remove_column", "activities", "gear_id"),
        ("remove_column", "activities", "garminconnect_gear_id"),
        *(("remove_column", "users_default_gear", column) for column in _LEGACY_DEFAULT_GEAR_COLUMNS),
    }
    assert foreign_keys == ["add_fk", "add_fk"]
    assert columns == [
        (
            "modify_comment",
            "activities",
            "average_speed",
            "Average speed seconds per meter (s/m)",
            "Average speed in meters per second (m/s)",
        ),
        (
            "modify_comment",
            "activities",
            "max_speed",
            "Max speed seconds per meter (s/m)",
            "Max speed in meters per second (m/s)",
        ),
        ("modify_comment", "activities", "average_cad", "Average cadence (rpm)", "Average cadence (rpm; spm on foot)"),
        ("modify_comment", "activities", "max_cad", "Max cadence (rpm)", "Max cadence (rpm; spm on foot)"),
        (
            "modify_comment",
            "activities",
            "is_hidden",
            "Indicates if the activity is hidden (e.g., duplicate activity waiting to be reviewed by the user)",
            "Whether the owner hides the activity from everyone else",
        ),
        (
            "modify_comment",
            "activity_ingestion_jobs",
            "cursor",
            "Last archive member a bulk import handled; the next batch resumes after it",
            "Where the job resumes: the last archive member a bulk import handled, or the ISO datetime "
            "the next chunk of a refresh's window starts at",
        ),
        ("modify_nullable", "activity_workout_steps", "duration_type", False, True),
        (
            "modify_comment",
            "gear",
            "gear_type",
            "Gear type (1 - bike, 2 - shoes, 3 - wetsuit, 4 - racquet, 5 - skis, 6 - snowboard, 7 - windsurf, "
            "8 - water sports board)",
            "Gear type (1 - bike, 2 - shoes, 3 - wetsuit, 4 - racquet, 5 - skis, 6 - snowboard, 7 - windsurf, "
            "8 - water sports board, 9 - treadmill, 10 - bike trainer)",
        ),
    ]
    tables = _tables(upgrade_db)
    assert not tables & {*_SUBSTRATE_TABLES, "uuid_migration_ids"}
    assert not {name for name in tables if name.startswith("jasil_")}
    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == alembic_chain.V0_21_HEAD


def test_a_fresh_install_holds_exactly_the_seed_rows(upgrade_db):
    alembic_chain.upgrade(upgrade_db, "head")

    counts = {name: count for name, count in alembic_chain.row_counts(upgrade_db).items() if count}
    assert counts == {"mail_settings": 1, "migrations": len(_HEAD_DATA_MIGRATIONS), "server_settings": 1}
    assert _row(upgrade_db, "server_settings") == _HEAD_SERVER_SETTINGS_SEED
    assert _row(upgrade_db, "mail_settings") == _MAIL_SETTINGS_SEED
    assert _migrations_state(upgrade_db) == _HEAD_DATA_MIGRATIONS


def test_the_baseline_seeds_the_rows_a_v0_21_install_has_before_its_data_migrations_run(upgrade_db):
    alembic_chain.upgrade(upgrade_db, alembic_chain.V0_21_HEAD)

    assert _migrations_state(upgrade_db) == {7: True}
    assert _row(upgrade_db, "server_settings") == _SERVER_SETTINGS_SEED
    assert _row(upgrade_db, "mail_settings") == _MAIL_SETTINGS_SEED


def test_the_v0_22_upgrade_refuses_while_a_v0_21_data_migration_is_pending(upgrade_db):
    alembic_chain.upgrade(upgrade_db, alembic_chain.V0_21_HEAD)
    _insert_user(upgrade_db)
    _set_data_migrations(upgrade_db, {11: True, 12: True, 13: False, 14: True})
    before = _migrations_state(upgrade_db)

    with pytest.raises(RuntimeError, match=r"Data migrations 13 .*v0\.21\.x"):
        alembic_chain.upgrade(upgrade_db, "head")

    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == alembic_chain.V0_21_HEAD
    assert _migrations_state(upgrade_db) == before


def test_the_v0_22_upgrade_retires_the_v0_21_data_migrations_once_they_have_all_run(upgrade_db):
    alembic_chain.upgrade(upgrade_db, alembic_chain.V0_21_HEAD)
    _insert_user(upgrade_db)
    _set_data_migrations(upgrade_db, dict.fromkeys(_DATA_MIGRATIONS, True))
    with upgrade_db.begin() as connection:
        connection.execute(sa.text("CREATE TABLE uuid_migration_ids (old_id integer, new_id uuid)"))

    alembic_chain.upgrade(upgrade_db, alembic_chain.V0_22_HEAD)

    assert _migrations_state(upgrade_db) == {15: True, 16: True, 17: False, 18: True}
    assert _scalar(upgrade_db, "SELECT to_regclass('uuid_migration_ids')") is None
    assert _scalar(upgrade_db, "SELECT count(*) FROM users") == 1
    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == alembic_chain.V0_22_HEAD


def test_each_revision_commits_on_its_own_so_a_failure_rolls_back_only_the_revision_that_failed(upgrade_db):
    # A single transaction would hold the ACCESS EXCLUSIVE lock an early revision takes on ``activities`` until the
    # last revision commits.
    alembic_chain.upgrade(upgrade_db, alembic_chain.V0_21_HEAD)

    @sa.event.listens_for(upgrade_db, "before_cursor_execute")
    def fail_the_start_time_index(_connection, _cursor, statement, *_args):
        if statement.startswith(f"CREATE INDEX {_START_TIME_INDEX}"):
            raise RuntimeError("the index build failed")

    with pytest.raises(RuntimeError, match="the index build failed"):
        alembic_chain.upgrade(upgrade_db, "head")

    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == _BEFORE_START_TIME_INDEX
    assert "parent_activity_id" in {column["name"] for column in sa.inspect(upgrade_db).get_columns("activities")}
    assert _START_TIME_INDEX not in {index["name"] for index in sa.inspect(upgrade_db).get_indexes("activities")}


def test_a_revision_runs_past_the_statement_timeout_of_the_connection_and_leaves_it_in_place(upgrade_db):
    # DB_STATEMENT_TIMEOUT_SECONDS reaches every pooled connection as a startup option, the one Alembic runs on too.
    # The timeout also bounds the dialect's own queries when the engine first connects, so it leaves them room on a
    # busy database; the slowed revision statement runs twice as long.
    engine = sa.create_engine(upgrade_db.url, connect_args={"options": "-c statement_timeout=500ms"})
    alembic_chain.upgrade(engine, alembic_chain.V0_21_HEAD)

    @sa.event.listens_for(engine, "before_cursor_execute")
    def slow_the_start_time_index(_connection, cursor, statement, *_args):
        if statement.startswith(f"CREATE INDEX {_START_TIME_INDEX}"):
            cursor.execute("SELECT pg_sleep(1)")

    try:
        with engine.connect() as connection:
            alembic_chain.command.upgrade(alembic_chain.alembic_config(connection), "head")
            timeout = connection.exec_driver_sql("SHOW statement_timeout").scalar_one()
    finally:
        engine.dispose()

    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == _HEAD_REVISION
    assert timeout == "500ms"


def test_startup_refuses_a_database_at_an_unknown_revision_before_any_revision_runs(upgrade_db, monkeypatch):
    with upgrade_db.begin() as connection:
        connection.execute(sa.text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        connection.execute(sa.text("INSERT INTO alembic_version VALUES ('d54bdd779392')"))
    monkeypatch.setattr(migrations_startup, "engine", upgrade_db)
    monkeypatch.chdir(Path(__file__).resolve().parents[2] / "app")

    with pytest.raises(RuntimeError, match=r"upgrades only from v0\.21\.x"):
        migrations_startup.run_alembic_upgrade()

    assert _tables(upgrade_db) == {"alembic_version"}
    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == "d54bdd779392"


def test_the_v0_21_data_migration_retirement_is_irreversible(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _RETIREMENT_REVISION)

    with pytest.raises(NotImplementedError, match="restore the database from the backup"):
        alembic_chain.downgrade(upgrade_db, alembic_chain.V0_21_HEAD)

    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == _RETIREMENT_REVISION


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
    alembic_chain.upgrade(upgrade_db, alembic_chain.V0_21_HEAD)

    with pytest.raises(NotImplementedError, match="restore the database from a backup"):
        alembic_chain.downgrade(upgrade_db, "base")

    assert _scalar(upgrade_db, "SELECT version_num FROM alembic_version") == alembic_chain.V0_21_HEAD
