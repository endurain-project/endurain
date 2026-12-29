"""A bulk import needs the scopes for everything its source writes, to start it, read what it did and undo it."""

import uuid

import pytest
from sqlalchemy import func, select

import core.config as core_config
import modules.activities.activity_ingestion.constants as ingestion_constants
import modules.activities.activity_ingestion.models as ingestion_models
import modules.activities.activity_ingestion.provider_registry as provider_registry
import modules.auth.api_keys.constants as api_keys_constants
import modules.integrations.garmin.integration_service as garmin_integration
import modules.integrations.strava.integration_service as strava_integration
from tests._factories.api_keys import key_client, make_api_key
from tests._factories.ingestion import stage_job
from tests._factories.users import make_user

_BULK = f"{core_config.ROOT_PATH}/activities/bulk-import"
_Scope = api_keys_constants.ApiKeyScope
_GEARS, _HEALTH = _Scope.GEARS_WRITE, _Scope.HEALTH_WRITE

#: What each source writes besides activities.
_WRITES = {"generic": (), "strava": (_GEARS,), "garmin": (_GEARS, _HEALTH)}
_NEEDED = [
    pytest.param(source, scope, id=f"{source}-{scope}") for source, scopes in _WRITES.items() for scope in scopes
]
_IMPORT_ROUTES = [("GET", ""), ("GET", "/items"), ("POST", "/undo")]


@pytest.fixture(autouse=True)
def _providers():
    provider_registry.clear()
    garmin_integration.register_activity_provider()
    strava_integration.register_activity_provider()
    yield
    provider_registry.clear()


@pytest.fixture
def user(committed_sessions):
    with committed_sessions() as db:
        user = make_user(db)
        db.commit()
    return user


@pytest.fixture
def client_with(app, user, committed_sessions):
    """Return a client that holds ``activities:write`` and the given scopes."""

    def client(*scopes: api_keys_constants.ApiKeyScope):
        with committed_sessions() as db:
            key, raw_key = make_api_key(db, user, scopes=[_Scope.ACTIVITIES_WRITE, *scopes])
            db.commit()
        return key_client(app, user, key, raw_key).client

    return client


def _start(client, source: str, route: str):
    # A name the import refuses, so a request that passes the scope check ends as a 400 and starts nothing.
    files = {"file": ("export.txt", b"x")} if route == "" else None
    return client.post(f"{_BULK}{route}", params={"source": source}, files=files)


def _finished(sessions, user_id, source: str | None) -> uuid.UUID:
    with sessions() as db:
        kind = ingestion_constants.IngestionJobKind.BULK_IMPORT
        job_id = stage_job(db, user_id, kind=kind, status="completed", import_source=source).id
        db.commit()
    return job_id


def _without(source: str, missing: api_keys_constants.ApiKeyScope) -> list[api_keys_constants.ApiKeyScope]:
    return [scope for scope in _WRITES[source] if scope != missing]


@pytest.mark.parametrize("route", ["", "/folder"])
@pytest.mark.parametrize(("source", "missing"), _NEEDED)
def test_an_import_that_writes_more_than_activities_is_refused_without_the_scope(
    client_with, committed_sessions, source, missing, route
):
    response = _start(client_with(*_without(source, missing)), source, route)

    assert (response.status_code, response.json()["missing_scopes"]) == (403, [missing.value])
    with committed_sessions() as db:
        assert db.scalar(select(func.count()).select_from(ingestion_models.ActivityIngestionJob)) == 0


@pytest.mark.parametrize("route", ["", "/folder"])
@pytest.mark.parametrize("source", _WRITES)
def test_the_scopes_of_a_source_are_enough_to_start_its_import(client_with, source, route):
    assert _start(client_with(*_WRITES[source]), source, route).status_code == 400


@pytest.mark.parametrize(("method", "path"), _IMPORT_ROUTES)
@pytest.mark.parametrize(("source", "missing"), _NEEDED)
def test_reading_and_undoing_an_import_needs_the_scopes_its_source_needs(
    client_with, user, committed_sessions, source, missing, method, path
):
    job_id = _finished(committed_sessions, user.id, source)

    refused = client_with(*_without(source, missing)).request(method, f"{_BULK}/{job_id}{path}")
    allowed = client_with(*_WRITES[source]).request(method, f"{_BULK}/{job_id}{path}")

    assert (refused.status_code, refused.json()["missing_scopes"]) == (403, [missing.value])
    assert allowed.is_success, allowed.text


@pytest.mark.parametrize("source", ["generic", None])
def test_an_import_of_plain_files_is_undone_with_the_activities_scope_alone(
    client_with, user, committed_sessions, source
):
    job_id = _finished(committed_sessions, user.id, source)

    assert client_with().post(f"{_BULK}/{job_id}/undo").status_code == 202


@pytest.mark.parametrize(("method", "path"), _IMPORT_ROUTES)
def test_another_users_import_is_not_found_whatever_the_scopes(client_with, committed_sessions, method, path):
    with committed_sessions() as db:
        stranger = make_user(db)
        db.commit()
    job_id = _finished(committed_sessions, stranger.id, "garmin")

    assert client_with().request(method, f"{_BULK}/{job_id}{path}").status_code == 404
