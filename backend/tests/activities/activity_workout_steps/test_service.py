"""Who reads an activity's workout steps, on the real database."""

import re

import fitdecode
import pytest

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_workout_steps.crud as steps_crud
import modules.activities.activity_workout_steps.service as steps_service
from tests._factories.activities import DEFAULT_START, make_activity, make_workout_steps
from tests._factories.followers import make_follow
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import make_user

_VISIBILITY = activity_constants.ActivityVisibility
_STEP = {"message_index": 0, "duration_type": "time", "duration_value": 300.0, "notes": "easy"}


@pytest.fixture
def owner(db):
    return make_user(db)


@pytest.fixture
def follower(db, owner):
    user = make_user(db)
    make_follow(db, user.id, owner.id, accepted=True)
    return user


def _shared(db, owner, visibility=_VISIBILITY.FOLLOWERS, **flags):
    activity = make_activity(db, owner.id, visibility=visibility, **flags)
    make_workout_steps(db, activity, [_STEP])
    return activity


class TestAuthenticatedRead:
    def test_the_owner_reads_the_steps_whatever_the_flags_say(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PRIVATE, hide_workout_sets_steps=True)

        page = steps_service.list_activity_workout_steps(activity.id, owner.id, db)

        assert [step.notes for step in page.items] == ["easy"]

    def test_a_follower_reads_the_steps_of_a_followers_only_activity(self, db, owner, follower):
        activity = _shared(db, owner)

        page = steps_service.list_activity_workout_steps(activity.id, follower.id, db)

        assert (page.total, page.items[0].duration_value) == (1, 300.0)

    def test_hide_workout_sets_steps_gives_a_follower_an_empty_page(self, db, owner, follower):
        activity = _shared(db, owner, hide_workout_sets_steps=True)

        page = steps_service.list_activity_workout_steps(activity.id, follower.id, db)

        assert (page.items, page.total) == ([], 0)

    def test_the_other_hide_flags_do_not_withhold_the_steps(self, db, owner, follower):
        activity = _shared(db, owner, hide_laps=True, hide_hr=True, hide_start_time=True)

        assert steps_service.list_activity_workout_steps(activity.id, follower.id, db).total == 1

    def test_a_stranger_gets_not_found_for_an_activity_that_does_not_exist(self, db, owner):
        activity = _shared(db, owner)

        with pytest.raises(core_exceptions.NotFoundError):
            steps_service.list_activity_workout_steps(activity.id, make_user(db).id, db)

    def test_the_steps_a_viewer_sees_with_the_activity_are_the_first_page_unless_hidden(self, db, owner, follower):
        activity = _shared(db, owner, hide_workout_sets_steps=True)

        assert steps_service.list_for_activity(activity, follower.id, db, detail_locked=False).total == 0
        assert steps_service.list_for_activity(activity, None, db, detail_locked=False).total == 0
        assert steps_service.list_for_activity(activity, owner.id, db, detail_locked=False).total == 1


class TestPublicRead:
    @pytest.fixture(autouse=True)
    def _links_on(self, db):
        edit_server_settings(db, public_shareable_links=True)

    def test_the_steps_of_a_public_activity_are_served(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PUBLIC)

        [step] = steps_service.list_public_activity_workout_steps(activity.id, db).items

        assert step.notes == "easy"

    @pytest.mark.parametrize("visibility", [_VISIBILITY.FOLLOWERS, _VISIBILITY.PRIVATE])
    def test_an_activity_that_is_not_public_is_not_found(self, db, owner, visibility):
        activity = _shared(db, owner, visibility)

        with pytest.raises(core_exceptions.NotFoundError):
            steps_service.list_public_activity_workout_steps(activity.id, db)

    def test_a_hidden_activity_is_not_found_and_a_hidden_collection_serves_no_steps(self, db, owner):
        hidden = _shared(db, owner, _VISIBILITY.PUBLIC, is_hidden=True)
        collapsed = _shared(
            db,
            owner,
            _VISIBILITY.PUBLIC,
            hide_workout_sets_steps=True,
            start_time=DEFAULT_START.replace(day=12),
            end_time=DEFAULT_START.replace(day=12, hour=9),
        )

        with pytest.raises(core_exceptions.NotFoundError):
            steps_service.list_public_activity_workout_steps(hidden.id, db)
        assert steps_service.list_public_activity_workout_steps(collapsed.id, db).total == 0

    def test_turning_public_links_off_makes_the_activity_not_found(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PUBLIC)
        edit_server_settings(db, public_shareable_links=False)

        with pytest.raises(core_exceptions.NotFoundError):
            steps_service.list_public_activity_workout_steps(activity.id, db)


