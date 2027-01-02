"""Structural invariants of the Alembic revision graph.

A branched graph is only discovered when a container boots and
``command.upgrade(cfg, "head")`` raises ``Multiple head revisions are present``,
which fails startup rather than CI. That happens whenever a new revision is
chained onto a stale head — most easily by adding it to a closed release
directory instead of the active one. These assertions move that failure to the
test run.
"""

import ast
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory

from tests._helpers import alembic_chain

_APP_DIR = Path(__file__).resolve().parents[2] / "app"


@pytest.fixture(scope="module")
def script_directory() -> ScriptDirectory:
    """Load the Alembic revision graph from the app's alembic.ini."""
    return alembic_chain.script_directory()


def test_revision_graph_has_exactly_one_head(script_directory: ScriptDirectory) -> None:
    heads = script_directory.get_heads()
    assert len(heads) == 1, (
        f"Alembic has {len(heads)} heads ({', '.join(sorted(heads))}). "
        "A new revision must chain onto the current head — check that its "
        "down_revision is the head of the ACTIVE release directory, not a closed one."
    )


def test_the_head_is_the_v2027_1_training_load_day_types_revision() -> None:
    assert alembic_chain.script_directory().get_heads() == ["c5e80b7d2a49"]


def test_the_history_is_the_v0_22_baseline_and_the_sixty_four_v2027_1_revisions() -> None:
    script = alembic_chain.script_directory()
    assert [revision.revision for revision in script.walk_revisions()] == [
        "c5e80b7d2a49",
        "d92f4c6a81b7",
        "c7a15e2b9d40",
        "9e4c1a7f3d52",
        "5b7e2d9c4a16",
        "a3d94f7c1b28",
        "8c2f6a1e5b94",
        "4e7a2c9f1d63",
        "6f1c3a9e7d24",
        "b3d8f60a271e",
        "7a1c4e9d52b8",
        "2f9b6d40e7c1",
        "c84e1f7a3b96",
        "a3f81c6e4d27",
        "6e8b30f2c9d7",
        "d41c7a9e5f20",
        "b27d5e90c6a3",
        "4c9a7e2f5b81",
        "fe77da164f5d",
        "3e8b5f1c9d47",
        "9b3e6d14a7c2",
        "5d1f8a3c6e90",
        "c7e1b95d2f48",
        "a4f2c8d17e36",
        "b6d2f9a4e318",
        "e8a5c2f71d64",
        "2b6f8d3c9e51",
        "c4e7a1d95f38",
        "7a3e9c5d2b86",
        "5d2f8b6a1c74",
        "1e8c5a7f3d92",
        "9a6e3d0b7c41",
        "4b9d1f6c2e85",
        "7e2f4b8d6a13",
        "3c7a5e9d1b48",
        "6d1e9a4c7f25",
        "2f9b7e4c6d18",
        "8b3d6f0a2c51",
        "5c8e1f3a7b94",
        "d4a9e2c7f135",
        "c6f1b8e3a924",
        "a2d7c4e9b516",
        "f3c8a5d2e947",
        "e6b3d9f1a572",
        "d7a2f9c4b813",
        "c4e8a1f6b370",
        "b1f7c3a9d5e2",
        "932afd5768c9",
        "94c6d99533e0",
        "b068c7658534",
        "d4b8a1e7c935",
        "4b9e2c7a1d35",
        "a3e7c1d94b28",
        "07f858e6501c",
        "eb8a53629ad5",
        "277505822c77",
        "8630bb8a0dbd",
        "f7ee54cd9e8e",
        "b7d41e9a3c62",
        "ec063b789c97",
        "565e01f0f74e",
        "5e8b2c7d1f40",
        "304dc6e88eb3",
        "3f6b2d8a9c41",
        "89816b85d583",
        alembic_chain.V0_22_HEAD,
    ]


def test_the_v2027_1_chain_starts_from_the_v0_22_head_with_the_upgrade_gate() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("89816b85d583").down_revision == "a7d3e91c5b20"
    assert script.get_revision("3f6b2d8a9c41").down_revision == "89816b85d583"
    assert script.get_revision("304dc6e88eb3").down_revision == "3f6b2d8a9c41"
    assert script.get_revision("5e8b2c7d1f40").down_revision == "304dc6e88eb3"


def test_the_training_thresholds_revision_follows_the_multiple_gear_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("565e01f0f74e").down_revision == "5e8b2c7d1f40"


def test_the_thumbnail_sport_colors_revision_follows_the_training_thresholds_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("ec063b789c97").down_revision == "565e01f0f74e"


def test_the_login_photo_webp_revision_follows_the_thumbnail_sport_colors_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("b7d41e9a3c62").down_revision == "ec063b789c97"


