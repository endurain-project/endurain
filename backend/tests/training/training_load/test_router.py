"""The training load routes through the production application: scopes, windows, shapes, rounding and privacy."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.auth.api_keys.constants as api_keys_constants
import modules.training.training_load.crud as crud
import modules.users.users.integration_service as users_integration
from tests._factories.activities import make_activity, make_multisport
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
        assert client.get(f"{_URL}/activities").status_code == 403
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
        assert set(body["days"][0]) == {"date", "load", "by_type", "fitness", "fatigue", "form"}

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

    def test_a_day_has_the_load_of_each_activity_type_rounded_to_one_decimal(self, me, user, committed_sessions):
        by_type = {
            _RIDE_DAY: {activity_constants.ActivityType.RIDE: 33.34, activity_constants.ActivityType.TRAIL_RUN: 10.04}
        }
        with committed_sessions() as db:
            crud.replace_days(user.id, {_RIDE_DAY: 43.38}, by_type, db)
            db.commit()

        days = me.client.get(_URL, params={"start_date": "2025-03-10", "end_date": "2025-03-11"}).json()["days"]

        # Each load is rounded on its own, so they need not add up to the rounded load of the day.
        assert [(day["load"], day["by_type"]) for day in days] == [
            (43.4, [{"activity_type": "trail_run", "load": 10.0}, {"activity_type": "ride", "load": 33.3}]),
            (0.0, []),
        ]

    def test_the_week_and_the_trend_are_rounded_to_one_decimal(self, me, user, committed_sessions):
        end = date(2025, 3, 10)
        # The four weeks before hold 70.07, 90.14, 65.13 and 80.12, oldest first.
        loads = dict.fromkeys(range(8, 43), 10.01) | {24: 30.08, 17: 5.07, 10: 20.06, 1: 33.33}
        with committed_sessions() as db:
            recompute_loads(db, user.id)
            crud.replace_days(user.id, {end - timedelta(days=n): load for n, load in loads.items()}, {}, db)
            db.commit()

        body = me.client.get(_URL, params={"start_date": "2025-03-10", "end_date": "2025-03-10"}).json()

        assert body["week"] == {
            "detail_locked": False,
            "load": 33.3,
            "change_percent": -56.4,
            "previous_loads": [70.1, 90.1, 65.1, 80.1],
        }
        assert body["trend"] == {"detail_locked": False, "change_percent": -5.8, "average_load": 9.1}

    def test_a_short_history_has_no_previous_week_and_no_change(self, me, user, make_ride):
        make_ride(user.id)

        body = me.client.get(_URL, params={"start_date": "2025-03-11", "end_date": "2025-03-11"}).json()

        assert body["week"] == {
            "detail_locked": False,
            "load": 89.9,
            "change_percent": None,
            "previous_loads": [],
        }
        assert body["trend"] == {"detail_locked": False, "change_percent": None, "average_load": None}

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


class TestActivities:
    @pytest.fixture
    def library(self, user, make_ride, committed_sessions):
        """A measured ride, an estimated walk hidden from everyone and a triathlon that runs past midnight."""
        ride = make_ride(user.id)
        with committed_sessions() as db:
            walk = make_activity(
                db,
                user.id,
                activity_type=activity_constants.ActivityType.WALK.stored,
                start_time=_RIDE_START + timedelta(days=1),
                end_time=_RIDE_START + timedelta(days=1, hours=1),
                is_hidden=True,
            )
            legs = [
                {
                    "activity_type": activity_constants.ActivityType.RIDE.stored,
                    "distance": 1000,
                    "minutes": 90,
                    "normalized_power": 200,
                }
            ] * 2
            race, _ = make_multisport(db, user.id, start=_RIDE_START + timedelta(days=2, hours=15), legs=legs)
            db.commit()
        return ride, walk, race

    def _list(self, me, **params):
        response = me.client.get(f"{_URL}/activities", params=params)
        assert response.status_code == 200
        return response.json()

    def test_it_gives_each_activity_what_its_own_read_gives_newest_first(self, me, library):
        ride, walk, race = library

        body = self._list(me)

        assert [item["activity_id"] for item in body["items"]] == [str(race.id), str(walk.id), str(ride.id)]
        assert body["items"] == [
            me.client.get(f"{_URL}/activities/{item['activity_id']}").json() for item in body["items"]
        ]
        assert all(item["load"] > 0 for item in body["items"])
        assert (body["total"], body["next"]) == (3, None)

    def test_a_multisport_activity_counts_all_its_legs_on_the_day_it_started(self, me, library):
        *_, race = library
        whole = me.client.get(f"{_URL}/activities/{race.id}").json()

        on_the_day = self._list(me, start_date="2025-03-12", end_date="2025-03-12")
        the_day_after = self._list(me, start_date="2025-03-13", end_date="2025-03-13")

        assert on_the_day["items"] == [whole]
        assert the_day_after["items"] == []

    def test_the_dates_and_the_page_choose_the_activities(self, me, library):
        ride, walk, _ = library

        days = self._list(me, start_date="2025-03-10", end_date="2025-03-11")
        second = self._list(me, start_date="2025-03-10", end_date="2025-03-11", num_records=1, page_number=2)

        assert [item["activity_id"] for item in days["items"]] == [str(walk.id), str(ride.id)]
        assert [item["activity_id"] for item in second["items"]] == [str(ride.id)]
        assert (second["total"], second["page"], second["next"]) == (2, 2, None)

    def test_the_activities_of_others_are_not_listed(self, me, make_ride, committed_sessions):
        with committed_sessions() as db:
            other = make_user(db, timezone="UTC")
            db.commit()
        make_ride(other.id, visibility=activity_constants.ActivityVisibility.PUBLIC)

        assert self._list(me)["items"] == []