#: Each metric's parent flags, with a step's target types, the durations that end on the metric and the repeats that do.
_METRICS = [
    (
        ["hide_hr"],
        ["heart_rate", "heart_rate_lap"],
        ["hr_less_than", "hr_greater_than"],
        ["repeat_until_hr_less_than", "repeat_until_hr_greater_than"],
    ),
    (
        ["hide_power"],
        ["power", "power_3s", "power_10s", "power_30s", "power_lap"],
        [
            "power_less_than",
            "power_greater_than",
            "power_3s_less_than",
            "power_10s_less_than",
            "power_30s_less_than",
            "power_3s_greater_than",
            "power_10s_greater_than",
            "power_30s_greater_than",
            "power_lap_less_than",
            "power_lap_greater_than",
        ],
        [
            "repeat_until_power_less_than",
            "repeat_until_power_greater_than",
            "repeat_until_power_last_lap_less_than",
            "repeat_until_max_power_last_lap_less_than",
        ],
    ),
    (["hide_cadence"], ["cadence"], [], []),
    (["hide_speed", "hide_pace"], ["speed", "speed_lap"], [], []),
    (["hide_calories"], [], ["calories"], ["repeat_until_calories"]),
]
_METRIC_FLAGS = [flag for flags, *_ in _METRICS for flag in flags]


class TestMetricFlags:
    """A step's target and duration follow the flag of the metric their types name."""

    def _read(self, db, activity, viewer_id):
        return steps_service.list_for_activity(activity, viewer_id, db, detail_locked=False).items

    def _planned(self, db, owner, steps, **flags):
        activity = make_activity(db, owner.id, visibility=_VISIBILITY.PUBLIC, **flags)
        make_workout_steps(db, activity, [{"message_index": index, **step} for index, step in enumerate(steps)])
        return activity

    @pytest.mark.parametrize(
        ("flag", "targets", "durations", "repeats"),
        [
            pytest.param(flag, targets, durations, repeats, id=flag)
            for flags, targets, durations, repeats in _METRICS
            for flag in flags
        ],
    )
    def test_a_flag_clears_the_values_of_its_metric_and_keeps_the_rest_of_the_step(
        self, db, owner, follower, flag, targets, durations, repeats
    ):
        activity = self._planned(
            db,
            owner,
            [
                *(
                    {"duration_type": "time", "duration_value": 300.0, "target_type": t, "target_value": 4}
                    for t in targets
                ),
                *({"duration_type": d, "duration_value": 250.0, "target_type": "open"} for d in durations),
                *({"duration_type": r, "duration_value": 1.0, "target_value": 250} for r in repeats),
            ],
            **{flag: True},
        )

        for viewer_id in (follower.id, None):
            assert [
                (s.duration_type, s.duration_value, s.target_type, s.target_value)
                for s in self._read(db, activity, viewer_id)
            ] == [
                *(("time", 300.0, t, None) for t in targets),
                *((d, None, "open", None) for d in durations),
                *((r, 1.0, None, None) for r in repeats),
            ]

    def test_a_flag_leaves_the_values_of_the_other_metrics(self, db, owner, follower):
        activity = self._planned(
            db,
            owner,
            [
                {"target_type": "heart_rate", "target_value": 4},
                {"target_type": "power", "target_value": 5},
                {"duration_type": "calories", "duration_value": 200.0},
            ],
            hide_hr=True,
        )

        assert [(s.target_value, s.duration_value) for s in self._read(db, activity, follower.id)] == [
            (None, None),
            (5, None),
            (None, 200.0),
        ]

    def test_a_step_whose_duration_and_target_are_two_metrics_answers_to_both_flags(self, db, owner, follower):
        step = {
            "duration_type": "hr_greater_than",
            "duration_value": 250.0,
            "target_type": "power",
            "target_value": 5,
        }
        both = self._planned(db, owner, [step], hide_hr=True, hide_power=True)
        power = self._planned(db, owner, [step], hide_power=True)

        [masked] = self._read(db, both, follower.id)
        [half_masked] = self._read(db, power, follower.id)

        assert (masked.duration_value, masked.target_value) == (None, None)
        assert (half_masked.duration_value, half_masked.target_value) == (250.0, None)

    def test_a_flag_clears_both_values_of_a_step_when_both_are_its_metric(self, db, owner, follower):
        step = {
            "duration_type": "hr_greater_than",
            "duration_value": 250.0,
            "target_type": "heart_rate",
            "target_value": 4,
        }
        activity = self._planned(db, owner, [step], hide_hr=True)

        [masked] = self._read(db, activity, follower.id)

        assert (masked.duration_value, masked.target_value) == (None, None)

    def test_what_no_metric_flag_covers_is_served_with_every_flag_set(self, db, owner, follower):
        activity = self._planned(
            db,
            owner,
            [
                {"duration_type": "time", "duration_value": 300.0, "target_type": "swim_stroke", "target_value": 9},
                {"duration_type": "reps", "duration_value": 12.0},
                {"duration_type": "repeat_until_steps_cmplt", "duration_value": 0.0, "target_value": 3},
                {"duration_type": None, "duration_value": 5.0, "target_type": None, "target_value": 7},
            ],
            **dict.fromkeys(_METRIC_FLAGS, True),
        )

        assert [(s.duration_value, s.target_value) for s in self._read(db, activity, follower.id)] == [
            (300.0, 9),
            (12.0, None),
            (0.0, 3),
            (5.0, 7),
        ]

    def test_the_owner_reads_every_value_whatever_the_flags_say(self, db, owner):
        activity = self._planned(
            db,
            owner,
            [
                {"target_type": "heart_rate", "target_value": 4},
                {"duration_type": "power_greater_than", "duration_value": 1250.0},
            ],
            **dict.fromkeys(_METRIC_FLAGS, True),
        )

        [target, duration] = self._read(db, activity, owner.id)

        assert (target.target_value, duration.duration_value) == (4, 1250.0)

    def test_every_metric_type_of_the_fit_profile_is_covered(self):
        [message] = [m for m in fitdecode.profile.MESSAGE_TYPES.values() if m.name == "workout_step"]
        types = {
            field.name: set(field.type.enum.values())
            for field in message.fields.values()
            if field.name.endswith("_type")
        }
        metric = re.compile(r"(^|_)(hr|heart_rate|power|cadence|speed|calories)(_|$)")

        assert {name for name in types["target_type"] if metric.search(name)} == {
            t for _, ts, _, _ in _METRICS for t in ts
        }
        assert {name for name in types["duration_type"] if metric.search(name)} == {
            name for _, _, durations, repeats in _METRICS for name in (*durations, *repeats)
        }


