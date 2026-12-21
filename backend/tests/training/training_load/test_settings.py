"""The training load settings: defaults, the versioned write, their effect on loads and the profile archive."""

import jasil.runtime as platform_runtime
import pytest

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.training.training_load.constants as training_load_constants
import modules.training.training_load.integration_service as training_load_integration
import modules.training.training_load.service as service
import modules.training.training_load.subscribers as training_load_subscribers
from tests._factories.activities import make_activity
from tests._factories.training import make_effort, make_threshold, recompute_loads
from tests._factories.users import make_user

_LOAD_URL = f"{core_config.ROOT_PATH}/training/load"
_URL = f"{_LOAD_URL}/settings"
_RUN_DAY = "2025-03-10"


@pytest.fixture
def me(committed_sessions, sign_in):
    with committed_sessions() as db:
        created = make_user(db, timezone="UTC")
        db.commit()
    return sign_in(created)


@pytest.fixture
def make_run(committed_sessions):
    """Return a function that commits a user's run measurable by pace and by heart rate, an hour at threshold."""

    def make(user_id):
        with committed_sessions() as db:
            make_threshold(db, user_id, metric="threshold_pace", sport="run", value=270)
            make_threshold(db, user_id, metric="threshold_hr", value=170)
            make_threshold(db, user_id, metric="resting_hr", value=50)
            make_threshold(db, user_id, metric="max_hr", value=190)
            run = make_activity(db, user_id, activity_type=activity_constants.ActivityType.RUN.stored, distance=10000)
            make_effort(db, run, hr_min_bpm=170)
            db.commit()
            recompute_loads(db, user_id)
        return run

    return make


def _run_first_by_heart_rate(signed_in):
    return signed_in.client.put(_URL, json={"heart_rate_first_sports": ["run"]}, headers={"If-Match": '"1"'})


def _method_of(signed_in, run):
    return signed_in.client.get(f"{_LOAD_URL}/activities/{run.id}").json()["method"]


def _load_on_the_run_day(signed_in):
    window = {"start_date": "2025-03-09", "end_date": "2025-03-12"}
    days = signed_in.client.get(_LOAD_URL, params=window).json()["days"]
    return next(day["load"] for day in days if day["date"] == _RUN_DAY)


def test_the_sports_offered_are_the_ones_with_another_method():
    assert {"run", "bike", "swim"} == training_load_constants.HEART_RATE_FIRST_SPORTS


class TestRoutes:
    def test_a_new_user_measures_no_sport_by_heart_rate_first(self, me):
        answer = me.client.get(_URL)

        assert answer.status_code == 200
        assert answer.json() == {"heart_rate_first_sports": [], "version": 1}
        assert answer.headers["ETag"] == '"1"'

    def test_the_sports_are_replaced_without_repeats(self, me):
        answer = me.client.put(
            _URL, json={"heart_rate_first_sports": ["swim", "run", "run"]}, headers={"If-Match": '"1"'}
        )

        assert answer.status_code == 200
        assert answer.json() == {"heart_rate_first_sports": ["run", "swim"], "version": 2}
        assert me.client.get(_URL).json() == answer.json()

    def test_a_write_without_the_version_read_is_refused(self, me):
        assert me.client.put(_URL, json={"heart_rate_first_sports": []}).status_code == 428

    def test_a_stale_write_is_refused(self, me):
        me.client.put(_URL, json={"heart_rate_first_sports": ["run"]}, headers={"If-Match": '"1"'})

        stale = me.client.put(_URL, json={"heart_rate_first_sports": []}, headers={"If-Match": '"1"'})

        assert stale.status_code == 412
        assert me.client.get(_URL).json()["heart_rate_first_sports"] == ["run"]

    @pytest.mark.parametrize(
        "body",
        [{}, {"heart_rate_first_sports": ["chess"]}, {"heart_rate_first_sports": [], "version": 3}],
    )
    def test_an_invalid_body_is_refused(self, me, body):
        assert me.client.put(_URL, json=body, headers={"If-Match": '"1"'}).status_code == 422

    def test_a_sport_whose_only_method_is_heart_rate_is_refused(self, me):
        answer = me.client.put(_URL, json={"heart_rate_first_sports": ["run", "hike"]}, headers={"If-Match": '"1"'})

        assert answer.status_code == 422
        assert me.client.get(_URL).json() == {"heart_rate_first_sports": [], "version": 1}


