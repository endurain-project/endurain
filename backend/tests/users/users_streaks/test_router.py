"""The weekly streak routes and the streak on a profile, on the production application."""

from datetime import UTC, datetime

import pytest

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.users.users_privacy_settings.integration_service as privacy_integration
import modules.users.users_privacy_settings.schema as privacy_schema
import modules.users.users_streaks.constants as constants
import modules.users.users_streaks.crud as crud
import modules.users.users_streaks.schema as schema
from tests._factories.activities import make_activity_at
from tests._factories.users import make_user

_STREAK_URL = f"{core_config.ROOT_PATH}/profile/streak"
_SETTINGS_URL = f"{core_config.ROOT_PATH}/profile/streak-settings"


@pytest.fixture
def me(sign_in, committed_sessions):
    with committed_sessions() as db:
        user = make_user(db, timezone="UTC", first_day_of_week="monday")
        for day in (4, 11):
            make_activity_at(
                db,
                user.id,
                datetime(2025, 3, day, 8, tzinfo=UTC),
                visibility=activity_constants.ActivityVisibility.PUBLIC,
            )
        settings = schema.UserStreakSettingsUpdate(
            enabled=True, target_unit=constants.StreakTargetUnit.DAYS, min_per_week=1, activity_types=[]
        )
        crud.edit_settings(user.id, settings, db, if_match='"1"')
        db.commit()
    return sign_in(user)


@pytest.fixture
def viewer(sign_in, committed_sessions):
    with committed_sessions() as db:
        user = make_user(db)
        db.commit()
    return sign_in(user)


def _put(signed_in, body, version='"2"'):
    return signed_in.client.put(_SETTINGS_URL, json=body, headers={"If-Match": version})


def _share(committed_sessions, user_id):
    with committed_sessions() as db:
        privacy_integration.edit_privacy_settings(
            user_id, privacy_schema.UserPrivacySettingsUpdate(streak_shared=True), db, if_match="*"
        )
        db.commit()


def _overview(signed_in, user_id):
    return signed_in.client.get(f"{core_config.ROOT_PATH}/users/{user_id}/overview")


class TestReadStreak:
    def test_the_streak_comes_with_this_weeks_progress_and_the_last_weeks(self, me):
        response = me.client.get(_STREAK_URL)

        assert response.status_code == 200
        body = response.json()
        weeks = body.pop("recent_weeks")
        days = body.pop("current_week_days")
        assert body == {
            "current_streak_weeks": 2,
            "current_streak_start_date": "2025-03-03",
            "longest_streak_weeks": 2,
            "longest_streak_start_date": "2025-03-03",
            "longest_streak_end_date": "2025-03-10",
            "today": "2025-03-12",
            "current_week_start_date": "2025-03-10",
            "current_week_count": 1,
            "is_current_week_met": True,
            "is_at_risk": False,
            "target_unit": "days",
            "min_per_week": 1,
        }
        assert len(days) == 7
        assert days[0] == {"local_date": "2025-03-10", "activity_count": 0, "activity_type": None}
        assert days[1] == {"local_date": "2025-03-11", "activity_count": 1, "activity_type": "run"}
        assert len(weeks) == 12
        assert weeks[-1] == {"start_date": "2025-03-10", "count": 1, "is_met": True}

    def test_it_is_null_while_the_streak_is_off(self, viewer):
        response = viewer.client.get(_STREAK_URL)

        assert (response.status_code, response.json()) == (200, None)
        assert _overview(viewer, viewer.user.id).json()["streak"] is None


class TestSettings:
    def test_the_settings_come_with_their_version_as_an_etag(self, me):
        response = me.client.get(_SETTINGS_URL)

        assert response.status_code == 200
        assert response.headers["ETag"] == '"2"'
        assert (response.json()["target_unit"], response.json()["min_per_week"]) == ("days", 1)
        assert response.json()["activity_types"] == []

    def test_the_settings_are_replaced_and_change_the_streak(self, me):
        response = _put(
            me,
            {
                "enabled": True,
                "target_unit": "activities",
                "min_per_week": 9,
                "activity_types": ["ride", "run", "ride"],
            },
        )

        assert response.status_code == 200
        assert response.headers["ETag"] == '"3"'
        assert (response.json()["target_unit"], response.json()["min_per_week"]) == ("activities", 9)
        assert sorted(response.json()["activity_types"]) == ["ride", "run"]
        assert me.client.get(_STREAK_URL).json()["current_streak_weeks"] == 0

    @pytest.mark.parametrize(
        "body",
        [
            {"enabled": True, "target_unit": "days", "min_per_week": 0, "activity_types": []},
            {"enabled": True, "target_unit": "days", "min_per_week": 8, "activity_types": []},
            {"enabled": True, "target_unit": "activities", "min_per_week": 22, "activity_types": []},
            {"enabled": True, "target_unit": "weeks", "min_per_week": 3, "activity_types": []},
            {"enabled": True, "min_per_week": 3, "activity_types": []},
            {"target_unit": "days", "min_per_week": 3, "activity_types": []},
            {"enabled": True, "target_unit": "days", "min_per_week": 3},
            {"enabled": True, "target_unit": "days", "activity_types": []},
            {"enabled": True, "target_unit": "days", "min_per_week": 3, "activity_types": ["unknown"]},
        ],
    )
    def test_an_invalid_body_is_refused_and_nothing_changes(self, me, committed_sessions, body):
        assert _put(me, body).status_code == 422

        with committed_sessions() as db:
            stored = crud.get_by_user_id(me.user.id, db)
        assert stored is not None
        assert (stored.min_per_week, stored.version) == (1, 2)


class TestProfileOverview:
    def test_a_viewer_reads_the_streak_only_when_its_owner_shares_it(self, committed_sessions, me, viewer):
        before = _overview(viewer, me.user.id)
        _share(committed_sessions, me.user.id)
        after = _overview(viewer, me.user.id)

        assert (before.status_code, before.json()["streak"]) == (200, None)
        assert after.json()["streak"]["current_streak_weeks"] == 2

    def test_the_owner_always_reads_their_own(self, me):
        assert _overview(me, me.user.id).json()["streak"] == me.client.get(_STREAK_URL).json()

    def test_the_shared_streak_of_an_inactive_account_is_not_found(self, committed_sessions, viewer):
        with committed_sessions() as db:
            gone = make_user(db, active=False)
            db.commit()
        _share(committed_sessions, gone.id)

        assert _overview(viewer, gone.id).status_code == 404
