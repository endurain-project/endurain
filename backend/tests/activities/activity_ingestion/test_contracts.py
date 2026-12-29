"""Tests for the ingestion source objects.

These replaced six loosely-related keyword arguments threaded through the
pipeline, so what is tested here is mostly *decisions the source now owns*: which
metadata applies to a file, where a failed file goes, and whether one activity of
a multi-activity file should be imported at all.

The Strava-export specialisation is a subclass owned by the Strava module and is
tested in ``tests/integrations/strava/test_bulk_import.py`` — the split that stopped
activities importing a provider.
"""

import uuid

import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity_ingestion.contracts as sources
from tests._factories.activities import make_parsed_activity
from tests._helpers.auth import MOCK_USER_ID


def _activity() -> activity_contracts.ActivityCore:
    return activity_contracts.ActivityCore(
        user_id=MOCK_USER_ID,
        name="Workout",
        distance=1000,
        activity_type=1,
        start_time="2023-10-21T07:41:47",
        end_time="2023-10-21T08:41:47",
    )


_GEAR_ID = uuid.uuid4()


class TestSourceKinds:
    def test_each_source_names_its_channel(self):
        assert sources.UploadSource().channel == "upload"
        assert sources.GarminSource(activity_id=1).channel == "garmin_sync"
        assert sources.BulkImportSource().channel == "bulk_import"


class TestGarminSource:
    def test_carries_the_gear_ids_the_provider_already_resolved(self):
        # Ingestion never asks a provider module which local gear a Garmin UUID
        # maps to; the provider resolves it and hands the ids over.
        source = sources.GarminSource(activity_id=1, gear_ids=(_GEAR_ID,), provider_gear_ids=("uuid-1",))
        assert (source.gear_ids, source.provider_gear_ids) == ((_GEAR_ID,), ("uuid-1",))


class TestMetadataFor:
    def test_a_plain_folder_import_has_no_metadata(self):
        activity = make_parsed_activity(MOCK_USER_ID).activity

        assert sources.BulkImportSource().metadata_for("f.gpx", activity) == sources.BulkImportMetadata()


class TestShouldImport:
    def test_a_plain_folder_import_never_skips(self):
        # Nothing lists the same file once per activity, so nothing is a duplicate.
        assert (
            sources.BulkImportSource().should_import("activity", sources.BulkImportMetadata(), activities_in_file=5)
            is True
        )


class TestBulkImportGearIds:
    def test_is_the_gear_the_manifest_names(self):
        assert sources.bulk_import_gear_ids(sources.BulkImportMetadata(gear_ids=(_GEAR_ID,))) == (_GEAR_ID,)

    def test_is_empty_when_the_manifest_names_none(self):
        assert sources.bulk_import_gear_ids(sources.BulkImportMetadata()) == ()


class TestApplyBulkImportMetadata:
    def test_manifest_values_take_precedence_over_the_parsed_file_and_leave_the_gear_to_ingestion(self):
        activity = _activity()

        sources.apply_bulk_import_metadata(
            activity,
            sources.BulkImportMetadata(
                name="Morning Ride", description="Felt good", private_notes="Sore knee", gear_ids=(_GEAR_ID,)
            ),
        )

        assert activity.name == "Morning Ride"
        assert activity.description == "Felt good"
        assert activity.private_notes == "Sore knee"
        assert activity.gear_ids == []

    def test_absent_metadata_leaves_the_parsed_values_alone(self):
        activity = _activity()

        sources.apply_bulk_import_metadata(activity, sources.BulkImportMetadata())

        assert activity.name == "Workout"
        assert activity.gear_ids == []

    def test_the_source_applies_through_the_shared_helper(self):
        activity = _activity()

        sources.BulkImportSource().apply_metadata(activity, sources.BulkImportMetadata(name="Morning Ride"))

        assert activity.name == "Morning Ride"


class TestImportSideArtifacts:
    def test_a_plain_folder_import_has_no_sidecar(self):
        assert sources.BulkImportSource().import_side_artifacts([], "f.gpx", None) is None
