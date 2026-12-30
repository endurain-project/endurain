"""Which data source each kind of credential writes with, for a single record and for an imported batch."""

import threading

import jasil.audit.models as jasil_audit_models
import pytest
import sqlalchemy as sa

import core.exceptions as core_exceptions
import modules.auth.api_keys.constants as api_keys_constants
import modules.auth.contracts as auth_contracts
import modules.health.health_data_sources.constants as constants
import modules.health.health_data_sources.contracts as contracts
import modules.health.health_data_sources.crud as crud
import modules.health.health_data_sources.schema as schema
import modules.health.health_data_sources.service as service
from tests._factories.api_keys import make_api_key
from tests._factories.health import make_client_source
from tests._factories.users import make_user

_WEB = "com.endurain.web"
_MOBILE = "com.endurain.endurain"
_GADGETBRIDGE = "nodomain.freeyourgadget.gadgetbridge"
_WATCH = contracts.Origin(app="com.example.watch", name="Watch")
_RING = contracts.Origin(app="com.example.ring", name="Ring")
_LIMIT = constants.MAX_CLIENT_SOURCES_PER_USER


@pytest.fixture
def user(db):
    return make_user(db)


def _app(user, app_id, name="An App"):
    return contracts.Writer(user_id=user.id, app=auth_contracts.ClientApp(app_id=app_id, app_name=name))


def _key(db, user, name="Bridge"):
    key, _ = make_api_key(db, user, scopes=[api_keys_constants.ApiKeyScope.HEALTH_WRITE], name=name)
    return contracts.Writer(user_id=user.id, api_key_id=key.id, app=auth_contracts.ClientApp(app_name=name))


class TestSingleRecords:
    @pytest.mark.parametrize("app_id", [_WEB, _MOBILE, None])
    def test_endurains_own_apps_and_a_session_that_names_none_write_what_the_user_typed(self, db, user, app_id):
        assert service.ensure_writer_source(_app(user, app_id), db).source == "manual"

    @pytest.mark.parametrize("app_id", [_GADGETBRIDGE, "org.example.unknown"])
    def test_any_other_app_has_a_source_named_after_it(self, db, user, app_id):
        writer = _app(user, app_id)
        assert service.find_writer_source(writer, db) is None

        source = service.ensure_writer_source(writer, db)

        stored = crud.get(user.id, source.id, db)
        assert (source.source, stored.app_id, stored.origin_app, stored.app_name) == ("client", app_id, None, "An App")
        assert stored.name is None, "the label is the user's to give"
        assert service.find_writer_source(_app(user, app_id, "Renamed"), db) == source

    def test_a_key_has_a_source_named_after_it(self, db, user):
        stored = crud.get(user.id, service.ensure_writer_source(_key(db, user), db).id, db)

        assert (stored.app_name, stored.name, stored.app_id, stored.origin_app) == ("Bridge", None, None, None)
        assert stored.api_key_id is not None


class TestBatches:
    @pytest.mark.parametrize("app_id", [_WEB, None])
    def test_the_web_app_and_a_session_that_names_no_app_are_refused(self, db, user, app_id):
        with pytest.raises(core_exceptions.AppIdentityRequiredError):
            service.ensure_import_source(_app(user, app_id), None, db)

    @pytest.mark.parametrize("app_id", [_MOBILE, _GADGETBRIDGE])
    def test_an_app_has_one_source_per_origin(self, db, user, app_id):
        writer = _app(user, app_id)

        own, watch, ring = (service.ensure_import_source(writer, origin, db) for origin in (None, _WATCH, _RING))

        assert len({own.id, watch.id, ring.id}) == 3
        assert service.ensure_import_source(writer, _WATCH, db) == watch
        stored = crud.get(user.id, watch.id, db)
        assert (stored.app_id, stored.origin_app, stored.origin_name) == (app_id, "com.example.watch", "Watch")

    def test_a_key_has_one_source_per_origin(self, db, user):
        writer = _key(db, user)

        own, watch = (service.ensure_import_source(writer, origin, db) for origin in (None, _WATCH))

        assert own == service.ensure_writer_source(writer, db)
        assert watch.id != own.id
        assert crud.get(user.id, watch.id, db).api_key_id == writer.api_key_id


