"""Steps from several sources on one day, over HTTP: each keeps its count and the user's order picks the value."""

from datetime import date, timedelta

import pytest
import sqlalchemy as sa
from jasil.audit.models import AuditLog

import core.config as core_config
import core.timezone as core_timezone
import modules.auth.api_keys.constants as api_keys_constants
import modules.health.health_data_sources.crud as health_data_sources_crud
import modules.health.health_steps.contracts as health_steps_contracts
import modules.health.health_steps.integration_service as health_steps_integration
from tests._factories.api_keys import key_client, make_api_key
from tests._factories.users import make_user

_HEALTH = f"{core_config.ROOT_PATH}/health"
_URL = f"{_HEALTH}/steps"
_DAY = date(2025, 3, 10)
_BODY = {"date": _DAY.isoformat(), "steps": 4000}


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
def garmin(committed_sessions, user):
    """Return a function that stores a day's steps the way the Garmin Connect sync does."""

    def store(steps, day=_DAY):
        with committed_sessions() as db:
            record = health_steps_integration.upsert_health_steps(
                user.id, health_steps_contracts.HealthStepsImport(date=day, steps=steps, source="garmin"), db
            )
            db.commit()
        return record

    return store


def _days(client, **params):
    items = client.get(f"{_URL}/days", params=params).json()["items"]
    return [(item["date"], [(record["source"], record["steps"]) for record in item["records"]]) for item in items]


def _put_first(client, record):
    """Put a record's data source first in the order for steps."""
    current = client.get(f"{_HEALTH}/data-sources/priorities/steps")
    response = client.put(
        f"{_HEALTH}/data-sources/priorities/steps",
        json={"data_source_ids": [str(record.data_source_id)]},
        headers={"If-Match": current.headers["ETag"]},
    )
    assert response.status_code == 200


class TestTwoSourcesOnOneDay:
    def test_a_manual_and_a_garmin_count_are_both_kept(self, me, garmin):
        assert me.post(_URL, json=_BODY).status_code == 201

        garmin(6000)
        garmin(6500)

        assert _days(me) == [("2025-03-10", [("manual", 4000), ("garmin", 6500)])]
        listed = me.get(_URL).json()
        assert (listed["total"], {item["date"] for item in listed["items"]}) == (2, {"2025-03-10"})

    def test_the_users_order_picks_the_days_value_in_the_list_the_chart_and_the_dashboard(self, me, garmin):
        today = core_timezone.today_in("UTC")
        me.post(_URL, json={"date": today.isoformat(), "steps": 4000})
        record = garmin(6000, today)

        def values():
            chart = me.get(f"{_URL}/chart", params={"interval": "last_7_days"}).json()["points"]
            dashboard = me.get(f"{_HEALTH}/stats/daily").json()["steps"]["steps"]
            return _days(me)[0][1][0][1], [point["value"] for point in chart], dashboard

        assert values() == (4000, [4000], 4000)

        _put_first(me, record)

        assert values() == (6000, [6000], 6000)

    def test_a_chart_bucket_averages_one_value_per_day(self, me, garmin):
        me.post(_URL, json=_BODY)
        garmin(6000)
        garmin(8000, date(2025, 3, 11))

        points = me.get(f"{_URL}/chart", params={"start_date": "2010-01-01", "end_date": "2025-12-31"}).json()["points"]

        assert [point["value"] for point in points] == [4000, 8000]

    def test_days_are_paged_by_day_and_bounded(self, me, garmin):
        for day in (1, 2, 3):
            me.post(_URL, json={"date": f"2025-03-0{day}", "steps": day})
            garmin(day * 10, date(2025, 3, day))

        page = me.get(f"{_URL}/days", params={"page_number": 1, "num_records": 2}).json()

        assert (page["total"], page["next"], [item["date"] for item in page["items"]]) == (
            3,
            2,
            ["2025-03-03", "2025-03-02"],
        )
        assert _days(me, page_number=2, num_records=2) == [("2025-03-01", [("manual", 1), ("garmin", 10)])]
        assert [day for day, _ in _days(me, start_date="2025-03-02", end_date="2025-03-02")] == ["2025-03-02"]

    def test_each_record_of_a_day_is_on_exactly_one_page_of_the_flat_list(self, me, make_bridge, garmin):
        me.post(_URL, json=_BODY)
        garmin(6000)
        for _ in range(3):
            make_bridge().client.post(_URL, json=_BODY)

        pages = [
            me.get(_URL, params={"page_number": number, "num_records": 1}).json()["items"] for number in range(1, 6)
        ]

        assert len({item["id"] for page in pages for item in page}) == 5

    def test_another_users_days_are_not_listed(self, me, sign_in, committed_sessions):
        me.post(_URL, json=_BODY)
        with committed_sessions() as db:
            other = make_user(db, timezone="UTC")
            db.commit()

        assert _days(sign_in(other).client) == []


