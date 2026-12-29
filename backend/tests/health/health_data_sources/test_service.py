"""The sources of health data on the real database: whose source a writer gets, and the order sources are read in."""

import threading
import uuid

import jasil.runtime as jasil_runtime
import pytest
import sqlalchemy as sa
from jasil.audit.models import AuditLog

import core.etag as core_etag
import core.exceptions as core_exceptions
import modules.auth.api_keys.constants as api_keys_constants
import modules.auth.contracts as auth_contracts
import modules.health.health_data_sources.constants as constants
import modules.health.health_data_sources.contracts as contracts
import modules.health.health_data_sources.crud as crud
import modules.health.health_data_sources.events as events
import modules.health.health_data_sources.models as models
import modules.health.health_data_sources.schema as schema
import modules.health.health_data_sources.service as service
from tests._factories.api_keys import make_api_key
from tests._factories.health import make_client_source
from tests._factories.users import make_user

_STEPS = constants.HealthMetric.STEPS
_MANUAL = constants.DataSourceKind.MANUAL
_PROVIDER = constants.DataSourceKind.PROVIDER
_CLIENT = constants.DataSourceKind.CLIENT


@pytest.fixture
def user(db):
    return make_user(db)


@pytest.fixture
def other(db):
    return make_user(db)


@pytest.fixture
def published():
    """The order changes published during the test."""
    received = []
    jasil_runtime.get_active_platform().events.subscribe(events.HEALTH_DATA_SOURCE_PRIORITY_CHANGED, received.append)
    return received


def _key(db, user, name="bridge"):
    key, _ = make_api_key(db, user, scopes=[api_keys_constants.ApiKeyScope.HEALTH_WRITE], name=name)
    return key


def _writer(user, key=None):
    return contracts.Writer(user_id=user.id, api_key_id=key.id if key else None)


def _audited(db):
    db.flush()
    rows = db.scalars(sa.select(AuditLog).where(AuditLog.action_id.like("health.%")).order_by(AuditLog.occurred_at))
    return [(row.action_id, row.target_type, row.target_id, row.target_owner_id, row.details) for row in rows]


def _etag(version):
    return core_etag.format_etag(version)


class TestNewUser:
    def test_a_new_user_has_a_manual_source_and_an_empty_order_per_metric(self, db, user):
        assert [source.kind for source in crud.list_for_user(user.id, db)] == [_MANUAL]
        assert [(p.metric, p.data_source_ids, p.version) for p in crud.list_priorities(user.id, db)] == [
            (metric, (), 1) for metric in constants.HealthMetric
        ]


class TestOwnAndProviderSource:
    def test_the_users_own_source_is_created_once(self, db, user):
        first = service.ensure_manual_source(user.id, db)

        assert service.ensure_manual_source(user.id, db) == first
        assert (first.kind, first.source) == (_MANUAL, "manual")

    def test_each_provider_has_one_source_that_its_records_are_named_after(self, db, user):
        garmin, polar = (service.ensure_provider_source(user.id, name, db) for name in ("garmin", "polar"))

        assert service.ensure_provider_source(user.id, "garmin", db) == garmin
        assert garmin.id != polar.id
        assert [(ref.kind, ref.source) for ref in (garmin, polar)] == [(_PROVIDER, "garmin"), (_PROVIDER, "polar")]

    def test_concurrent_writers_end_with_one_source(self, committed_sessions):
        with committed_sessions() as db:
            user = make_user(db)
            db.commit()
        barrier = threading.Barrier(4)
        found = []

        def ensure():
            with committed_sessions() as db:
                barrier.wait()
                found.append(service.ensure_provider_source(user.id, "garmin", db))
                db.commit()

        threads = [threading.Thread(target=ensure) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)

        assert (len(found), len(set(found))) == (4, 1)


class TestWriterSource:
    def test_a_session_writes_with_the_manual_source(self, db, user):
        assert service.ensure_writer_source(_writer(user), db).kind is _MANUAL
        assert service.find_writer_source(_writer(user), db) == service.ensure_writer_source(_writer(user), db)

    def test_an_api_key_gets_one_source_of_its_own_and_its_creation_is_audited_once(self, db, user):
        key = _key(db, user)
        writer = _writer(user, key)
        assert service.find_writer_source(writer, db) is None

        source = service.ensure_writer_source(writer, db)

        assert source.kind is _CLIENT
        assert service.ensure_writer_source(writer, db) == source
        assert service.find_writer_source(writer, db) == source
        assert crud.get(user.id, source.id, db).api_key_id == key.id
        assert _audited(db) == [("health.data_source.create", "health_data_source", str(source.id), str(user.id), None)]

    def test_two_keys_have_a_source_each(self, db, user):
        sources = {service.ensure_writer_source(_writer(user, _key(db, user)), db).id for _ in range(2)}

        assert len(sources) == 2


