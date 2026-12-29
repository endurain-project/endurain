"""Fetching an activity's original file again from Garmin Connect: the route, the job and what it restores."""

import uuid
from datetime import UTC, datetime, timedelta

import garminconnect
import jasil.runtime as jasil_runtime
import pytest
from sqlalchemy import delete, select, update

import core.config as core_config
import modules.activities.activity.models as activity_models
import modules.activities.activity_file_storage.constants as file_storage_constants
import modules.activities.activity_file_storage.models as file_models
import modules.integrations.garmin.activity_service as garmin_activity_service
import modules.integrations.garmin.constants as garmin_constants
import modules.integrations.garmin.events as garmin_events
import modules.integrations.garmin.sync_service as garmin_sync_service
from tests._factories import garmin as garmin_factories
from tests._factories.activities import make_activity
from tests._factories.auth import SignedIn
from tests._factories.ingestion import retained_file
from tests._factories.reprocess import TRIATHLON, import_legacy_legs, start_ordered
from tests._factories.server_settings import edit_server_settings

_URL = f"{core_config.ROOT_PATH}/garmin/activities"
_FILE_URL = f"{core_config.ROOT_PATH}/activities"
_AREA = file_storage_constants.ACTIVITY_FILE_STORAGE_AREA
_RUN_ID = 31337
_START = datetime(2026, 1, 15, 8, 0, tzinfo=UTC)
_TRIATHLON_ID = 24846754341
Kind = garmin_constants.SyncKind
Status = garmin_constants.SyncStatus


@pytest.fixture
def storage():
    return jasil_runtime.get_active_platform().storage


@pytest.fixture
def linked_me(sign_in, linked) -> SignedIn:
    return sign_in(linked)


def _synced_run(account, user, rate_limits, committed_sessions) -> uuid.UUID:
    """Sync one Garmin Connect run, which keeps its original file, and return the activity."""
    account.add_activity(_RUN_ID, start=_START)
    garmin_activity_service.get_user_garminconnect_activities_by_dates(
        user.id, _START - timedelta(days=1), _START + timedelta(days=1), rate_limits, lambda: None
    )
    with committed_sessions() as db:
        return db.scalars(select(activity_models.Activity.id).where(activity_models.Activity.user_id == user.id)).one()


def _file_row(committed_sessions, activity_id: uuid.UUID) -> file_models.ActivityFile | None:
    with committed_sessions() as db:
        file_id = db.scalar(select(activity_models.Activity.file_id).where(activity_models.Activity.id == activity_id))
        if file_id is None:
            return None
        row = db.scalars(select(file_models.ActivityFile).where(file_models.ActivityFile.id == file_id)).one()
        db.expunge(row)
        return row


def _lose_blob(committed_sessions, storage, activity_id: uuid.UUID) -> None:
    row = _file_row(committed_sessions, activity_id)
    assert row is not None
    storage.delete(_AREA, row.storage_key)


def _drop_file(committed_sessions, storage, activity_ids: list[uuid.UUID]) -> None:
    """Leave activities with no file row and no blob, as v0.21 left the Garmin legs of a multisport activity."""
    with committed_sessions() as db:
        file_ids = [
            file_id
            for file_id in db.scalars(
                select(activity_models.Activity.file_id).where(activity_models.Activity.id.in_(activity_ids))
            )
            if file_id is not None
        ]
        keys = list(
            db.scalars(select(file_models.ActivityFile.storage_key).where(file_models.ActivityFile.id.in_(file_ids)))
        )
        db.execute(
            update(activity_models.Activity).where(activity_models.Activity.id.in_(activity_ids)).values(file_id=None)
        )
        db.execute(delete(file_models.ActivityFile).where(file_models.ActivityFile.id.in_(file_ids)))
        db.commit()
    for key in keys:
        storage.delete(_AREA, key)
    for activity_id in activity_ids:
        for extension in (".fit", ".gpx", ".tcx"):
            storage.delete(_AREA, f"processed/{activity_id}{extension}")


def _job(sync_states, user, activity_id: uuid.UUID) -> garmin_events.SyncRequestedPayload:
    job = sync_states.begin(user.id, Kind.ACTIVITY_FILE, conflict="busy")
    return garmin_events.SyncRequestedPayload(
        user_id=user.id, job_id=job.id, kind=Kind.ACTIVITY_FILE, activity_id=activity_id
    )


