"""The writes of the peaks and best efforts backfills, against what other sessions do to the same samples."""

import sqlalchemy as sa

import modules.activities.activity_streams.best_efforts as streams_best_efforts
import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as streams_contracts
import modules.activities.activity_streams.crud as streams_crud
import modules.activities.activity_streams.migration_service as streams_migration
import modules.activities.activity_streams.models as streams_models
import modules.activities.activity_streams.peaks as streams_peaks
from tests._factories.activities import make_activity
from tests._factories.users import make_user
from tests._helpers.concurrency import run_while_held


def _store_samples_without_peaks(committed_sessions, count=1):
    """Commit ``count`` activities with samples and no peaks row, as samples stored before the table are; return ids."""
    ids = []
    with committed_sessions() as db:
        user_id = make_user(db).id
        for _ in range(count):
            activity_id = make_activity(db, user_id).id
            samples = streams_contracts.ParsedSamples(
                offsets_ms=list(range(0, 11000, 1000)), heart_rate=[100.0] * 5 + [160.0] * 6
            )
            streams_crud.create_activity_samples(activity_id, samples, db)
            ids.append(activity_id)
        db.execute(sa.delete(streams_models.ActivityPeaks))
        db.commit()
    return ids


def test_the_samples_missing_peaks_are_counted_and_listed_in_id_order(committed_sessions):
    ids = _store_samples_without_peaks(committed_sessions, 3)

    assert streams_migration.count_samples_missing_peaks() == 3
    assert streams_migration.list_activity_ids_missing_peaks(None, 10) == sorted(ids)
    assert streams_migration.list_activity_ids_missing_peaks(sorted(ids)[0], 10) == sorted(ids)[1:]


def test_missing_peaks_are_stored_once(committed_sessions):
    (activity_id,) = _store_samples_without_peaks(committed_sessions)

    assert streams_migration.store_missing_peaks(activity_id) is True
    assert streams_migration.store_missing_peaks(activity_id) is False

    with committed_sessions() as db:
        stored = streams_crud.get_activities_peaks([activity_id], db)
    assert stored == {activity_id: streams_contracts.ActivityPeaks(160.0, None, None, None, None, None)}
    assert streams_migration.count_samples_missing_peaks() == 0


def test_samples_with_no_peak_still_get_a_row_so_they_are_not_read_again(committed_sessions):
    with committed_sessions() as db:
        activity_id = make_activity(db, make_user(db).id).id
        streams_crud.create_activity_samples(
            activity_id, streams_contracts.ParsedSamples(offsets_ms=[0], elevation=[1.0]), db
        )
        db.execute(sa.delete(streams_models.ActivityPeaks))
        db.commit()

    assert streams_migration.store_missing_peaks(activity_id) is True

    assert streams_migration.count_samples_missing_peaks() == 0


def test_samples_deleted_before_their_peaks_are_stored_store_nothing(committed_sessions):
    (activity_id,) = _store_samples_without_peaks(committed_sessions)
    with committed_sessions() as db:
        streams_crud.delete_activity_samples(activity_id, db)
        db.commit()

    assert streams_migration.store_missing_peaks(activity_id) is False

    with committed_sessions() as db:
        assert db.scalar(sa.select(sa.func.count()).select_from(streams_models.ActivityPeaks)) == 0


def test_samples_cannot_be_deleted_between_reading_them_and_storing_their_peaks(committed_sessions, monkeypatch):
    (activity_id,) = _store_samples_without_peaks(committed_sessions)
    compute = streams_peaks.peaks_of
    refused = []

    def delete_meanwhile(samples):
        with committed_sessions() as other:
            other.execute(sa.text("SET LOCAL lock_timeout = '100ms'"))
            try:
                streams_crud.delete_activity_samples(activity_id, other)
                other.commit()
            except sa.exc.OperationalError as err:
                refused.append(err)
        return compute(samples)

    monkeypatch.setattr(streams_peaks, "peaks_of", delete_meanwhile)

    assert streams_migration.store_missing_peaks(activity_id) is True
    assert refused, "the deletion waits until the peaks are stored"

    with committed_sessions() as db:
        streams_crud.delete_activity_samples(activity_id, db)
        db.commit()
        left = db.scalar(sa.select(sa.func.count()).select_from(streams_models.ActivityPeaks))
    assert left == 0, "the peaks go with their samples"


def _power_samples(watts, seconds=10):
    """Samples of a steady power, one a second."""
    return streams_contracts.ParsedSamples(
        offsets_ms=list(range(0, (seconds + 1) * 1000, 1000)), power=[watts] * (seconds + 1)
    )


