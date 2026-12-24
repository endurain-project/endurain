"""Tests for core.attempt_state (provider-backed claim, polled state and the job index)."""

import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from unittest.mock import patch

import pytest
from jasil.backends.state_memory import MemoryState
from jasil.providers import ClockProvider, StateBackendUnavailableError
from pydantic import BaseModel, ValidationError

import core.attempt_state as core_attempt_state
import core.exceptions as core_exceptions
import core.job_status as core_job_status
from tests._helpers.auth import MOCK_USER_ID, OTHER_USER_ID
from tests._helpers.clock import memory_state, platform_clock


class _State(BaseModel):
    step: str


class Announcements:
    """A callback that records what it is told."""

    def __init__(self) -> None:
        self.told: list[object] = []

    def __call__(self, job) -> None:
        self.told.append(job)


@pytest.fixture
def advance():
    """Return a function that moves the platform clock the in-process state expires keys by, so a TTL passes unslept."""
    return platform_clock().advance


def _store(state=None, ttl=60, announce=None) -> core_attempt_state.AttemptStateStore:
    return core_attempt_state.AttemptStateStore(state or memory_state(), "feature", "job", ttl, announce=announce)


def _begin(store, subject="1", owner_id=MOCK_USER_ID):
    return store.begin(subject, _State(step="queued"), kind="feature_job", owner_id=owner_id, conflict="Busy")


def test_keys_are_namespaced_by_feature_and_kind():
    state = memory_state()
    store = _store(state)
    _begin(store)

    assert state.get(core_attempt_state.key("feature", "job:state", "1")) is not None
    assert state.get(core_attempt_state.key("feature", "job:claim", "1")) is not None
    assert core_attempt_state.key("garmin", "link:state", "1") == "endurain:garmin:link:state:1"


def test_begin_starts_a_job_with_its_own_id_and_indexes_it():
    state = memory_state()
    store = _store(state)

    job = _begin(store, owner_id=OTHER_USER_ID)

    assert job.kind == "feature_job"
    assert job.owner_id == OTHER_USER_ID
    assert job.subject == "1"
    assert job.finished_at is None
    assert core_attempt_state.JobIndex(state).get(job.id) == job
    assert list(core_attempt_state.JobIndex(state).iter_owned(OTHER_USER_ID)) == [job]
    assert list(core_attempt_state.JobIndex(state).iter_owned(uuid.uuid4())) == []


def test_a_second_begin_is_refused_with_the_running_job_until_the_attempt_finishes():
    store = _store()
    first = _begin(store)

    with pytest.raises(core_exceptions.JobAlreadyRunningError) as refused:
        _begin(store)

    assert refused.value.detail == "Busy"
    assert refused.value.job_id == first.id
    store.record("1", first.id, _State(step="done"), finished=True)
    assert _begin(store).id != first.id


def test_a_claim_whose_job_expired_is_refused_without_naming_a_job():
    state = memory_state()
    store = _store(state)
    state.set(core_attempt_state.key("feature", "job:claim", "1"), str(uuid.uuid4()).encode(), ttl_seconds=60)

    with pytest.raises(core_exceptions.JobAlreadyRunningError) as refused:
        _begin(store)

    assert refused.value.job_id is None


def test_job_ids_are_uuids():
    job = _begin(_store())

    assert isinstance(job.id, uuid.UUID)


def test_subjects_and_features_do_not_block_each_other():
    state = memory_state()
    store = _store(state)
    other_feature = core_attempt_state.AttemptStateStore(state, "other", "job", 60)
    _begin(store)

    _begin(store, subject="2")
    _begin(other_feature)


def test_a_malformed_stored_state_raises_instead_of_reading_as_none():
    state = memory_state()
    store = _store(state)
    state.set(core_attempt_state.key("feature", "job:state", "1"), b'{"status":"running"}', ttl_seconds=60)

    with pytest.raises(ValidationError):
        store.read_stored("1")


def test_read_returns_the_recorded_state_or_none():
    store = _store()
    assert store.read("1") is None

    job = _begin(store)
    store.record("1", job.id, _State(step="running"), finished=False)

    assert _State.model_validate_json(store.read("1")) == _State(step="running")


def test_a_finished_record_stamps_the_job_and_announces_it():
    state = memory_state()
    announce = Announcements()
    store = _store(state, announce=announce)
    job = _begin(store)

    store.record("1", job.id, _State(step="running"), finished=False)
    assert announce.told == []
    store.record("1", job.id, _State(step="done"), finished=True)

    finished = core_attempt_state.JobIndex(state).get(job.id)
    assert finished is not None
    assert finished.finished_at is not None
    assert announce.told == [finished]


def test_read_job_returns_the_job_only_while_its_subject_still_holds_it():
    store = _store()
    first = _begin(store)
    store.record("1", first.id, _State(step="done"), finished=True)

    stored = store.read_job(first)
    assert stored is not None
    assert stored.job.id == first.id
    assert _State.model_validate_json(stored.state_json()) == _State(step="done")

    second = _begin(store)

    assert store.read_job(first) is None
    assert store.read_job(second).job.id == second.id


