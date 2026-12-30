"""Restoring an activity's original file fetched again from its provider: what it stores, regroups and refuses."""

import concurrent.futures
import hashlib
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import modules.activities.activity.audit_actions as activity_audit_actions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
import modules.activities.activity_file_storage.constants as file_storage_constants
import modules.activities.activity_file_storage.integration_service as file_storage_integration
import modules.activities.activity_file_storage.models as file_models
import modules.activities.activity_ingestion.constants as ingestion_constants
import modules.activities.activity_ingestion.integration_service as ingestion_integration
import modules.activities.activity_ingestion.pipeline_service as pipeline_service
import modules.activities.activity_lengths.crud as lengths_crud
import modules.activities.computation as activities_computation
from tests._factories.activities import make_activity
from tests._factories.gears import make_gear
from tests._factories.ingestion import fit_file, retained_file, stored_bytes
from tests._factories.reprocess import (
    POOL_COLUMNS,
    POOL_SWIM,
    RUN,
    TRIATHLON,
    degrade,
    forget_pool_lengths,
    import_fixture,
    import_legacy_legs,
    start_ordered,
)
from tests._factories.users import audit_rows_of, make_user
from tests.activities.activity_file_import import synthetic_files

_AREA = file_storage_constants.ACTIVITY_FILE_STORAGE_AREA
_KIND = activity_constants.SOURCE_KIND_GARMIN
_Outcome = ingestion_constants.RestoreOutcome
_GARMIN_ID = "24846754341"
_VISIBILITY = activity_constants.ActivityVisibility
OLD = datetime(2020, 1, 1, tzinfo=UTC)


@pytest.fixture
def owner(db: Session):
    user = make_user(db, timezone="Europe/Lisbon")
    db.commit()
    return user


@pytest.fixture
def other(db: Session):
    user = make_user(db, timezone="Europe/Lisbon")
    db.commit()
    return user


def _row(db: Session, activity_id: uuid.UUID) -> activity_models.Activity:
    db.expire_all()
    return db.execute(select(activity_models.Activity).where(activity_models.Activity.id == activity_id)).scalar_one()


def _file_rows(db: Session) -> list[file_models.ActivityFile]:
    db.expire_all()
    return list(db.scalars(select(file_models.ActivityFile)).all())


def _file_row(db: Session, activity_id: uuid.UUID) -> file_models.ActivityFile:
    file_id = _row(db, activity_id).file_id
    assert file_id is not None
    return db.execute(select(file_models.ActivityFile).where(file_models.ActivityFile.id == file_id)).scalar_one()


def _drop_files(db: Session, activity_ids: list[uuid.UUID], storage) -> None:
    """Leave activities with no retained file at all: no row and no blob."""
    db.expire_all()
    file_ids = [
        file_id
        for file_id in db.scalars(
            select(activity_models.Activity.file_id).where(activity_models.Activity.id.in_(activity_ids))
        )
        if file_id is not None
    ]
    rows = list(db.scalars(select(file_models.ActivityFile).where(file_models.ActivityFile.id.in_(file_ids))))
    keys = [row.storage_key for row in rows]
    db.execute(
        update(activity_models.Activity).where(activity_models.Activity.id.in_(activity_ids)).values(file_id=None)
    )
    db.execute(delete(file_models.ActivityFile).where(file_models.ActivityFile.id.in_(file_ids)))
    db.commit()
    for key in keys:
        storage.delete(_AREA, key)


def _garmin_sources(db: Session, user_id: uuid.UUID, activity_ids: list[uuid.UUID]) -> None:
    """Give each activity the Garmin source of its session, as the Garmin sync stored legs before groups."""
    for activity_id in activity_ids:
        start = _row(db, activity_id).start_time
        db.execute(
            delete(activity_models.ActivitySource).where(activity_models.ActivitySource.activity_id == activity_id)
        )
        db.add(
            activity_models.ActivitySource(
                activity_id=activity_id,
                user_id=user_id,
                kind="garmin",
                external_id=_GARMIN_ID,
                session_start=start,
                precedence=2,
            )
        )
    db.commit()


def _synced_legs(db: Session, user_id: uuid.UUID, tmp_path: Path, storage, monkeypatch) -> list[uuid.UUID]:
    """Store the triathlon's sessions as the Garmin sync did before groups, in start order: no file, one Garmin id."""
    legs = start_ordered(db, import_legacy_legs(db, user_id, TRIATHLON, tmp_path, storage, monkeypatch))
    _drop_files(db, legs, storage)
    _garmin_sources(db, user_id, legs)
    _set(db, legs, analysis_version=activities_computation.ANALYSIS_VERSION)
    return legs


