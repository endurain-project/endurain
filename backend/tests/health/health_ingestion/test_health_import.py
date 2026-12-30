"""``POST /health/import`` through the production application: who may send a batch, and what it stores."""

import threading
from datetime import date, timedelta

import pytest
import sqlalchemy as sa

import core.config as core_config
import core.sync_runner as core_sync_runner
import core.timezone as core_timezone
import modules.auth.api_keys.constants as api_keys_constants
import modules.auth.sessions.models as sessions_models
import modules.health.health_data_sources.constants as sources_constants
import modules.health.health_data_sources.models as sources_models
import modules.health.health_ingestion.contracts as contracts
import modules.health.health_ingestion.sync_service as sync_service
import modules.health.health_sleep.contracts as sleep_contracts
import modules.health.health_sleep.models as sleep_models
import modules.health.health_steps.contracts as steps_contracts
import modules.health.health_steps.models as steps_models
import modules.health.health_water.contracts as water_contracts
import modules.health.health_water.models as water_models
import modules.health.health_weight.contracts as weight_contracts
import modules.health.health_weight.models as weight_models
from tests._factories.api_keys import key_client, make_api_key
from tests._factories.health import make_client_source
from tests._factories.users import limit_account, make_user
from tests.health.health_ingestion.conftest import PROVIDER

_URL = f"{core_config.ROOT_PATH}/health/import"
_HEALTH = f"{core_config.ROOT_PATH}/health"
_BRIDGE = "nodomain.freeyourgadget.gadgetbridge"
_WATCH = {"origin_app": "com.example.watch", "origin_name": "Watch"}
_DAY = "2026-01-01"
_MODELS = {
    "sleep": sleep_models.HealthSleep,
    "steps": steps_models.HealthSteps,
    "weight": weight_models.HealthWeight,
    "water": water_models.HealthWater,
}
_NIGHT = {
    "date": _DAY,
    "total_sleep_seconds": 28800,
    "deep_sleep_seconds": 7200,
    "light_sleep_seconds": 14400,
    "rem_sleep_seconds": 7200,
    "sleep_start_time_gmt": "2025-12-31T23:00:00Z",
    "sleep_end_time_gmt": "2026-01-01T07:00:00Z",
    "sleep_start_time_local": "2026-01-01T00:00:00",
    "sleep_end_time_local": "2026-01-01T08:00:00",
    "avg_spo2_percent": 95.7,
    "overnight_hrv_sdnn_ms": 61.5,
    "resting_heart_rate": 48,
    "sleep_score_overall": 77,
    "sleep_stages": [{"stage_type": "deep", "duration_seconds": 7200}],
}
_FULL = {
    "sleep": [_NIGHT],
    "steps": [{"date": _DAY, "steps": 9000}],
    "weight": [{"date": _DAY, "weight_kg": 75.0, "body_fat_percent": 18.5}],
    "water": [{"date": _DAY, "amount_ml": 900}],
}


def _steps(day: str | date = _DAY, steps: int = 9000) -> dict:
    return {"steps": [{"date": str(day), "steps": steps}]}


def _today() -> date:
    return core_timezone.today_in(core_timezone.or_default("UTC"))


@pytest.fixture
def user(committed_sessions):
    with committed_sessions() as db:
        created = make_user(db, timezone="UTC")
        db.commit()
    return created


@pytest.fixture
def as_app(sign_in, committed_sessions, user):
    """Return a function that signs the user in with an app and returns the client."""

    def signed_in(app_id: str | None = _BRIDGE, of=user):
        me = sign_in(of)
        with committed_sessions() as db:
            session = sessions_models.UsersSessions
            db.execute(
                sa.update(session).where(session.id == me.session_id).values(app_id=app_id, app_name="Gadgetbridge")
            )
            db.commit()
        return me.client

    return signed_in


@pytest.fixture
def key(app, committed_sessions, user):
    """A client that writes with an API key of the user."""
    with committed_sessions() as db:
        scopes = [api_keys_constants.ApiKeyScope.HEALTH_WRITE]
        stored, raw = make_api_key(db, user, scopes=scopes, name="Bridge key")
        db.commit()
    return key_client(app, user, stored, raw).client