def test_a_record_without_a_job_keeps_no_state_but_still_frees_the_claim():
    state = memory_state()
    store = _store(state)
    job_id = uuid.uuid4()
    state.set(core_attempt_state.key("feature", "job:claim", "1"), str(job_id).encode(), ttl_seconds=60)

    assert store.read("1") is None
    store.record("1", job_id, _State(step="done"), finished=True)

    assert store.read("1") is None
    _begin(store)


def _supersede(state, store):
    """Return a first job whose claim expired, and a second job that began after it."""
    first = _begin(store)
    state.delete(core_attempt_state.key("feature", "job:claim", "1"))
    second = _begin(store)
    return first, second


def test_a_superseded_attempt_neither_overwrites_the_newer_state_nor_frees_its_claim():
    state = memory_state()
    announce = Announcements()
    store = _store(state, announce=announce)
    first, second = _supersede(state, store)

    store.record("1", first.id, _State(step="first-done"), finished=True)

    stored = store.read_stored("1")
    assert stored is not None
    assert stored.job == second
    assert _State.model_validate_json(stored.state_json()) == _State(step="queued")
    assert announce.told == []
    with pytest.raises(core_exceptions.JobAlreadyRunningError) as refused:
        _begin(store)
    assert refused.value.job_id == second.id


def test_a_superseded_attempt_does_not_renew_the_newer_claim_with_its_own():
    state = memory_state()
    store = _store(state)
    first, second = _supersede(state, store)

    store.record("1", first.id, _State(step="running"), finished=False)

    assert state.get(core_attempt_state.key("feature", "job:claim", "1")) == str(second.id).encode()


def test_the_owner_still_records_and_frees_its_claim_after_a_superseded_attempt_tried():
    state = memory_state()
    store = _store(state)
    first, second = _supersede(state, store)
    store.record("1", first.id, _State(step="first-done"), finished=True)

    store.record("1", second.id, _State(step="second-done"), finished=True)

    assert _State.model_validate_json(store.read("1")) == _State(step="second-done")
    assert _begin(store).id not in (first.id, second.id)


def test_read_by_job_id_returns_the_state_only_for_the_job_that_holds_it():
    store = _store()
    first = _begin(store)

    assert store.read("1", job_id=first.id) is not None
    assert store.read("1", job_id=uuid.uuid4()) is None


def test_progress_renews_the_claim(advance):
    store = _store(ttl=60)
    job = _begin(store)

    advance(40)
    store.record("1", job.id, _State(step="running"), finished=False)
    advance(40)

    with pytest.raises(core_exceptions.JobAlreadyRunningError):
        _begin(store)


def test_a_record_with_its_own_lifetime_keeps_the_state_and_renews_the_claim_for_it(advance):
    state = memory_state()
    store = _store(state, ttl=60)
    job = _begin(store)

    store.record("1", job.id, _State(step="waiting"), finished=False, ttl_seconds=600)
    advance(500)

    assert store.read("1") is not None
    assert state.get(core_attempt_state.key("feature", "job:claim", "1")) == str(job.id).encode()


def test_a_claim_nobody_renews_expires(advance):
    store = _store(ttl=60)
    _begin(store)

    advance(61)

    assert _begin(store) is not None


def test_release_frees_the_claim_without_touching_the_state():
    store = _store()
    _begin(store)

    store.release("1")

    assert store.read("1") is not None
    _begin(store)


def test_discard_removes_the_claim_the_state_and_the_job():
    state = memory_state()
    store = _store(state)
    job = _begin(store)

    store.discard("1")

    assert store.read("1") is None
    assert core_attempt_state.JobIndex(state).get(job.id) is None
    assert list(core_attempt_state.JobIndex(state).iter_owned(MOCK_USER_ID)) == []
    _begin(store)


def test_an_outage_while_discarding_is_swallowed():
    state = memory_state()
    store = _store(state)
    _begin(store)
    with patch.object(state, "delete", side_effect=StateBackendUnavailableError("down")):
        store.discard("1")


def test_a_claim_is_not_left_behind_when_the_first_state_cannot_be_written():
    state = memory_state()
    store = _store(state)
    with (
        patch.object(state, "set", side_effect=StateBackendUnavailableError("down")),
        pytest.raises(core_attempt_state.StateUnavailableError),
    ):
        _begin(store)

    _begin(store)


def test_an_outage_on_read_is_a_service_unavailable_error():
    state = memory_state()
    store = _store(state)
    with (
        patch.object(state, "get", side_effect=StateBackendUnavailableError("down")),
        pytest.raises(core_attempt_state.StateUnavailableError),
    ):
        store.read("1")