class TestTheRoute:
    def test_a_lost_file_is_fetched_again_and_downloads_once_the_job_succeeds(
        self, account, linked, linked_me, rate_limits, committed_sessions, storage, sync_pool
    ):
        activity_id = _synced_run(account, linked, rate_limits, committed_sessions)
        original = retained_file(activity_id, storage)
        _lose_blob(committed_sessions, storage, activity_id)
        missing = linked_me.client.get(f"{_FILE_URL}/{activity_id}/file")

        response = linked_me.client.post(f"{_URL}/{activity_id}/refetch-file")
        sync_pool.drain()

        body = response.json()
        assert missing.status_code == 404
        assert missing.json()["type"] == "urn:endurain:error:original-file-missing"
        assert response.status_code == 202
        assert (body["kind"], body["status"]) == ("garmin_sync_activity_file", "queued")
        assert response.headers["Content-Location"] == f"{core_config.ROOT_PATH}/jobs/{body['id']}"
        assert linked_me.client.get(response.headers["Content-Location"]).json()["status"] == "succeeded"
        downloaded = linked_me.client.get(f"{_FILE_URL}/{activity_id}/file")
        assert downloaded.status_code == 200
        assert original is not None and downloaded.content == original[1]
        assert account.called("download_activity")[-1][0] == _RUN_ID

    def test_another_users_activity_is_not_found_and_nothing_is_queued(
        self, account, linked, sign_in, make_linked, rate_limits, committed_sessions, sync_states
    ):
        activity_id = _synced_run(account, linked, rate_limits, committed_sessions)
        stranger = make_linked()

        response = sign_in(stranger).client.post(f"{_URL}/{activity_id}/refetch-file")

        assert response.status_code == 404
        assert sync_states.get(stranger.id, Kind.ACTIVITY_FILE) is None

    def test_an_unknown_activity_is_not_found(self, linked_me):
        assert linked_me.client.post(f"{_URL}/{uuid.uuid4()}/refetch-file").status_code == 404

    def test_an_activity_not_synced_from_garmin_connect_is_a_conflict(self, linked, linked_me, committed_sessions):
        with committed_sessions() as db:
            activity = make_activity(db, linked.id)
            db.commit()

        assert linked_me.client.post(f"{_URL}/{activity.id}/refetch-file").status_code == 409

    def test_a_leg_is_a_conflict_as_its_file_is_its_multisport_activitys(
        self, account, linked, linked_me, rate_limits, committed_sessions
    ):
        archive = garmin_factories.zip_of({TRIATHLON.name: TRIATHLON.read_bytes()})
        account.add_multisport_activity(_TRIATHLON_ID, archive, [], start=datetime(2026, 1, 15, 12, tzinfo=UTC))
        garmin_activity_service.get_user_garminconnect_activities_by_dates(
            linked.id, _START - timedelta(days=1), _START + timedelta(days=1), rate_limits, lambda: None
        )
        with committed_sessions() as db:
            leg = db.scalars(
                select(activity_models.Activity.id).where(activity_models.Activity.parent_activity_id.is_not(None))
            ).first()

        assert linked_me.client.post(f"{_URL}/{leg}/refetch-file").status_code == 409

    def test_a_server_that_keeps_no_files_is_a_conflict(
        self, account, linked, linked_me, rate_limits, committed_sessions, storage
    ):
        activity_id = _synced_run(account, linked, rate_limits, committed_sessions)
        with committed_sessions() as db:
            edit_server_settings(db, activity_file_retention="none")
            db.commit()

        assert linked_me.client.post(f"{_URL}/{activity_id}/refetch-file").status_code == 409

    def test_a_second_refetch_while_one_is_pending_is_a_conflict(
        self, account, linked, linked_me, rate_limits, committed_sessions, blocked_pool, monkeypatch
    ):
        activity_id = _synced_run(account, linked, rate_limits, committed_sessions)
        monkeypatch.setattr(garmin_sync_service, "_sync_pool", blocked_pool.with_held_worker(3))

        first = linked_me.client.post(f"{_URL}/{activity_id}/refetch-file")
        second = linked_me.client.post(f"{_URL}/{activity_id}/refetch-file")

        assert (first.status_code, second.status_code) == (202, 409)