def _set(db: Session, activity_ids: list[uuid.UUID], **values: object) -> None:
    db.execute(update(activity_models.Activity).where(activity_models.Activity.id.in_(activity_ids)).values(**values))
    db.commit()


def _sources_of(db: Session, activity_id: uuid.UUID) -> list[tuple[str, str | None, bool]]:
    """Return an activity's sources as ``(kind, provider id, has a start)``."""
    rows = db.scalars(
        select(activity_models.ActivitySource).where(activity_models.ActivitySource.activity_id == activity_id)
    ).all()
    return sorted((row.kind, row.external_id, row.session_start is not None) for row in rows)


def _attach_garmin(
    db: Session, user_id: uuid.UUID, activity_id: uuid.UUID, external_id: str = _GARMIN_ID, *, whole_file: bool = False
) -> None:
    """Attach a Garmin source to an activity whose data comes from another one; a multisport one's is the whole file."""
    db.add(
        activity_models.ActivitySource(
            activity_id=activity_id,
            user_id=user_id,
            kind="garmin",
            external_id=external_id,
            session_start=None if whole_file else _row(db, activity_id).start_time,
            precedence=2,
        )
    )
    db.commit()


def _primary_of(db: Session, activity_id: uuid.UUID) -> tuple[str, str | None]:
    """Return the one source an activity's data comes from as ``(kind, provider id)``."""
    db.expire_all()
    source = db.scalars(
        select(activity_models.ActivitySource).where(
            activity_models.ActivitySource.activity_id == activity_id, activity_models.ActivitySource.is_primary
        )
    ).one()
    return source.kind, source.external_id


def _take_the_parent_key(db: Session, user_id: uuid.UUID) -> None:
    """Store an activity under the source the regrouped parent would take: the Garmin id with no session start."""
    taken = make_activity(db, user_id, start_time=OLD, end_time=OLD + timedelta(hours=1))
    db.add(
        activity_models.ActivitySource(
            activity_id=taken.id, user_id=user_id, kind="garmin", external_id=_GARMIN_ID, precedence=2
        )
    )
    db.commit()


def _legs_of(db: Session, parent_id: uuid.UUID) -> list[uuid.UUID]:
    db.expire_all()
    return list(
        db.execute(
            select(activity_models.Activity.id)
            .where(activity_models.Activity.parent_activity_id == parent_id)
            .order_by(activity_models.Activity.start_time)
        ).scalars()
    )


def _staged(tmp_path: Path, data: bytes, extension: str = ".fit") -> str:
    path = tmp_path / f"{uuid.uuid4().hex}{extension}"
    path.write_bytes(data)
    return str(path)


def _lose_blob(db: Session, activity_id: uuid.UUID, storage) -> None:
    """Remove an activity's file from storage and leave its row, as a storage that was not backed up does."""
    storage.delete(_AREA, _file_row(db, activity_id).storage_key)


def _pool_values(db: Session, activity_id: uuid.UUID) -> tuple[object, ...]:
    """Return what an activity stores of its pool lengths, and how many lengths."""
    row = _row(db, activity_id)
    return (
        *(getattr(row, column) for column in POOL_COLUMNS),
        lengths_crud.count_activity_lengths(activity_id, db),
    )


def _restore(activity_id: uuid.UUID, path: str) -> ingestion_constants.RestoreOutcome:
    return ingestion_integration.restore_activity_file(activity_id, path, kind=_KIND, external_id=_GARMIN_ID)