@pytest.fixture
def rows(committed_sessions):
    """Return a function that reads every stored record of a kind, oldest day first."""

    def read(kind: str) -> list:
        model = _MODELS[kind]
        with committed_sessions() as db:
            return list(db.scalars(sa.select(model).order_by(model.date, model.id)))

    return read


@pytest.fixture
def sources(committed_sessions):
    """Return a function that reads every data source of an app or an API key."""

    def read() -> list[sources_models.HealthDataSource]:
        model = sources_models.HealthDataSource
        with committed_sessions() as db:
            return list(db.scalars(sa.select(model).where(model.kind == "client").order_by(model.created_at)))

    return read


class TestWhoMaySend:
    @pytest.mark.parametrize("app_id", ["com.endurain.web", None])
    def test_the_web_app_and_a_session_that_names_no_app_are_refused(self, as_app, rows, app_id):
        response = as_app(app_id).post(_URL, json=_steps())

        assert response.status_code == 403
        assert response.json()["type"].endswith("app-identity-required")
        assert rows("steps") == []

    @pytest.mark.parametrize("app_id", ["com.endurain.endurain", _BRIDGE, "org.example.unknown"])
    def test_any_other_app_writes_as_a_source_named_after_it(self, as_app, rows, sources, app_id):
        response = as_app(app_id).post(_URL, json=_steps())

        assert response.status_code == 200, response.text
        [source] = sources()
        assert (source.app_id, source.origin_app, source.app_name) == (app_id, None, "Gadgetbridge")
        assert [(row.steps, row.source, row.data_source_id) for row in rows("steps")] == [(9000, "client", source.id)]

    def test_an_api_key_writes_as_its_own_source(self, key, rows, sources):
        assert key.post(_URL, json=_steps()).status_code == 200

        [source] = sources()
        assert (source.app_id, source.app_name, source.api_key_id is None) == (None, "Bridge key", False)
        assert rows("steps")[0].data_source_id == source.id

    def test_the_write_scope_is_required(self, app, committed_sessions, user):
        with committed_sessions() as db:
            stored, raw = make_api_key(db, user, scopes=[api_keys_constants.ApiKeyScope.HEALTH_READ])
            db.commit()

        assert key_client(app, user, stored, raw).client.post(_URL, json=_steps()).status_code == 403

    def test_sessions_of_one_app_share_its_source(self, as_app, rows, sources):
        for day in (1, 2, 3):
            assert as_app().post(_URL, json=_steps(f"2026-01-0{day}")).status_code == 200

        assert len(sources()) == 1
        assert len(rows("steps")) == 3

    def test_every_version_of_gadgetbridge_shares_one_source(self, as_app, rows, sources):
        versions = [f"{_BRIDGE}.nightly", _BRIDGE, "com.espruino.gadgetbridge.banglejs"]
        for day, app_id in enumerate(versions, start=1):
            assert as_app(app_id).post(_URL, json=_steps(f"2026-01-0{day}")).status_code == 200

        [source] = sources()
        assert source.app_id == _BRIDGE
        assert {row.data_source_id for row in rows("steps")} == {source.id}

    def test_two_origins_keep_their_own_record_of_a_day(self, as_app, rows, sources):
        client = as_app()

        client.post(_URL, json={**_steps(steps=1000), **_WATCH})
        client.post(_URL, json={**_steps(steps=2000), "origin_app": "com.example.ring"})

        origins = {source.id: (source.origin_app, source.origin_name) for source in sources()}
        assert {origins[row.data_source_id]: row.steps for row in rows("steps")} == {
            ("com.example.watch", "Watch"): 1000,
            ("com.example.ring", None): 2000,
        }

    def test_first_writes_at_once_create_one_source(self, as_app, rows, sources):
        clients = [as_app(), as_app()]
        barrier = threading.Barrier(len(clients))
        codes: list[int] = []

        def send(client, day: str) -> None:
            barrier.wait(10)
            codes.append(client.post(_URL, json=_steps(day)).status_code)

        threads = [
            threading.Thread(target=send, args=(client, f"2026-01-0{number}"))
            for number, client in enumerate(clients, start=1)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)

        assert codes == [200, 200]
        assert (len(sources()), len(rows("steps"))) == (1, 2)

    def test_one_source_too_many_is_refused_and_stores_nothing(self, as_app, committed_sessions, user, rows):
        with committed_sessions() as db:
            for _ in range(sources_constants.MAX_CLIENT_SOURCES_PER_USER):
                make_client_source(db, user.id)
            db.commit()

        response = as_app().post(_URL, json=_steps())

        assert response.status_code == 409
        assert response.json()["type"].endswith("health-data-source-limit")
        assert rows("steps") == []