class TestTheJob:
    def test_an_activity_with_no_file_takes_the_original_again(
        self, account, linked, rate_limits, committed_sessions, storage, sync_states
    ):
        activity_id = _synced_run(account, linked, rate_limits, committed_sessions)
        _drop_file(committed_sessions, storage, [activity_id])

        garmin_sync_service.run_sync(_job(sync_states, linked, activity_id), sync_states, rate_limits)

        assert sync_states.get(linked.id, Kind.ACTIVITY_FILE).status == Status.SUCCEEDED
        assert retained_file(activity_id, storage) is not None

    def test_legs_synced_on_their_own_before_groups_are_regrouped_under_a_parent_with_the_file(
        self, account, linked, rate_limits, committed_sessions, storage, sync_states, tmp_path, monkeypatch
    ):
        with committed_sessions() as db:
            legs = start_ordered(db, import_legacy_legs(db, linked.id, TRIATHLON, tmp_path, storage, monkeypatch))
            for leg in legs:
                start = db.scalar(select(activity_models.Activity.start_time).where(activity_models.Activity.id == leg))
                db.execute(
                    delete(activity_models.ActivitySource).where(activity_models.ActivitySource.activity_id == leg)
                )
                db.add(
                    activity_models.ActivitySource(
                        activity_id=leg,
                        user_id=linked.id,
                        kind="garmin",
                        external_id=str(_TRIATHLON_ID),
                        session_start=start,
                        precedence=2,
                    )
                )
            db.commit()
        _drop_file(committed_sessions, storage, legs)
        account.archives[_TRIATHLON_ID] = garmin_factories.zip_of({TRIATHLON.name: TRIATHLON.read_bytes()})

        garmin_sync_service.run_sync(_job(sync_states, linked, legs[0]), sync_states, rate_limits)

        assert sync_states.get(linked.id, Kind.ACTIVITY_FILE).status == Status.SUCCEEDED
        with committed_sessions() as db:
            parents = {
                db.scalar(select(activity_models.Activity.parent_activity_id).where(activity_models.Activity.id == leg))
                for leg in legs
            }
        [parent_id] = parents
        assert parent_id is not None
        assert retained_file(parent_id, storage) == (".fit", TRIATHLON.read_bytes())
        assert account.called("download_activity") == [(_TRIATHLON_ID,)]

    def test_a_file_that_does_not_record_the_activity_fails_the_job_and_keeps_nothing(
        self, account, linked, rate_limits, committed_sessions, storage, sync_states
    ):
        activity_id = _synced_run(account, linked, rate_limits, committed_sessions)
        _drop_file(committed_sessions, storage, [activity_id])
        account.archives[_RUN_ID] = garmin_factories.activity_archive(_RUN_ID, start=_START + timedelta(days=3))

        garmin_sync_service.run_sync(_job(sync_states, linked, activity_id), sync_states, rate_limits)

        assert sync_states.get(linked.id, Kind.ACTIVITY_FILE).status == Status.FAILED
        assert _file_row(committed_sessions, activity_id) is None

    def test_an_unlinked_account_fails_the_job(self, account, unlinked, rate_limits, committed_sessions, sync_states):
        with committed_sessions() as db:
            activity = make_activity(db, unlinked.id)
            db.commit()

        garmin_sync_service.run_sync(_job(sync_states, unlinked, activity.id), sync_states, rate_limits)

        assert sync_states.get(unlinked.id, Kind.ACTIVITY_FILE).status == Status.FAILED
        assert account.called("download_activity") == []

    def test_a_rate_limited_download_fails_the_job_and_records_the_limit(
        self, account, linked, rate_limits, committed_sessions, storage, sync_states
    ):
        activity_id = _synced_run(account, linked, rate_limits, committed_sessions)
        _drop_file(committed_sessions, storage, [activity_id])
        account.fail("download_activity", garminconnect.GarminConnectTooManyRequestsError("429"))

        garmin_sync_service.run_sync(_job(sync_states, linked, activity_id), sync_states, rate_limits)

        assert sync_states.get(linked.id, Kind.ACTIVITY_FILE).status == Status.FAILED
        assert rate_limits.rate_limited_until(linked.id) is not None

    def test_a_payload_for_an_activity_file_needs_the_activity(self, linked):
        with pytest.raises(ValueError, match="activity_id"):
            garmin_events.SyncRequestedPayload(user_id=linked.id, job_id=uuid.uuid4(), kind=Kind.ACTIVITY_FILE)
