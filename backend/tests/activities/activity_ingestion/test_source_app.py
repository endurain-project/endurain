"""An uploaded activity records the app that sent it, and the app it says it relayed the recording for."""

import uuid

import pytest
import sqlalchemy as sa

import core.config as core_config
import core.hashing as core_hashing
import modules.activities.activity.models as activity_models
import modules.activities.activity_ingestion.constants as ingestion_constants
import modules.auth.api_keys.constants as api_keys_constants
import modules.auth.sessions.models as sessions_models
from tests._factories.api_keys import key_client, make_api_key
from tests._factories.garmin import activity_gpx, zip_of
from tests._factories.ingestion import all_jobs, fit_file
from tests._factories.reprocess import TRIATHLON

_API = core_config.ROOT_PATH
_APP = ("org.example.never-heard-of", "Never Heard Of")
_ORIGIN = {"origin_app": "com.sec.android.app.shealth", "origin_name": "Samsung Health"}


@pytest.fixture
def me(make_signed_in):
    """A signed-in regular user."""
    return make_signed_in()


def _name_app(sessions, user, app_id: str | None, app_name: str | None) -> None:
    """Make the user's session one that an app signed in with."""
    with sessions() as db:
        db.execute(
            sa.update(sessions_models.UsersSessions)
            .where(sessions_models.UsersSessions.id == user.session_id)
            .values(app_id=app_id, app_name=app_name)
        )
        db.commit()


def _upload(client, content: bytes | None = None, *, name: str = "ride.gpx", key: str | None = None, **query: str):
    return client.post(
        f"{_API}/activities/upload",
        params=query,
        files={"file": (name, content or activity_gpx())},
        headers={"Idempotency-Key": f'"{key}"'} if key else {},
    )


def _sources(sessions, user_id: uuid.UUID) -> list[tuple[str | None, ...]]:
    columns = activity_models.ActivitySource
    with sessions() as db:
        return [
            tuple(row)
            for row in db.execute(
                sa.select(columns.app_id, columns.app_name, columns.origin_app, columns.origin_name).where(
                    columns.user_id == user_id
                )
            )
        ]


class TestWhoSentIt:
    def test_an_app_the_code_does_not_know_and_the_app_it_relayed(self, me, pool, committed_sessions):
        _name_app(committed_sessions, me, *_APP)

        assert _upload(me.client, **_ORIGIN).status_code == 202
        pool.drain()

        assert _sources(committed_sessions, me.user.id) == [(*_APP, *_ORIGIN.values())]

    def test_the_web_app(self, me, pool, committed_sessions):
        _name_app(committed_sessions, me, "com.endurain.web", None)

        _upload(me.client)
        pool.drain()

        assert _sources(committed_sessions, me.user.id) == [("com.endurain.web", None, None, None)]

    def test_a_session_that_names_no_app(self, me, pool, committed_sessions):
        _name_app(committed_sessions, me, None, None)

        _upload(me.client)
        pool.drain()

        assert _sources(committed_sessions, me.user.id) == [(None, None, None, None)]

    def test_an_api_key_is_labelled_with_its_name(self, app, me, pool, committed_sessions):
        with committed_sessions() as db:
            key, raw_key = make_api_key(
                db, me.user, scopes=[api_keys_constants.ApiKeyScope.ACTIVITIES_UPLOAD], name="My script"
            )
            db.commit()

        assert _upload(key_client(app, me.user, key, raw_key).client).status_code == 202
        pool.drain()

        assert _sources(committed_sessions, me.user.id) == [(None, "My script", None, None)]

    def test_the_parent_and_the_legs_of_a_multisport_file_carry_the_app(self, me, pool, committed_sessions):
        _name_app(committed_sessions, me, *_APP)

        _upload(me.client, TRIATHLON.read_bytes(), name="race.fit")
        pool.drain()

        sources = _sources(committed_sessions, me.user.id)
        assert len(sources) > 1
        assert set(sources) == {(*_APP, None, None)}

    def test_the_same_file_sent_by_another_app_keeps_the_first(self, me, pool, committed_sessions):
        _name_app(committed_sessions, me, *_APP)
        _upload(me.client)
        pool.drain()
        _name_app(committed_sessions, me, "org.example.other", None)

        _upload(me.client)
        pool.drain()

        assert _sources(committed_sessions, me.user.id) == [(*_APP, None, None)]

    def test_an_activity_entered_by_hand_records_the_app(self, me, committed_sessions):
        _name_app(committed_sessions, me, *_APP)

        created = me.client.post(
            f"{_API}/activities",
            json={
                "name": "Morning run",
                "activity_type": "run",
                "start_time": "2026-03-10T07:10:00Z",
                "timezone": "UTC",
                "duration_seconds": 1800,
            },
        )

        assert created.status_code == 201, created.text
        assert _sources(committed_sessions, me.user.id) == [(*_APP, None, None)]

    def test_a_bulk_import_records_no_app(self, me, pool, committed_sessions):
        _name_app(committed_sessions, me, *_APP)

        response = me.client.post(
            f"{_API}/activities/bulk-import",
            files={"file": ("export.zip", zip_of({"ride.gpx": activity_gpx()}), "application/zip")},
        )
        assert response.status_code == 202, response.text
        pool.drain()

        assert _sources(committed_sessions, me.user.id) == [(None, None, None, None)]


