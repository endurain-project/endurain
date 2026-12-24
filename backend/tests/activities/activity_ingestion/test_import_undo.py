"""Undoing a bulk import: what the preview says, what the job deletes and keeps, and how a run ends."""

import uuid
from datetime import UTC, date, datetime, timedelta

import jasil.jobs.registry as jobs_registry
import pytest
from jasil.audit.models import AuditLog
from sqlalchemy import select

import core.config as core_config
import core.job_status as core_job_status
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
import modules.activities.activity_ingestion.constants as ingestion_constants
import modules.activities.activity_ingestion.contracts as ingestion_contracts
import modules.activities.activity_ingestion.events as ingestion_events
import modules.activities.activity_ingestion.import_item_crud as import_item_crud
import modules.activities.activity_ingestion.import_undo_service as undo_service
import modules.activities.activity_ingestion.import_undo_state_store as undo_state_store
import modules.activities.activity_ingestion.subscribers as ingestion_subscribers
import modules.gears.gear.models as gears_models
import modules.gears.gear_components.models as components_models
import modules.health.health_sleep.models as sleep_models
import modules.health.health_steps.models as steps_models
import modules.health.health_weight.models as weight_models
import modules.health.models as health_models
import modules.server_settings.models as server_settings_models
from tests._factories.activities import make_activity, make_multisport, make_source
from tests._factories.garmin import activity_gpx
from tests._factories.gears import make_gear, make_gear_component
from tests._factories.health import make_health_sleep, make_health_steps, make_health_weight
from tests._factories.ingestion import activities_of, archive_of, queued_events, stage_job
from tests._factories.users import make_user

_BULK = f"{core_config.ROOT_PATH}/activities/bulk-import"
_JOBS = f"{core_config.ROOT_PATH}/jobs"
_START = datetime(2026, 3, 1, 8, tzinfo=UTC)
_CREATED = ingestion_constants.ImportItemOutcome.CREATED
_Kind = ingestion_constants.ImportItemKind
_DAY = date(2026, 3, 1)
_HEALTH = {
    _Kind.STEPS: (make_health_steps, steps_models.HealthSteps),
    _Kind.WEIGHT: (make_health_weight, weight_models.HealthWeight),
    _Kind.SLEEP: (make_health_sleep, sleep_models.HealthSleep),
}
_Status = core_job_status.JobState
_NOTHING = {"activities": 0, "gear": 0, "components": 0, "health_records": 0}


def _imported_source() -> activity_contracts.NewSource:
    """A file's source as a bulk import stores it."""
    return activity_contracts.NewSource(
        activity_constants.SOURCE_KIND_FILE,
        None,
        uuid.uuid4().hex * 2,
        None,
        activity_constants.SOURCE_PRECEDENCE_DEVICE_FILE,
        activity_constants.SOURCE_CHANNEL_BULK_IMPORT,
    )


class _Import:
    """A finished bulk import a test fills with what it created."""

    def __init__(self, sessions, user_id, *, status="completed", **options):
        self.sessions = sessions
        self.user_id = user_id
        with sessions() as db:
            self.id = stage_job(
                db, user_id, kind=ingestion_constants.IngestionJobKind.BULK_IMPORT, status=status, **options
            ).id
            db.commit()

    def record(self, activity_id, outcome=_CREATED):
        with self.sessions() as db:
            import_item_crud.record_activities(self.id, [activity_id], outcome, db)
            db.commit()

    def activity(self, **options) -> uuid.UUID:
        with self.sessions() as db:
            created = make_activity(db, self.user_id, source=_imported_source(), **options)
            db.commit()
        self.record(created.id)
        return created.id

    def gear(self, *, components: int = 0) -> tuple[uuid.UUID, list[uuid.UUID]]:
        with self.sessions() as db:
            gear = make_gear(db, self.user_id, nickname=f"Bike {uuid.uuid4().hex[:6]}")
            parts = [make_gear_component(db, self.user_id, gear.id).id for _ in range(components)]
            import_item_crud.record_gear(self.id, [gear.id], parts, db)
            db.commit()
        return gear.id, parts

    def component(self, gear_id) -> uuid.UUID:
        with self.sessions() as db:
            part = make_gear_component(db, self.user_id, gear_id)
            import_item_crud.record_gear(self.id, [], [part.id], db)
            db.commit()
        return part.id

    def health(self, kind=_Kind.STEPS, *, day=_DAY, outcome=_CREATED) -> uuid.UUID:
        """Store a Garmin Connect record of the day, unless the user has it, and record what the import did to it."""
        make, model = _HEALTH[kind]
        with self.sessions() as db:
            record_id = db.scalar(select(model.id).where(model.user_id == self.user_id, model.date == day))
            if record_id is None:
                record_id = make(db, self.user_id, date=day, source="garmin").id
            created, updated = ([record_id], []) if outcome is _CREATED else ([], [record_id])
            imported = ingestion_contracts.ImportedHealth(kind, created, updated, 0, 0, 0)
            import_item_crud.record_health(self.id, [imported], db)
            db.commit()
        return record_id