class TestWhatIsStored:
    def test_a_batch_answers_with_counts_and_none_of_its_values(self, as_app):
        body = as_app().post(_URL, json=_FULL).json()

        assert body == {kind: {"created": 1, "updated": 0, "unchanged": 0} for kind in _MODELS}

    def test_sending_a_batch_again_changes_nothing(self, as_app, rows):
        client = as_app()
        client.post(_URL, json=_FULL)

        body = client.post(_URL, json=_FULL).json()

        assert body == {kind: {"created": 0, "updated": 0, "unchanged": 1} for kind in _MODELS}
        assert {row.version for kind in _MODELS for row in rows(kind)} == {1}

    def test_the_last_batch_wins_and_a_field_it_leaves_out_keeps_its_value(self, as_app, rows):
        as_app().post(_URL, json=_FULL)

        body = as_app().post(_URL, json={"weight": [{"date": _DAY, "weight_kg": 74.0}]}).json()

        assert body["weight"] == {"created": 0, "updated": 1, "unchanged": 0}
        [weight] = rows("weight")
        assert (weight.weight_kg, weight.body_fat_percent, weight.version) == (74, 18.5, 2)

    @pytest.mark.parametrize(
        ("kind", "record"),
        [
            pytest.param("sleep", {"avg_spo2_percent": 95.25}, id="one-decimal"),
            pytest.param("sleep", {"overnight_hrv_ms": 61.45}, id="one-decimal-hrv"),
            pytest.param("weight", {"weight_kg": 75.125}, id="two-decimals"),
        ],
    )
    def test_a_value_halfway_between_two_stored_ones_sent_again_changes_nothing(self, as_app, rows, kind, record):
        client = as_app()
        batch = {kind: [{"date": _DAY, **record}]}
        client.post(_URL, json=batch)

        assert client.post(_URL, json=batch).json()[kind] == {"created": 0, "updated": 0, "unchanged": 1}
        assert [row.version for row in rows(kind)] == [1]

    def test_a_patch_with_the_etag_from_before_a_batch_is_refused(self, as_app, rows):
        client = as_app()
        client.post(_URL, json=_steps(steps=1000))
        [stored] = rows("steps")
        client.post(_URL, json=_steps(steps=2000))

        response = client.patch(f"{_HEALTH}/steps/{stored.id}", json={"steps": 3000}, headers={"If-Match": '"1"'})

        assert response.status_code == 412
        assert [row.steps for row in rows("steps")] == [2000]

    def test_what_the_user_typed_is_left_as_it_is(self, as_app, rows):
        as_app("com.endurain.web").post(f"{_HEALTH}/steps", json={"date": _DAY, "steps": 5})

        as_app().post(_URL, json=_steps())

        assert {(row.source, row.steps) for row in rows("steps")} == {("manual", 5), ("client", 9000)}

    def test_the_apps_sleep_score_is_kept_and_a_night_without_one_gets_endurains(self, as_app, rows):
        unscored = {name: value for name, value in _NIGHT.items() if name != "sleep_score_overall"}

        as_app().post(_URL, json={"sleep": [_NIGHT, {**unscored, "date": "2026-01-02"}]})

        first, second = rows("sleep")
        assert (first.sleep_score_overall, first.sleep_score_origin) == (77, "provider")
        assert (second.sleep_score_overall is not None, second.sleep_score_origin) == (True, "endurain")

    def test_a_provider_and_an_app_that_send_the_same_values_store_the_same(
        self, provider, linked, states, as_app, rows, user
    ):
        provider.batches[date.fromisoformat(_DAY)] = contracts.HealthBatch(
            sleep=[sleep_contracts.HealthSleepImport.model_validate(_NIGHT)],
            steps=[steps_contracts.HealthStepsImport.model_validate(_FULL["steps"][0])],
            weight=[weight_contracts.HealthWeightImport.model_validate(_FULL["weight"][0])],
            water=[water_contracts.HealthWaterImport.model_validate(_FULL["water"][0])],
        )
        day = date.fromisoformat(_DAY)
        job = states.begin(linked.id, f"{PROVIDER}.range", conflict="busy", start_date=day, end_date=day)
        sync_service.run_sync(
            sync_service._Payload(user_id=linked.id, job_id=job.id, provider=PROVIDER, start_date=day, end_date=day),
            states,
        )

        as_app().post(_URL, json=_FULL)

        identity = {"id", "user_id", "data_source_id", "source", "updated_at"}
        for kind, model in _MODELS.items():
            fields = [column.key for column in sa.inspect(model).column_attrs if column.key not in identity]
            theirs, own = (next(row for row in rows(kind) if row.user_id == owner) for owner in (linked.id, user.id))
            assert {name: getattr(theirs, name) for name in fields} == {name: getattr(own, name) for name in fields}