def test_an_outage_while_recording_or_releasing_is_swallowed():
    state = memory_state()
    store = _store(state)
    job = _begin(store)
    with patch.object(state, "set", side_effect=StateBackendUnavailableError("down")):
        store.record("1", job.id, _State(step="running"), finished=False)
    with patch.object(state, "delete", side_effect=StateBackendUnavailableError("down")):
        store.release("1")


def test_an_outage_while_recording_strictly_raises():
    state = memory_state()
    store = _store(state)
    job = _begin(store)
    with (
        patch.object(state, "set", side_effect=StateBackendUnavailableError("down")),
        pytest.raises(core_attempt_state.StateUnavailableError),
    ):
        store.record("1", job.id, _State(step="running"), finished=False, strict=True)


def test_an_outage_reading_the_index_is_a_service_unavailable_error():
    state = memory_state()
    index = core_attempt_state.JobIndex(state)

    def down(*args, **kwargs):
        raise StateBackendUnavailableError("down")

    with patch.object(state, "get", down), patch.object(state, "index_range", down):
        with pytest.raises(core_attempt_state.StateUnavailableError):
            index.get(uuid.uuid4())
        with pytest.raises(core_attempt_state.StateUnavailableError):
            list(index.iter_owned(MOCK_USER_ID))


def _ref(created_at, job_id=None, owner_id=MOCK_USER_ID):
    return core_job_status.JobRef(
        id=job_id or uuid.uuid4(), kind="feature_job", owner_id=owner_id, subject="s", created_at=created_at
    )


def _no_scan(state):
    return patch.object(state, "iter_keys", side_effect=AssertionError("the keyspace was scanned"))


def test_listing_owned_jobs_reads_the_owner_index_newest_first_without_scanning_the_keyspace():
    state = memory_state()
    index = core_attempt_state.JobIndex(state)
    start = datetime(2026, 1, 1, tzinfo=UTC)
    refs = [_ref(start + timedelta(minutes=minute)) for minute in (2, 0, 1)]
    for ref in refs:
        index.put(ref, 60)

    with _no_scan(state):
        listed = list(index.iter_owned(MOCK_USER_ID, batch_size=2))

    assert listed == [refs[0], refs[2], refs[1]]


def test_listing_resumes_after_a_position_across_jobs_created_at_the_same_instant():
    state = memory_state()
    index = core_attempt_state.JobIndex(state)
    at = datetime(2026, 1, 1, tzinfo=UTC)
    refs = sorted((_ref(at) for _ in range(5)), key=lambda ref: ref.id, reverse=True)
    for ref in refs:
        index.put(ref, 60)

    assert list(index.iter_owned(MOCK_USER_ID, batch_size=2)) == refs
    assert list(index.iter_owned(MOCK_USER_ID, before=(at, refs[1].id), batch_size=1)) == refs[2:]


def test_a_reference_that_expired_after_the_range_is_skipped():
    state = memory_state()
    index = core_attempt_state.JobIndex(state)
    start = datetime(2026, 1, 1, tzinfo=UTC)
    refs = [_ref(start + timedelta(minutes=minute)) for minute in (2, 1, 0)]
    for ref in refs:
        index.put(ref, 60)
    state.delete(core_attempt_state.key("jobs", "ref", str(refs[1].id)))

    assert list(index.iter_owned(MOCK_USER_ID, batch_size=1)) == [refs[0], refs[2]]


def test_a_removed_job_is_no_longer_listed():
    state = memory_state()
    index = core_attempt_state.JobIndex(state)
    kept = _ref(datetime(2026, 1, 1, tzinfo=UTC))
    gone = _ref(datetime(2026, 1, 2, tzinfo=UTC))
    index.put(kept, 60)
    index.put(gone, 60)

    index.remove(gone)

    assert list(index.iter_owned(MOCK_USER_ID)) == [kept]
    assert index.get(gone.id) is None


class _ClaimTakenOver(MemoryState):
    """A state whose claim is taken by a newer attempt just before the first attempt frees or renews it."""

    def __init__(self, clock: ClockProvider, claim_key_part: str, taker: bytes) -> None:
        super().__init__(clock)
        self._part = claim_key_part
        self._taker = taker
        self.armed = False

    def get(self, key):
        value = super().get(key)
        if self.armed and self._part in key:
            self.armed = False
            self.set(key, self._taker, ttl_seconds=60)
        return value


@pytest.mark.parametrize("finished", [True, False])
def test_a_superseded_attempt_neither_frees_nor_renews_the_new_owners_claim(finished):
    newer = uuid.uuid4()
    state = _ClaimTakenOver(platform_clock(), ":claim:", str(newer).encode())
    store = _store(state)
    job = _begin(store)
    state.armed = True

    store.record("1", job.id, _State(step="done"), finished=finished)

    assert state.get(core_attempt_state.key("feature", "job:claim", "1")) == str(newer).encode()