def test_the_activity_peaks_revision_follows_the_login_photo_webp_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("f7ee54cd9e8e").down_revision == "b7d41e9a3c62"


def test_the_detected_training_thresholds_revision_follows_the_activity_peaks_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("8630bb8a0dbd").down_revision == "f7ee54cd9e8e"


def test_the_training_zone_sets_revision_follows_the_detected_training_thresholds_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("277505822c77").down_revision == "8630bb8a0dbd"


def test_the_ingestion_job_cursor_comment_revision_follows_the_training_zone_sets_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("eb8a53629ad5").down_revision == "277505822c77"


def test_the_one_open_range_refresh_revision_follows_the_ingestion_job_cursor_comment_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("07f858e6501c").down_revision == "eb8a53629ad5"


def test_the_deferrals_without_progress_revision_follows_the_one_open_range_refresh_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("a3e7c1d94b28").down_revision == "07f858e6501c"


def test_the_activity_file_compression_revision_follows_the_deferrals_without_progress_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("4b9e2c7a1d35").down_revision == "a3e7c1d94b28"


def test_the_manual_activity_sources_revision_follows_the_activity_file_compression_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("d4b8a1e7c935").down_revision == "4b9e2c7a1d35"


def test_the_v0_22_data_migrations_retirement_follows_the_manual_activity_sources_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("b068c7658534").down_revision == "d4b8a1e7c935"


def test_the_legacy_activity_storage_drop_follows_the_v0_22_data_migrations_retirement() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("94c6d99533e0").down_revision == "b068c7658534"


def test_the_training_activity_efforts_revision_follows_the_legacy_activity_storage_drop() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("932afd5768c9").down_revision == "94c6d99533e0"


def test_the_effort_samples_stamp_revision_follows_the_training_activity_efforts_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("b1f7c3a9d5e2").down_revision == "932afd5768c9"


def test_the_training_load_settings_revision_follows_the_effort_samples_stamp_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("c4e8a1f6b370").down_revision == "b1f7c3a9d5e2"


def test_the_effort_heart_rate_rejected_revision_follows_the_training_load_settings_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("d7a2f9c4b813").down_revision == "c4e8a1f6b370"


def test_the_activity_heart_rate_source_revision_follows_the_effort_heart_rate_rejected_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("e6b3d9f1a572").down_revision == "d7a2f9c4b813"


def test_the_effort_paced_heart_rate_revision_follows_the_activity_heart_rate_source_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("f3c8a5d2e947").down_revision == "e6b3d9f1a572"


def test_the_effort_recorded_seconds_revision_follows_the_effort_paced_heart_rate_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("a2d7c4e9b516").down_revision == "f3c8a5d2e947"


def test_the_effort_normalized_graded_speed_revision_follows_the_effort_recorded_seconds_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("c6f1b8e3a924").down_revision == "a2d7c4e9b516"


def test_the_training_load_days_revision_follows_the_effort_normalized_graded_speed_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("d4a9e2c7f135").down_revision == "c6f1b8e3a924"


def test_the_ingestion_job_file_counts_revision_follows_the_training_load_days_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("5c8e1f3a7b94").down_revision == "d4a9e2c7f135"


def test_the_ingestion_job_gear_counts_revision_follows_the_ingestion_job_file_counts_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("8b3d6f0a2c51").down_revision == "5c8e1f3a7b94"


def test_the_activity_text_revision_follows_the_ingestion_job_gear_counts_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("2f9b7e4c6d18").down_revision == "8b3d6f0a2c51"


def test_the_audit_retention_settings_revision_follows_the_activity_text_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("6d1e9a4c7f25").down_revision == "2f9b7e4c6d18"


def test_the_record_retention_settings_revision_follows_the_audit_retention_settings_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("3c7a5e9d1b48").down_revision == "6d1e9a4c7f25"


def test_the_ingestion_job_files_left_out_revision_follows_the_record_retention_settings_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("7e2f4b8d6a13").down_revision == "3c7a5e9d1b48"


def test_the_bulk_import_folder_scan_revision_follows_the_ingestion_job_files_left_out_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("4b9d1f6c2e85").down_revision == "7e2f4b8d6a13"


def test_the_ingestion_job_items_revision_follows_the_bulk_import_folder_scan_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("9a6e3d0b7c41").down_revision == "4b9d1f6c2e85"


def test_the_ingestion_job_failed_file_reasons_revision_follows_the_ingestion_job_items_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("1e8c5a7f3d92").down_revision == "9a6e3d0b7c41"


def test_the_health_data_sources_revision_follows_the_ingestion_job_failed_file_reasons_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("5d2f8b6a1c74").down_revision == "1e8c5a7f3d92"


def test_the_health_records_per_source_revision_follows_the_health_data_sources_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("7a3e9c5d2b86").down_revision == "5d2f8b6a1c74"