class TestAnActivityWithNoFile:
    def test_takes_the_file_and_is_recomputed_from_it(self, db, owner, other, storage, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        [expected_id] = import_fixture(db, other.id, RUN, tmp_path, storage)
        _drop_files(db, [activity_id], storage)
        degrade(db, activity_id)
        db.execute(
            update(activity_models.Activity)
            .where(activity_models.Activity.id == activity_id)
            .values(analysis_version=activities_computation.ANALYSIS_VERSION)
        )
        db.commit()
        version = _row(db, activity_id).version

        outcome = _restore(activity_id, _staged(tmp_path, RUN.read_bytes()))

        assert outcome is _Outcome.RESTORED
        row = _row(db, activity_id)
        assert _file_row(db, activity_id).sha256 == hashlib.sha256(RUN.read_bytes()).hexdigest()
        assert retained_file(activity_id, storage) == (".fit", RUN.read_bytes())
        assert row.distance == _row(db, expected_id).distance
        assert row.analysis_version == activities_computation.ANALYSIS_VERSION
        assert row.version == version

    def test_a_file_that_does_not_record_it_is_refused_and_nothing_is_kept(self, db, owner, storage, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        _drop_files(db, [activity_id], storage)

        outcome = _restore(activity_id, _staged(tmp_path, fit_file(start=datetime(2001, 1, 1, tzinfo=UTC))))

        assert outcome is _Outcome.NO_MATCH
        assert _row(db, activity_id).file_id is None
        assert _file_rows(db) == []

    def test_a_file_that_cannot_be_parsed_is_refused(self, db, owner, storage, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        _drop_files(db, [activity_id], storage)

        outcome = _restore(activity_id, _staged(tmp_path, b"this is not a fit file at all"))

        assert outcome is _Outcome.NO_MATCH
        assert _row(db, activity_id).file_id is None
        assert _file_rows(db) == []

    def test_a_deleted_activity_has_changed(self, db, storage, tmp_path):
        assert _restore(uuid.uuid4(), _staged(tmp_path, RUN.read_bytes())) is _Outcome.CHANGED
        assert _file_rows(db) == []


class TestLegsStoredOnTheirOwnBeforeGroups:
    def test_end_under_one_multisport_parent_that_keeps_the_file(self, db, owner, storage, tmp_path, monkeypatch):
        legs = _synced_legs(db, owner.id, tmp_path, storage, monkeypatch)

        outcome = _restore(legs[2], _staged(tmp_path, TRIATHLON.read_bytes()))

        assert outcome is _Outcome.RESTORED
        parent_id = _row(db, legs[0]).parent_activity_id
        assert parent_id is not None
        assert _legs_of(db, parent_id) == legs
        parent = _row(db, parent_id)
        assert parent.activity_type == activity_constants.ActivityType.MULTISPORT.stored
        assert parent.garminconnect_activity_id == int(_GARMIN_ID)
        assert _file_row(db, parent_id).sha256 == hashlib.sha256(TRIATHLON.read_bytes()).hexdigest()
        assert retained_file(parent_id, storage) == (".fit", TRIATHLON.read_bytes())
        assert all(_row(db, leg).file_id is None for leg in legs)
        assert _sources_of(db, parent_id) == [("garmin", _GARMIN_ID, False)]
        for leg in legs:
            assert _sources_of(db, leg) == [("garmin", _GARMIN_ID, True)]
            assert _row(db, leg).analysis_version == activities_computation.ANALYSIS_VERSION

    def test_the_list_shows_the_parent_and_not_the_legs(self, db, owner, storage, tmp_path, monkeypatch):
        legs = _synced_legs(db, owner.id, tmp_path, storage, monkeypatch)

        _restore(legs[0], _staged(tmp_path, TRIATHLON.read_bytes()))

        parent_id = _row(db, legs[0]).parent_activity_id
        listed = activity_crud.get_user_activities_with_pagination(owner.id, db, user_is_owner=True)
        assert [activity.id for activity in listed] == [parent_id]
        with_legs = activity_crud.get_user_activities_with_pagination(
            owner.id, db, user_is_owner=True, include_legs=True
        )
        assert {activity.id for activity in with_legs} == {parent_id, *legs}

    def test_the_most_private_combination_is_applied_to_the_parent_and_every_leg(
        self, db, owner, storage, tmp_path, monkeypatch
    ):
        legs = _synced_legs(db, owner.id, tmp_path, storage, monkeypatch)
        _set(db, [legs[0]], visibility=_VISIBILITY.PUBLIC.stored, hide_hr=True)
        _set(db, [legs[1]], visibility=_VISIBILITY.FOLLOWERS.stored, hide_map=True)
        _set(db, [legs[2]], visibility=_VISIBILITY.PUBLIC.stored, is_hidden=True)
        _set(db, [legs[3]], visibility=_VISIBILITY.PUBLIC.stored, hide_gear=True)
        _set(db, [legs[4]], visibility=_VISIBILITY.PUBLIC.stored)

        _restore(legs[0], _staged(tmp_path, TRIATHLON.read_bytes()))

        parent_id = _row(db, legs[0]).parent_activity_id
        assert parent_id is not None
        for activity_id in (parent_id, *legs):
            row = _row(db, activity_id)
            assert row.visibility == _VISIBILITY.FOLLOWERS.stored
            assert {flag for flag in activity_constants.PRIVACY_FIELDS if getattr(row, flag) is True} == {
                "is_hidden",
                "hide_hr",
                "hide_map",
                "hide_gear",
            }

    def test_each_leg_whose_visibility_changed_gets_one_audit_row_without_values(
        self, db, owner, storage, tmp_path, monkeypatch
    ):
        legs = _synced_legs(db, owner.id, tmp_path, storage, monkeypatch)
        _set(db, legs, visibility=_VISIBILITY.PRIVATE.stored)
        _set(db, [legs[1]], visibility=_VISIBILITY.PUBLIC.stored, hide_hr=True)
        _set(db, [legs[3]], hide_map=True)

        _restore(legs[0], _staged(tmp_path, TRIATHLON.read_bytes()))

        rows = audit_rows_of(db, activity_audit_actions.VISIBILITY_UPDATE.id)
        details = {row.target_id: sorted(row.details["changed_fields"]) for row in rows}
        assert len(rows) == len(details)
        assert details == {
            str(legs[0]): ["hide_hr", "hide_map"],
            str(legs[1]): ["hide_map", "visibility"],
            str(legs[2]): ["hide_hr", "hide_map"],
            str(legs[3]): ["hide_hr"],
            str(legs[4]): ["hide_hr", "hide_map"],
        }
        assert {row.target_owner_id for row in rows} == {str(owner.id)}

    def test_a_leg_with_nothing_to_change_in_privacy_has_no_audit_row(self, db, owner, storage, tmp_path, monkeypatch):
        legs = _synced_legs(db, owner.id, tmp_path, storage, monkeypatch)
        _set(db, legs, visibility=_VISIBILITY.FOLLOWERS.stored)

        _restore(legs[0], _staged(tmp_path, TRIATHLON.read_bytes()))

        assert audit_rows_of(db, activity_audit_actions.VISIBILITY_UPDATE.id) == []

    def test_leg_names_notes_types_and_gear_are_kept(self, db, owner, storage, tmp_path, monkeypatch):
        legs = _synced_legs(db, owner.id, tmp_path, storage, monkeypatch)
        gear = make_gear(db, owner.id)
        db.commit()
        for index, leg in enumerate(legs):
            _set(db, [leg], name=f"Leg {index}", description=f"About {index}", private_notes=f"Note {index}")
        db.add(activity_models.ActivityGear(activity_id=legs[1], gear_id=gear.id))
        db.commit()
        kept = ("name", "description", "private_notes", "activity_type", "gear_ids")
        before = {leg: [getattr(_row(db, leg), field) for field in kept] for leg in legs}

        _restore(legs[0], _staged(tmp_path, TRIATHLON.read_bytes()))

        assert {leg: [getattr(_row(db, leg), field) for field in kept] for leg in legs} == before

    def test_the_parent_takes_the_name_and_description_the_legs_share(self, db, owner, storage, tmp_path, monkeypatch):
        legs = _synced_legs(db, owner.id, tmp_path, storage, monkeypatch)
        _set(db, legs, name="Race day", description="Sunny")

        _restore(legs[0], _staged(tmp_path, TRIATHLON.read_bytes()))

        parent = _row(db, _row(db, legs[0]).parent_activity_id)
        assert (parent.name, parent.description) == ("Race day", "Sunny")

    def test_the_parent_takes_the_files_name_when_the_legs_differ(
        self, db, owner, other, storage, tmp_path, monkeypatch
    ):
        legs = _synced_legs(db, owner.id, tmp_path, storage, monkeypatch)
        [expected_id] = import_fixture(db, other.id, TRIATHLON, tmp_path, storage)
        _set(db, [legs[0]], name="First", description="One")
        _set(db, [legs[1]], name="Second", description="Two")

        _restore(legs[0], _staged(tmp_path, TRIATHLON.read_bytes()))

        parent = _row(db, _row(db, legs[0]).parent_activity_id)
        expected = _row(db, expected_id)
        assert (parent.name, parent.description) == (expected.name, expected.description)

    def test_each_leg_has_its_version_bumped_and_updated_at_stamped(self, db, owner, storage, tmp_path, monkeypatch):
        legs = _synced_legs(db, owner.id, tmp_path, storage, monkeypatch)
        _set(db, legs, updated_at=OLD)
        versions = {leg: _row(db, leg).version for leg in legs}

        _restore(legs[0], _staged(tmp_path, TRIATHLON.read_bytes()))

        for leg in legs:
            assert _row(db, leg).version > versions[leg]
            assert _row(db, leg).updated_at > OLD

    def test_the_file_is_staged_before_the_group_commits_and_attached_with_it(
        self, db, owner, storage, tmp_path, monkeypatch
    ):
        legs = _synced_legs(db, owner.id, tmp_path, storage, monkeypatch)
        real = file_storage_integration.stage_file
        seen: list[int] = []

        def recording(*args, **kwargs):
            db.expire_all()
            seen.append(
                len(
                    db.execute(
                        select(activity_models.Activity.id).where(
                            activity_models.Activity.activity_type == activity_constants.ActivityType.MULTISPORT.stored
                        )
                    ).all()
                )
            )
            return real(*args, **kwargs)

        monkeypatch.setattr(file_storage_integration, "stage_file", recording)

        _restore(legs[0], _staged(tmp_path, TRIATHLON.read_bytes()))

        assert seen == [0]
        parent_id = _row(db, legs[0]).parent_activity_id
        [row] = _file_rows(db)
        assert (_row(db, parent_id).file_id, row.state) == (row.id, file_storage_constants.ActivityFileState.ATTACHED)

    def test_a_transaction_that_raises_leaves_no_parent_and_no_file(self, db, owner, storage, tmp_path, monkeypatch):
        legs = _synced_legs(db, owner.id, tmp_path, storage, monkeypatch)

        def boom(*args, **kwargs):
            raise RuntimeError("database is down")

        monkeypatch.setattr(activity_integration, "regroup_legs", boom)

        with pytest.raises(RuntimeError, match="database is down"):
            _restore(legs[0], _staged(tmp_path, TRIATHLON.read_bytes()))

        assert {_row(db, leg).parent_activity_id for leg in legs} == {None}
        assert {_row(db, leg).file_id for leg in legs} == {None}
        assert _file_rows(db) == []

    def test_a_parent_key_that_is_already_stored_changes_nothing(self, db, owner, storage, tmp_path, monkeypatch):
        legs = _synced_legs(db, owner.id, tmp_path, storage, monkeypatch)
        _take_the_parent_key(db, owner.id)

        outcome = _restore(legs[0], _staged(tmp_path, TRIATHLON.read_bytes()))

        assert outcome is _Outcome.CHANGED
        assert {_row(db, leg).parent_activity_id for leg in legs} == {None}
        assert _file_rows(db) == []

    def test_a_concurrent_sync_holding_the_matching_lock_is_seen_and_nothing_is_regrouped(
        self, committed_sessions, storage, tmp_path, monkeypatch
    ):
        with committed_sessions() as db:
            user = make_user(db, timezone="Europe/Lisbon")
            db.commit()
            legs = _synced_legs(db, user.id, tmp_path, storage, monkeypatch)
        # A sync of the same Garmin activity, mid-transaction: it holds the owner's matching lock and has staged the
        # parent's source, which commits only once the restore is waiting.
        importer = committed_sessions()
        try:
            activity_integration.lock_user_matching(user.id, importer)
            synced = make_activity(importer, user.id, start_time=OLD, end_time=OLD + timedelta(hours=1))
            importer.add(
                activity_models.ActivitySource(
                    activity_id=synced.id, user_id=user.id, kind="garmin", external_id=_GARMIN_ID, precedence=2
                )
            )
            importer.flush()
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                restored = executor.submit(_restore, legs[0], _staged(tmp_path, TRIATHLON.read_bytes()))
                with committed_sessions() as watcher:
                    deadline = time.monotonic() + 30
                    while not watcher.scalar(
                        select(func.count()).select_from(text("pg_locks")).where(text("NOT granted"))
                    ):
                        assert time.monotonic() < deadline, "the restore never waited for the sync"
                        watcher.rollback()
                importer.commit()
                outcome = restored.result(timeout=60)
        finally:
            importer.close()

        assert outcome is _Outcome.CHANGED
        with committed_sessions() as db:
            assert {_row(db, leg).parent_activity_id for leg in legs} == {None}
            assert _file_rows(db) == []

    def test_a_leg_that_references_the_file_row_leaves_it_to_the_parent(
        self, db, owner, storage, tmp_path, monkeypatch
    ):
        legs = start_ordered(db, import_legacy_legs(db, owner.id, TRIATHLON, tmp_path, storage, monkeypatch))
        [shared] = _file_rows(db)
        _garmin_sources(db, owner.id, legs)
        _set(db, [legs[0]], file_id=None)

        outcome = _restore(legs[0], _staged(tmp_path, TRIATHLON.read_bytes()))

        assert outcome is _Outcome.RESTORED
        parent_id = _row(db, legs[0]).parent_activity_id
        assert parent_id is not None
        assert _row(db, parent_id).file_id == shared.id
        assert {_row(db, leg).file_id for leg in legs} == {None}
        assert [row.id for row in _file_rows(db)] == [shared.id]

    def test_another_users_legs_of_the_same_garmin_activity_are_not_siblings(
        self, db, owner, other, storage, tmp_path, monkeypatch
    ):
        legs = _synced_legs(db, owner.id, tmp_path, storage, monkeypatch)
        others = _synced_legs(db, other.id, tmp_path, storage, monkeypatch)

        _restore(legs[0], _staged(tmp_path, TRIATHLON.read_bytes()))

        parent_id = _row(db, legs[0]).parent_activity_id
        assert {_row(db, leg).parent_activity_id for leg in legs} == {parent_id}
        assert {_row(db, leg).parent_activity_id for leg in others} == {None}

    def test_are_not_grouped_with_an_activity_of_another_provider_recording(
        self, db, owner, storage, tmp_path, monkeypatch
    ):
        legs = start_ordered(db, import_legacy_legs(db, owner.id, TRIATHLON, tmp_path, storage, monkeypatch))
        _drop_files(db, legs, storage)
        _garmin_sources(db, owner.id, legs[1:])

        outcome = _restore(legs[2], _staged(tmp_path, TRIATHLON.read_bytes()))

        assert outcome is _Outcome.RESTORED
        assert {_row(db, leg).parent_activity_id for leg in legs} == {None}
        assert _row(db, legs[2]).file_id is not None


class TestAFileRowWhoseBlobIsGone:
    def test_the_same_bytes_are_written_back_under_the_row(self, db, owner, storage, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        row = _file_row(db, activity_id)
        storage.delete(_AREA, row.storage_key)
        updated_at = _row(db, activity_id).updated_at

        outcome = _restore(activity_id, _staged(tmp_path, RUN.read_bytes()))

        assert outcome is _Outcome.RESTORED
        assert [file.id for file in _file_rows(db)] == [row.id]
        assert stored_bytes(storage, row.storage_key) == RUN.read_bytes()
        assert _row(db, activity_id).updated_at == updated_at

    def test_other_bytes_replace_the_row_and_recompute_the_activity(self, db, owner, storage, tmp_path):
        start = datetime(2024, 5, 1, 7, 0, tzinfo=UTC)
        [activity_id] = import_fixture(
            db, owner.id, _fixture(tmp_path, fit_file(start=start, points=20)), tmp_path, storage
        )
        old = _file_row(db, activity_id)
        old_id = old.id
        storage.delete(_AREA, old.storage_key)
        longer = fit_file(start=start, points=40)

        outcome = _restore(activity_id, _staged(tmp_path, longer))

        assert outcome is _Outcome.RESTORED
        new = _file_row(db, activity_id)
        assert new.id != old_id
        assert new.sha256 == hashlib.sha256(longer).hexdigest()
        assert [file.id for file in _file_rows(db)] == [new.id]
        assert retained_file(activity_id, storage) == (".fit", longer)
        assert _row(db, activity_id).end_time - start == timedelta(seconds=30 * 39)


class TestWhatTheActivityLacksOfAFileWrittenBack:
    """The same bytes come back for an activity stored before the values its file holds were read."""

    @pytest.fixture(params=["fetched_again", "uploaded_again"])
    def bring_back(self, request, db, owner, storage, tmp_path):
        """Return a function that brings an activity's own file back, by each way it can come."""

        def bring_back(activity_id: uuid.UUID, data: bytes) -> None:
            if request.param == "fetched_again":
                assert _restore(activity_id, _staged(tmp_path, data)) is _Outcome.RESTORED
            else:
                assert import_fixture(db, owner.id, _fixture(tmp_path, data), tmp_path, storage) == [activity_id]
            assert retained_file(activity_id, storage) == (".fit", data)

        return bring_back

    def test_a_swim_takes_its_pool_lengths(self, db, owner, storage, tmp_path, bring_back):
        [activity_id] = import_fixture(db, owner.id, POOL_SWIM, tmp_path, storage)
        expected = _pool_values(db, activity_id)
        forget_pool_lengths(db, activity_id)
        _lose_blob(db, activity_id, storage)
        version = _row(db, activity_id).version

        bring_back(activity_id, POOL_SWIM.read_bytes())

        assert expected[-1] > 0
        assert _pool_values(db, activity_id) == expected
        assert _row(db, activity_id).version == version
        assert _row(db, activity_id).updated_at != OLD

    def test_the_swim_leg_of_a_multisport_activity_takes_its_pool_lengths(
        self, db, owner, storage, tmp_path, bring_back
    ):
        data = synthetic_files.fit_swim_and_run()
        [parent_id] = import_fixture(db, owner.id, _fixture(tmp_path, data), tmp_path, storage)
        swim_id, run_id = _legs_of(db, parent_id)
        expected = _pool_values(db, swim_id)
        forget_pool_lengths(db, swim_id)
        _lose_blob(db, parent_id, storage)

        bring_back(parent_id, data)

        assert expected[-1] == 2
        assert _pool_values(db, swim_id) == expected
        assert _pool_values(db, run_id)[-1] == 0

    def test_an_activity_and_its_legs_take_the_heart_rate_source(self, db, owner, storage, tmp_path, bring_back):
        [parent_id] = import_fixture(db, owner.id, TRIATHLON, tmp_path, storage)
        served = [parent_id, *_legs_of(db, parent_id)]
        expected = [_row(db, activity_id).heart_rate_source for activity_id in served]
        _set(db, served, heart_rate_source=None)
        _lose_blob(db, parent_id, storage)

        bring_back(parent_id, TRIATHLON.read_bytes())

        assert any(source is not None for source in expected)
        assert [_row(db, activity_id).heart_rate_source for activity_id in served] == expected

    def test_values_the_activity_has_stay(self, db, owner, storage, tmp_path, bring_back):
        [activity_id] = import_fixture(db, owner.id, POOL_SWIM, tmp_path, storage)
        mixed = activity_constants.HeartRateSource.MIXED.stored
        _set(db, [activity_id], pool_length=33, heart_rate_source=mixed, updated_at=OLD)
        _lose_blob(db, activity_id, storage)

        bring_back(activity_id, POOL_SWIM.read_bytes())

        row = _row(db, activity_id)
        assert (row.pool_length, row.heart_rate_source, row.updated_at) == (33, mixed, OLD)

    def test_a_file_that_no_longer_parses_is_written_back_all_the_same(self, db, owner, storage, tmp_path, monkeypatch):
        [activity_id] = import_fixture(db, owner.id, POOL_SWIM, tmp_path, storage)
        forget_pool_lengths(db, activity_id)
        _lose_blob(db, activity_id, storage)

        def refuse(*_args, **_kwargs):
            raise core_exceptions.InvalidInputError("The activity file could not be read")

        monkeypatch.setattr(pipeline_service, "parse_file", refuse)

        assert _restore(activity_id, _staged(tmp_path, POOL_SWIM.read_bytes())) is _Outcome.RESTORED

        assert retained_file(activity_id, storage) == (".fit", POOL_SWIM.read_bytes())
        assert _pool_values(db, activity_id)[-1] == 0

    def test_a_parse_that_could_not_run_leaves_the_file_missing_so_a_retry_reads_it(
        self, db, owner, storage, tmp_path, monkeypatch
    ):
        [activity_id] = import_fixture(db, owner.id, POOL_SWIM, tmp_path, storage)
        expected = _pool_values(db, activity_id)
        forget_pool_lengths(db, activity_id)
        _lose_blob(db, activity_id, storage)

        def unavailable(*_args, **_kwargs):
            raise core_exceptions.ServiceUnavailableError("The activity file could not be parsed now")

        with monkeypatch.context() as patch:
            patch.setattr(pipeline_service, "parse_file", unavailable)
            with pytest.raises(core_exceptions.ServiceUnavailableError):
                _restore(activity_id, _staged(tmp_path, POOL_SWIM.read_bytes()))

        assert _restore(activity_id, _staged(tmp_path, POOL_SWIM.read_bytes())) is _Outcome.RESTORED
        assert _pool_values(db, activity_id) == expected


class TestTheSourceTheDataComesFrom:
    def test_is_the_provider_once_the_activity_is_recomputed_from_its_file(self, db, owner, storage, tmp_path):
        start = datetime(2024, 5, 1, 7, 0, tzinfo=UTC)
        [activity_id] = import_fixture(
            db, owner.id, _fixture(tmp_path, fit_file(start=start, points=20)), tmp_path, storage
        )
        _attach_garmin(db, owner.id, activity_id, external_id="1")
        _attach_garmin(db, owner.id, activity_id)
        storage.delete(_AREA, _file_row(db, activity_id).storage_key)
        assert _primary_of(db, activity_id) == ("file", None)

        assert _restore(activity_id, _staged(tmp_path, fit_file(start=start, points=40))) is _Outcome.RESTORED

        assert _primary_of(db, activity_id) == ("garmin", _GARMIN_ID)

    def test_stays_when_the_same_bytes_come_back(self, db, owner, storage, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        _attach_garmin(db, owner.id, activity_id)
        storage.delete(_AREA, _file_row(db, activity_id).storage_key)

        assert _restore(activity_id, _staged(tmp_path, RUN.read_bytes())) is _Outcome.RESTORED

        assert _primary_of(db, activity_id) == ("file", None)

    def test_is_the_provider_for_each_leg_regrouped_under_the_file(self, db, owner, storage, tmp_path, monkeypatch):
        legs = start_ordered(db, import_legacy_legs(db, owner.id, TRIATHLON, tmp_path, storage, monkeypatch))
        _drop_files(db, legs, storage)
        for leg in legs:
            _attach_garmin(db, owner.id, leg)
        assert {_primary_of(db, leg)[0] for leg in legs} == {"file"}

        assert _restore(legs[0], _staged(tmp_path, TRIATHLON.read_bytes())) is _Outcome.RESTORED

        parent_id = _row(db, legs[0]).parent_activity_id
        assert parent_id is not None
        assert {_primary_of(db, activity_id) for activity_id in (parent_id, *legs)} == {("garmin", _GARMIN_ID)}

    def test_is_the_provider_for_the_legs_too_when_only_their_parent_had_its_source(self, db, owner, storage, tmp_path):
        [parent_id] = import_fixture(db, owner.id, TRIATHLON, tmp_path, storage)
        legs = _legs_of(db, parent_id)
        _attach_garmin(db, owner.id, parent_id, whole_file=True)
        _drop_files(db, [parent_id], storage)

        assert _restore(parent_id, _staged(tmp_path, TRIATHLON.read_bytes())) is _Outcome.RESTORED

        assert {_primary_of(db, activity_id) for activity_id in (parent_id, *legs)} == {("garmin", _GARMIN_ID)}
        sources = db.scalars(
            select(activity_models.ActivitySource).where(
                activity_models.ActivitySource.activity_id.in_(legs), activity_models.ActivitySource.is_primary
            )
        )
        assert {
            (source.activity_id, source.session_start, source.precedence, source.channel) for source in sources
        } == {(leg, _row(db, leg).start_time.replace(microsecond=0), 2, "garmin_sync") for leg in legs}

    def test_stays_when_the_activity_has_no_source_of_the_provider(self, db, owner, storage, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        _drop_files(db, [activity_id], storage)

        assert _restore(activity_id, _staged(tmp_path, RUN.read_bytes())) is _Outcome.RESTORED

        assert _primary_of(db, activity_id) == ("file", None)


class TestAnActivityWhoseFileIsThere:
    def test_is_left_as_it_is(self, db, owner, storage, tmp_path):
        [activity_id] = import_fixture(db, owner.id, RUN, tmp_path, storage)
        row = _file_row(db, activity_id)
        updated_at = _row(db, activity_id).updated_at

        outcome = _restore(activity_id, _staged(tmp_path, fit_file()))

        assert outcome is _Outcome.PRESENT
        assert [file.id for file in _file_rows(db)] == [row.id]
        assert _row(db, activity_id).updated_at == updated_at


class TestALeg:
    def test_has_changed_as_its_file_is_its_multisport_activitys(self, db, owner, storage, tmp_path):
        [parent_id] = import_fixture(db, owner.id, TRIATHLON, tmp_path, storage)
        leg = _legs_of(db, parent_id)[0]

        assert _restore(leg, _staged(tmp_path, TRIATHLON.read_bytes())) is _Outcome.CHANGED


def _fixture(tmp_path: Path, data: bytes) -> Path:
    path = tmp_path / f"{uuid.uuid4().hex}.fit"
    path.write_bytes(data)
    return path
