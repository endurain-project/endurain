"""A user's weekly streak and its settings against the real database."""

from datetime import UTC, date, datetime, timedelta

import pytest

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.integration_service as activity_integration
import modules.users.users.crud as users_crud
import modules.users.users_privacy_settings.integration_service as privacy_integration
import modules.users.users_privacy_settings.schema as privacy_schema
import modules.users.users_streaks.constants as constants
import modules.users.users_streaks.integration_service as integration_service
import modules.users.users_streaks.schema as schema
import modules.users.users_streaks.service as service
from tests._factories.activities import make_activity_at
from tests._factories.followers import make_follow
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import make_user
from tests.users.users_streaks.conftest import NOW

_TYPE = activity_constants.ActivityType
_VISIBILITY = activity_constants.ActivityVisibility
_DAYS = constants.StreakTargetUnit.DAYS
_ACTIVITIES = constants.StreakTargetUnit.ACTIVITIES


@pytest.fixture
def user(db):
    """A user who keeps a streak on the default target."""
    user = make_user(db, timezone="UTC", first_day_of_week="monday")
    _aim(db, user, 1)
    return user


@pytest.fixture
def viewer(db):
    return make_user(db, timezone="UTC")


def _run_on(db, user, *days, **fields):
    """Stage a run at 08:00 on each of the March 2025 days."""
    for day in days:
        make_activity_at(db, user.id, datetime(2025, 3, day, 8, tzinfo=UTC), **fields)


def _aim(db, user, target, activity_types=(), *, unit=_DAYS, enabled=True):
    update = schema.UserStreakSettingsUpdate(
        enabled=enabled, target_unit=unit, min_per_week=target, activity_types=list(activity_types)
    )
    return service.edit_settings(user.id, update, db, if_match="*")


def _share(db, user):
    privacy_integration.edit_privacy_settings(
        user.id, privacy_schema.UserPrivacySettingsUpdate(streak_shared=True), db, if_match="*"
    )


class TestOwnStreak:
    def test_one_activity_of_any_type_a_week_keeps_the_streak_by_default(self, db, user):
        _run_on(db, user, 4)
        _run_on(db, user, 11, activity_type=_TYPE.YOGA.stored)

        streak = service.read_own_streak(user.id, db, now=NOW)

        assert (streak.current_streak_weeks, streak.current_streak_start_date) == (2, date(2025, 3, 3))
        assert (streak.current_week_start_date, streak.current_week_count) == (date(2025, 3, 10), 1)

    def test_only_the_chosen_types_count(self, db, user):
        _run_on(db, user, 4)
        _run_on(db, user, 11, activity_type=_TYPE.YOGA.stored)

        _aim(db, user, 1, [_TYPE.RUN])

        streak = service.read_own_streak(user.id, db, now=NOW)
        assert (streak.current_streak_weeks, streak.current_week_count) == (1, 0)
        assert {day.activity_count for day in streak.current_week_days} == {0}

    def test_a_limit_on_activity_detail_does_not_shorten_it(self, db, user, viewer):
        _share(db, user)
        old = make_activity_at(db, user.id, datetime(2025, 2, 25, 8, tzinfo=UTC), visibility=_VISIBILITY.PUBLIC)
        _run_on(db, user, 4, 11, visibility=_VISIBILITY.PUBLIC)

        def streaks():
            return [
                service.read_own_streak(user.id, db, now=NOW),
                service.read_streak(user.id, viewer.id, db, now=NOW),
            ]

        without_limit = streaks()
        edit_server_settings(db, activity_detail_days=1)

        assert activity_integration.get_locked_detail_days(old.id, db) == 1
        assert streaks() == without_limit
        assert [streak.current_streak_weeks for streak in without_limit] == [3, 3]

    def test_an_activity_that_has_not_started_does_not_count(self, db, user):
        make_activity_at(db, user.id, NOW + timedelta(hours=1))

        assert service.read_own_streak(user.id, db, now=NOW).current_week_count == 0

    def test_an_activity_whose_week_began_before_the_owners_counts_in_the_current_week(self, db, user):
        # Sunday 16 March for the owner in UTC, and already Monday in Kiritimati (UTC+14), where the activity is.
        sunday = datetime(2025, 3, 16, 12, tzinfo=UTC)
        _run_on(db, user, 12)
        make_activity_at(db, user.id, sunday - timedelta(hours=1), timezone="Pacific/Kiritimati")

        streak = service.read_own_streak(user.id, db, now=sunday)

        assert (streak.current_week_start_date, streak.current_week_count) == (date(2025, 3, 17), 1)
        assert streak.current_streak_weeks == 2

    def test_the_current_week_says_what_was_done_on_each_day(self, db, user):
        _run_on(db, user, 10)
        make_activity_at(db, user.id, NOW - timedelta(hours=1), activity_type=_TYPE.RIDE.stored)
        make_activity_at(db, user.id, NOW - timedelta(hours=2), activity_type=_TYPE.YOGA.stored)

        streak = service.read_own_streak(user.id, db, now=NOW)

        assert streak.today == NOW.date()
        assert [day.local_date for day in streak.current_week_days] == [date(2025, 3, day) for day in range(10, 17)]
        assert [(day.activity_count, day.activity_type) for day in streak.current_week_days[:4]] == [
            (1, _TYPE.RUN),
            (0, None),
            (2, _TYPE.RIDE),
            (0, None),
        ]

    def test_a_new_target_applies_to_the_past_weeks_at_once(self, db, user):
        _run_on(db, user, 3, 5, 10, 11, 12)
        assert service.read_own_streak(user.id, db, now=NOW).longest_streak_weeks == 2

        _aim(db, user, 3)

        streak = service.read_own_streak(user.id, db, now=NOW)
        assert (streak.current_streak_weeks, streak.longest_streak_weeks) == (1, 1)

    def test_changing_what_the_target_counts_applies_to_the_past_weeks_at_once(self, db, user):
        # Two runs on the Monday of last week and two on the Monday of this one.
        _run_on(db, user, 3, 3, 10, 10)
        _aim(db, user, 2)
        by_days = service.read_own_streak(user.id, db, now=NOW)

        _aim(db, user, 2, unit=_ACTIVITIES)

        by_activities = service.read_own_streak(user.id, db, now=NOW)
        assert (by_days.current_streak_weeks, by_days.current_week_count) == (0, 1)
        assert (by_activities.current_streak_weeks, by_activities.current_week_count) == (2, 2)

    def test_changing_the_first_day_of_the_week_regroups_the_past_weeks(self, db, user):
        # A Saturday, the Sunday after it and the Monday after that.
        _run_on(db, user, 1, 2, 3)
        _aim(db, user, 3)

        longest = []
        for first_day in ("saturday", "monday", "saturday"):
            users_crud.update_user(user.id, {"first_day_of_week": first_day}, db)
            longest.append(service.read_own_streak(user.id, db, now=NOW).longest_streak_weeks)

        assert longest == [1, 0, 1]