class TestExerciseLabels:
    """A step carries its own name and the canonical keys of its FIT exercise codes."""

    def _read(self, db, owner, *steps):
        activity = make_activity(db, owner.id)
        make_workout_steps(db, activity, [{"message_index": index, **step} for index, step in enumerate(steps)])
        return steps_service.list_activity_workout_steps(activity.id, owner.id, db).items

    def test_the_codes_resolve_to_their_catalogue_keys_and_the_name_is_carried(self, db, owner):
        [step] = self._read(db, owner, {"exercise_category": 28, "exercise_name": 61, "name": "Heavy day with Bob"})

        assert (step.exercise_category_key, step.exercise_name_key, step.name) == (
            "squat",
            "squat",
            "Heavy day with Bob",
        )

    def test_category_zero_and_exercise_zero_are_real_codes(self, db, owner):
        [step] = self._read(db, owner, {"exercise_category": 0, "exercise_name": 1})

        assert (step.exercise_category_key, step.exercise_name_key) == ("bench_press", "barbell_bench_press")

    def test_a_code_the_catalogue_does_not_know_has_no_key(self, db, owner):
        [unknown_exercise, unknown_category] = self._read(
            db,
            owner,
            {"exercise_category": 0, "exercise_name": 60000},
            {"exercise_category": 60000, "exercise_name": 1},
        )

        assert (unknown_exercise.exercise_category_key, unknown_exercise.exercise_name_key) == ("bench_press", None)
        assert (unknown_category.exercise_category_key, unknown_category.exercise_name_key) == (None, None)

    def test_a_step_without_codes_has_no_keys_and_no_name(self, db, owner):
        [step] = self._read(db, owner, {"duration_type": "time"})

        assert (step.exercise_category_key, step.exercise_name_key, step.name) == (None, None, None)

    def test_the_profile_export_shape_carries_no_keys(self, db, owner):
        activity = make_activity(db, owner.id)
        make_workout_steps(db, activity, [{"message_index": 0, "exercise_category": 28, "exercise_name": 61}])

        [exported] = steps_crud.get_activities_workout_steps([activity.id], db)

        assert "exercise_category_key" not in exported.model_dump()


class TestNameFollowsTheStepsPrivacy:
    def test_a_follower_reads_the_name_unless_the_steps_are_hidden(self, db, owner, follower):
        shown = make_activity(db, owner.id, visibility=_VISIBILITY.FOLLOWERS)
        make_workout_steps(db, shown, [{"message_index": 0, "name": "Heavy day with Bob"}])
        hidden = make_activity(
            db,
            owner.id,
            visibility=_VISIBILITY.FOLLOWERS,
            hide_workout_sets_steps=True,
            start_time=DEFAULT_START.replace(day=12),
            end_time=DEFAULT_START.replace(day=12, hour=9),
        )
        make_workout_steps(db, hidden, [{"message_index": 0, "name": "Heavy day with Bob"}])

        assert [s.name for s in steps_service.list_activity_workout_steps(shown.id, follower.id, db).items] == [
            "Heavy day with Bob"
        ]
        assert steps_service.list_activity_workout_steps(hidden.id, follower.id, db).items == []
        assert steps_service.list_for_activity(hidden, follower.id, db, detail_locked=False).items == []
        assert steps_service.list_for_activity(hidden, None, db, detail_locked=False).items == []

    def test_a_stranger_reads_no_name_of_a_private_activity(self, db, owner):
        activity = make_activity(db, owner.id, visibility=_VISIBILITY.PRIVATE)
        make_workout_steps(db, activity, [{"message_index": 0, "name": "Heavy day with Bob"}])

        with pytest.raises(core_exceptions.NotFoundError):
            steps_service.list_activity_workout_steps(activity.id, make_user(db).id, db)
