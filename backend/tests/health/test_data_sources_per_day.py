"""Several sources' records of one day, over HTTP: each keeps its own and the user's order picks the day's value."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

import pytest
import sqlalchemy as sa
from jasil.audit.models import AuditLog

import core.config as core_config
import core.timezone as core_timezone
import modules.auth.api_keys.constants as api_keys_constants
import modules.health.health_data_sources.crud as health_data_sources_crud
import modules.health.health_sleep.contracts as health_sleep_contracts
import modules.health.health_sleep.service as health_sleep_service
import modules.health.health_steps.contracts as health_steps_contracts
import modules.health.health_steps.service as health_steps_service
import modules.health.health_water.contracts as health_water_contracts
import modules.health.health_water.service as health_water_service
import modules.health.health_weight.contracts as health_weight_contracts
import modules.health.health_weight.service as health_weight_service
from tests._factories.api_keys import key_client, make_api_key
from tests._factories.users import make_user

_HEALTH = f"{core_config.ROOT_PATH}/health"
_DAY = date(2025, 3, 10)


@dataclass(frozen=True)
class _Kind:
    """A metric a user has one record of per day and data source."""

    name: str
    #: The field that holds the day's value.
    field: str
    record: Callable
    upsert: Callable

    @property
    def url(self) -> str:
        return f"{_HEALTH}/{self.name}"

    def body(self, value: int, day: date = _DAY) -> dict:
        return {"date": day.isoformat(), self.field: value}


_KINDS = [
    _Kind("steps", "steps", health_steps_contracts.HealthStepsImport, health_steps_service.stage_upsert_health_steps),
    _Kind(
        "weight",
        "weight_kg",
        health_weight_contracts.HealthWeightImport,
        health_weight_service.stage_upsert_health_weight,
    ),
    _Kind(
        "water", "amount_ml", health_water_contracts.HealthWaterImport, health_water_service.stage_upsert_health_water
    ),
    _Kind(
        "sleep",
        "total_sleep_seconds",
        health_sleep_contracts.HealthSleepImport,
        health_sleep_service.stage_upsert_health_sleep,
    ),
]


@pytest.fixture(params=_KINDS, ids=lambda kind: kind.name)
def kind(request):
    return request.param


@pytest.fixture
def user(committed_sessions):
    with committed_sessions() as db:
        created = make_user(db, timezone="UTC")
        db.commit()
    return created


@pytest.fixture
def me(sign_in, user):
    """The user's web session."""
    return sign_in(user).client


@pytest.fixture
def make_bridge(app, committed_sessions, user):
    """Return a function that makes a client of the application with an API key of the user."""

    def make():
        scopes = [api_keys_constants.ApiKeyScope.HEALTH_READ, api_keys_constants.ApiKeyScope.HEALTH_WRITE]
        with committed_sessions() as db:
            key, raw = make_api_key(db, user, scopes=scopes)
            db.commit()
        return key_client(app, user, key, raw)

    return make


@pytest.fixture
def garmin(committed_sessions, user, kind):
    """Return a function that stores a day's record the way the Garmin Connect sync does."""

    def store(value, day=_DAY):
        with committed_sessions() as db:
            record = kind.upsert(user.id, kind.record.model_validate({**kind.body(value, day), "source": "garmin"}), db)
            db.commit()
        return record

    return store


def _days(kind, client, **params):
    items = client.get(f"{kind.url}/days", params=params).json()["items"]
    return [(item["date"], [(record["source"], record[kind.field]) for record in item["records"]]) for item in items]


def _put_first(kind, client, record):
    """Put a record's data source first in the order for its metric."""
    current = client.get(f"{_HEALTH}/data-sources/priorities/{kind.name}")
    response = client.put(
        f"{_HEALTH}/data-sources/priorities/{kind.name}",
        json={"data_source_ids": [str(record.data_source_id)]},
        headers={"If-Match": current.headers["ETag"]},
    )
    assert response.status_code == 200