def test_the_owning_attempt_frees_its_claim_when_finished_and_renews_it_otherwise(advance):
    state = memory_state()
    store = _store(state, ttl=60)
    job = _begin(store)
    claim = core_attempt_state.key("feature", "job:claim", "1")

    advance(40)
    store.record("1", job.id, _State(step="running"), finished=False)
    advance(40)
    assert state.get(claim) == str(job.id).encode()

    store.record("1", job.id, _State(step="done"), finished=True)
    assert state.get(claim) is None


class _Kind(StrEnum):
    GEAR = "gear"
    HEALTH = "health"


Status = core_job_status.JobState


def _syncs(state=None, announce=None) -> core_attempt_state.SyncStateStore:
    return core_attempt_state.SyncStateStore(
        state or memory_state(), "feature", 60, job_kind=lambda kind: f"feature_{kind.value}", announce=announce
    )


def _queue(syncs, user_id, kind, owner_id=None):
    return syncs.begin(user_id, kind, conflict="Busy", owner_id=owner_id)


class TestSyncStateStore:
    def test_a_first_sync_is_queued_as_a_job_of_its_kind_and_blocks_another(self):
        syncs = _syncs()

        job = _queue(syncs, MOCK_USER_ID, _Kind.GEAR)

        assert job.kind == "feature_gear"
        assert job.owner_id == MOCK_USER_ID
        assert syncs.get(MOCK_USER_ID, _Kind.GEAR) == core_attempt_state.SyncState(status=Status.QUEUED)
        with pytest.raises(core_exceptions.JobAlreadyRunningError) as refused:
            _queue(syncs, MOCK_USER_ID, _Kind.GEAR)
        assert refused.value.job_id == job.id

    def test_the_pending_job_is_named_while_queued_or_running_and_none_once_it_ends(self):
        syncs = _syncs()
        assert syncs.pending_job_id(MOCK_USER_ID, _Kind.GEAR) is None

        job = _queue(syncs, MOCK_USER_ID, _Kind.GEAR)
        assert syncs.pending_job_id(MOCK_USER_ID, _Kind.GEAR) == job.id

        syncs.set_status(MOCK_USER_ID, _Kind.GEAR, Status.RUNNING, job_id=job.id)
        assert syncs.pending_job_id(MOCK_USER_ID, _Kind.GEAR) == job.id

        syncs.set_status(MOCK_USER_ID, _Kind.GEAR, Status.SUCCEEDED, job_id=job.id)
        assert syncs.pending_job_id(MOCK_USER_ID, _Kind.GEAR) is None

    def test_a_sync_waiting_for_a_rate_limit_is_pending(self):
        syncs = _syncs()
        job = _queue(syncs, MOCK_USER_ID, _Kind.GEAR)
        now = platform_clock().now()

        syncs.defer(MOCK_USER_ID, _Kind.GEAR, job_id=job.id, retry_at=now + timedelta(hours=1), now=now)

        assert syncs.pending_job_id(MOCK_USER_ID, _Kind.GEAR) == job.id

    def test_the_pending_job_of_another_kind_or_user_is_not_named(self):
        syncs = _syncs()
        _queue(syncs, MOCK_USER_ID, _Kind.GEAR)

        assert syncs.pending_job_id(MOCK_USER_ID, _Kind.HEALTH) is None
        assert syncs.pending_job_id(OTHER_USER_ID, _Kind.GEAR) is None

    def test_another_user_can_own_the_sync(self):
        assert _queue(_syncs(), OTHER_USER_ID, _Kind.GEAR, owner_id=MOCK_USER_ID).owner_id == MOCK_USER_ID

    def test_progress_keeps_blocking_until_the_sync_finishes(self):
        announce = Announcements()
        syncs = _syncs(announce=announce)
        job = _queue(syncs, MOCK_USER_ID, _Kind.HEALTH)
        syncs.set_status(MOCK_USER_ID, _Kind.HEALTH, Status.RUNNING, job_id=job.id)
        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            _queue(syncs, MOCK_USER_ID, _Kind.HEALTH)

        syncs.set_status(MOCK_USER_ID, _Kind.HEALTH, Status.SUCCEEDED, job_id=job.id)

        assert syncs.get(MOCK_USER_ID, _Kind.HEALTH).status == Status.SUCCEEDED
        assert [told.id for told in announce.told][-1] == job.id
        _queue(syncs, MOCK_USER_ID, _Kind.HEALTH)

    def test_a_failed_sync_can_be_retried(self):
        syncs = _syncs()
        job = _queue(syncs, MOCK_USER_ID, _Kind.GEAR)
        syncs.set_status(MOCK_USER_ID, _Kind.GEAR, Status.FAILED, job_id=job.id)

        _queue(syncs, MOCK_USER_ID, _Kind.GEAR)

    def test_read_job_returns_the_sync_while_it_is_the_latest_of_its_kind(self):
        syncs = _syncs()
        first = _queue(syncs, MOCK_USER_ID, _Kind.GEAR)
        syncs.set_status(MOCK_USER_ID, _Kind.GEAR, Status.SUCCEEDED, job_id=first.id)

        job, state = syncs.read_job(first)
        assert job.id == first.id
        assert job.finished_at is not None
        assert state.status == Status.SUCCEEDED

        _queue(syncs, MOCK_USER_ID, _Kind.GEAR)
        assert syncs.read_job(first) is None

    def test_a_discarded_sync_leaves_no_state_and_frees_the_claim(self):
        syncs = _syncs()
        _queue(syncs, MOCK_USER_ID, _Kind.GEAR)

        syncs.discard(MOCK_USER_ID, _Kind.GEAR)

        assert syncs.get(MOCK_USER_ID, _Kind.GEAR) is None
        _queue(syncs, MOCK_USER_ID, _Kind.GEAR)

    def test_kinds_users_and_features_do_not_block_each_other(self):
        state = memory_state()
        syncs = _syncs(state)
        _queue(syncs, MOCK_USER_ID, _Kind.GEAR)

        _queue(syncs, MOCK_USER_ID, _Kind.HEALTH)
        _queue(syncs, OTHER_USER_ID, _Kind.GEAR)
        other = core_attempt_state.SyncStateStore(state, "other", 60, job_kind=lambda kind: kind.value)
        _queue(other, MOCK_USER_ID, _Kind.GEAR)

    def test_the_keys_are_the_ones_each_feature_always_used(self):
        state = memory_state()
        _queue(_syncs(state), MOCK_USER_ID, _Kind.GEAR)

        assert state.get(f"endurain:feature:sync:state:{MOCK_USER_ID}:gear") is not None
        assert state.get(f"endurain:feature:sync:claim:{MOCK_USER_ID}:gear") is not None

    def test_no_sync_reads_as_none(self):
        assert _syncs().get(uuid.uuid4(), _Kind.GEAR) is None

    @pytest.mark.parametrize("pending", [Status.QUEUED, Status.RUNNING])
    def test_a_pending_sync_is_closed_as_failed_and_frees_the_claim(self, pending):
        syncs = _syncs()
        job = _queue(syncs, MOCK_USER_ID, _Kind.GEAR)
        syncs.set_status(MOCK_USER_ID, _Kind.GEAR, pending, job_id=job.id)

        assert syncs.close_pending(MOCK_USER_ID, _Kind.GEAR, job_id=job.id) is True
        assert syncs.get(MOCK_USER_ID, _Kind.GEAR).status == Status.FAILED
        _queue(syncs, MOCK_USER_ID, _Kind.GEAR)

    @pytest.mark.parametrize("finished", [Status.SUCCEEDED, Status.FAILED])
    def test_a_finished_sync_is_left_as_it_is(self, finished):
        syncs = _syncs()
        job = _queue(syncs, MOCK_USER_ID, _Kind.GEAR)
        syncs.set_status(MOCK_USER_ID, _Kind.GEAR, finished, job_id=job.id)

        assert syncs.close_pending(MOCK_USER_ID, _Kind.GEAR, job_id=job.id) is False
        assert syncs.get(MOCK_USER_ID, _Kind.GEAR).status == finished

    def test_a_sync_a_newer_one_superseded_is_neither_recorded_nor_closed(self):
        state = memory_state()
        syncs = _syncs(state)
        first = _queue(syncs, MOCK_USER_ID, _Kind.GEAR)
        state.delete(f"endurain:feature:sync:claim:{MOCK_USER_ID}:gear")
        second = _queue(syncs, MOCK_USER_ID, _Kind.GEAR)

        syncs.set_status(MOCK_USER_ID, _Kind.GEAR, Status.SUCCEEDED, job_id=first.id)
        assert syncs.close_pending(MOCK_USER_ID, _Kind.GEAR, job_id=first.id) is False

        assert syncs.get(MOCK_USER_ID, _Kind.GEAR).status == Status.QUEUED
        assert syncs.read_job(second) is not None
        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            _queue(syncs, MOCK_USER_ID, _Kind.GEAR)

    def test_an_expired_sync_is_left_alone(self):
        assert _syncs().close_pending(MOCK_USER_ID, _Kind.GEAR, job_id=uuid.uuid4()) is False

    def test_an_unavailable_backend_fails_a_read_and_a_begin_but_not_a_recorded_outcome(self):
        state = memory_state()

        def down(*args, **kwargs):
            raise StateBackendUnavailableError("down")

        for method in ("set", "get", "delete", "set_if_absent"):
            setattr(state, method, down)
        syncs = _syncs(state)

        with pytest.raises(core_attempt_state.StateUnavailableError):
            _queue(syncs, MOCK_USER_ID, _Kind.GEAR)
        with pytest.raises(core_attempt_state.StateUnavailableError):
            syncs.get(MOCK_USER_ID, _Kind.GEAR)
        syncs.set_status(MOCK_USER_ID, _Kind.GEAR, Status.SUCCEEDED, job_id=uuid.uuid4())