class TestKeyOnASource:
    def _bind(self, db, user, source_id, key_id):
        return service.edit_source(
            user.id, source_id, schema.HealthDataSourceUpdate(api_key_id=key_id), db, if_match='"1"'
        )

    def test_an_apps_source_takes_no_key(self, db, user):
        source = service.ensure_writer_source(_app(user, _GADGETBRIDGE), db)

        with pytest.raises(core_exceptions.InvalidInputError):
            self._bind(db, user, source.id, _key(db, user).api_key_id)

    def test_a_key_leaves_only_the_source_of_the_same_origin(self, db, user):
        writer = _key(db, user)
        own, watch = (service.ensure_import_source(writer, origin, db) for origin in (None, _WATCH))
        new = make_client_source(db, user.id)

        self._bind(db, user, new.id, writer.api_key_id)

        db.expire_all()
        assert crud.get(user.id, own.id, db).api_key_id is None
        assert crud.get(user.id, watch.id, db).api_key_id == writer.api_key_id


class TestTheLimit:
    def test_one_more_client_source_is_refused_and_a_known_one_still_writes(self, db, user):
        writer = _app(user, _GADGETBRIDGE)
        known = service.ensure_writer_source(writer, db)
        for _ in range(_LIMIT - 1):
            make_client_source(db, user.id)

        with pytest.raises(core_exceptions.HealthDataSourceLimitError):
            service.ensure_import_source(writer, _WATCH, db)

        assert crud.count_client_sources(user.id, db) == _LIMIT
        assert service.ensure_writer_source(writer, db) == known
        assert service.ensure_provider_source(user.id, "garmin", db).source == "garmin"

    def test_a_profile_import_is_not_held_to_it(self, db, user):
        for _ in range(_LIMIT):
            make_client_source(db, user.id)
        archived = [
            {
                "id": "00000000-0000-4000-8000-000000000001",
                "kind": "client",
                "app_id": _GADGETBRIDGE,
                "created_at": "2026-01-01T00:00:00Z",
            }
        ]

        assert service.restore_profile_records(archived, user.id, {}, db) == 1

        assert crud.count_client_sources(user.id, db) == _LIMIT + 1


def _race(sessions, writers):
    """Ask for each writer's source at once, each in a transaction of its own, and return what each got."""
    barrier = threading.Barrier(len(writers))
    outcomes = []

    def ensure(writer, origin):
        with sessions() as db:
            barrier.wait()
            try:
                outcomes.append(service.ensure_import_source(writer, origin, db).id)
                db.commit()
            except core_exceptions.HealthDataSourceLimitError as err:
                outcomes.append(err)

    threads = [threading.Thread(target=ensure, args=writer) for writer in writers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    return outcomes


class TestAtOnce:
    @pytest.fixture
    def user(self, committed_sessions):
        with committed_sessions() as db:
            created = make_user(db)
            db.commit()
        return created

    def test_first_writes_of_one_app_create_one_source_and_one_audit_row(self, committed_sessions, user):
        outcomes = _race(committed_sessions, [(_app(user, _GADGETBRIDGE), None)] * 4)

        assert (len(outcomes), len(set(outcomes))) == (4, 1)
        with committed_sessions() as db:
            rows = jasil_audit_models.AuditLog
            created = sa.select(sa.func.count()).where(rows.action_id == "health.data_source.create")
            assert db.scalar(created) == 1

    def test_two_apps_that_want_the_last_place_get_it_once(self, committed_sessions, user):
        with committed_sessions() as db:
            for _ in range(_LIMIT - 1):
                make_client_source(db, user.id)
            db.commit()

        outcomes = _race(committed_sessions, [(_app(user, _GADGETBRIDGE), origin) for origin in (_WATCH, _RING)])

        refused = [outcome for outcome in outcomes if isinstance(outcome, core_exceptions.HealthDataSourceLimitError)]
        assert (len(outcomes), len(refused)) == (2, 1)
        with committed_sessions() as db:
            assert crud.count_client_sources(user.id, db) == _LIMIT


class TestArchive:
    def test_an_apps_source_is_restored_into_the_users_own_of_that_app_and_origin(self, db, user):
        writer = _app(user, _GADGETBRIDGE)
        source = service.ensure_import_source(writer, _WATCH, db)
        archived = [record.model_dump(mode="json") for record in service.export_profile_records(user.id, db)]
        other = make_user(db)
        theirs = service.ensure_import_source(_app(other, _GADGETBRIDGE), _WATCH, db)
        ids = {}

        service.restore_profile_records(archived, other.id, ids, db)

        assert ids["health_data_sources"][source.id] == theirs.id
        third = make_user(db)
        service.restore_profile_records(archived, third.id, ids, db)
        copy = crud.get(third.id, ids["health_data_sources"][source.id], db)
        assert (copy.app_id, copy.origin_app, copy.origin_name) == (_GADGETBRIDGE, "com.example.watch", "Watch")