def _store_samples_without_efforts(committed_sessions, samples=None, count=1):
    """Commit ``count`` activities with samples and no efforts, as samples stored before the table are; return ids."""
    ids = []
    with committed_sessions() as db:
        user_id = make_user(db).id
        for _ in range(count):
            activity_id = make_activity(db, user_id).id
            streams_crud.create_activity_samples(activity_id, samples or _power_samples(200.0), db)
            ids.append(activity_id)
        db.execute(sa.delete(streams_models.ActivityBestEffort))
        db.commit()
    return ids


def _efforts(committed_sessions, activity_id):
    """The stored efforts of an activity as ``(kind, value)``, in kind order."""
    efforts = streams_models.ActivityBestEffort
    with committed_sessions() as db:
        rows = db.execute(
            sa.select(efforts.kind, efforts.value).where(efforts.activity_id == activity_id).order_by(efforts.kind)
        )
        return [(activity_streams_constants.EffortKind.from_stored(kind), value) for kind, value in rows]


_POWER_5S = activity_streams_constants.EffortKind.POWER_5S
_POWER_1MIN = activity_streams_constants.EffortKind.POWER_1MIN


def _replace_samples(db, activity_id, samples):
    """Replace an activity's samples, as a reprocess does, leaving the commit to the caller."""
    streams_crud.delete_activity_samples(activity_id, db)
    streams_crud.create_activity_samples(activity_id, samples, db)


def test_the_activities_with_samples_after_a_position_are_listed_and_counted_in_id_order(committed_sessions):
    ids = sorted(_store_samples_without_efforts(committed_sessions, count=3))

    assert streams_migration.list_activity_ids_with_samples_after(None, 10) == ids
    assert streams_migration.list_activity_ids_with_samples_after(ids[0], 1) == [ids[1]]
    assert streams_migration.count_activities_with_samples_after(None) == 3
    assert streams_migration.count_activities_with_samples_after(ids[0]) == 2


def test_missing_best_efforts_are_stored_once(committed_sessions):
    (activity_id,) = _store_samples_without_efforts(committed_sessions)

    assert streams_migration.store_missing_best_efforts(activity_id) is True
    assert streams_migration.store_missing_best_efforts(activity_id) is False

    assert _efforts(committed_sessions, activity_id) == [(_POWER_5S, 200.0)]


def test_samples_without_any_effort_store_none(committed_sessions):
    samples = streams_contracts.ParsedSamples(offsets_ms=[0], elevation=[1.0])
    (activity_id,) = _store_samples_without_efforts(committed_sessions, samples)

    assert streams_migration.store_missing_best_efforts(activity_id) is False

    assert _efforts(committed_sessions, activity_id) == []


def test_samples_deleted_before_their_best_efforts_are_stored_store_nothing(committed_sessions):
    (activity_id,) = _store_samples_without_efforts(committed_sessions)
    with committed_sessions() as db:
        streams_crud.delete_activity_samples(activity_id, db)
        db.commit()

    assert streams_migration.store_missing_best_efforts(activity_id) is False

    assert _efforts(committed_sessions, activity_id) == []


def test_a_replacement_waits_for_the_best_efforts_being_computed_and_then_replaces_them(
    committed_sessions, monkeypatch
):
    (activity_id,) = _store_samples_without_efforts(committed_sessions)
    seen_meanwhile = []

    def replace(db):
        _replace_samples(db, activity_id, _power_samples(300.0, seconds=60))
        seen_meanwhile.append(_efforts(committed_sessions, activity_id))
        db.commit()

    walk, replacement = run_while_held(
        committed_sessions,
        monkeypatch,
        streams_best_efforts,
        "best_efforts_of",
        lambda _db: streams_migration.store_missing_best_efforts(activity_id),
        replace,
    )

    assert (walk.error, replacement.error) == (None, None)
    assert walk.result is True
    assert seen_meanwhile == [[(_POWER_5S, 200.0)]], "the replacement waited until the old efforts were committed"
    assert _efforts(committed_sessions, activity_id) == [(_POWER_5S, 300.0), (_POWER_1MIN, 300.0)]


def test_best_efforts_wait_for_a_replacement_in_progress_and_leave_the_new_samples_alone(
    committed_sessions, monkeypatch
):
    (activity_id,) = _store_samples_without_efforts(committed_sessions)

    def replace(db):
        _replace_samples(db, activity_id, _power_samples(300.0))
        db.commit()

    replacement, walk = run_while_held(
        committed_sessions,
        monkeypatch,
        streams_crud,
        "create_activity_samples",
        replace,
        lambda _db: streams_migration.store_missing_best_efforts(activity_id),
    )

    assert (walk.error, replacement.error) == (None, None)
    assert walk.result is False
    assert _efforts(committed_sessions, activity_id) == [(_POWER_5S, 300.0)]