class TestWhatARequestMaySay:
    @pytest.mark.parametrize(
        ("query", "refused"),
        [
            ({"origin_name": "Samsung Health"}, "origin_name"),
            ({"origin_app": "shealth"}, "origin_app"),
            ({"origin_app": "com.example app"}, "origin_app"),
            ({"origin_app": "com." + "a" * 252}, "origin_app"),
            ({"origin_app": "com.example.app", "origin_name": "a" * 101}, "origin_name"),
            ({"origin_app": "com.example.app", "origin_name": "a\u202eb"}, "origin_name"),
        ],
    )
    def test_a_malformed_origin_is_refused_and_queues_nothing(self, me, committed_sessions, query, refused):
        response = _upload(me.client, **query)

        assert response.status_code == 422
        assert [error["field"] for error in response.json()["errors"]] == [f"query.{refused}"]
        assert all_jobs(committed_sessions) == []

    def test_the_app_is_never_read_from_the_request(self, me, pool, committed_sessions):
        _name_app(committed_sessions, me, *_APP)

        _upload(me.client, app_id="org.example.fake", app_name="Fake")
        pool.drain()

        assert _sources(committed_sessions, me.user.id) == [(*_APP, None, None)]


class TestARepeatWithAKey:
    @pytest.fixture(autouse=True)
    def _durable(self, durable_jobs):
        """Nothing runs the jobs, so a repeated request leaves a trace in the rows."""

    def test_the_origin_is_not_compared_and_the_first_one_is_kept(self, me, committed_sessions):
        first = _upload(me.client, key="k-1", **_ORIGIN)

        same = _upload(me.client, key="k-1", **_ORIGIN)
        renamed = _upload(me.client, key="k-1", origin_app=_ORIGIN["origin_app"], origin_name="Other")
        without = _upload(me.client, key="k-1")

        assert [repeat.status_code for repeat in (same, renamed, without)] == [202, 202, 202]
        assert {repeat.json()["id"] for repeat in (same, renamed, without)} == {first.json()["id"]}
        [job] = all_jobs(committed_sessions)
        assert (job.origin_app, job.origin_name) == (_ORIGIN["origin_app"], _ORIGIN["origin_name"])

    def test_an_origin_named_only_by_the_repeat_is_not_recorded(self, me, committed_sessions):
        first = _upload(me.client, key="k-2")

        repeat = _upload(me.client, key="k-2", **_ORIGIN)

        assert (repeat.status_code, repeat.json()["id"]) == (202, first.json()["id"])
        [job] = all_jobs(committed_sessions)
        assert (job.origin_app, job.origin_name) == (None, None)

    def test_another_file_is_refused_whatever_the_origin(self, me, committed_sessions):
        _upload(me.client, key="k-4", **_ORIGIN)

        other = _upload(me.client, activity_gpx(sport="running"), key="k-4", **_ORIGIN)

        assert other.status_code == 422
        assert other.json()["type"] == "urn:endurain:error:idempotency-key-reused"
        assert len(all_jobs(committed_sessions)) == 1

    @pytest.mark.parametrize("origin", [{}, _ORIGIN])
    def test_the_fingerprint_is_the_hash_of_the_file(self, me, committed_sessions, origin):
        _upload(me.client, key="k-5", **origin)

        [job] = all_jobs(committed_sessions)
        assert job.request_fingerprint == core_hashing.sha256_hex(activity_gpx())

    def test_the_app_is_not_part_of_the_request(self, me, committed_sessions):
        _name_app(committed_sessions, me, *_APP)
        first = _upload(me.client, key="k-3")
        _name_app(committed_sessions, me, "org.example.other", None)

        repeat = _upload(me.client, key="k-3")

        assert repeat.json()["id"] == first.json()["id"]
        [job] = all_jobs(committed_sessions)
        assert job.kind == ingestion_constants.IngestionJobKind.UPLOAD
        assert (job.app_id, job.app_name) == _APP


class TestThePrimarySource:
    @pytest.mark.parametrize("fit_first", [True, False])
    def test_it_is_the_better_recording_in_either_order(self, me, pool, fit_first):
        files = {"ride.fit": fit_file(), "ride.gpx": activity_gpx(sport="running")}
        for name in sorted(files, reverse=not fit_first):
            _upload(me.client, files[name], name=name)
            pool.drain()

        [activity] = me.client.get(f"{_API}/activities").json()["items"]
        sources = me.client.get(f"{_API}/activities/{activity['id']}").json()["sources"]

        assert len(sources) == 2
        fit_position = 0 if fit_first else 1
        assert [source["is_primary"] for source in sources] == [index == fit_position for index in range(2)]