class TestRefusedBatches:
    @pytest.mark.parametrize(
        "body",
        [
            pytest.param({}, id="empty"),
            pytest.param({"steps": []}, id="no-record"),
            pytest.param({"steps": [{"steps": 1}]}, id="no-date"),
            pytest.param({"steps": [{"date": None, "steps": 1}]}, id="null-date"),
            pytest.param({"steps": [{"date": _DAY, "steps": 1}, {"date": _DAY, "steps": 2}]}, id="day-twice"),
            pytest.param({**_steps(), "origin_name": "Watch"}, id="origin-name-alone"),
            pytest.param({**_steps(), "origin_app": "watch"}, id="origin-app-malformed"),
            pytest.param({**_steps(), "source": "garmin"}, id="source"),
            pytest.param({**_steps(), "app_id": _BRIDGE}, id="app-id"),
            pytest.param({"sleep": [{"date": _DAY, "sleep_score_origin": "provider"}]}, id="score-origin"),
        ],
    )
    def test_a_body_that_does_not_fit_the_schema_is_a_validation_error(self, as_app, sources, body):
        assert as_app().post(_URL, json=body).status_code == 422
        assert sources() == []

    def test_a_batch_covers_at_most_thirty_one_days(self, as_app, rows):
        days = [date(2026, 1, 1) + timedelta(days=offset) for offset in range(32)]
        steps = [{"date": day.isoformat(), "steps": 1} for day in days]
        water = [{"date": days[-1].isoformat(), "amount_ml": 1}]
        client = as_app()

        assert client.post(_URL, json={"steps": steps}).status_code == 422
        assert client.post(_URL, json={"steps": steps[:31], "water": water}).status_code == 422
        assert client.post(_URL, json={"steps": steps[:31]}).status_code == 200
        assert len(rows("steps")) == 31

    def test_a_night_that_contradicts_itself_refuses_the_whole_batch_and_is_named(self, as_app, rows, sources):
        night = {**_NIGHT, "date": "2026-01-02", "total_sleep_seconds": 3600}

        response = as_app().post(_URL, json={**_FULL, "sleep": [_NIGHT, night]})

        assert response.status_code == 400
        assert "sleep record of 2026-01-02" in response.json()["detail"]
        assert response.json()["record"] == {"kind": "sleep", "date": "2026-01-02"}
        assert ([rows(kind) for kind in _MODELS], sources()) == ([[], [], [], []], [])

    @pytest.mark.parametrize(
        ("change", "unknown"),
        [
            pytest.param({"sleep_start_time_gmt": "2026-01-01T07:30:00Z"}, (), id="gmt"),
            pytest.param({"sleep_start_time_local": "2026-01-01T08:30:00"}, ("sleep_end_time_gmt",), id="local"),
        ],
    )
    @pytest.mark.parametrize("left_out", [(), ("total_sleep_seconds",), ("sleep_score_overall",)])
    def test_a_start_after_the_stored_end_is_refused_and_the_night_still_reads(
        self, as_app, rows, change, unknown, left_out
    ):
        left_out += unknown
        client = as_app()
        client.post(_URL, json={"sleep": [{name: _NIGHT[name] for name in _NIGHT if name not in left_out}]})

        response = client.post(_URL, json={"sleep": [{"date": _DAY, **change}]})

        assert response.status_code == 400
        assert f"sleep record of {_DAY}" in response.json()["detail"]
        assert response.json()["record"] == {"kind": "sleep", "date": _DAY}
        assert [row.version for row in rows("sleep")] == [1]
        assert client.get(f"{_HEALTH}/sleep").status_code == 200

    def test_a_night_across_time_zones_is_stored_and_changed(self, as_app, rows):
        client = as_app()
        times = {
            "sleep_start_time_gmt": "2026-01-01T09:00:00Z",
            "sleep_end_time_gmt": "2026-01-01T17:00:00Z",
            "sleep_start_time_local": "2026-01-01T18:00:00",
            "sleep_end_time_local": "2026-01-01T09:00:00",
        }

        stored = client.post(_URL, json={"sleep": [{**_NIGHT, **times}]})
        changed = client.post(_URL, json={"sleep": [{"date": _DAY, "awake_count": 4}]})

        assert (stored.status_code, changed.status_code) == (200, 200)
        assert [row.awake_count for row in rows("sleep")] == [4]
        assert client.get(f"{_HEALTH}/sleep").status_code == 200

    def test_a_day_in_the_future_refuses_the_whole_batch_and_is_named(self, as_app, rows):
        tomorrow = _today() + timedelta(days=1)
        batch = {**_steps(_today()), "water": [{"date": tomorrow.isoformat(), "amount_ml": 1}]}

        response = as_app().post(_URL, json=batch)

        assert response.status_code == 400
        assert response.json()["type"] == "urn:endurain:error:invalid-input"
        assert f"water record of {tomorrow}" in response.json()["detail"]
        assert response.json()["record"] == {"kind": "water", "date": tomorrow.isoformat()}
        assert rows("steps") == []


