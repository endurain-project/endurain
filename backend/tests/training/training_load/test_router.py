"""The training load routes through the production application: scopes, windows, shapes, rounding and privacy."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.auth.api_keys.constants as api_keys_constants
import modules.users.users.integration_service as users_integration
from tests._factories.activities import make_activity
from tests._factories.api_keys import key_client, make_api_key
from tests._factories.followers import make_follow
from tests._factories.training import make_effort, make_threshold, recompute_loads
from tests._factories.users import make_user

_URL = f"{core_config.ROOT_PATH}/training/load"
_RIDE_DAY = date(2025, 3, 10)
_RIDE_START = datetime(2025, 3, 10, 8, tzinfo=UTC)


@pytest.fixture
def user(committed_sessions):
    with committed_sessions() as db:
        created = make_user(db, timezone="UTC")
        db.commit()
    return created


@pytest.fixture
def me(sign_in, user):
    return sign_in(user)


@pytest.fixture
def make_ride(committed_sessions):
    """Return a function that commits a one-hour ride of a user at a normalized power, with an FTP of 250 W."""

    def make(user_id, power=237, visibility=activity_constants.ActivityVisibility.PRIVATE):
        with committed_sessions() as db:
            make_threshold(db, user_id, metric="ftp", sport="bike", value=250, effective_from=date(2024, 1, 1))
            ride = make_activity(
                db,
                user_id,
                visibility=visibility,
                activity_type=activity_constants.ActivityType.RIDE.stored,
                start_time=_RIDE_START,
                end_time=_RIDE_START + timedelta(hours=1),
                normalized_power=power,
            )
            db.commit()
            recompute_loads(db, user_id)
        return ride

    return make


class TestScopes:
    def test_a_key_without_the_training_read_scope_is_refused(self, app, user, committed_sessions):
        with committed_sessions() as db:
            key, raw_key = make_api_key(db, user, scopes=[api_keys_constants.ApiKeyScope.HEALTH_READ])
            db.commit()
        client = key_client(app, user, key, raw_key).client

        assert client.get(_URL).status_code == 403
        assert client.get(f"{_URL}/activities/{uuid.uuid4()}").status_code == 403

    def test_a_key_with_the_training_read_scope_is_served(self, app, user, committed_sessions):
        with committed_sessions() as db:
            key, raw_key = make_api_key(db, user, scopes=[api_keys_constants.ApiKeyScope.TRAINING_READ])
            db.commit()

        response = key_client(app, user, key, raw_key).client.get(_URL)

        assert response.status_code == 200

    def test_a_request_without_credentials_is_refused(self, app):
        assert TestClient(app).get(_URL).status_code == 401


class TestSeries:
    def test_with_no_window_it_covers_the_last_90_days_ending_today(self, me, user, committed_sessions):
        response = me.client.get(_URL)

        assert response.status_code == 200
        body = response.json()
        with committed_sessions() as db:
            today = users_integration.local_today(user.id, db)
        assert body["end_date"] == today.isoformat()
        assert body["start_date"] == (today - timedelta(days=89)).isoformat()
        assert len(body["days"]) == 90
        assert body["days"][0]["date"] == body["start_date"]
        assert body["days"][-1]["date"] == body["end_date"]
        assert set(body["days"][0]) == {"date", "load", "fitness", "fatigue", "form"}

    def test_a_window_returns_one_entry_per_day_oldest_first(self, me, user, make_ride):
        make_ride(user.id)

        response = me.client.get(_URL, params={"start_date": "2025-03-09", "end_date": "2025-03-12"})

        body = response.json()
        assert [day["date"] for day in body["days"]] == ["2025-03-09", "2025-03-10", "2025-03-11", "2025-03-12"]
        assert (body["start_date"], body["end_date"]) == ("2025-03-09", "2025-03-12")
        before, ride_day, after, _ = body["days"]
        assert before["load"] == 0
        assert ride_day["load"] == 89.9
        assert ride_day["fitness"] > 0
        assert after["form"] != 0

    def test_load_fitness_fatigue_and_form_are_rounded_to_one_decimal(self, me, user, make_ride):
        make_ride(user.id)

        days = me.client.get(_URL, params={"start_date": "2025-03-10", "end_date": "2025-03-20"}).json()["days"]

        for day in days:
            for name in ("load", "fitness", "fatigue", "form"):
                assert day[name] == round(day[name], 1)

    def test_a_window_ending_in_the_future_is_refused_with_400(self, me):
        tomorrow = (datetime.now(UTC) + timedelta(days=3)).date()

        response = me.client.get(_URL, params={"end_date": tomorrow.isoformat()})

        assert response.status_code == 400

    def test_a_window_over_the_longest_is_refused_with_400(self, me):
        response = me.client.get(_URL, params={"start_date": "2020-01-01", "end_date": "2025-01-01"})

        assert response.status_code == 400

    def test_a_reversed_window_is_refused_with_422(self, me):
        response = me.client.get(_URL, params={"start_date": "2025-03-12", "end_date": "2025-03-10"})

        assert response.status_code == 422

    def test_it_sets_no_etag(self, me):
        assert "ETag" not in me.client.get(_URL).headers


class TestActivity:
    def test_a_ride_reports_its_load_and_how_it_was_computed(self, me, user, make_ride):
        ride = make_ride(user.id)

        response = me.client.get(f"{_URL}/activities/{ride.id}")

        assert response.status_code == 200
        assert response.json() == {
            "activity_id": str(ride.id),
            "detail_locked": False,
            "load": 89.9,
            "intensity_factor": 0.95,
            "method": "power",
            "threshold_metric": "ftp",
            "threshold_value": 250,
            "threshold_source": "entered",
            "missing_thresholds": [],
        }
        assert "ETag" not in response.headers

    def test_an_estimated_load_names_its_method_and_what_is_missing(self, me, user, committed_sessions):
        with committed_sessions() as db:
            ride = make_activity(
                db,
                user.id,
                activity_type=activity_constants.ActivityType.RIDE.stored,
                start_time=_RIDE_START,
                end_time=_RIDE_START + timedelta(hours=1),
                normalized_power=200,
            )
            db.commit()

        body = me.client.get(f"{_URL}/activities/{ride.id}").json()

        assert body["load"] == 50
        assert body["method"] == "assumed"
        assert body["intensity_factor"] is None
        assert body["threshold_metric"] is None
        assert body["threshold_value"] is None
        assert body["threshold_source"] is None
        assert "ftp" in body["missing_thresholds"]

    def test_a_run_whose_heart_rate_was_rejected_is_not_measured_by_its_average(self, me, user, committed_sessions):
        with committed_sessions() as db:
            for metric, value in (("resting_hr", 50), ("max_hr", 190), ("threshold_hr", 170)):
                make_threshold(db, user.id, metric=metric, value=value)
            run = make_activity(db, user.id, average_hr=170)
            make_effort(db, run, hr_min_bpm=None, hr_seconds=None, hr_rejected=True)
            db.commit()

        body = me.client.get(f"{_URL}/activities/{run.id}").json()

        assert (body["method"], body["missing_thresholds"]) == ("assumed", ["threshold_pace"])

    def test_a_missing_activity_is_404(self, me):
        assert me.client.get(f"{_URL}/activities/{uuid.uuid4()}").status_code == 404

    def test_another_users_activity_is_404(self, me, make_ride, committed_sessions):
        with committed_sessions() as db:
            stranger = make_user(db, timezone="UTC")
            db.commit()
        ride = make_ride(stranger.id)

        assert me.client.get(f"{_URL}/activities/{ride.id}").status_code == 404

    def test_an_activitys_training_load_is_hidden_from_everyone_but_its_owner(
        self, sign_in, make_ride, committed_sessions
    ):
        with committed_sessions() as db:
            owner = make_user(db, timezone="UTC")
            follower = make_user(db, timezone="UTC")
            make_follow(db, follower.id, owner.id, accepted=True)
            db.commit()
        ride = make_ride(owner.id, visibility=activity_constants.ActivityVisibility.PUBLIC)

        assert sign_in(owner).client.get(f"{_URL}/activities/{ride.id}").status_code == 200
        assert sign_in(follower).client.get(f"{_URL}/activities/{ride.id}").status_code == 404
