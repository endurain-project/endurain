"""Downloading an activity's original file, or the activity written as GPX or TCX: owner only, and audited."""

from datetime import timedelta

import pytest
from jasil.audit.models import AuditLog
from sqlalchemy import select

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_file_storage.constants as file_storage_constants
import modules.activities.activity_file_storage.integration_service as file_storage_integration
from tests._factories.activities import (
    DEFAULT_START,
    make_activity,
    make_laps,
    make_multisport,
    make_samples,
)
from tests._factories.ingestion import make_file_row, retain_file
from tests._factories.users import make_user

_URL = f"{core_config.ROOT_PATH}/activities"
_Visibility = activity_constants.ActivityVisibility
_DOWNLOAD = "activities.file.download"
_POSITIONED = {
    "latitude": [38.7, 38.7001, 38.7002],
    "longitude": [-9.1, -9.1001, -9.1002],
    "heart_rate": [140.0, 141.0, 142.0],
}


def _downloads(committed_sessions) -> list[AuditLog]:
    with committed_sessions() as db:
        return list(db.scalars(select(AuditLog).where(AuditLog.action_id == _DOWNLOAD)))


@pytest.fixture
def owner(arrange):
    return arrange(lambda db: make_user(db, timezone="UTC"))


@pytest.fixture
def me(sign_in, owner):
    return sign_in(owner)


@pytest.fixture
def stranger(sign_in, arrange):
    return sign_in(arrange(lambda db: make_user(db, timezone="UTC")))


@pytest.fixture
def activity(arrange, owner):
    return arrange(lambda db: make_activity(db, owner.id, visibility=_Visibility.PUBLIC))


@pytest.fixture
def positioned(arrange, activity):
    arrange(lambda db: make_samples(db, activity, [0, 1000, 2000], **_POSITIONED))
    return activity


class TestOriginalFile:
    def test_the_owner_downloads_the_retained_file_as_it_was_uploaded_and_it_is_audited(
        self, committed_sessions, me, owner, activity, storage
    ):
        retain_file(owner.id, activity.id, b"fit-bytes", storage, extension=".fit")

        response = me.client.get(f"{_URL}/{activity.id}/file")

        assert response.status_code == 200
        assert response.content == b"fit-bytes"
        assert response.headers["content-type"] == "application/vnd.ant.fit"
        assert response.headers["content-disposition"] == f'attachment; filename="activity_{activity.id}.fit"'
        assert response.headers["cache-control"] == "no-store"
        (row,) = _downloads(committed_sessions)
        assert (row.target_type, row.target_id, row.target_owner_id) == ("activity", str(activity.id), str(owner.id))
        assert row.details == {"file_format": "fit", "generated": False}

    def test_a_gpx_original_is_sent_as_gpx(self, me, owner, activity, storage):
        retain_file(owner.id, activity.id, b"<gpx/>", storage, extension=".gpx")

        response = me.client.get(f"{_URL}/{activity.id}/file")

        assert response.status_code == 200
        assert response.headers["content-type"] == "application/gpx+xml"
        assert response.headers["content-disposition"] == f'attachment; filename="activity_{activity.id}.gpx"'

    def test_a_file_stored_uncompressed_before_v0_22_is_downloaded_too(self, committed_sessions, me, activity, storage):
        key = f"processed/{activity.id}.tcx"
        ref = make_file_row(activity.user_id, b"tcx-bytes", storage_key=key, extension=".tcx")
        storage.save(file_storage_constants.ACTIVITY_FILE_STORAGE_AREA, key, b"tcx-bytes")
        with committed_sessions() as db:
            assert activity_integration.set_file_id(activity.id, ref.file_id, db)
            db.commit()

        response = me.client.get(f"{_URL}/{activity.id}/file")

        assert response.status_code == 200
        assert response.content == b"tcx-bytes"
        assert response.headers["content-type"] == "application/vnd.garmin.tcx+xml"

    def test_an_activity_without_a_retained_file_has_none_to_download(self, committed_sessions, me, activity):
        response = me.client.get(f"{_URL}/{activity.id}/file")

        assert response.status_code == 404
        assert response.json()["type"] == "urn:endurain:error:not-found"
        assert _downloads(committed_sessions) == []

    def test_a_file_whose_blob_was_lost_is_missing_and_not_audited(
        self, committed_sessions, me, owner, activity, storage
    ):
        retain_file(owner.id, activity.id, b"fit-bytes", storage, extension=".fit")
        with committed_sessions() as db:
            key = file_storage_integration.get_activity_file_ref(activity.id, db).storage_key
        storage.delete(file_storage_constants.ACTIVITY_FILE_STORAGE_AREA, key)

        response = me.client.get(f"{_URL}/{activity.id}/file")

        assert response.status_code == 404
        assert response.json()["type"] == "urn:endurain:error:original-file-missing"
        assert _downloads(committed_sessions) == []

    def test_another_user_gets_no_file_even_of_a_public_activity(
        self, committed_sessions, stranger, owner, activity, storage
    ):
        retain_file(owner.id, activity.id, b"fit-bytes", storage)

        response = stranger.client.get(f"{_URL}/{activity.id}/file")

        assert response.status_code == 404
        assert _downloads(committed_sessions) == []

    def test_a_malformed_id_is_422(self, me):
        assert me.client.get(f"{_URL}/not-a-uuid/file").status_code == 422

    def test_an_anonymous_caller_is_refused(self, client, activity):
        assert client.get(f"{_URL}/{activity.id}/file").status_code == 401