class TestAccountLimits:
    def test_a_day_before_the_first_open_one_is_stored_and_not_answered(self, as_app, committed_sessions, user, rows):
        limit_account(committed_sessions, user.id, bulk_import_allowed=True, health_detail_days=7)

        response = as_app().post(_URL, json=_steps("2020-01-01", steps=4321))

        assert response.status_code == 200
        assert "4321" not in response.text
        assert [row.steps for row in rows("steps")] == [4321]

    @pytest.mark.parametrize(("detail_days", "reach"), [(0, core_sync_runner.LIMITED_SYNC_DAYS), (7, 7), (90, 90)])
    def test_an_account_that_may_not_import_in_bulk_reaches_as_far_back_as_a_sync(
        self, as_app, committed_sessions, user, rows, detail_days, reach
    ):
        limit_account(committed_sessions, user.id, bulk_import_allowed=False, health_detail_days=detail_days)
        first = _today() - timedelta(days=reach)
        early = first - timedelta(days=1)
        client = as_app()

        refused = client.post(
            _URL, json={"steps": [{"date": str(first), "steps": 1}, {"date": str(early), "steps": 1}]}
        )

        assert refused.status_code == 400
        assert f"steps record of {early}" in refused.json()["detail"]
        assert refused.json()["record"] == {"kind": "steps", "date": early.isoformat()}
        assert rows("steps") == []
        assert client.post(_URL, json=_steps(first)).status_code == 200