class TestSwitch:
    def test_a_new_account_keeps_no_streak(self, db, viewer):
        """``docs/features/goals.md#weekly-streak``: the streak is off until the user turns it on."""
        _run_on(db, viewer, 11)

        assert service.read_own_streak(viewer.id, db, now=NOW) is None

    def test_a_streak_that_is_off_shows_to_nobody_even_when_shared(self, db, user, viewer):
        _run_on(db, user, 11, visibility=_VISIBILITY.PUBLIC)
        _share(db, user)
        assert integration_service.read_streak(user.id, viewer.id, db, now=NOW) is not None

        _aim(db, user, 1, enabled=False)

        assert integration_service.read_streak(user.id, viewer.id, db, now=NOW) is None
        assert integration_service.read_streak(user.id, user.id, db, now=NOW) is None

    def test_turning_it_on_again_brings_the_target_and_the_past_weeks_back(self, db, user):
        _run_on(db, user, 4, 11)
        _aim(db, user, 1, enabled=False)

        settings = service.get_settings(user.id, db)
        assert (settings.target_unit, settings.min_per_week) == (_DAYS, 1)
        _aim(db, user, settings.min_per_week)

        assert service.read_own_streak(user.id, db, now=NOW).current_streak_weeks == 2


class TestAnotherUsersStreak:
    def test_a_new_account_does_not_show_its_streak_on_the_profile(self, db, user, viewer):
        """``docs/features/goals.md#weekly-streak``: others see a streak only once its owner shares it."""
        _run_on(db, user, 11, visibility=_VISIBILITY.PUBLIC)

        settings = privacy_integration.get_privacy_settings(user.id, db)

        assert settings is not None
        assert settings.streak_shared is False
        assert integration_service.read_streak(user.id, viewer.id, db, now=NOW) is None

    def test_the_owner_reads_a_streak_they_do_not_share(self, db, user):
        assert integration_service.read_streak(user.id, user.id, db, now=NOW) is not None

    def test_a_shared_streak_counts_only_what_the_viewer_may_see(self, db, user, viewer):
        _share(db, user)
        _run_on(db, user, 10, visibility=_VISIBILITY.PUBLIC)
        _run_on(db, user, 11, visibility=_VISIBILITY.PRIVATE)
        _run_on(db, user, 12, visibility=_VISIBILITY.FOLLOWERS)
        follower = make_user(db)
        make_follow(db, follower.id, user.id, accepted=True)

        streaks = [
            integration_service.read_streak(user.id, reader.id, db, now=NOW) for reader in (viewer, follower, user)
        ]

        assert [streak.current_week_count for streak in streaks] == [1, 2, 3]
        assert [
            [day.local_date.day for day in streak.current_week_days if day.activity_count] for streak in streaks
        ] == [[10], [10, 12], [10, 11, 12]]


class TestSettings:
    def test_a_stale_version_is_refused_and_nothing_changes(self, db, user):
        _aim(db, user, 4)

        with pytest.raises(core_exceptions.PreconditionFailedError):
            service.edit_settings(
                user.id,
                schema.UserStreakSettingsUpdate(enabled=True, target_unit=_DAYS, min_per_week=2, activity_types=[]),
                db,
                if_match='"1"',
            )

        assert service.get_settings(user.id, db).min_per_week == 4


class TestProfileArchive:
    def test_the_exported_settings_replace_the_ones_of_the_importing_account(self, db, user, viewer):
        _aim(db, user, 12, [_TYPE.RUN], unit=_ACTIVITIES)
        records = [row.model_dump(mode="json") for row in integration_service.export_settings(user.id, db)]

        assert integration_service.restore_profile_records(records, viewer.id, {}, db) == 1

        restored = service.get_settings(viewer.id, db)
        assert (restored.user_id, restored.activity_types) == (viewer.id, [_TYPE.RUN])
        assert restored.enabled is True
        assert (restored.target_unit, restored.min_per_week) == (_ACTIVITIES, 12)

    @pytest.mark.parametrize(
        "record",
        [{"enabled": True, "target_unit": "days", "min_per_week": 9, "activity_types": []}, {"min_per_week": 3}, {}],
        ids=["out of range", "missing field", "empty"],
    )
    def test_an_invalid_record_is_skipped(self, db, user, record):
        assert integration_service.restore_profile_records([record], user.id, {}, db) == 0
        assert service.get_settings(user.id, db).min_per_week == 1