class TestTwoSourcesOnOneDay:
    def test_a_manual_and_a_garmin_count_are_both_kept(self, kind, me, garmin):
        assert me.post(kind.url, json=kind.body(40)).status_code == 201

        garmin(60)
        garmin(65)

        assert _days(kind, me) == [("2025-03-10", [("manual", 40), ("garmin", 65)])]
        listed = me.get(kind.url).json()
        assert (listed["total"], {item["date"] for item in listed["items"]}) == (2, {"2025-03-10"})

    def test_the_users_order_picks_the_days_value_in_the_list_the_chart_and_the_dashboard(self, kind, me, garmin):
        today = core_timezone.today_in("UTC")
        me.post(kind.url, json=kind.body(40, today))
        record = garmin(60, today)

        def values():
            chart = me.get(f"{kind.url}/chart", params={"interval": "last_7_days"}).json()["points"]
            dashboard = me.get(f"{_HEALTH}/stats/daily").json()[kind.name][kind.field]
            return _days(kind, me)[0][1][0][1], [point["value"] for point in chart], dashboard

        assert values() == (40, [40], 40)

        _put_first(kind, me, record)

        assert values() == (60, [60], 60)

    def test_a_chart_bucket_averages_one_value_per_day(self, kind, me, garmin):
        me.post(kind.url, json=kind.body(40))
        garmin(60)
        garmin(80, date(2025, 3, 11))

        points = me.get(f"{kind.url}/chart", params={"start_date": "2010-01-01", "end_date": "2025-12-31"}).json()[
            "points"
        ]

        assert [point["value"] for point in points] == [40, 80]

    def test_days_are_paged_by_day_and_bounded(self, kind, me, garmin):
        for day in (1, 2, 3):
            me.post(kind.url, json=kind.body(day, date(2025, 3, day)))
            garmin(day * 10, date(2025, 3, day))

        page = me.get(f"{kind.url}/days", params={"page_number": 1, "num_records": 2}).json()

        assert (page["total"], page["next"], [item["date"] for item in page["items"]]) == (
            3,
            2,
            ["2025-03-03", "2025-03-02"],
        )
        assert _days(kind, me, page_number=2, num_records=2) == [("2025-03-01", [("manual", 1), ("garmin", 10)])]
        assert [day for day, _ in _days(kind, me, start_date="2025-03-02", end_date="2025-03-02")] == ["2025-03-02"]

    def test_each_record_of_a_day_is_on_exactly_one_page_of_the_flat_list(self, kind, me, make_bridge, garmin):
        me.post(kind.url, json=kind.body(40))
        garmin(60)
        for _ in range(3):
            make_bridge().client.post(kind.url, json=kind.body(40))

        pages = [
            me.get(kind.url, params={"page_number": number, "num_records": 1}).json()["items"] for number in range(1, 6)
        ]

        assert len({item["id"] for page in pages for item in page}) == 5

    def test_another_users_days_are_not_listed(self, kind, me, sign_in, committed_sessions):
        me.post(kind.url, json=kind.body(40))
        with committed_sessions() as db:
            other = make_user(db, timezone="UTC")
            db.commit()

        assert _days(kind, sign_in(other).client) == []


class TestApiKey:
    def test_a_key_writes_with_a_source_of_its_own_which_is_audited(
        self, kind, me, make_bridge, committed_sessions, user
    ):
        bridge = make_bridge()

        created = bridge.client.post(kind.url, json=kind.body(40))

        assert (created.status_code, created.json()["source"]) == (201, "client")
        with committed_sessions() as db:
            source = health_data_sources_crud.find_by_api_key(user.id, bridge.key.id, db)
            rows = db.scalars(sa.select(AuditLog).where(AuditLog.action_id == "health.data_source.create")).all()
            assert created.json()["data_source_id"] == str(source.id)
            assert [(row.target_id, row.target_owner_id) for row in rows] == [(str(source.id), str(user.id))]
        assert bridge.client.post(kind.url, json=kind.body(40)).status_code == 409
        assert me.post(kind.url, json=kind.body(40)).status_code == 201
        assert make_bridge().client.post(kind.url, json=kind.body(40)).status_code == 201

    def test_a_refused_first_write_leaves_no_source(self, kind, make_bridge, committed_sessions, user):
        bridge = make_bridge()

        future = core_timezone.today_in("UTC") + timedelta(days=1)

        assert bridge.client.post(kind.url, json=kind.body(1, future)).status_code == 400

        with committed_sessions() as db:
            assert health_data_sources_crud.find_by_api_key(user.id, bridge.key.id, db) is None


class TestEditingAnotherSource:
    @staticmethod
    def _patch(kind, client, record_id, body=None):
        return client.patch(f"{kind.url}/{record_id}", json=body or {kind.field: 1}, headers={"If-Match": '"1"'})

    def test_a_session_cannot_edit_a_garmin_record_but_can_delete_it(self, kind, me, garmin):
        record = garmin(60)

        refused = self._patch(kind, me, record.id)

        assert refused.status_code == 403
        assert "another data source" in refused.json()["detail"]
        assert _days(kind, me) == [("2025-03-10", [("garmin", 60)])]
        assert me.delete(f"{kind.url}/{record.id}", headers={"If-Match": '"1"'}).status_code == 204
        assert _days(kind, me) == []

    def test_a_key_edits_its_own_record_only(self, kind, me, make_bridge):
        bridge, second = make_bridge(), make_bridge()
        manual = me.post(kind.url, json=kind.body(40)).json()["id"]
        assert self._patch(kind, bridge.client, manual).status_code == 403
        own = bridge.client.post(kind.url, json=kind.body(40)).json()["id"]

        assert self._patch(kind, second.client, own).status_code == 403
        assert self._patch(kind, me, own).status_code == 403
        edited = self._patch(kind, bridge.client, own)

        assert (edited.status_code, edited.json()[kind.field], edited.json()["source"]) == (200, 1, "client")

    def test_a_record_moves_onto_a_day_only_another_source_has(self, kind, me, garmin):
        garmin(60, date(2025, 3, 11))
        record = me.post(kind.url, json=kind.body(40)).json()["id"]

        assert self._patch(kind, me, record, {"date": "2025-03-11"}).status_code == 200
