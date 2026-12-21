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


def test_the_head_is_the_v0_23_effort_recorded_seconds_revision() -> None:
    assert alembic_chain.script_directory().get_heads() == ["a2d7c4e9b516"]


def test_the_history_is_the_baseline_the_twenty_nine_v0_22_revisions_and_the_twenty_one_v0_23_ones() -> None:
    script = alembic_chain.script_directory()
    assert [revision.revision for revision in script.walk_revisions()] == [
        "a2d7c4e9b516",
        "f3c8a5d2e947",
        "e6b3d9f1a572",
        "d7a2f9c4b813",
        "c4e8a1f6b370",
        "b1f7c3a9d5e2",
        "932afd5768c9",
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
        "a7d3e91c5b20",
        "f2a6c9d41b37",
        "8e4a1d6c2f95",
        "5d2f8b7a1c64",
        "c04c1a80a2ee",
        "9afd65316723",
        "4dd2f2f9eaa0",
        "c3d8f1a6b2e9",
        "e6b3f9a1c4d7",
        "a47c3e9b1f62",
        "8b4f2c6e1d93",
        "d1e7a39f5c80",
        "5a3c8e1f7d24",
        "7e2b4d9a1c56",
        "4c9e1a7d3b68",
        "2b7e5f0c9d31",
        "6a1d9c4e7b25",
        "4f8c2b6d1a93",
        "9e3b7a2c5d18",
        "7d4a9c1e6b52",
        "5b8e2d4f6a13",
        "3c1f5a7d9e24",
        "069908f3eab8",
        "daa50e9181bb",
        "86ddd2645a0c",
        "3c9e5a7d1f20",
        "8d2f61b0c7a4",
        "50ac9225ce4f",
        "b6cf67a93d94",
        alembic_chain.V0_21_HEAD,
    ]


def test_the_v0_22_chain_starts_from_the_v0_21_head() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("b6cf67a93d94").down_revision == alembic_chain.V0_21_HEAD
    assert script.get_revision("50ac9225ce4f").down_revision == "b6cf67a93d94"
    assert script.get_revision("8d2f61b0c7a4").down_revision == "50ac9225ce4f"
    assert script.get_revision("3c9e5a7d1f20").down_revision == "8d2f61b0c7a4"
    assert script.get_revision("86ddd2645a0c").down_revision == "3c9e5a7d1f20"
    assert script.get_revision("daa50e9181bb").down_revision == "86ddd2645a0c"
    assert script.get_revision("069908f3eab8").down_revision == "daa50e9181bb"
    assert script.get_revision("3c1f5a7d9e24").down_revision == "069908f3eab8"
    assert script.get_revision("5b8e2d4f6a13").down_revision == "3c1f5a7d9e24"
    assert script.get_revision("7d4a9c1e6b52").down_revision == "5b8e2d4f6a13"
    assert script.get_revision("9e3b7a2c5d18").down_revision == "7d4a9c1e6b52"
    assert script.get_revision("4f8c2b6d1a93").down_revision == "9e3b7a2c5d18"
    assert script.get_revision("6a1d9c4e7b25").down_revision == "4f8c2b6d1a93"
    assert script.get_revision("2b7e5f0c9d31").down_revision == "6a1d9c4e7b25"
    assert script.get_revision("4c9e1a7d3b68").down_revision == "2b7e5f0c9d31"
    assert script.get_revision("7e2b4d9a1c56").down_revision == "4c9e1a7d3b68"
    assert script.get_revision("5a3c8e1f7d24").down_revision == "7e2b4d9a1c56"
    assert script.get_revision("d1e7a39f5c80").down_revision == "5a3c8e1f7d24"
    assert script.get_revision("8b4f2c6e1d93").down_revision == "d1e7a39f5c80"
    assert script.get_revision("a47c3e9b1f62").down_revision == "8b4f2c6e1d93"
    assert script.get_revision("e6b3f9a1c4d7").down_revision == "a47c3e9b1f62"
    assert script.get_revision("c3d8f1a6b2e9").down_revision == "e6b3f9a1c4d7"
    assert script.get_revision("4dd2f2f9eaa0").down_revision == "c3d8f1a6b2e9"
    assert script.get_revision("9afd65316723").down_revision == "4dd2f2f9eaa0"
    assert script.get_revision("c04c1a80a2ee").down_revision == "9afd65316723"
    assert script.get_revision("5d2f8b7a1c64").down_revision == "c04c1a80a2ee"
    assert script.get_revision("8e4a1d6c2f95").down_revision == "5d2f8b7a1c64"
    assert script.get_revision("f2a6c9d41b37").down_revision == "8e4a1d6c2f95"
    assert script.get_revision("a7d3e91c5b20").down_revision == "f2a6c9d41b37"


def test_the_v0_23_chain_starts_from_the_v0_22_head() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("3f6b2d8a9c41").down_revision == "a7d3e91c5b20"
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


def test_the_training_activity_efforts_revision_follows_the_manual_activity_sources_revision() -> None:
    script = alembic_chain.script_directory()
    assert script.get_revision("932afd5768c9").down_revision == "d4b8a1e7c935"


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


def test_every_revision_since_the_baseline_is_in_its_release_directory() -> None:
    script = alembic_chain.script_directory()
    directories = {
        revision.revision: Path(revision.path).parent.name
        for revision in script.walk_revisions()
        if revision.revision != alembic_chain.V0_21_HEAD
    }
    assert set(directories.values()) == {"v0_22_0", "v0_23_0"}
    assert [revision for revision, directory in directories.items() if directory == "v0_23_0"] == [
        "a2d7c4e9b516",
        "f3c8a5d2e947",
        "e6b3d9f1a572",
        "d7a2f9c4b813",
        "c4e8a1f6b370",
        "b1f7c3a9d5e2",
        "932afd5768c9",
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
    ]


def test_the_baseline_is_the_only_revision_without_a_parent() -> None:
    script = alembic_chain.script_directory()
    roots = [revision.revision for revision in script.walk_revisions() if revision.down_revision is None]
    assert roots == [alembic_chain.V0_21_HEAD]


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
    assert "7" in seen, "The baseline must register the v0.19.0 data migration"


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