class TestGeneratedFile:
    def test_the_owner_downloads_the_activity_written_as_gpx_and_it_is_audited(
        self, committed_sessions, me, owner, positioned
    ):
        response = me.client.get(f"{_URL}/{positioned.id}/export", params={"format": "gpx"})

        assert response.status_code == 200
        assert response.headers["content-type"] == "application/gpx+xml"
        assert response.headers["content-disposition"] == f'attachment; filename="activity_{positioned.id}.gpx"'
        assert response.headers["cache-control"] == "no-store"
        assert response.text.count("<trkpt ") == 3
        assert "<name>Morning run</name>" in response.text
        (row,) = _downloads(committed_sessions)
        assert (row.target_type, row.target_id, row.target_owner_id) == (
            "activity",
            str(positioned.id),
            str(owner.id),
        )
        assert row.details == {"file_format": "gpx", "generated": True}

    def test_an_activity_without_samples_is_written_as_tcx_from_its_totals(self, me, activity):
        response = me.client.get(f"{_URL}/{activity.id}/export", params={"format": "tcx"})

        assert response.status_code == 200
        assert response.headers["content-type"] == "application/vnd.garmin.tcx+xml"
        assert response.headers["content-disposition"] == f'attachment; filename="activity_{activity.id}.tcx"'
        assert '<Activity Sport="Running">' in response.text
        assert "<TotalTimeSeconds>3600.0</TotalTimeSeconds>" in response.text

    def test_a_tcx_carries_every_stored_lap_in_recorded_order(self, arrange, me, activity):
        starts = [DEFAULT_START + timedelta(minutes=minute) for minute in (30, 0)]
        arrange(lambda db: make_laps(db, activity, [{"start_time": start.isoformat()} for start in starts]))

        response = me.client.get(f"{_URL}/{activity.id}/export", params={"format": "tcx"})

        assert response.status_code == 200
        assert '<Lap StartTime="2025-03-10T08:00:00Z">' in response.text
        assert response.text.index("08:00:00Z") < response.text.index('<Lap StartTime="2025-03-10T08:30:00Z">')

    def test_a_multisport_activity_is_written_with_one_activity_per_leg(self, arrange, me, owner):
        parent, _legs = arrange(lambda db: make_multisport(db, owner.id))

        response = me.client.get(f"{_URL}/{parent.id}/export", params={"format": "tcx"})

        assert response.status_code == 200
        assert response.text.count("<Activity ") == 5

    def test_an_activity_without_a_position_has_no_gpx(self, committed_sessions, me, activity):
        response = me.client.get(f"{_URL}/{activity.id}/export", params={"format": "gpx"})

        assert response.status_code == 400
        assert _downloads(committed_sessions) == []

    @pytest.mark.parametrize("params", [{"format": "fit"}, {}])
    def test_a_format_it_does_not_write_is_422(self, me, activity, params):
        assert me.client.get(f"{_URL}/{activity.id}/export", params=params).status_code == 422

    def test_another_user_gets_no_file_even_of_a_public_activity(self, committed_sessions, stranger, positioned):
        response = stranger.client.get(f"{_URL}/{positioned.id}/export", params={"format": "gpx"})

        assert response.status_code == 404
        assert _downloads(committed_sessions) == []