def test_the_sleep_respiration_decimal_revision_follows_the_health_records_per_source_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("c4e7a1d95f38").down_revision == "7a3e9c5d2b86"


def test_the_sleep_overnight_hrv_revision_follows_the_sleep_respiration_decimal_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("2b6f8d3c9e51").down_revision == "c4e7a1d95f38"


def test_the_ingestion_job_health_records_revision_follows_the_sleep_overnight_hrv_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("e8a5c2f71d64").down_revision == "2b6f8d3c9e51"


def test_the_geocoding_path_and_key_header_revision_follows_the_ingestion_job_health_records_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("b6d2f9a4e318").down_revision == "e8a5c2f71d64"


def test_the_activity_photos_webp_revision_follows_the_geocoding_path_and_key_header_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("a4f2c8d17e36").down_revision == "b6d2f9a4e318"


def test_the_account_limits_revision_follows_the_activity_photos_webp_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("c7e1b95d2f48").down_revision == "a4f2c8d17e36"


def test_the_activity_media_size_revision_follows_the_account_limits_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("5d1f8a3c6e90").down_revision == "c7e1b95d2f48"


def test_the_health_detail_days_revision_follows_the_activity_media_size_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("9b3e6d14a7c2").down_revision == "5d1f8a3c6e90"


def test_the_activity_climbs_revision_follows_the_health_detail_days_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("3e8b5f1c9d47").down_revision == "9b3e6d14a7c2"


def test_the_activity_best_efforts_revision_follows_the_activity_climbs_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("fe77da164f5d").down_revision == "3e8b5f1c9d47"


def test_the_goal_completions_shared_revision_follows_the_activity_best_efforts_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("4c9a7e2f5b81").down_revision == "fe77da164f5d"


def test_the_privacy_defaults_revision_follows_the_goal_completions_shared_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("b27d5e90c6a3").down_revision == "4c9a7e2f5b81"


def test_the_session_app_revision_follows_the_privacy_defaults_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("d41c7a9e5f20").down_revision == "b27d5e90c6a3"


def test_the_activity_source_app_revision_follows_the_session_app_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("6e8b30f2c9d7").down_revision == "d41c7a9e5f20"


def test_the_oauth_state_app_revision_follows_the_activity_source_app_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("a3f81c6e4d27").down_revision == "6e8b30f2c9d7"


def test_the_health_provider_sources_revision_follows_the_oauth_state_app_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("c84e1f7a3b96").down_revision == "a3f81c6e4d27"


def test_the_sleep_provider_fields_revision_follows_the_health_provider_sources_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("2f9b6d40e7c1").down_revision == "c84e1f7a3b96"


def test_the_health_source_app_name_revision_follows_the_sleep_provider_fields_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("7a1c4e9d52b8").down_revision == "2f9b6d40e7c1"


def test_the_activity_primary_source_revision_follows_the_health_source_app_name_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("b3d8f60a271e").down_revision == "7a1c4e9d52b8"


def test_the_user_date_time_formats_revision_follows_the_activity_primary_source_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("6f1c3a9e7d24").down_revision == "b3d8f60a271e"


def test_the_strava_lap_start_times_revision_follows_the_user_date_time_formats_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("4e7a2c9f1d63").down_revision == "6f1c3a9e7d24"


def test_the_activity_lengths_revision_follows_the_strava_lap_start_times_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("8c2f6a1e5b94").down_revision == "4e7a2c9f1d63"


def test_the_activity_photo_sharing_revision_follows_the_activity_lengths_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("a3d94f7c1b28").down_revision == "8c2f6a1e5b94"


def test_the_activity_threshold_use_revision_follows_the_weekly_streak_switch_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("c7a15e2b9d40").down_revision == "9e4c1a7f3d52"


def test_the_weekly_streak_switch_revision_follows_the_weekly_streak_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("9e4c1a7f3d52").down_revision == "5b7e2d9c4a16"


def test_the_weekly_streak_revision_follows_the_activity_photo_sharing_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("5b7e2d9c4a16").down_revision == "a3d94f7c1b28"


def test_the_activity_race_marker_revision_follows_the_activity_threshold_use_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("d92f4c6a81b7").down_revision == "c7a15e2b9d40"


def test_the_training_load_day_types_revision_follows_the_activity_race_marker_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("c5e80b7d2a49").down_revision == "d92f4c6a81b7"