_START = datetime(2026, 1, 1, tzinfo=UTC).date()
_END = datetime(2026, 3, 1, tzinfo=UTC).date()
_RETRY_AT = datetime(2026, 3, 2, 12, 0, tzinfo=UTC)


def _ranged(syncs):
    return syncs.begin(MOCK_USER_ID, _Kind.HEALTH, conflict="Busy", start_date=_START, end_date=_END)


class TestSyncStateProgress:
    """A ranged sync keeps its range, its cursor and its deferrals across every write of the same job."""

    def test_a_sync_begins_with_its_range_and_nothing_else(self):
        syncs = _syncs()

        _ranged(syncs)

        assert syncs.get(MOCK_USER_ID, _Kind.HEALTH) == core_attempt_state.SyncState(
            status=Status.QUEUED, start_date=_START, end_date=_END
        )

    def test_a_status_change_keeps_the_range_the_cursor_and_the_count_and_clears_the_wait(self):
        syncs = _syncs()
        job = _ranged(syncs)
        syncs.set_status(MOCK_USER_ID, _Kind.HEALTH, Status.RUNNING, job_id=job.id, cursor=_START + timedelta(days=28))
        syncs.defer(MOCK_USER_ID, _Kind.HEALTH, job_id=job.id, retry_at=_RETRY_AT, now=platform_clock().now())

        syncs.set_status(MOCK_USER_ID, _Kind.HEALTH, Status.RUNNING, job_id=job.id)

        state = syncs.get(MOCK_USER_ID, _Kind.HEALTH)
        assert (state.status, state.start_date, state.end_date, state.cursor) == (
            Status.RUNNING,
            _START,
            _END,
            _START + timedelta(days=28),
        )
        assert (state.retry_at, state.deferrals_without_progress, state.error_code) == (None, 1, None)

    def test_an_advanced_cursor_resets_the_count(self):
        syncs = _syncs()
        job = _ranged(syncs)
        syncs.defer(MOCK_USER_ID, _Kind.HEALTH, job_id=job.id, retry_at=_RETRY_AT, now=platform_clock().now())
        syncs.defer(MOCK_USER_ID, _Kind.HEALTH, job_id=job.id, retry_at=_RETRY_AT, now=platform_clock().now())

        syncs.set_status(MOCK_USER_ID, _Kind.HEALTH, Status.RUNNING, job_id=job.id, cursor=_START + timedelta(days=28))

        assert syncs.get(MOCK_USER_ID, _Kind.HEALTH).deferrals_without_progress == 0

    def test_a_failure_records_its_reason(self):
        syncs = _syncs()
        job = _ranged(syncs)

        syncs.set_status(MOCK_USER_ID, _Kind.HEALTH, Status.FAILED, job_id=job.id, error_code="too_many_requests")

        state = syncs.get(MOCK_USER_ID, _Kind.HEALTH)
        assert (state.status, state.error_code, state.start_date) == (Status.FAILED, "too_many_requests", _START)

    def test_a_closed_sync_keeps_its_range(self):
        syncs = _syncs()
        job = _ranged(syncs)

        syncs.close_pending(MOCK_USER_ID, _Kind.HEALTH, job_id=job.id)

        assert syncs.get(MOCK_USER_ID, _Kind.HEALTH).start_date == _START

    def test_a_deferral_waits_queued_counts_keeps_the_claim_and_is_indexed_until_its_time(self):
        state = memory_state()
        syncs = _syncs(state)
        job = _ranged(syncs)
        syncs.set_status(MOCK_USER_ID, _Kind.HEALTH, Status.RUNNING, job_id=job.id)

        syncs.defer(MOCK_USER_ID, _Kind.HEALTH, job_id=job.id, retry_at=_RETRY_AT, now=platform_clock().now())

        deferred = syncs.get(MOCK_USER_ID, _Kind.HEALTH)
        assert (deferred.status, deferred.retry_at, deferred.deferrals_without_progress) == (
            Status.QUEUED,
            _RETRY_AT,
            1,
        )
        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            _ranged(syncs)
        assert state.index_range("endurain:feature:sync_deferred:health", limit=10) == [
            (f"{MOCK_USER_ID}|{job.id}", _RETRY_AT.timestamp())
        ]
        assert syncs.list_deferred(_Kind.HEALTH) == [(MOCK_USER_ID, job.id, _RETRY_AT)]

    def test_a_deferral_lasts_until_its_retry_time_and_a_full_lifetime_after(self, advance):
        state = memory_state()
        syncs = _syncs(state)
        job = _ranged(syncs)
        now = platform_clock().now()

        syncs.defer(MOCK_USER_ID, _Kind.HEALTH, job_id=job.id, retry_at=now + timedelta(seconds=120), now=now)

        advance(150)
        assert core_attempt_state.JobIndex(state).get(job.id) is not None
        assert syncs.get(MOCK_USER_ID, _Kind.HEALTH, job_id=job.id) is not None
        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            _ranged(syncs)
        assert [deferred[1] for deferred in syncs.list_deferred(_Kind.HEALTH)] == [job.id]
        advance(40)
        assert syncs.get(MOCK_USER_ID, _Kind.HEALTH) is None
        assert syncs.list_deferred(_Kind.HEALTH) == []

    def test_a_deferral_already_due_lasts_the_stores_lifetime(self, advance):
        syncs = _syncs()
        job = _ranged(syncs)
        now = platform_clock().now()

        syncs.defer(MOCK_USER_ID, _Kind.HEALTH, job_id=job.id, retry_at=now - timedelta(seconds=10), now=now)

        advance(59)
        assert syncs.get(MOCK_USER_ID, _Kind.HEALTH) is not None
        advance(2)
        assert syncs.get(MOCK_USER_ID, _Kind.HEALTH) is None

    def test_a_status_change_after_a_deferral_gives_back_the_stores_lifetime(self, advance):
        syncs = _syncs()
        job = _ranged(syncs)
        now = platform_clock().now()
        syncs.defer(MOCK_USER_ID, _Kind.HEALTH, job_id=job.id, retry_at=now + timedelta(hours=10), now=now)

        syncs.set_status(MOCK_USER_ID, _Kind.HEALTH, Status.RUNNING, job_id=job.id)
        advance(61)

        assert syncs.get(MOCK_USER_ID, _Kind.HEALTH) is None

    def test_a_deferral_put_back_does_not_count(self):
        syncs = _syncs()
        job = _ranged(syncs)
        syncs.defer(MOCK_USER_ID, _Kind.HEALTH, job_id=job.id, retry_at=_RETRY_AT, now=platform_clock().now())
        syncs.set_status(MOCK_USER_ID, _Kind.HEALTH, Status.QUEUED, job_id=job.id)

        syncs.defer(
            MOCK_USER_ID, _Kind.HEALTH, job_id=job.id, retry_at=_RETRY_AT, now=platform_clock().now(), counted=False
        )

        state = syncs.get(MOCK_USER_ID, _Kind.HEALTH)
        assert (state.retry_at, state.deferrals_without_progress) == (_RETRY_AT, 1)

    def test_a_deferral_without_a_rate_limit_is_listed_due_now_and_shows_no_wait(self, advance):
        syncs = _syncs()
        job = _ranged(syncs)
        syncs.set_status(MOCK_USER_ID, _Kind.HEALTH, Status.RUNNING, job_id=job.id, cursor=_START + timedelta(days=28))
        now = platform_clock().now()

        syncs.defer(MOCK_USER_ID, _Kind.HEALTH, job_id=job.id, retry_at=None, now=now, counted=False)

        state = syncs.get(MOCK_USER_ID, _Kind.HEALTH)
        assert (state.status, state.retry_at, state.cursor, state.deferrals_without_progress) == (
            Status.QUEUED,
            None,
            _START + timedelta(days=28),
            0,
        )
        assert syncs.list_deferred(_Kind.HEALTH) == [(MOCK_USER_ID, job.id, now)]
        with pytest.raises(core_exceptions.JobAlreadyRunningError):
            _ranged(syncs)
        advance(61)
        assert syncs.get(MOCK_USER_ID, _Kind.HEALTH) is None

    def test_a_deferral_and_the_end_of_its_wait_are_announced_but_not_a_checkpoint(self):
        announce = Announcements()
        syncs = _syncs(announce=announce)
        job = _ranged(syncs)
        syncs.set_status(MOCK_USER_ID, _Kind.HEALTH, Status.RUNNING, job_id=job.id, cursor=_START + timedelta(days=28))
        assert announce.told == []

        syncs.defer(MOCK_USER_ID, _Kind.HEALTH, job_id=job.id, retry_at=_RETRY_AT, now=platform_clock().now())
        assert [told.id for told in announce.told] == [job.id]

        syncs.set_status(MOCK_USER_ID, _Kind.HEALTH, Status.QUEUED, job_id=job.id, announce=True)
        assert [told.id for told in announce.told] == [job.id, job.id]

    def test_a_removed_deferral_leaves_the_index(self):
        syncs = _syncs()
        job = _ranged(syncs)
        syncs.defer(MOCK_USER_ID, _Kind.HEALTH, job_id=job.id, retry_at=_RETRY_AT, now=platform_clock().now())

        syncs.remove_deferred(MOCK_USER_ID, _Kind.HEALTH, job_id=job.id)

        assert syncs.list_deferred(_Kind.HEALTH) == []

    def test_every_deferred_sync_is_listed_past_one_page(self, monkeypatch):
        monkeypatch.setattr(core_attempt_state, "LIST_BATCH_SIZE", 2)
        syncs = _syncs()
        users = [uuid.uuid4() for _ in range(5)]
        jobs = [syncs.begin(user, _Kind.HEALTH, conflict="Busy") for user in users]
        for user, job in zip(users, jobs, strict=True):
            syncs.defer(user, _Kind.HEALTH, job_id=job.id, retry_at=_RETRY_AT, now=platform_clock().now())

        assert sorted(syncs.list_deferred(_Kind.HEALTH)) == sorted(
            (user, job.id, _RETRY_AT) for user, job in zip(users, jobs, strict=True)
        )

    @pytest.mark.parametrize("failing", ["set", "index_add"])
    def test_a_deferral_that_cannot_be_written_raises(self, failing):
        state = memory_state()
        syncs = _syncs(state)
        job = _ranged(syncs)

        def down(*args, **kwargs):
            raise StateBackendUnavailableError("down")

        setattr(state, failing, down)

        with pytest.raises(core_attempt_state.StateUnavailableError):
            syncs.defer(MOCK_USER_ID, _Kind.HEALTH, job_id=job.id, retry_at=_RETRY_AT, now=platform_clock().now())

    def test_a_sync_whose_state_expired_is_restored_running_from_its_range_as_the_same_job(self):
        state = memory_state()
        syncs = _syncs(state)
        job_id = uuid.uuid4()

        restored = syncs.restore(MOCK_USER_ID, _Kind.HEALTH, job_id=job_id, start_date=_START, end_date=_END)

        expected = core_attempt_state.SyncState(status=Status.RUNNING, start_date=_START, end_date=_END)
        assert restored == expected
        assert syncs.get(MOCK_USER_ID, _Kind.HEALTH, job_id=job_id) == expected
        job = core_attempt_state.JobIndex(state).get(job_id)
        assert (job.kind, job.owner_id, job.subject) == ("feature_health", MOCK_USER_ID, f"{MOCK_USER_ID}:health")
        with pytest.raises(core_exceptions.JobAlreadyRunningError) as refused:
            _ranged(syncs)
        assert refused.value.job_id == job_id

    def test_a_sync_is_not_restored_over_another_that_holds_the_claim(self):
        state = memory_state()
        syncs = _syncs(state)
        other = _ranged(syncs)
        state.delete(f"endurain:feature:sync:state:{MOCK_USER_ID}:health")

        restored = syncs.restore(MOCK_USER_ID, _Kind.HEALTH, job_id=uuid.uuid4(), start_date=_START, end_date=_END)

        assert restored is None
        assert syncs.get(MOCK_USER_ID, _Kind.HEALTH) is None
        assert state.get(f"endurain:feature:sync:claim:{MOCK_USER_ID}:health") == str(other.id).encode()

    def test_a_sync_is_not_restored_over_the_state_of_a_newer_one_that_finished(self):
        syncs = _syncs()
        other = _ranged(syncs)
        syncs.set_status(MOCK_USER_ID, _Kind.HEALTH, Status.SUCCEEDED, job_id=other.id)

        restored = syncs.restore(MOCK_USER_ID, _Kind.HEALTH, job_id=uuid.uuid4(), start_date=_START, end_date=_END)

        assert restored is None
        assert syncs.read_job(other)[1].status == Status.SUCCEEDED
        _ranged(syncs)

    def test_a_restore_whose_state_cannot_be_written_raises_and_leaves_no_claim(self):
        state = memory_state()
        syncs = _syncs(state)

        with (
            patch.object(state, "set", side_effect=StateBackendUnavailableError("down")),
            pytest.raises(core_attempt_state.StateUnavailableError),
        ):
            syncs.restore(MOCK_USER_ID, _Kind.HEALTH, job_id=uuid.uuid4(), start_date=_START, end_date=_END)

        _ranged(syncs)

    def test_a_state_stored_before_the_range_fields_still_reads(self):
        state = memory_state()
        syncs = _syncs(state)
        job = _queue(syncs, MOCK_USER_ID, _Kind.GEAR)
        key = f"endurain:feature:sync:state:{MOCK_USER_ID}:gear"
        stored = core_attempt_state.StoredJob.model_validate_json(state.get(key))
        state.set(key, stored.model_copy(update={"state": {"status": "running"}}).model_dump_json().encode(), 60)

        syncs.set_status(MOCK_USER_ID, _Kind.GEAR, Status.SUCCEEDED, job_id=job.id)

        assert syncs.get(MOCK_USER_ID, _Kind.GEAR) == core_attempt_state.SyncState(status=Status.SUCCEEDED)


def test_an_outage_is_logged_as_a_warning_without_a_traceback(app_log):
    import logging

    state = memory_state()
    store = _store(state)
    with (
        patch.object(state, "get", side_effect=StateBackendUnavailableError("down")),
        pytest.raises(core_attempt_state.StateUnavailableError),
    ):
        store.read("1")

    [record] = [r for r in app_log.records if "storage" in r.getMessage()]
    assert (record.levelno, record.exc_info) == (logging.WARNING, None)