class TestEffectiveOrder:
    @pytest.fixture
    def sources(self, db, user):
        """A client source older than the Garmin one, and a second client source, by name."""
        first = make_client_source(db, user.id)
        garmin = service.ensure_provider_source(user.id, "garmin", db)
        second = make_client_source(db, user.id)
        # One transaction stamps every row with the same instant.
        for minutes, ref in enumerate((first, garmin, second), start=1):
            db.execute(
                sa.update(models.HealthDataSource)
                .where(models.HealthDataSource.id == ref.id)
                .values(created_at=sa.func.now() + sa.func.make_interval(0, 0, 0, 0, 0, minutes))
            )
        manual = service.ensure_manual_source(user.id, db)
        return {"manual": manual.id, "garmin": garmin.id, "first": first.id, "second": second.id}

    def _save(self, db, user, ids):
        crud.edit_priority(user.id, _STEPS, ids, db, if_match="*")

    def _names(self, db, user, sources):
        names = {source_id: name for name, source_id in sources.items()}
        return [names[source_id] for source_id in service.effective_order(user.id, _STEPS, db)]

    def test_without_a_saved_order_manual_comes_first_then_garmin_then_the_keys_by_age(self, db, user, sources):
        assert self._names(db, user, sources) == ["manual", "garmin", "first", "second"]

    def test_the_saved_order_is_respected(self, db, user, sources):
        self._save(db, user, [sources[name] for name in ("second", "garmin", "manual", "first")])

        assert self._names(db, user, sources) == ["second", "garmin", "manual", "first"]

    def test_a_source_the_order_does_not_name_joins_at_the_bottom_in_the_default_order(self, db, user, sources):
        self._save(db, user, [sources["second"]])

        assert self._names(db, user, sources) == ["second", "manual", "garmin", "first"]

    def test_a_saved_source_that_no_longer_exists_is_left_out(self, db, user, sources):
        self._save(db, user, [uuid.uuid4(), sources["garmin"]])

        assert self._names(db, user, sources) == ["garmin", "manual", "first", "second"]

    def test_the_order_of_one_metric_does_not_change_anothers(self, db, user, sources):
        self._save(db, user, [sources["second"]])

        assert service.effective_order(user.id, constants.HealthMetric.WEIGHT, db)[0] == sources["manual"]


class TestReplacePriority:
    def _replace(self, db, user, ids, *, if_match='"1"'):
        return service.replace_priority(
            user.id, _STEPS, schema.HealthSourcePriorityReplace(data_source_ids=ids), db, if_match=if_match
        )

    def test_the_order_is_saved_and_the_change_announced(self, db, user, published):
        manual = service.ensure_manual_source(user.id, db).id
        garmin = service.ensure_provider_source(user.id, "garmin", db).id

        replaced = self._replace(db, user, [garmin])

        assert (replaced.metric, replaced.data_source_ids, replaced.version) == (_STEPS, [garmin, manual], 2)
        assert crud.get_priority(user.id, _STEPS, db).data_source_ids == (garmin,)
        [event] = published
        assert event.payload == {"user_id": str(user.id), "metric": "steps"}

    def test_a_stale_version_is_refused_and_nothing_is_announced(self, db, user, published):
        with pytest.raises(core_exceptions.PreconditionFailedError):
            self._replace(db, user, [], if_match='"9"')

        assert published == []

    def test_a_source_of_another_user_is_refused(self, db, user, other, published):
        theirs = service.ensure_manual_source(other.id, db).id

        for foreign in (theirs, uuid.uuid4()):
            with pytest.raises(core_exceptions.InvalidInputError):
                self._replace(db, user, [foreign])

        assert published == []
        assert crud.get_priority(user.id, _STEPS, db).version == 1