@pytest.fixture
def me(make_signed_in):
    return make_signed_in()


@pytest.fixture
def imported(committed_sessions, me) -> _Import:
    return _Import(committed_sessions, me.user.id)


@pytest.fixture
def states(platform):
    return undo_state_store.ImportUndoStateStore(platform.state)


def _ids(sessions, model) -> set[uuid.UUID]:
    with sessions() as db:
        return set(db.scalars(select(model.id)))


def _activities(sessions):
    return _ids(sessions, activity_models.Activity)


def _add(sessions, stage) -> uuid.UUID:
    """Commit what a function stages and return its id."""
    with sessions() as db:
        created = stage(db)
        db.commit()
    return created.id


def _read(me, import_id):
    response = me.client.get(f"{_BULK}/{import_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _reasons(me, import_id) -> dict[uuid.UUID, str | None]:
    response = me.client.get(f"{_BULK}/{import_id}/items")
    assert response.status_code == 200, response.text
    return {uuid.UUID(item["id"]): item["kept_reason"] for item in response.json()["items"]}


def _undo(me, import_id, pool) -> dict:
    """Undo an import on the in-process pool and return how the job ended."""
    response = me.client.post(f"{_BULK}/{import_id}/undo")
    assert response.status_code == 202, response.text
    pool.drain()
    return me.client.get(f"{_JOBS}/{response.json()['id']}").json()


class TestWhatAnUndoKeeps:
    """Each case is shown by the preview with its reason, and the job then does what the preview said."""

    def _assert_only_kept(self, me, imported, pool, sessions, activity_id, reason):
        assert _reasons(me, imported.id)[activity_id] == reason
        assert _read(me, imported.id)["undo_deletes"]["activities"] == 0

        assert _undo(me, imported.id, pool)["status"] == "succeeded"

        assert activity_id in _activities(sessions)

    @pytest.mark.parametrize("outcome", [o for o in ingestion_constants.ImportItemOutcome if o is not _CREATED])
    def test_an_activity_the_import_only_added_to(self, me, imported, pool, committed_sessions, outcome):
        stored = _add(committed_sessions, lambda db: make_activity(db, me.user.id, source=_imported_source()))
        imported.record(stored, outcome)

        self._assert_only_kept(me, imported, pool, committed_sessions, stored, "not_created")

    @pytest.mark.parametrize("channel", [activity_constants.SYNC_CHANNEL_BY_KIND["garmin"], None])
    def test_an_activity_that_also_came_from_elsewhere(self, me, imported, pool, committed_sessions, channel):
        activity_id = imported.activity()
        with committed_sessions() as db:
            activity = activity_crud.get_activity_by_id(activity_id, db)
            make_source(db, activity, kind="garmin", external_id="77", channel=channel)
            db.commit()

        self._assert_only_kept(me, imported, pool, committed_sessions, activity_id, "other_source")

    def test_a_multisport_activity_whose_leg_also_came_from_elsewhere(self, me, imported, pool, committed_sessions):
        with committed_sessions() as db:
            parent, legs = make_multisport(db, me.user.id, source=None)
            db.execute(
                activity_models.ActivitySource.__table__.update().values(
                    channel=activity_constants.SOURCE_CHANNEL_BULK_IMPORT
                )
            )
            make_source(db, legs[2], kind="strava", external_id="9", channel="strava_sync")
            db.commit()
        imported.record(parent.id)

        self._assert_only_kept(me, imported, pool, committed_sessions, parent.id, "other_source")

    def test_an_activity_a_later_import_added_to(self, me, imported, pool, committed_sessions):
        activity_id = imported.activity()
        _Import(committed_sessions, me.user.id).record(activity_id, ingestion_constants.ImportItemOutcome.ATTACHED)

        self._assert_only_kept(me, imported, pool, committed_sessions, activity_id, "later_import")

    def test_an_activity_that_became_a_leg(self, me, imported, pool, committed_sessions):
        activity_id = imported.activity()
        with committed_sessions() as db:
            parent = make_activity(
                db, me.user.id, activity_type=activity_constants.ActivityType.MULTISPORT.stored, distance=0
            )
            db.get(activity_models.Activity, activity_id).parent_activity_id = parent.id
            db.commit()

        self._assert_only_kept(me, imported, pool, committed_sessions, activity_id, "multisport_leg")

    def test_gear_an_activity_that_stays_carries_and_its_components(self, me, imported, pool, committed_sessions):
        gear_id, [part] = imported.gear(components=1)
        _add(committed_sessions, lambda db: make_activity(db, me.user.id, gear_ids=[gear_id]))

        assert _reasons(me, imported.id) == {gear_id: "gear_in_use", part: "gear_kept"}
        assert _undo(me, imported.id, pool)["deleted"] == _NOTHING

        assert _ids(committed_sessions, gears_models.Gear) == {gear_id}
        assert _ids(committed_sessions, components_models.GearComponents) == {part}

    def test_gear_the_user_added_a_component_to(self, me, imported, pool, committed_sessions):
        gear_id, [part] = imported.gear(components=1)
        added = _add(committed_sessions, lambda db: make_gear_component(db, me.user.id, gear_id))

        assert _reasons(me, imported.id) == {gear_id: "gear_has_other_components", part: "gear_kept"}
        _undo(me, imported.id, pool)

        assert _ids(committed_sessions, components_models.GearComponents) == {part, added}

    def _assert_record_kept(self, me, imported, pool, sessions, record_id, reason):
        assert _reasons(me, imported.id) == {record_id: reason}
        assert _read(me, imported.id)["undo_keeps"]["health_records"] == 1

        assert _undo(me, imported.id, pool)["deleted"] == _NOTHING

        assert _ids(sessions, steps_models.HealthSteps) == {record_id}

    def test_a_health_record_the_import_only_added_to(self, me, imported, pool, committed_sessions):
        record_id = imported.health(outcome=ingestion_constants.ImportItemOutcome.ATTACHED)

        self._assert_record_kept(me, imported, pool, committed_sessions, record_id, "not_created")

    def test_a_health_record_a_later_import_added_to(self, me, imported, pool, committed_sessions):
        record_id = imported.health()
        later = _Import(committed_sessions, me.user.id)
        assert later.health(outcome=ingestion_constants.ImportItemOutcome.ATTACHED) == record_id

        self._assert_record_kept(me, imported, pool, committed_sessions, record_id, "later_import")

    def test_a_health_record_a_sync_changed_since(self, me, imported, pool, committed_sessions):
        record_id = imported.health()
        with committed_sessions() as db:
            db.get(steps_models.HealthSteps, record_id).steps = 12345
            db.commit()

        self._assert_record_kept(me, imported, pool, committed_sessions, record_id, "other_source")


class TestWhatAnUndoDeletes:
    def test_the_health_records_go_and_the_users_own_stay(self, me, imported, pool, committed_sessions):
        created = {kind: imported.health(kind) for kind in _HEALTH}
        own = _add(committed_sessions, lambda db: make_health_steps(db, me.user.id, date=_DAY))

        listed = me.client.get(f"{_BULK}/{imported.id}/items").json()["items"]
        ended = _undo(me, imported.id, pool)

        assert [(item["kind"], item["id"], item["date"], item["name"]) for item in listed] == [
            (kind.value, str(record_id), _DAY.isoformat(), None) for kind, record_id in created.items()
        ]
        assert ended["deleted"] == {**_NOTHING, "health_records": 3}
        assert _ids(committed_sessions, steps_models.HealthSteps) == {own}
        assert _ids(committed_sessions, weight_models.HealthWeight) == set()
        assert _ids(committed_sessions, sleep_models.HealthSleep) == set()
        with committed_sessions() as db:
            assert set(db.scalars(select(health_models.HealthRecordDeletion.record_id))) == set(created.values())

    def test_activities_gear_and_components_go_and_the_rest_stays(self, me, imported, pool, committed_sessions):
        gear_id, _ = imported.gear(components=2)
        imported.activity(gear_ids=[gear_id])
        imported.activity(start_time=_START)
        own_gear = _add(committed_sessions, lambda db: make_gear(db, me.user.id, nickname="Mine"))
        imported.component(own_gear)
        own = _add(committed_sessions, lambda db: make_activity(db, me.user.id, gear_ids=[own_gear]))
        everything = {"activities": 2, "gear": 1, "components": 3, "health_records": 0}

        summary = _read(me, imported.id)
        ended = _undo(me, imported.id, pool)

        assert (summary["total"], summary["undo_deletes"], summary["undo_keeps"]) == (everything, everything, _NOTHING)
        assert (ended["status"], ended["bulk_import_id"], ended["deleted"]) == (
            "succeeded",
            str(imported.id),
            everything,
        )
        assert _activities(committed_sessions) == {own}
        assert _ids(committed_sessions, gears_models.Gear) == {own_gear}
        assert _ids(committed_sessions, components_models.GearComponents) == set()
        assert _read(me, imported.id)["total"] == _NOTHING

    def test_a_multisport_activity_goes_with_its_legs(self, me, imported, pool, committed_sessions):
        gear_id, _ = imported.gear()
        with committed_sessions() as db:
            parent, _legs = make_multisport(db, me.user.id, gear_ids=[gear_id])
            db.execute(
                activity_models.ActivitySource.__table__.update().values(
                    channel=activity_constants.SOURCE_CHANNEL_BULK_IMPORT
                )
            )
            db.commit()
        imported.record(parent.id)

        assert _read(me, imported.id)["undo_deletes"] == {**_NOTHING, "activities": 1, "gear": 1}
        _undo(me, imported.id, pool)

        assert _activities(committed_sessions) == set()
        assert _ids(committed_sessions, gears_models.Gear) == set()

    def test_a_changed_activity_is_counted_and_deleted(self, me, imported, pool, committed_sessions):
        activity_id = imported.activity()
        imported.activity(start_time=_START)
        etag = me.client.get(f"{core_config.ROOT_PATH}/activities/{activity_id}").headers["ETag"]
        edited = me.client.patch(
            f"{core_config.ROOT_PATH}/activities/{activity_id}", json={"name": "Renamed"}, headers={"If-Match": etag}
        )
        assert edited.status_code == 200, edited.text

        assert _read(me, imported.id)["undo_deletes_changed"] == 1
        _undo(me, imported.id, pool)

        assert _activities(committed_sessions) == set()

    def test_it_works_in_batches_and_tells_sync_clients_and_subscribers(
        self, me, imported, pool, committed_sessions, monkeypatch, platform
    ):
        monkeypatch.setattr(ingestion_constants, "IMPORT_UNDO_BATCH_SIZE", 2)
        deleted_events: list = []
        platform.events.subscribe("activity.deleted", deleted_events.append)
        ids = {imported.activity(start_time=_START + timedelta(days=day)) for day in range(5)}
        gear_id, [part] = imported.gear(components=1)

        _undo(me, imported.id, pool)

        assert {uuid.UUID(event.payload["activity_id"]) for event in deleted_events} == ids
        with committed_sessions() as db:
            assert set(db.scalars(select(activity_models.ActivityDeletion.record_id))) == ids
            assert list(db.scalars(select(gears_models.GearDeletion.record_id))) == [gear_id]
            assert list(db.scalars(select(components_models.GearComponentDeletion.record_id))) == [part]

    def test_a_failed_import_is_undone_too(self, me, pool, committed_sessions):
        failed = _Import(committed_sessions, me.user.id, status="failed")
        failed.activity()

        assert _undo(me, failed.id, pool)["deleted"]["activities"] == 1

    def test_an_import_with_nothing_left_ends_as_succeeded(self, me, imported, pool):
        ended = _undo(me, imported.id, pool)

        assert (ended["status"], ended["deleted"]) == ("succeeded", _NOTHING)

    def test_a_source_that_arrives_after_the_request_keeps_the_activity(
        self, me, imported, pool, committed_sessions, monkeypatch
    ):
        activity_id = imported.activity()
        lock = activity_integration.lock_user_matching

        def sync_first(user_id, db):
            with committed_sessions() as other:
                activity = activity_crud.get_activity_by_id(activity_id, other)
                make_source(other, activity, kind="garmin", external_id="5", channel="garmin_sync")
                other.commit()
            lock(user_id, db)

        monkeypatch.setattr(activity_integration, "lock_user_matching", sync_first)

        ended = _undo(me, imported.id, pool)

        assert (ended["status"], ended["deleted"]) == ("succeeded", _NOTHING)
        assert _activities(committed_sessions) == {activity_id}


class TestImportingAgain:
    def test_the_same_archive_and_key_import_everything_again(self, me, pool, committed_sessions):
        archive = archive_of({"a.gpx": activity_gpx(start=_START, name="A")})
        key = f'"{uuid.uuid4()}"'

        def run():
            response = me.client.post(_BULK, files={"file": ("export.zip", archive)}, headers={"Idempotency-Key": key})
            pool.drain()
            return response.json()["id"]

        first = run()
        assert _read(me, first)["undo_deletes_changed"] == 0
        _undo(me, first, pool)
        assert activities_of(committed_sessions, me.user.id) == []

        second = run()

        assert second != first
        assert len(activities_of(committed_sessions, me.user.id)) == 1


class TestTheRoutes:
    @pytest.mark.parametrize(("method", "path"), [("GET", ""), ("GET", "/items"), ("POST", "/undo")])
    def test_another_users_import_or_another_kind_of_job_is_not_found(
        self, me, committed_sessions, method, path, platform
    ):
        with committed_sessions() as db:
            stranger = make_user(db)
            upload = stage_job(db, me.user.id, status="completed").id
            db.commit()
        foreign = _Import(committed_sessions, stranger.id)

        for job_id in (foreign.id, upload, uuid.uuid4()):
            assert me.client.request(method, f"{_BULK}/{job_id}{path}").status_code == 404

    def test_a_running_import_cannot_be_undone(self, me, committed_sessions):
        running = _Import(committed_sessions, me.user.id, status="processing")

        response = me.client.post(f"{_BULK}/{running.id}/undo")

        assert (response.status_code, response.json()["job_id"]) == (409, str(running.id))

    def test_an_import_being_undone_names_the_undo(self, me, imported, states):
        undo = states.begin(imported.id, me.user.id, ingestion_contracts.ImportItemCounts())

        response = me.client.post(f"{_BULK}/{imported.id}/undo")

        assert (response.status_code, response.json()["job_id"]) == (409, str(undo.id))

    def test_the_items_are_paged_activities_first(self, me, imported):
        gear_id, _ = imported.gear()
        activity_id = imported.activity()

        pages = [
            me.client.get(f"{_BULK}/{imported.id}/items", params={"page_number": n, "num_records": 1}).json()
            for n in (1, 2)
        ]

        assert [[item["id"] for item in page["items"]] for page in pages] == [[str(activity_id)], [str(gear_id)]]
        assert [(page["total"], page["next"]) for page in pages] == [(2, 2), (2, None)]
        [activity], [gear] = (page["items"] for page in pages)
        assert (activity["kind"], activity["name"], activity["activity_type"]) == ("activity", "Morning run", "run")
        assert (gear["kind"], gear["outcome"], gear["start_time"]) == ("gear", "created", None)

    def test_the_deadline_follows_the_job_retention(self, me, committed_sessions):
        ended = datetime(2026, 3, 1, tzinfo=UTC)
        finished = _Import(committed_sessions, me.user.id, completed_at=ended)

        def keep(days):
            with committed_sessions() as db:
                db.scalars(select(server_settings_models.ServerSettings)).one().jobs_retention_days = days
                db.commit()
            return _read(me, finished.id)["undo_until"]

        assert datetime.fromisoformat(keep(30)) == ended + timedelta(days=30)
        assert keep(0) is None


def _audit(sessions, action):
    with sessions() as db:
        return [
            (row.outcome, {key: row.details[key] for key in _NOTHING}, row.target_id)
            for row in db.scalars(select(AuditLog).where(AuditLog.action_id == action))
        ]


class TestTheJob:
    def _handler(self):
        return jobs_registry.registry.get(ingestion_subscribers.BULK_IMPORT_UNDO_SUBSCRIBER_ID)

    def _payload(self, imported, states, created=(1, 0, 0)):
        counts = ingestion_contracts.ImportItemCounts(*created)
        undo = states.begin(imported.id, imported.user_id, counts)
        return ingestion_events.BulkImportUndoRequestedPayload(
            user_id=imported.user_id, import_id=imported.id, job_id=undo.id
        )

    def test_the_request_and_its_end_are_audited_with_counts_alone(self, me, imported, pool, committed_sessions):
        imported.activity()

        _undo(me, imported.id, pool)

        counts = {**_NOTHING, "activities": 1}
        assert _audit(committed_sessions, "activities.import.undo") == [("success", counts, str(imported.id))]
        assert _audit(committed_sessions, "activities.import.undo_complete") == [("success", counts, str(imported.id))]

    def test_a_worker_that_died_midway_finishes_and_counts_everything(
        self, me, imported, durable_jobs, committed_sessions, monkeypatch, states
    ):
        monkeypatch.setattr(ingestion_constants, "IMPORT_UNDO_BATCH_SIZE", 1)
        for day in range(3):
            imported.activity(start_time=_START + timedelta(days=day))
        job_id = me.client.post(f"{_BULK}/{imported.id}/undo").json()["id"]
        [event] = queued_events(committed_sessions)
        with monkeypatch.context() as crash:
            crash.setattr(undo_service, "_finish", _die)
            with pytest.raises(RuntimeError):
                self._handler()(event)
        assert me.client.get(f"{_JOBS}/{job_id}").json()["status"] == "queued"

        self._handler()(event)

        ended = me.client.get(f"{_JOBS}/{job_id}").json()
        assert (ended["status"], ended["deleted"]["activities"]) == ("succeeded", 3)

    def test_a_failure_nothing_retries_is_recorded_and_can_be_asked_for_again(
        self, me, imported, committed_sessions, monkeypatch, states
    ):
        imported.activity()
        payload = self._payload(imported, states)
        with monkeypatch.context() as broken:
            broken.setattr(undo_service, "_delete_activities", _die)
            undo_service.run_undo(payload, states)

        assert states.get(imported.id, payload.job_id).status == _Status.FAILED
        [(outcome, details, _)] = _audit(committed_sessions, "activities.import.undo_complete")
        assert (outcome, details["activities"]) == ("failure", 0)
        self._payload(imported, states)

    def test_a_dead_lettered_undo_is_closed_once(self, imported, committed_sessions, states):
        payload = self._payload(imported, states, created=(0, 0, 0))

        undo_service.close_undo(payload, states)
        undo_service.close_undo(payload, states)

        assert states.get(imported.id, payload.job_id).status == _Status.FAILED
        assert len(_audit(committed_sessions, "activities.import.undo_complete")) == 1

    def test_a_finished_undo_does_not_run_again(self, imported, committed_sessions, states):
        activity_id = imported.activity()
        payload = self._payload(imported, states)
        states.record(imported.id, payload.job_id, _Status.SUCCEEDED)

        undo_service.run_undo(payload, states)

        assert _activities(committed_sessions) == {activity_id}


def _die(*_args, **_kwargs):
    raise RuntimeError("the worker died")
