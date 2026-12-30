"""The data source routes, through the production application: scopes, versions and what the body may hold."""

import uuid

import pytest
import sqlalchemy as sa

import core.config as core_config
import modules.auth.api_keys.constants as api_keys_constants
import modules.health.health_data_sources.constants as constants
from tests._factories.api_keys import key_client, make_api_key
from tests._factories.health import make_client_source, make_health_steps
from tests._factories.users import make_user

_URL = f"{core_config.ROOT_PATH}/health/data-sources"
_PRIORITY = f"{_URL}/priorities/steps"


@pytest.fixture
def user(committed_sessions):
    with committed_sessions() as db:
        created = make_user(db, timezone="UTC")
        db.commit()
    return created


@pytest.fixture
def me(sign_in, user):
    return sign_in(user).client


@pytest.fixture
def client_source(committed_sessions, user):
    with committed_sessions() as db:
        source = make_client_source(db, user.id)
        db.commit()
    return source


class TestSources:
    def test_the_users_sources_are_listed_in_a_page(self, me, client_source, committed_sessions):
        with committed_sessions() as db:
            make_client_source(db, make_user(db).id)
            db.commit()

        body = me.get(_URL).json()

        assert (body["total"], body["page"], body["next"]) == (2, 1, None)
        assert {item["kind"] for item in body["items"]} == {"manual", "client"}
        assert set(body["items"][0]) == {
            "id",
            "kind",
            "provider",
            "name",
            "api_key_id",
            "app_id",
            "app_name",
            "origin_app",
            "origin_name",
            "created_at",
            "version",
            "updated_at",
        }

    def test_a_page_holds_its_slice(self, me, client_source):
        first = me.get(_URL, params={"num_records": 1}).json()

        assert (len(first["items"]), first["total"], first["next"]) == (1, 2, 2)

    def test_a_source_is_read_with_its_etag_and_renamed_with_it(self, me, client_source):
        read = me.get(f"{_URL}/{client_source.id}")
        assert (read.status_code, read.headers["ETag"]) == (200, '"1"')

        renamed = me.patch(f"{_URL}/{client_source.id}", json={"name": "Watch"}, headers={"If-Match": '"1"'})

        assert (renamed.status_code, renamed.headers["ETag"], renamed.json()["name"]) == (200, '"2"', "Watch")

    def test_the_edit_needs_a_current_version(self, me, client_source):
        url = f"{_URL}/{client_source.id}"

        assert me.patch(url, json={"name": "Watch"}).status_code == 428
        assert me.patch(url, json={"name": "Watch"}, headers={"If-Match": '"9"'}).status_code == 412

    @pytest.mark.parametrize(
        "body", [{"name": " "}, {"name": "x" * 101}, {"kind": "manual"}, {"version": 2}, {"api_key_id": "x"}]
    )
    def test_a_body_the_schema_refuses_is_422(self, me, client_source, body):
        response = me.patch(f"{_URL}/{client_source.id}", json=body, headers={"If-Match": '"1"'})

        assert response.status_code == 422

    def test_a_key_that_is_not_the_users_is_400(self, me, client_source):
        response = me.patch(
            f"{_URL}/{client_source.id}", json={"api_key_id": str(uuid.uuid4())}, headers={"If-Match": '"1"'}
        )

        assert response.status_code == 400

    def test_a_key_without_the_health_scopes_reaches_no_source(self, app, committed_sessions, user, client_source):
        with committed_sessions() as db:
            key, raw = make_api_key(db, user, scopes=[api_keys_constants.ApiKeyScope.ACTIVITIES_READ])
            db.commit()
        client = key_client(app, user, key, raw).client

        assert client.get(_URL).status_code == 403
        assert client.put(_PRIORITY, json={"data_source_ids": []}, headers={"If-Match": '"1"'}).status_code == 403


class TestPriorities:
    def test_there_is_one_order_per_metric_with_every_source(self, me, client_source):
        body = me.get(f"{_URL}/priorities").json()

        assert [item["metric"] for item in body["items"]] == [metric.value for metric in constants.HealthMetric]
        assert all(item["data_source_ids"][-1] == str(client_source.id) for item in body["items"])
        assert all(len(item["data_source_ids"]) == 2 for item in body["items"])

    def test_an_order_is_replaced_with_its_etag_and_read_back(self, me, client_source):
        read = me.get(_PRIORITY)
        assert read.headers["ETag"] == '"1"'
        wanted = list(reversed(read.json()["data_source_ids"]))

        replaced = me.put(_PRIORITY, json={"data_source_ids": wanted}, headers={"If-Match": '"1"'})

        assert (replaced.status_code, replaced.headers["ETag"]) == (200, '"2"')
        assert me.get(_PRIORITY).json() == {"metric": "steps", "data_source_ids": wanted, "version": 2}

    def test_the_replacement_needs_a_current_version(self, me):
        assert me.put(_PRIORITY, json={"data_source_ids": []}).status_code == 428
        assert me.put(_PRIORITY, json={"data_source_ids": []}, headers={"If-Match": '"9"'}).status_code == 412

    def test_an_unknown_source_is_400_and_a_repeated_one_422(self, me, client_source):
        headers = {"If-Match": '"1"'}
        twice = [str(client_source.id)] * 2

        assert me.put(_PRIORITY, json={"data_source_ids": [str(uuid.uuid4())]}, headers=headers).status_code == 400
        assert me.put(_PRIORITY, json={"data_source_ids": twice}, headers=headers).status_code == 422
        assert me.put(_PRIORITY, json={}, headers=headers).status_code == 422

    def test_an_unknown_metric_is_422(self, me):
        assert me.get(f"{_URL}/priorities/poop").status_code == 422


class TestUserDeletion:
    def test_a_user_with_records_from_a_source_can_be_deleted(self, committed_sessions, user):
        with committed_sessions() as db:
            make_health_steps(db, user.id)
            db.commit()
            db.execute(sa.text("DELETE FROM users WHERE id = :id"), {"id": user.id})
            db.commit()

            assert db.scalar(sa.text("SELECT count(*) FROM health_data_sources")) == 0