def test_every_revision_is_in_its_release_directory() -> None:
    script = alembic_chain.script_directory()
    directories = {revision.revision: Path(revision.path).parent.name for revision in script.walk_revisions()}
    assert directories.pop(alembic_chain.V0_22_HEAD) == "v0_22_0"
    assert set(directories.values()) == {"v2027_1_0"}
    assert [revision for revision, directory in directories.items() if directory == "v2027_1_0"] == [
        "c5e80b7d2a49",
        "d92f4c6a81b7",
        "c7a15e2b9d40",
        "9e4c1a7f3d52",
        "5b7e2d9c4a16",
        "a3d94f7c1b28",
        "8c2f6a1e5b94",
        "4e7a2c9f1d63",
        "6f1c3a9e7d24",
        "b3d8f60a271e",
        "7a1c4e9d52b8",
        "2f9b6d40e7c1",
        "c84e1f7a3b96",
        "a3f81c6e4d27",
        "6e8b30f2c9d7",
        "d41c7a9e5f20",
        "b27d5e90c6a3",
        "4c9a7e2f5b81",
        "fe77da164f5d",
        "3e8b5f1c9d47",
        "9b3e6d14a7c2",
        "5d1f8a3c6e90",
        "c7e1b95d2f48",
        "a4f2c8d17e36",
        "b6d2f9a4e318",
        "e8a5c2f71d64",
        "2b6f8d3c9e51",
        "c4e7a1d95f38",
        "7a3e9c5d2b86",
        "5d2f8b6a1c74",
        "1e8c5a7f3d92",
        "9a6e3d0b7c41",
        "4b9d1f6c2e85",
        "7e2f4b8d6a13",
        "3c7a5e9d1b48",
        "6d1e9a4c7f25",
        "2f9b7e4c6d18",
        "8b3d6f0a2c51",
        "5c8e1f3a7b94",
        "d4a9e2c7f135",
        "c6f1b8e3a924",
        "a2d7c4e9b516",
        "f3c8a5d2e947",
        "e6b3d9f1a572",
        "d7a2f9c4b813",
        "c4e8a1f6b370",
        "b1f7c3a9d5e2",
        "932afd5768c9",
        "94c6d99533e0",
        "b068c7658534",
        "d4b8a1e7c935",
        "4b9e2c7a1d35",
        "a3e7c1d94b28",
        "07f858e6501c",
        "eb8a53629ad5",
        "277505822c77",
        "8630bb8a0dbd",
        "f7ee54cd9e8e",
        "b7d41e9a3c62",
        "ec063b789c97",
        "565e01f0f74e",
        "5e8b2c7d1f40",
        "304dc6e88eb3",
        "3f6b2d8a9c41",
        "89816b85d583",
    ]


def test_the_baseline_is_the_only_revision_without_a_parent() -> None:
    script = alembic_chain.script_directory()
    roots = [revision.revision for revision in script.walk_revisions() if revision.down_revision is None]
    assert roots == [alembic_chain.V0_22_HEAD]


def test_every_down_revision_resolves(script_directory: ScriptDirectory) -> None:
    revisions = {revision.revision for revision in script_directory.walk_revisions()}
    for revision in script_directory.walk_revisions():
        if revision.down_revision is None:
            continue
        parents = revision.down_revision if isinstance(revision.down_revision, tuple) else (revision.down_revision,)
        for parent in parents:
            assert parent in revisions, f"Revision {revision.revision} points at unknown down_revision {parent}"


def test_registered_data_migration_ids_are_unique() -> None:
    """Each ``INSERT INTO migrations`` must claim an unused id.

    The id is the primary key the data-migration runner keys off, so a duplicate
    fails the Alembic upgrade with an integrity error at startup. The baseline
    inserts its rows from a SQL script beside the revision, so both are read.
    """
    import re

    pattern = re.compile(r"INSERT INTO (?:public\.)?migrations[^;]*?VALUES\s*\((\d+),", re.IGNORECASE | re.DOTALL)
    seen: dict[str, Path] = {}
    versions = _APP_DIR / "alembic" / "versions"
    for path in [*versions.rglob("*.py"), *versions.rglob("*.sql")]:
        for migration_id in pattern.findall(path.read_text()):
            assert migration_id not in seen, (
                f"Data migration id {migration_id} is registered twice: {seen[migration_id].name} and {path.name}"
            )
            seen[migration_id] = path
    assert {"15", "16", "17", "18"} <= seen.keys(), "The baseline must register the v0.22 data migrations"


def _opens_an_autocommit_block(path: Path) -> bool:
    return any(
        isinstance(node, ast.Attribute) and node.attr == "autocommit_block"
        for node in ast.walk(ast.parse(path.read_text()))
    )


def test_no_revision_commits_in_the_middle_of_an_upgrade() -> None:
    """``autocommit_block`` commits the whole upgrade so far, before the revision is recorded.

    A later failure then leaves the schema ahead of ``alembic_version``, and every following start fails on what is
    already there. ``CREATE INDEX CONCURRENTLY`` needs such a block, so a revision builds its indexes plainly.
    """
    revisions = (_APP_DIR / "alembic" / "versions").rglob("*.py")

    assert [path.name for path in revisions if _opens_an_autocommit_block(path)] == []