class TestApiKey:
    def test_a_key_writes_with_a_source_of_its_own_which_is_audited(
        self, me, make_bridge, garmin, committed_sessions, user
    ):
        bridge = make_bridge()

        created = bridge.client.post(_URL, json=_BODY)

        assert (created.status_code, created.json()["source"]) == (201, "client")
        with committed_sessions() as db:
            source = health_data_sources_crud.find_by_api_key(user.id, bridge.key.id, db)
            rows = db.scalars(sa.select(AuditLog).where(AuditLog.action_id == "health.data_source.create")).all()
            assert created.json()["data_source_id"] == str(source.id)
            assert [(row.target_id, row.target_owner_id) for row in rows] == [(str(source.id), str(user.id))]
        assert bridge.client.post(_URL, json=_BODY).status_code == 409
        assert me.post(_URL, json=_BODY).status_code == 201
        assert make_bridge().client.post(_URL, json=_BODY).status_code == 201

    def test_a_refused_first_write_leaves_no_source(self, make_bridge, committed_sessions, user):
        bridge = make_bridge()

        future = core_timezone.today_in("UTC") + timedelta(days=1)

        assert bridge.client.post(_URL, json={"date": future.isoformat(), "steps": 1}).status_code == 400

        with committed_sessions() as db:
            assert health_data_sources_crud.find_by_api_key(user.id, bridge.key.id, db) is None


class TestEditingAnotherSource:
    @staticmethod
    def _patch(client, record_id, body=None):
        return client.patch(f"{_URL}/{record_id}", json=body or {"steps": 1}, headers={"If-Match": '"1"'})

    def test_a_session_cannot_edit_a_garmin_record_but_can_delete_it(self, me, garmin):
        record = garmin(6000)

        refused = self._patch(me, record.id)

        assert refused.status_code == 403
        assert "another data source" in refused.json()["detail"]
        assert _days(me) == [("2025-03-10", [("garmin", 6000)])]
        assert me.delete(f"{_URL}/{record.id}", headers={"If-Match": '"1"'}).status_code == 204
        assert _days(me) == []

    def test_a_key_edits_its_own_record_only(self, me, make_bridge):
        bridge, second = make_bridge(), make_bridge()
        manual = me.post(_URL, json=_BODY).json()["id"]
        assert self._patch(bridge.client, manual).status_code == 403
        own = bridge.client.post(_URL, json=_BODY).json()["id"]

        assert self._patch(second.client, own).status_code == 403
        assert self._patch(me, own).status_code == 403
        edited = self._patch(bridge.client, own)

        assert (edited.status_code, edited.json()["steps"], edited.json()["source"]) == (200, 1, "client")

    def test_a_record_moves_onto_a_day_only_another_source_has(self, me, garmin):
        garmin(6000, date(2025, 3, 11))
        record = me.post(_URL, json=_BODY).json()["id"]

        assert self._patch(me, record, {"date": "2025-03-11"}).status_code == 200
