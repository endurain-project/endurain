"""The training zone routes through the production application: scopes, ETags, handlers and database."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest

import core.config as core_config
import modules.auth.api_keys.constants as api_keys_constants
import modules.training.training_zones.crud as training_zones_crud
from tests._factories.api_keys import key_client, make_api_key
from tests._factories.training import make_threshold, make_zone_set
from tests._factories.users import make_user

_URL = f"{core_config.ROOT_PATH}/training/zone-sets"
_BODY = {"kind": "heart_rate", "sport": "run", "method": "percent_max_hr", "edges_percent": [60, 70, 80, 90]}
_REPLACE = {"method": "percent_hrr", "edges_percent": [50, 60, 70]}
_KEY = {"Idempotency-Key": '"zones-0001"'}


@pytest.fixture
def user(committed_sessions):
    with committed_sessions() as db:
        created = make_user(db, timezone="UTC", birthdate=date(1990, 6, 15))
        db.commit()
    return created


@pytest.fixture
def me(sign_in, user):
    return sign_in(user)


@pytest.fixture
def make_owned(committed_sessions, user):
    """Return a function that commits a zone set of the signed-in user."""

    def make(**overrides):
        with committed_sessions() as db:
            zone_set = make_zone_set(db, user.id, **overrides)
            db.commit()
        return zone_set

    return make


def _stored(committed_sessions, user_id, zone_set_id):
    with committed_sessions() as db:
        if not training_zones_crud.zone_set_exists(user_id, zone_set_id, db):
            return None
        return training_zones_crud.get_zone_set(user_id, zone_set_id, db)


class TestCreate:
    def test_a_set_is_created_with_its_location_and_etag(self, me, user, committed_sessions):
        response = me.client.post(_URL, json=_BODY)

        assert response.status_code == 201
        zone_set_id = uuid.UUID(response.json()["id"])
        assert response.headers["Location"].endswith(f"/training/zone-sets/{zone_set_id}")
        assert response.headers["ETag"] == '"1"'
        stored = _stored(committed_sessions, user.id, zone_set_id)
        assert stored is not None
        assert (stored.kind, stored.sport, stored.method, stored.edges_percent) == (
            "heart_rate",
            "run",
            "percent_max_hr",
            [60, 70, 80, 90],
        )
        assert response.json()["user_id"] == str(user.id)

    def test_a_duplicate_is_a_conflict(self, me, make_owned):
        make_owned(sport="run")

        assert me.client.post(_URL, json=_BODY).status_code == 409

    def test_a_repeated_create_with_the_same_key_replays_the_answer_and_stores_one_set(
        self, me, user, committed_sessions
    ):
        first = me.client.post(_URL, json=_BODY, headers=_KEY)
        second = me.client.post(_URL, json=_BODY, headers=_KEY)

        assert first.status_code == second.status_code == 201
        assert second.content == first.content
        assert second.headers["Location"] == first.headers["Location"]
        with committed_sessions() as db:
            assert training_zones_crud.count_zone_sets(user.id, db) == 1

    @pytest.mark.parametrize(
        "changes",
        [
            {"edges_percent": [70, 60]},
            {"edges_percent": [60]},
            {"edges_percent": list(range(10, 110, 10))},
            {"edges_percent": [60, 70, 150]},
            {"edges_percent": [60.5, 70]},
            {"method": "percent_ftp"},
            {"kind": "pace", "method": "percent_threshold_pace", "sport": "swim", "edges_percent": [120, 100]},
            {"kind": "pace", "method": "percent_threshold_pace", "sport": None, "edges_percent": [120, 100]},
            {"kind": "pace", "method": "percent_threshold_pace", "sport": "bike", "edges_percent": [120, 100]},
            {"kind": "power", "method": "percent_ftp", "sport": "swim", "edges_percent": [56, 76]},
            {"kind": "power", "method": "percent_ftp", "sport": "rowing", "edges_percent": [56, 76]},
            {"kind": "power", "method": "percent_ftp", "edges_percent": [100, 80]},
            {"kind": "pace", "method": "percent_css", "sport": "swim", "edges_percent": [80, 100]},
            {"kind": "cadence"},
            {"sport": "curling"},
        ],
        ids=[
            "decreasing",
            "one-edge",
            "too-many-edges",
            "heart-rate-above-100",
            "fractional",
            "method-of-another-kind",
            "threshold-pace-for-swim",
            "pace-for-all-sports",
            "threshold-pace-for-bike",
            "power-for-swim",
            "power-for-rowing",
            "decreasing-power",
            "increasing-pace",
            "unknown-kind",
            "unknown-sport",
        ],
    )
    def test_a_body_that_breaks_a_rule_is_a_validation_error(self, me, changes):
        response = me.client.post(_URL, json={**_BODY, **changes})

        assert response.status_code == 422

    @pytest.mark.parametrize(
        "extra",
        [
            {"user_id": str(uuid.uuid4())},
            {"id": str(uuid.uuid4())},
            {"version": 5},
            {"source": "detected"},
            {"colour": "red"},
        ],
        ids=lambda extra: next(iter(extra)),
    )
    def test_a_field_the_server_owns_or_does_not_know_is_a_validation_error(self, me, extra):
        assert me.client.post(_URL, json={**_BODY, **extra}).status_code == 422

    def test_a_missing_field_is_a_validation_error(self, me):
        assert me.client.post(_URL, json={"kind": "heart_rate"}).status_code == 422


class TestList:
    def test_the_sets_come_in_a_page_and_the_kind_filter_applies(self, me, make_owned):
        power = make_owned(kind="power", method="percent_ftp", edges_percent=[56, 76])
        make_owned(sport="run")

        everything = me.client.get(_URL).json()
        filtered = me.client.get(_URL, params={"kind": "power"}).json()

        assert everything["total"] == 2
        assert [item["id"] for item in filtered["items"]] == [str(power.id)]
        assert filtered["total"] == 1

    def test_another_users_sets_are_not_listed(self, me, committed_sessions):
        with committed_sessions() as db:
            stranger = make_user(db)
            make_zone_set(db, stranger.id)
            db.commit()

        assert me.client.get(_URL).json()["items"] == []

    def test_an_unknown_kind_is_a_validation_error(self, me):
        assert me.client.get(_URL, params={"kind": "cadence"}).status_code == 422


class TestRead:
    def test_a_set_carries_its_version_as_an_etag(self, me, make_owned):
        zone_set = make_owned()

        response = me.client.get(f"{_URL}/{zone_set.id}")

        assert response.status_code == 200
        assert response.headers["ETag"] == '"1"'
        assert response.json()["edges_percent"] == [55, 65, 75, 85]

    def test_another_users_set_is_not_found(self, me, committed_sessions):
        with committed_sessions() as db:
            stranger = make_user(db)
            theirs = make_zone_set(db, stranger.id)
            db.commit()

        assert me.client.get(f"{_URL}/{theirs.id}").status_code == 404

    def test_a_missing_set_is_not_found(self, me):
        assert me.client.get(f"{_URL}/{uuid.uuid4()}").status_code == 404

    def test_a_malformed_id_is_a_validation_error(self, me):
        assert me.client.get(f"{_URL}/not-a-uuid").status_code == 422


class TestReplace:
    def test_the_set_is_replaced_and_the_new_version_returned(self, me, user, make_owned, committed_sessions):
        zone_set = make_owned()

        response = me.client.put(f"{_URL}/{zone_set.id}", json=_REPLACE, headers={"If-Match": '"1"'})

        assert response.status_code == 200
        assert response.headers["ETag"] == '"2"'
        assert response.json()["method"] == "percent_hrr"
        stored = _stored(committed_sessions, user.id, zone_set.id)
        assert stored is not None
        assert (stored.method, stored.edges_percent, stored.kind, stored.sport) == (
            "percent_hrr",
            [50, 60, 70],
            "heart_rate",
            None,
        )

    def test_without_if_match_the_replace_is_428_and_nothing_changes(self, me, user, make_owned, committed_sessions):
        zone_set = make_owned()

        response = me.client.put(f"{_URL}/{zone_set.id}", json=_REPLACE)

        assert response.status_code == 428
        stored = _stored(committed_sessions, user.id, zone_set.id)
        assert stored is not None
        assert (stored.method, stored.version) == ("percent_max_hr", 1)

    def test_a_stale_version_is_412_and_the_set_is_unchanged(self, me, user, make_owned, committed_sessions):
        zone_set = make_owned()

        response = me.client.put(f"{_URL}/{zone_set.id}", json=_REPLACE, headers={"If-Match": '"9"'})

        assert response.status_code == 412
        stored = _stored(committed_sessions, user.id, zone_set.id)
        assert stored is not None
        assert (stored.method, stored.version) == ("percent_max_hr", 1)

    def test_the_wildcard_if_match_is_refused(self, me, make_owned):
        zone_set = make_owned()

        assert me.client.put(f"{_URL}/{zone_set.id}", json=_REPLACE, headers={"If-Match": "*"}).status_code == 400

    def test_a_stale_version_wins_over_a_method_of_another_kind(self, me, make_owned):
        zone_set = make_owned()
        body = {"method": "percent_ftp", "edges_percent": [60, 70]}

        assert me.client.put(f"{_URL}/{zone_set.id}", json=body, headers={"If-Match": '"9"'}).status_code == 412

    def test_a_method_of_another_kind_is_refused_with_a_400_and_nothing_changes(
        self, me, user, make_owned, committed_sessions
    ):
        zone_set = make_owned()
        body = {"method": "percent_threshold_pace", "edges_percent": [120, 100]}

        response = me.client.put(f"{_URL}/{zone_set.id}", json=body, headers={"If-Match": '"1"'})

        assert response.status_code == 400
        stored = _stored(committed_sessions, user.id, zone_set.id)
        assert stored is not None
        assert (stored.method, stored.version) == ("percent_max_hr", 1)

    def test_edges_the_stored_methods_bounds_refuse_are_a_400(self, me, make_owned):
        zone_set = make_owned()
        body = {"method": "percent_max_hr", "edges_percent": [60, 120]}

        assert me.client.put(f"{_URL}/{zone_set.id}", json=body, headers={"If-Match": '"1"'}).status_code == 400

    @pytest.mark.parametrize(
        "body",
        [
            {"method": "percent_hrr"},
            {"edges_percent": [50, 60]},
            {**_REPLACE, "kind": "power"},
            {**_REPLACE, "sport": "run"},
            {**_REPLACE, "version": 3},
            {"method": "percent_hrr", "edges_percent": [70, 60]},
        ],
        ids=["no-edges", "no-method", "kind", "sport", "version", "decreasing"],
    )
    def test_a_body_that_is_not_a_whole_replacement_is_a_validation_error_or_a_refusal(self, me, make_owned, body):
        zone_set = make_owned()

        response = me.client.put(f"{_URL}/{zone_set.id}", json=body, headers={"If-Match": '"1"'})

        assert response.status_code in {400, 422}
        assert response.status_code == (400 if body.get("edges_percent") == [70, 60] else 422)

    def test_another_users_set_is_not_found(self, me, committed_sessions):
        with committed_sessions() as db:
            stranger = make_user(db)
            theirs = make_zone_set(db, stranger.id)
            db.commit()

        response = me.client.put(f"{_URL}/{theirs.id}", json=_REPLACE, headers={"If-Match": '"1"'})

        assert response.status_code == 404


class TestDelete:
    def test_the_set_is_deleted(self, me, user, make_owned, committed_sessions):
        zone_set = make_owned()

        response = me.client.delete(f"{_URL}/{zone_set.id}", headers={"If-Match": '"1"'})

        assert response.status_code == 204
        assert _stored(committed_sessions, user.id, zone_set.id) is None
        assert me.client.get(f"{_URL}/{zone_set.id}").status_code == 404

    def test_a_stale_version_keeps_the_set(self, me, user, make_owned, committed_sessions):
        zone_set = make_owned()

        response = me.client.delete(f"{_URL}/{zone_set.id}", headers={"If-Match": '"3"'})

        assert response.status_code == 412
        assert _stored(committed_sessions, user.id, zone_set.id) is not None

    def test_without_if_match_the_delete_is_428(self, me, make_owned):
        zone_set = make_owned()

        assert me.client.delete(f"{_URL}/{zone_set.id}").status_code == 428

    def test_a_missing_set_is_not_found(self, me):
        assert me.client.delete(f"{_URL}/{uuid.uuid4()}", headers={"If-Match": '"1"'}).status_code == 404

    def test_another_users_set_is_not_found_and_stays(self, me, committed_sessions):
        with committed_sessions() as db:
            stranger = make_user(db)
            theirs = make_zone_set(db, stranger.id)
            db.commit()

        assert me.client.delete(f"{_URL}/{theirs.id}", headers={"If-Match": '"1"'}).status_code == 404
        with committed_sessions() as db:
            assert training_zones_crud.zone_set_exists(stranger.id, theirs.id, db)


class TestEffective:
    def test_an_athlete_with_nothing_saved_gets_the_defaults_in_absolute_units(self, me, user, committed_sessions):
        with committed_sessions() as db:
            make_threshold(db, user.id, metric="max_hr", value=190)
            make_threshold(db, user.id, metric="threshold_pace", sport="run", value=300)
            make_threshold(db, user.id, metric="ftp", sport="run", value=300)
            db.commit()

        response = me.client.get(f"{_URL}/effective", params={"sport": "run", "date": "2025-03-20"})

        assert response.status_code == 200
        assert "ETag" not in response.headers
        body = response.json()
        assert (body["date"], body["sport"]) == ("2025-03-20", "run")
        assert body["heart_rate"] == {
            "method": "percent_max_hr",
            "edges_percent": [60, 70, 80, 90],
            "is_default": True,
            "zone_set_id": None,
            "edges": [114.0, 133.0, 152.0, 171.0],
        }
        assert body["power"] == {
            "method": "percent_ftp",
            "edges_percent": [80, 90, 100, 115],
            "is_default": True,
            "zone_set_id": None,
            "edges": [240.0, 270.0, 300.0, 345.0],
        }
        assert body["pace"]["method"] == "percent_threshold_pace"
        assert body["pace"]["edges"] == sorted(body["pace"]["edges"])

    def test_a_date_before_1900_is_refused(self, me):
        assert me.client.get(f"{_URL}/effective", params={"date": "0001-01-01"}).status_code == 422

    def test_cycling_gets_the_power_default_and_no_pace_and_all_sports_get_no_power_default(
        self, me, user, committed_sessions
    ):
        with committed_sessions() as db:
            make_threshold(db, user.id, metric="ftp", sport="bike", value=200)
            db.commit()

        bike = me.client.get(f"{_URL}/effective", params={"sport": "bike", "date": "2025-03-20"}).json()
        everything = me.client.get(f"{_URL}/effective", params={"date": "2025-03-20"}).json()

        assert bike["power"]["method"] == "percent_ftp"
        assert bike["power"]["is_default"] is True
        assert bike["power"]["edges"] == [112.0, 152.0, 182.0, 212.0, 242.0, 302.0]
        assert bike["pace"] is None
        assert everything["power"] is None

    def test_a_saved_set_is_reported_with_its_id(self, me, user, make_owned):
        saved = make_owned(sport="run")

        body = me.client.get(f"{_URL}/effective", params={"sport": "run"}).json()

        assert body["heart_rate"]["zone_set_id"] == str(saved.id)
        assert body["heart_rate"]["is_default"] is False

    def test_without_a_sport_the_pace_is_null_and_the_date_is_today(self, me):
        body = me.client.get(f"{_URL}/effective").json()

        assert body["sport"] is None
        assert body["pace"] is None
        assert abs(date.fromisoformat(body["date"]) - datetime.now(UTC).date()) <= timedelta(days=1)

    def test_effective_is_not_read_as_a_set_id(self, me):
        assert me.client.get(f"{_URL}/effective").status_code == 200

    def test_a_date_after_today_is_refused(self, me):
        tomorrow = (datetime.now(UTC).date() + timedelta(days=2)).isoformat()

        assert me.client.get(f"{_URL}/effective", params={"date": tomorrow}).status_code == 400

    def test_an_unknown_sport_is_a_validation_error(self, me):
        assert me.client.get(f"{_URL}/effective", params={"sport": "curling"}).status_code == 422


class TestScopes:
    def _holder(self, app, committed_sessions, user, *scopes):
        with committed_sessions() as db:
            key, raw_key = make_api_key(db, user, scopes=list(scopes))
            db.commit()
        return key_client(app, user, key, raw_key).client

    def test_a_key_without_a_training_scope_is_refused_everywhere(self, app, committed_sessions, user, make_owned):
        zone_set = make_owned()
        client = self._holder(app, committed_sessions, user, api_keys_constants.ApiKeyScope.HEALTH_READ)

        assert client.get(_URL).status_code == 403
        assert client.get(f"{_URL}/effective").status_code == 403
        assert client.get(f"{_URL}/{zone_set.id}").status_code == 403
        assert client.post(_URL, json=_BODY).status_code == 403
        assert client.put(f"{_URL}/{zone_set.id}", json=_REPLACE, headers={"If-Match": '"1"'}).status_code == 403
        assert client.delete(f"{_URL}/{zone_set.id}", headers={"If-Match": '"1"'}).status_code == 403

    def test_the_read_scope_reads_but_does_not_write(self, app, committed_sessions, user, make_owned):
        zone_set = make_owned()
        client = self._holder(app, committed_sessions, user, api_keys_constants.ApiKeyScope.TRAINING_READ)

        assert client.get(_URL).status_code == 200
        assert client.get(f"{_URL}/effective").status_code == 200
        assert client.get(f"{_URL}/{zone_set.id}").status_code == 200
        assert client.post(_URL, json=_BODY).status_code == 403
        assert client.put(f"{_URL}/{zone_set.id}", json=_REPLACE, headers={"If-Match": '"1"'}).status_code == 403
        assert client.delete(f"{_URL}/{zone_set.id}", headers={"If-Match": '"1"'}).status_code == 403

    def test_the_write_scope_writes_but_does_not_read(self, app, committed_sessions, user, make_owned):
        zone_set = make_owned()
        client = self._holder(app, committed_sessions, user, api_keys_constants.ApiKeyScope.TRAINING_WRITE)

        assert client.get(_URL).status_code == 403
        assert client.get(f"{_URL}/{zone_set.id}").status_code == 403
        assert client.post(_URL, json=_BODY).status_code == 201
        assert client.put(f"{_URL}/{zone_set.id}", json=_REPLACE, headers={"If-Match": '"1"'}).status_code == 200
        assert client.delete(f"{_URL}/{zone_set.id}", headers={"If-Match": '"2"'}).status_code == 204
