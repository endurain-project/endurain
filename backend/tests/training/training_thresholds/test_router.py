"""The training thresholds routes through the production application: scopes, ETags, handlers and database."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest

import core.config as core_config
import modules.training.training_thresholds.crud as training_thresholds_crud
from tests._factories.health import make_health_sleep
from tests._factories.training import make_detected_threshold, make_threshold
from tests._factories.users import make_user

_URL = f"{core_config.ROOT_PATH}/training/thresholds"
_BODY = {"metric": "ftp", "sport": "bike", "value": 250, "effective_from": "2024-01-01"}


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
    """Return a function that commits a threshold value of the signed-in user."""

    def make(**overrides):
        with committed_sessions() as db:
            threshold = make_threshold(db, user.id, **overrides)
            db.commit()
        return threshold

    return make


@pytest.fixture
def make_detected(committed_sessions, user):
    """Return a function that commits a detected threshold value of the signed-in user."""

    def make(**overrides):
        with committed_sessions() as db:
            threshold = make_detected_threshold(db, user.id, **overrides)
            db.commit()
        return threshold

    return make


def _stored(committed_sessions, user_id, threshold_id):
    with committed_sessions() as db:
        if not training_thresholds_crud.threshold_exists(user_id, threshold_id, db):
            return None
        return training_thresholds_crud.get_threshold(user_id, threshold_id, db)


class TestCreate:
    def test_a_value_is_created_with_its_location_and_etag(self, me, user, committed_sessions):
        response = me.client.post(_URL, json=_BODY)

        assert response.status_code == 201
        threshold_id = uuid.UUID(response.json()["id"])
        assert response.headers["Location"].endswith(f"/training/thresholds/{threshold_id}")
        assert response.headers["ETag"] == '"1"'
        stored = _stored(committed_sessions, user.id, threshold_id)
        assert stored is not None
        assert (stored.metric, stored.sport, stored.value) == ("ftp", "bike", 250)

    def test_a_duplicate_is_a_conflict(self, me, make_owned):
        make_owned(metric="ftp", sport="bike", value=240, effective_from=date(2024, 1, 1))

        assert me.client.post(_URL, json=_BODY).status_code == 409

    def test_a_resting_heart_rate_for_a_sport_is_a_validation_error(self, me):
        body = {"metric": "resting_hr", "sport": "run", "value": 50, "effective_from": "2024-01-01"}

        assert me.client.post(_URL, json=body).status_code == 422

    @pytest.mark.parametrize(
        ("metric", "sport"),
        [("ftp", "swim"), ("ftp", "rowing"), ("ftp", "walk"), ("threshold_pace", "bike"), ("threshold_pace", "rowing")],
    )
    def test_a_metric_for_a_sport_it_does_not_apply_to_is_a_validation_error(self, me, metric, sport):
        body = {**_BODY, "metric": metric, "sport": sport}

        assert me.client.post(_URL, json=body).status_code == 422

    def test_a_value_dated_tomorrow_is_refused(self, me):
        tomorrow = (datetime.now(UTC).date() + timedelta(days=1)).isoformat()

        response = me.client.post(_URL, json={**_BODY, "effective_from": tomorrow})

        assert response.status_code == 400

    def test_a_field_the_server_owns_is_a_validation_error(self, me):
        assert me.client.post(_URL, json={**_BODY, "user_id": str(uuid.uuid4())}).status_code == 422


class TestList:
    def test_the_values_come_in_a_page_and_the_metric_filter_applies(self, me, make_owned):
        ftp = make_owned(metric="ftp", sport="bike", value=250)
        make_owned(metric="max_hr", sport=None, value=190)

        everything = me.client.get(_URL).json()
        filtered = me.client.get(_URL, params={"metric": "ftp"}).json()

        assert everything["total"] == 2
        assert [item["id"] for item in filtered["items"]] == [str(ftp.id)]
        assert filtered["total"] == 1

    def test_another_users_values_are_not_listed(self, me, committed_sessions):
        with committed_sessions() as db:
            stranger = make_user(db)
            make_threshold(db, stranger.id)
            db.commit()

        assert me.client.get(_URL).json()["items"] == []

    def test_an_unknown_metric_is_a_validation_error(self, me):
        assert me.client.get(_URL, params={"metric": "vo2max"}).status_code == 422


class TestRead:
    def test_a_value_carries_its_version_as_an_etag(self, me, make_owned):
        threshold = make_owned()

        response = me.client.get(f"{_URL}/{threshold.id}")

        assert response.status_code == 200
        assert response.headers["ETag"] == '"1"'
        assert response.json()["value"] == 190

    def test_another_users_value_is_not_found(self, me, committed_sessions):
        with committed_sessions() as db:
            stranger = make_user(db)
            theirs = make_threshold(db, stranger.id)
            db.commit()

        assert me.client.get(f"{_URL}/{theirs.id}").status_code == 404

    def test_a_missing_value_is_not_found(self, me):
        assert me.client.get(f"{_URL}/{uuid.uuid4()}").status_code == 404


class TestDetectedValues:
    def test_a_read_carries_the_source_and_the_activity_of_a_detected_value(self, me, make_detected):
        detected = make_detected(value=170)

        response = me.client.get(f"{_URL}/{detected.id}")

        assert response.status_code == 200
        assert response.json()["source"] == "detected"
        assert response.json()["activity_id"] == str(detected.activity_id)

    def test_a_read_of_an_entered_value_has_no_activity(self, me, make_owned):
        threshold = make_owned()

        body = me.client.get(f"{_URL}/{threshold.id}").json()

        assert (body["source"], body["activity_id"]) == ("entered", None)

    def test_the_list_carries_the_source_of_each_value(self, me, make_owned, make_detected):
        make_owned(metric="max_hr", sport=None, value=190)
        make_detected(value=170)

        items = me.client.get(_URL).json()["items"]

        assert sorted((item["metric"], item["source"]) for item in items) == [
            ("max_hr", "entered"),
            ("threshold_hr", "detected"),
        ]

    def test_a_created_value_is_entered(self, me):
        body = me.client.post(_URL, json=_BODY).json()

        assert (body["source"], body["activity_id"]) == ("entered", None)

    @pytest.mark.parametrize("field", ["source", "activity_id"])
    def test_a_create_cannot_set_the_detection_fields(self, me, field):
        value = "detected" if field == "source" else str(uuid.uuid4())

        assert me.client.post(_URL, json={**_BODY, field: value}).status_code == 422

    def test_a_detected_value_cannot_be_edited(self, me, user, make_detected, committed_sessions):
        detected = make_detected(value=170)

        response = me.client.patch(f"{_URL}/{detected.id}", json={"value": 175}, headers={"If-Match": '"1"'})

        assert response.status_code == 409
        stored = _stored(committed_sessions, user.id, detected.id)
        assert stored is not None
        assert (stored.value, stored.version) == (170, 1)

    def test_a_detected_value_cannot_be_deleted(self, me, user, make_detected, committed_sessions):
        detected = make_detected()

        response = me.client.delete(f"{_URL}/{detected.id}", headers={"If-Match": '"1"'})

        assert response.status_code == 409
        assert _stored(committed_sessions, user.id, detected.id) is not None

    def test_recording_a_value_deletes_the_detected_values_it_overrides(
        self, me, user, make_detected, committed_sessions
    ):
        detected = make_detected(sport="run", effective_from=date(2024, 6, 1))

        response = me.client.post(
            _URL, json={"metric": "threshold_hr", "sport": "run", "value": 165, "effective_from": "2024-01-01"}
        )

        assert response.status_code == 201
        assert _stored(committed_sessions, user.id, detected.id) is None

    def test_the_effective_value_is_aged_to_the_date_and_the_list_keeps_the_measured_one(self, me, make_detected):
        make_detected(value=170, effective_from=date(2015, 3, 1))

        effective = me.client.get(f"{_URL}/effective", params={"sport": "run", "date": "2025-03-01"}).json()
        [listed] = me.client.get(_URL).json()["items"]

        assert effective["threshold_hr"] == {
            "value": pytest.approx(163.74, abs=0.01),
            "source": "detected",
            "as_of": "2015-03-01",
        }
        assert (listed["value"], listed["effective_from"]) == (170, "2015-03-01")


class TestEdit:
    def test_the_value_is_changed_and_the_new_version_returned(self, me, user, make_owned, committed_sessions):
        threshold = make_owned()

        response = me.client.patch(f"{_URL}/{threshold.id}", json={"value": 195}, headers={"If-Match": '"1"'})

        assert response.status_code == 200
        assert response.headers["ETag"] == '"2"'
        stored = _stored(committed_sessions, user.id, threshold.id)
        assert stored is not None
        assert stored.value == 195

    def test_without_if_match_the_edit_is_428_and_nothing_changes(self, me, user, make_owned, committed_sessions):
        threshold = make_owned()

        response = me.client.patch(f"{_URL}/{threshold.id}", json={"value": 195})

        assert response.status_code == 428
        stored = _stored(committed_sessions, user.id, threshold.id)
        assert stored is not None
        assert stored.value == 190

    def test_a_stale_version_is_refused_and_the_value_is_unchanged(self, me, user, make_owned, committed_sessions):
        threshold = make_owned()

        response = me.client.patch(f"{_URL}/{threshold.id}", json={"value": 195}, headers={"If-Match": '"9"'})

        assert response.status_code == 412
        stored = _stored(committed_sessions, user.id, threshold.id)
        assert stored is not None
        assert (stored.value, stored.version) == (190, 1)

    def test_a_replayed_edit_is_refused_and_the_new_version_permits_the_next(
        self, me, user, make_owned, committed_sessions
    ):
        threshold = make_owned()
        url = f"{_URL}/{threshold.id}"

        first = me.client.patch(url, json={"value": 195}, headers={"If-Match": '"1"'})
        replayed = me.client.patch(url, json={"value": 185}, headers={"If-Match": '"1"'})

        assert (first.status_code, replayed.status_code) == (200, 412)
        stored = _stored(committed_sessions, user.id, threshold.id)
        assert stored is not None
        assert (stored.value, stored.version) == (195, 2)
        assert me.client.patch(url, json={"value": 185}, headers={"If-Match": '"2"'}).status_code == 200

    def test_a_stale_version_wins_over_a_value_outside_the_bounds(self, me, make_owned):
        threshold = make_owned(metric="resting_hr", value=50)

        response = me.client.patch(f"{_URL}/{threshold.id}", json={"value": 200}, headers={"If-Match": '"9"'})

        assert response.status_code == 412

    def test_a_stale_version_wins_over_a_date_after_today(self, me, make_owned):
        threshold = make_owned()
        tomorrow = (datetime.now(UTC).date() + timedelta(days=1)).isoformat()

        response = me.client.patch(
            f"{_URL}/{threshold.id}", json={"effective_from": tomorrow}, headers={"If-Match": '"9"'}
        )

        assert response.status_code == 412

    def test_moving_the_date_onto_another_value_of_the_same_metric_and_sport_is_a_conflict(
        self, me, user, make_owned, committed_sessions
    ):
        make_owned(effective_from=date(2024, 1, 1))
        moved = make_owned(effective_from=date(2025, 1, 1))

        response = me.client.patch(
            f"{_URL}/{moved.id}", json={"effective_from": "2024-01-01"}, headers={"If-Match": '"1"'}
        )

        assert response.status_code == 409
        stored = _stored(committed_sessions, user.id, moved.id)
        assert stored is not None
        assert (stored.effective_from, stored.version) == (date(2025, 1, 1), 1)

    def test_the_metric_cannot_be_changed(self, me, make_owned):
        threshold = make_owned()

        response = me.client.patch(f"{_URL}/{threshold.id}", json={"metric": "ftp"}, headers={"If-Match": '"1"'})

        assert response.status_code == 422

    def test_a_value_outside_the_stored_metrics_bounds_is_refused(self, me, make_owned):
        threshold = make_owned(metric="resting_hr", value=50)

        response = me.client.patch(f"{_URL}/{threshold.id}", json={"value": 200}, headers={"If-Match": '"1"'})

        assert response.status_code == 400

    def test_another_users_value_is_not_found(self, me, committed_sessions):
        with committed_sessions() as db:
            stranger = make_user(db)
            theirs = make_threshold(db, stranger.id)
            db.commit()

        response = me.client.patch(f"{_URL}/{theirs.id}", json={"value": 195}, headers={"If-Match": '"1"'})

        assert response.status_code == 404


class TestDelete:
    def test_the_value_is_deleted(self, me, user, make_owned, committed_sessions):
        threshold = make_owned()

        response = me.client.delete(f"{_URL}/{threshold.id}", headers={"If-Match": '"1"'})

        assert response.status_code == 204
        assert _stored(committed_sessions, user.id, threshold.id) is None
        assert me.client.get(f"{_URL}/{threshold.id}").status_code == 404

    def test_a_stale_version_keeps_the_value(self, me, user, make_owned, committed_sessions):
        threshold = make_owned()

        response = me.client.delete(f"{_URL}/{threshold.id}", headers={"If-Match": '"3"'})

        assert response.status_code == 412
        assert _stored(committed_sessions, user.id, threshold.id) is not None

    def test_without_if_match_the_delete_is_428(self, me, make_owned):
        threshold = make_owned()

        assert me.client.delete(f"{_URL}/{threshold.id}").status_code == 428

    def test_a_missing_value_is_not_found(self, me):
        assert me.client.delete(f"{_URL}/{uuid.uuid4()}", headers={"If-Match": '"1"'}).status_code == 404


class TestEffective:
    def test_an_athlete_with_nothing_entered_gets_the_estimated_and_the_measured_values(
        self, me, user, committed_sessions
    ):
        today = datetime.now(UTC).date()
        with committed_sessions() as db:
            for days_ago, rate in ((1, 50), (2, 52), (3, 54)):
                make_health_sleep(db, user.id, date=today - timedelta(days=days_ago), resting_heart_rate=rate)
            db.commit()

        response = me.client.get(f"{_URL}/effective")

        assert response.status_code == 200
        assert "ETag" not in response.headers
        body = response.json()
        assert body["date"] == today.isoformat()
        assert body["sport"] is None
        assert body["max_hr"]["source"] == "estimated"
        assert body["resting_hr"]["source"] == "measured"
        assert body["resting_hr"]["value"] == 52.0
        assert [body[key] for key in ("threshold_hr", "ftp", "threshold_pace", "css")] == [None] * 4

    def test_the_sport_and_date_asked_for_are_echoed_and_an_entered_value_shows(self, me, make_owned):
        make_owned(metric="ftp", sport="bike", value=250, effective_from=date(2024, 1, 1))

        response = me.client.get(f"{_URL}/effective", params={"sport": "bike", "date": "2024-06-01"})

        body = response.json()
        assert (body["sport"], body["date"]) == ("bike", "2024-06-01")
        assert body["ftp"] == {"value": 250.0, "source": "entered", "as_of": "2024-01-01"}

    def test_a_date_after_today_is_refused(self, me):
        tomorrow = (datetime.now(UTC).date() + timedelta(days=2)).isoformat()

        assert me.client.get(f"{_URL}/effective", params={"date": tomorrow}).status_code == 400


class TestEffectiveDate:
    @pytest.mark.parametrize("sent", ["0001-01-01", "1899-12-31"])
    def test_a_date_before_1900_is_refused(self, me, sent):
        assert me.client.get(f"{_URL}/effective", params={"date": sent}).status_code == 422

    def test_the_first_accepted_date_is_answered(self, me):
        response = me.client.get(f"{_URL}/effective", params={"date": "1900-01-01"})

        assert (response.status_code, response.json()["date"]) == (200, "1900-01-01")
