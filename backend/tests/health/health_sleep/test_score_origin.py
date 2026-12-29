"""Whose the scores of a night are: the source's own when it sends one, Endurain's otherwise."""

from datetime import UTC, date, datetime

import pytest

import core.etag as core_etag
import core.exceptions as core_exceptions
import modules.auth.contracts as auth_contracts
import modules.health.health_data_sources.contracts as contracts
import modules.health.health_sleep.schema as sleep_schema
import modules.health.health_sleep.service as sleep_service
from tests._factories.health import make_client_source, store_synced, writer
from tests._factories.users import make_user

_DAY = date(2025, 3, 10)
_NIGHT = {
    "total_sleep_seconds": 28800,
    "deep_sleep_seconds": 5400,
    "light_sleep_seconds": 16200,
    "rem_sleep_seconds": 7200,
}


@pytest.fixture
def user(db):
    return make_user(db, timezone="UTC")


@pytest.fixture
def app(user):
    return contracts.Writer(
        user_id=user.id, app=auth_contracts.ClientApp(app_id="org.example.sleep", app_name="Sleep App")
    )


def _create(db, who, **fields):
    record = sleep_schema.HealthSleepCreate(**{"date": _DAY, **_NIGHT, **fields})
    return sleep_service.create_health_sleep(who, record, db)


def _edit(db, who, record, **changes):
    return sleep_service.edit_health_sleep(
        who, record.id, sleep_schema.HealthSleepUpdate(**changes), db, if_match=core_etag.format_etag(record.version)
    )


def _score(record):
    return record.sleep_score_overall, record.sleep_score_origin


class TestTheUser:
    def test_endurain_scores_the_night_whatever_the_user_sends(self, db, user):
        created = _create(db, writer(user.id), sleep_score_overall=1)

        assert created.sleep_score_origin == "endurain"
        assert created.sleep_score_overall not in (None, 1)

    def test_a_night_without_a_duration_has_no_score(self, db, user):
        created = _create(
            db,
            writer(user.id),
            total_sleep_seconds=None,
            deep_sleep_seconds=None,
            light_sleep_seconds=None,
            rem_sleep_seconds=None,
            resting_heart_rate=50,
        )

        assert _score(created) == (None, None)


class TestAnApp:
    def test_a_score_it_sends_is_kept_with_only_the_ratings_it_sent(self, db, app):
        created = _create(db, app, sleep_score_overall=71)

        assert (_score(created), created.sleep_score_duration) == ((71, "provider"), None)

    def test_a_night_it_does_not_score_is_scored_by_endurain(self, db, app):
        assert _create(db, app).sleep_score_origin == "endurain"

    def test_its_score_survives_a_change_of_the_night(self, db, app):
        created = _create(db, app, sleep_score_overall=71)

        assert _score(_edit(db, app, created, awake_count=9)) == (71, "provider")

    def test_clearing_its_score_makes_endurain_score_the_night(self, db, app):
        created = _create(db, app, sleep_score_overall=71)

        edited = _edit(db, app, created, sleep_score_overall=None)

        assert edited.sleep_score_origin == "endurain"
        assert edited.sleep_score_overall is not None

    def test_a_score_sent_later_replaces_endurains(self, db, app):
        scored = _create(db, app)

        edited = _edit(db, app, scored, sleep_score_overall=71, sleep_score_quality="FAIR")

        assert _score(edited) == (71, "provider")
        # What it did not send was Endurain's, so it is gone with Endurain's score
        assert scored.sleep_score_duration is not None
        assert (edited.sleep_score_quality, edited.sleep_score_duration, edited.deep_percentage_score) == (
            "FAIR",
            None,
            None,
        )

    def test_a_batch_follows_the_same_rules_and_sending_it_again_changes_nothing(self, db, user):
        source = make_client_source(db, user.id)
        scored = {"date": _DAY, **_NIGHT, "sleep_score_overall": 71}
        plain = {"date": date(2025, 3, 11), **_NIGHT}

        first = [store_synced(db, user.id, "sleep", data_source=source, **night) for night in (scored, plain)]
        again = [store_synced(db, user.id, "sleep", data_source=source, **night) for night in (scored, plain)]

        assert [night.sleep_score_origin for night in first] == ["provider", "endurain"]
        assert first == again


class TestAProvider:
    def test_its_score_is_its_own_and_a_night_it_does_not_score_has_none(self, db, user):
        scored = store_synced(db, user.id, "sleep", date=_DAY, **_NIGHT, sleep_score_overall=81)
        plain = store_synced(db, user.id, "sleep", date=date(2025, 3, 11), **_NIGHT)

        assert (_score(scored), _score(plain)) == ((81, "provider"), (None, None))

    def test_a_score_it_takes_back_leaves_no_owner(self, db, user):
        store_synced(db, user.id, "sleep", date=_DAY, **_NIGHT, sleep_score_overall=81)

        assert _score(store_synced(db, user.id, "sleep", date=_DAY, sleep_score_overall=None)) == (None, None)

    @pytest.mark.parametrize("fill", [False, True])
    def test_a_time_that_contradicts_the_stored_night_is_left_out(self, db, user, fill):
        times = {"sleep_end_time_gmt": datetime(2025, 3, 10, 6, tzinfo=UTC)}
        store_synced(db, user.id, "sleep", date=_DAY, **_NIGHT, **times)

        late = datetime(2025, 3, 10, 7, tzinfo=UTC)
        night = store_synced(
            db, user.id, "sleep", date=_DAY, fill=fill, sleep_start_time_gmt=late, resting_heart_rate=50
        )

        assert (night.sleep_start_time_gmt, night.sleep_end_time_gmt) == (None, times["sleep_end_time_gmt"])
        assert night.resting_heart_rate == 50


class TestTheClock:
    def test_a_local_time_is_kept_as_sent_and_served_without_an_offset(self, db, user):
        created = _create(db, writer(user.id), sleep_start_time_local="2025-03-09T23:15:00+05:30")

        assert created.sleep_start_time_local == datetime(2025, 3, 9, 23, 15)

    def test_an_edit_that_puts_the_start_after_the_stored_end_is_refused(self, db, user):
        created = _create(
            db,
            writer(user.id),
            sleep_start_time_gmt="2025-03-09T22:00:00Z",
            sleep_end_time_gmt="2025-03-10T06:00:00Z",
        )

        with pytest.raises(core_exceptions.InvalidInputError):
            _edit(db, writer(user.id), created, sleep_start_time_gmt="2025-03-10T07:00:00Z", awake_count=1)


def test_the_new_readings_are_stored_with_their_decimal(db, user):
    created = _create(
        db, writer(user.id), avg_spo2_percent=96.4, overnight_hrv_sdnn_ms=45.5, avg_skin_temp_celsius=34.2
    )

    assert (created.avg_spo2_percent, created.overnight_hrv_sdnn_ms, created.avg_skin_temp_celsius) == (
        96.4,
        45.5,
        34.2,
    )