class TestEditSource:
    def _edit(self, db, user, source_id, *, if_match=None, **changes):
        version = crud.get(user.id, source_id, db).version if if_match is None else None
        return service.edit_source(
            user.id,
            source_id,
            schema.HealthDataSourceUpdate(**changes),
            db,
            if_match=if_match or _etag(version),
        )

    def test_a_client_source_is_renamed_and_the_name_cleared_without_an_audit_row(self, db, user):
        source = make_client_source(db, user.id)

        assert self._edit(db, user, source.id, name="  Watch  ").name == "Watch"
        assert self._edit(db, user, source.id, name=None).name is None
        assert _audited(db) == []

    def test_clearing_the_label_keeps_the_name_the_app_gave_itself(self, db, user):
        app = auth_contracts.ClientApp(app_id="com.example.app", app_name="Example")
        source = service.ensure_writer_source(contracts.Writer(user_id=user.id, app=app), db)

        self._edit(db, user, source.id, name="Watch")
        cleared = self._edit(db, user, source.id, name=None)

        assert (cleared.name, cleared.app_name) == (None, "Example")

    @pytest.mark.parametrize("provider", [None, "garmin"])
    @pytest.mark.parametrize("changes", [{"name": "Mine"}, {"api_key_id": None}])
    def test_a_source_that_is_not_a_clients_cannot_be_changed(self, db, user, provider, changes):
        source = (
            service.ensure_provider_source(user.id, provider, db)
            if provider
            else service.ensure_manual_source(user.id, db)
        )

        with pytest.raises(core_exceptions.InvalidInputError):
            self._edit(db, user, source.id, **changes)

    def test_a_key_another_source_has_moves_and_the_change_is_audited(self, db, user):
        key = _key(db, user)
        old = service.ensure_writer_source(_writer(user, key), db)
        new = make_client_source(db, user.id)

        moved = self._edit(db, user, new.id, api_key_id=key.id)

        assert (moved.api_key_id, moved.version) == (key.id, 2)
        db.expire_all()
        left = crud.get(user.id, old.id, db)
        assert (left.api_key_id, left.version) == (None, 2)
        assert _audited(db)[-1] == (
            "health.data_source.bind_key",
            "health_data_source",
            str(new.id),
            str(user.id),
            None,
        )

    def test_a_key_is_removed_and_the_change_is_audited(self, db, user):
        source = make_client_source(db, user.id, api_key_id=_key(db, user).id)

        assert self._edit(db, user, source.id, api_key_id=None).api_key_id is None
        assert [row[0] for row in _audited(db)] == ["health.data_source.bind_key"]

    def test_the_key_the_source_already_has_changes_nothing(self, db, user):
        key = _key(db, user)
        source = make_client_source(db, user.id, api_key_id=key.id)

        assert self._edit(db, user, source.id, api_key_id=key.id).version == 1
        assert _audited(db) == []

    def test_another_users_key_is_refused_and_stays_with_its_source(self, db, user, other):
        theirs = _key(db, other)
        their_source = make_client_source(db, other.id, api_key_id=theirs.id)
        source = make_client_source(db, user.id)

        with pytest.raises(core_exceptions.InvalidInputError):
            self._edit(db, user, source.id, api_key_id=theirs.id)

        db.expire_all()
        assert crud.get(other.id, their_source.id, db).api_key_id == theirs.id
        assert _audited(db) == []

    def test_a_stale_version_is_refused(self, db, user):
        source = make_client_source(db, user.id)

        with pytest.raises(core_exceptions.PreconditionFailedError):
            self._edit(db, user, source.id, if_match='"9"', name="Watch")

    def test_another_users_source_is_not_found(self, db, user, other):
        theirs = make_client_source(db, other.id)

        with pytest.raises(core_exceptions.NotFoundError):
            self._edit(db, user, theirs.id, if_match='"1"', name="Watch")


class TestProfileArchive:
    def _archive(self, db, user):
        return [record.model_dump(mode="json") for record in service.export_profile_records(user.id, db)]

    def test_the_export_names_every_source_and_no_api_key(self, db, user):
        key = _key(db, user)
        client = make_client_source(db, user.id, api_key_id=key.id, name="Watch")

        exported = self._archive(db, user)

        assert {(row["kind"], row["name"]) for row in exported} == {("manual", None), ("client", "Watch")}
        assert str(client.id) in {row["id"] for row in exported}
        assert all("api_key_id" not in row for row in exported)

    def test_each_source_is_restored_as_the_new_users_own(self, db, user, other):
        manual = service.ensure_manual_source(user.id, db)
        garmin = service.ensure_provider_source(user.id, "garmin", db)
        client = make_client_source(db, user.id, api_key_id=_key(db, user).id, name="Watch")
        ids = {}

        assert service.restore_profile_records(self._archive(db, user), other.id, ids, db) == 3

        restored = ids["health_data_sources"]
        assert restored[manual.id] == service.ensure_manual_source(other.id, db).id
        assert restored[garmin.id] == service.ensure_provider_source(other.id, "garmin", db).id
        copy = crud.get(other.id, restored[client.id], db)
        assert (copy.kind, copy.name, copy.api_key_id) == (_CLIENT, "Watch", None)
        assert copy.created_at == crud.get(user.id, client.id, db).created_at
        assert copy.id != client.id

    def test_an_apps_source_is_restored_with_its_own_name_and_the_label(self, db, user, other):
        app = auth_contracts.ClientApp(app_id="com.example.app", app_name="Example")
        source = service.ensure_writer_source(contracts.Writer(user_id=user.id, app=app), db)
        crud.edit(user.id, source.id, schema.HealthDataSourceUpdate(name="My watch"), db, if_match='"1"')
        ids = {}

        service.restore_profile_records(self._archive(db, user), other.id, ids, db)

        copy = crud.get(other.id, ids["health_data_sources"][source.id], db)
        assert (copy.app_id, copy.app_name, copy.name) == ("com.example.app", "Example", "My watch")

    def test_an_archive_of_the_same_account_adds_no_source(self, db, user):
        client = make_client_source(db, user.id, name="Watch")
        ids = {}

        service.restore_profile_records(self._archive(db, user), user.id, ids, db)

        assert ids["health_data_sources"][client.id] == client.id
        assert crud.count_for_user(user.id, db) == 2

    def test_an_invalid_source_is_skipped(self, db, user):
        ids = {}

        assert (
            service.restore_profile_records([{"id": "x", "kind": "manual"}, {"kind": "watch"}], user.id, ids, db) == 0
        )
        assert ids["health_data_sources"] == {}