class TestEffectThroughTheRoutes:
    def test_the_write_changes_the_method_of_an_activity_load(self, me, make_run):
        run = make_run(me.user.id)
        before = _method_of(me, run)

        assert _run_first_by_heart_rate(me).status_code == 200
        assert (before, _method_of(me, run)) == ("pace", "heart_rate")

    def test_the_write_changes_the_load_series(self, me, make_run):
        training_load_subscribers.register_bus_subscribers(platform_runtime.get_active_platform().events)
        make_run(me.user.id)
        before = _load_on_the_run_day(me)

        assert _run_first_by_heart_rate(me).status_code == 200
        after = _load_on_the_run_day(me)
        assert before > 0
        assert after == 100.0
        assert before != after

    @pytest.mark.parametrize("writer", [0, 1])
    def test_the_write_changes_only_the_writers_loads(self, sign_in, committed_sessions, make_run, writer):
        with committed_sessions() as db:
            users = [make_user(db, timezone="UTC"), make_user(db, timezone="UTC")]
            db.commit()
        athletes = [sign_in(user) for user in users]
        runs = [make_run(user.id) for user in users]
        before = [_method_of(athlete, run) for athlete, run in zip(athletes, runs, strict=True)]

        assert _run_first_by_heart_rate(athletes[writer]).status_code == 200
        after = [_method_of(athlete, run) for athlete, run in zip(athletes, runs, strict=True)]
        assert before == ["pace", "pace"]
        assert after[writer] == "heart_rate"
        assert after[1 - writer] == "pace"


class TestEffect:
    def test_the_setting_changes_the_method_of_a_stored_activity(self, db, user):
        make_threshold(db, user.id, metric="threshold_pace", sport="run", value=270)
        make_threshold(db, user.id, metric="threshold_hr", value=170)
        make_threshold(db, user.id, metric="resting_hr", value=50)
        make_threshold(db, user.id, metric="max_hr", value=190)
        run = make_activity(db, user.id, activity_type=activity_constants.ActivityType.RUN.stored, distance=10000)
        make_effort(db, run)
        before = service.activity_load(user.id, run.id, db).method

        training_load_integration.profile_section().restore(
            [{"heart_rate_first_sports": ["run"], "version": 7}], user.id, {}, db
        )

        assert (before, service.activity_load(user.id, run.id, db).method) == ("pace", "heart_rate")


class TestProfileArchive:
    def test_the_settings_are_exported_and_an_invalid_record_is_skipped(self, db, user):
        section = training_load_integration.profile_section()

        assert section.restore([{"heart_rate_first_sports": ["chess"]}, {}], user.id, {}, db) == 0
        assert [row.heart_rate_first_sports for row in section.export(user.id, db)] == [[]]

    def test_a_setting_written_by_the_route_is_exported_and_restored_on_another_account(
        self, me, sign_in, committed_sessions
    ):
        assert _run_first_by_heart_rate(me).status_code == 200
        section = training_load_integration.profile_section()

        with committed_sessions() as db:
            archived = [row.model_dump(mode="json") for row in section.export(me.user.id, db)]
            other = make_user(db, timezone="UTC")
            staged = section.restore(archived, other.id, {}, db)
            db.commit()

        assert [record["heart_rate_first_sports"] for record in archived] == [["run"]]
        assert staged == 1
        assert sign_in(other).client.get(_URL).json()["heart_rate_first_sports"] == ["run"]

    def test_a_valid_record_after_an_invalid_one_is_restored(self, db, user):
        section = training_load_integration.profile_section()
        records = [{"heart_rate_first_sports": ["chess"]}, {"heart_rate_first_sports": ["run"]}]

        staged = section.restore(records, user.id, {}, db)

        assert staged == 1
        assert service.get_settings(user.id, db).heart_rate_first_sports == ["run"]

    def test_a_record_with_a_sport_whose_only_method_is_heart_rate_is_skipped(self, db, user):
        section = training_load_integration.profile_section()

        assert section.restore([{"heart_rate_first_sports": ["run", "hike"]}], user.id, {}, db) == 0
        assert service.get_settings(user.id, db).heart_rate_first_sports == []
