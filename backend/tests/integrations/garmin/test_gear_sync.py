"""The Garmin Connect gear sync on the real database: the gear stored and the activities it is assigned to."""

from datetime import UTC, datetime

import garminconnect
import pytest
from sqlalchemy import select

import core.database as core_database
import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
import modules.gears.gear.integration_service as gears_integration
import modules.gears.gear.models as gear_models
import modules.integrations.garmin.gear_service as garmin_gear_service
import modules.integrations.garmin.models as garmin_models
from tests._factories import garmin as garmin_factories
from tests._factories.activities import make_activity
from tests._factories.gears import gear_payload, make_gear
from tests._factories.users import make_user
from tests.integrations.garmin.conftest import notifications_of, stored_token


def _gears(sessions, user):
    with sessions() as db:
        return list(
            db.scalars(
                select(gear_models.Gear)
                .where(gear_models.Gear.user_id == user.id, gear_models.Gear.garminconnect_gear_id.is_not(None))
                .order_by(gear_models.Gear.garminconnect_gear_id)
            )
        )


def _sync_gear_is_on(sessions, user) -> bool:
    with sessions() as db:
        return db.scalars(
            select(garmin_models.GarminLinks.sync_gear).where(garmin_models.GarminLinks.user_id == user.id)
        ).one()


class TestGearSync:
    def test_the_gear_is_stored_and_gear_sync_turns_on(self, account, linked, rate_limits, committed_sessions):
        account.gear = [
            garmin_factories.gear_payload("g-shoes"),
            garmin_factories.gear_payload(
                "g-bike", gearTypeName="Bike", gearMakeName="Canyon", gearModelName="Grail", displayName="Gravel"
            ),
            garmin_factories.gear_payload("g-old", gearStatusName="retired", displayName="Old shoes"),
        ]

        assert garmin_gear_service.get_user_gear(linked.id, rate_limits) is True

        bike, old, shoes = _gears(committed_sessions, linked)
        assert (bike.nickname, bike.brand, bike.model, bike.active) == ("Gravel", "Canyon", "Grail", True)
        assert (shoes.nickname, shoes.brand, shoes.model, shoes.active) == ("Road shoes", "Nike", "Pegasus", True)
        assert old.active is False
        assert bike.gear_type != shoes.gear_type
        assert _sync_gear_is_on(committed_sessions, linked) is True
        assert account.called("get_gear") == [(42,)]

    def test_a_piece_without_a_display_name_is_named_after_its_custom_make_and_model(
        self, account, linked, rate_limits, committed_sessions
    ):
        account.gear = [garmin_factories.gear_payload("g-1", displayName="", customMakeModel="Home built")]

        garmin_gear_service.get_user_gear(linked.id, rate_limits)

        assert [gear.nickname for gear in _gears(committed_sessions, linked)] == ["Home built"]

    def test_a_piece_without_a_make_or_model_stores_none(self, account, linked, rate_limits, committed_sessions):
        account.gear = [garmin_factories.gear_payload("g-1", gearMakeName="", gearModelName=None)]

        garmin_gear_service.get_user_gear(linked.id, rate_limits)

        [gear] = _gears(committed_sessions, linked)
        assert (gear.brand, gear.model) == (None, None)

    def test_gear_already_stored_is_not_stored_twice_and_a_hand_made_gear_is_kept(
        self, account, linked, rate_limits, committed_sessions
    ):
        with committed_sessions() as db:
            make_gear(db, linked.id, nickname="By hand")
            db.commit()
        account.gear = [garmin_factories.gear_payload("g-1")]
        garmin_gear_service.get_user_gear(linked.id, rate_limits)
        account.gear = [
            garmin_factories.gear_payload("g-1"),
            garmin_factories.gear_payload("g-2", displayName="Trail shoes"),
        ]

        assert garmin_gear_service.get_user_gear(linked.id, rate_limits) is True

        assert [gear.garminconnect_gear_id for gear in _gears(committed_sessions, linked)] == ["g-1", "g-2"]
        with committed_sessions() as db:
            nicknames = set(db.scalars(select(gear_models.Gear.nickname).where(gear_models.Gear.user_id == linked.id)))
        assert "By hand" in nicknames

    def test_another_users_gear_with_the_same_garmin_id_does_not_count_as_stored(
        self, account, linked, make_linked, rate_limits, committed_sessions
    ):
        account.gear = [garmin_factories.gear_payload("g-1")]
        other = make_linked()
        garmin_gear_service.get_user_gear(other.id, rate_limits)

        garmin_gear_service.get_user_gear(linked.id, rate_limits)

        assert len(_gears(committed_sessions, linked)) == 1

    def test_an_unlinked_user_is_not_synced_and_gear_sync_stays_off(
        self, account, unlinked, rate_limits, committed_sessions
    ):
        assert garmin_gear_service.get_user_gear(unlinked.id, rate_limits) is False

        assert _sync_gear_is_on(committed_sessions, unlinked) is False
        assert account.calls == []

    def test_gear_sync_stays_off_when_the_account_was_unlinked_while_the_gear_was_fetched(
        self, account, linked, rate_limits, committed_sessions
    ):
        account.gear = [garmin_factories.gear_payload("g-1")]

        def unlink_meanwhile(method):
            if method == "get_gear":
                with committed_sessions() as db:
                    row = db.scalars(
                        select(garmin_models.GarminLinks).where(garmin_models.GarminLinks.user_id == linked.id)
                    ).one()
                    row.token = None
                    db.commit()

        account.on_call = unlink_meanwhile

        assert garmin_gear_service.get_user_gear(linked.id, rate_limits) is False

        assert _sync_gear_is_on(committed_sessions, linked) is False

    def test_a_gear_answer_that_is_not_a_list_is_a_garmin_failure_and_gear_sync_stays_off(
        self, account, linked, rate_limits, committed_sessions
    ):
        account.gear = {"uuid": "a"}

        with pytest.raises(core_exceptions.DependencyFailedError):
            garmin_gear_service.get_user_gear(linked.id, rate_limits)

        assert _sync_gear_is_on(committed_sessions, linked) is False

    def test_garmin_is_called_with_no_database_connection_checked_out(self, account, linked, rate_limits):
        account.gear = [garmin_factories.gear_payload("g-1")]
        checked_out: list[tuple[str, int]] = []
        account.on_call = lambda method: checked_out.append((method, core_database.engine.pool.checkedout()))

        garmin_gear_service.get_user_gear(linked.id, rate_limits)

        assert {method for method, _ in checked_out} == {"get_device_last_used", "get_gear"}
        assert {count for _, count in checked_out} == {0}


class TestKeyLinkedAccount:
    def test_a_job_for_a_key_linked_account_asks_garmin_nothing_and_gear_sync_stays_off(
        self, key_linked, personal_api, rate_limits, committed_sessions
    ):
        assert garmin_gear_service.get_user_gear(key_linked.id, rate_limits) is False

        assert personal_api.requests == []
        assert _sync_gear_is_on(committed_sessions, key_linked) is False
        assert _gears(committed_sessions, key_linked) == []


class TestRejectedToken:
    def test_an_expired_token_unlinks_the_account_and_leaves_gear_sync_off(
        self, account, linked, rate_limits, committed_sessions
    ):
        account.fail("get_device_last_used", garminconnect.GarminConnectAuthenticationError("401"))

        assert garmin_gear_service.get_user_gear(linked.id, rate_limits) is False

        assert stored_token(committed_sessions, linked.id) is None
        assert _sync_gear_is_on(committed_sessions, linked) is False
        assert len(notifications_of(committed_sessions, linked.id)) == 1

    def test_a_token_that_expires_during_an_outage_fails_the_sync_and_keeps_the_account_linked(
        self, account, linked, rate_limits, committed_sessions
    ):
        account.on_call = lambda _method: account.expiring_tokens.add("access-1")
        account.refresh_error = garminconnect.GarminConnectAuthenticationError("DI token refresh failed: 503")
        account.fail("get_device_last_used", garminconnect.GarminConnectAuthenticationError("401"))

        with pytest.raises(garminconnect.GarminConnectConnectionError):
            garmin_gear_service.get_user_gear(linked.id, rate_limits)

        assert stored_token(committed_sessions, linked.id) is not None
        assert notifications_of(committed_sessions, linked.id) == []


class TestRateLimit:
    def test_a_rate_limit_is_recorded_and_surfaces_with_when_it_clears_and_leaves_gear_sync_off(
        self, account, linked, rate_limits, committed_sessions
    ):
        account.fail("get_gear", garminconnect.GarminConnectTooManyRequestsError("429"))
        before = datetime.now(UTC)

        with pytest.raises(core_exceptions.TooManyRequestsError) as raised:
            garmin_gear_service.get_user_gear(linked.id, rate_limits)

        assert raised.value.scope == core_exceptions.TooManyRequestsScope.PROVIDER
        assert raised.value.retry_at is not None and raised.value.retry_at > before
        assert rate_limits.rate_limited_until(linked.id) == raised.value.retry_at
        assert stored_token(committed_sessions, linked.id) is not None
        assert _sync_gear_is_on(committed_sessions, linked) is False


class TestGearOfActivities:
    def test_activities_carrying_a_garmin_gear_id_get_the_matching_local_gear(
        self, account, linked, rate_limits, committed_sessions
    ):
        with committed_sessions() as db:
            matched = make_activity(db, linked.id, garminconnect_gear_ids=["g-1"])
            unmatched = make_activity(db, linked.id, garminconnect_gear_ids=["g-other"], start_time=matched.start_time)
            plain = make_activity(db, linked.id)
            db.commit()
        account.gear = [garmin_factories.gear_payload("g-1")]

        garmin_gear_service.get_user_gear(linked.id, rate_limits)

        [gear] = _gears(committed_sessions, linked)
        with committed_sessions() as db:
            assigned = {row.id: row.gear_ids for row in db.scalars(select(activity_models.Activity)).all()}
        assert assigned[matched.id] == [gear.id]
        assert assigned[unmatched.id] == []
        assert assigned[plain.id] == []

    def test_an_activity_whose_gear_is_not_stored_stays_without_gear(
        self, account, linked, rate_limits, committed_sessions
    ):
        with committed_sessions() as db:
            activity = make_activity(db, linked.id, garminconnect_gear_ids=["g-other"])
            db.commit()
        account.gear = [garmin_factories.gear_payload("g-1")]

        assert garmin_gear_service.get_user_gear(linked.id, rate_limits) is True

        with committed_sessions() as db:
            assert db.get(activity_models.Activity, activity.id).gear_ids == []


class TestGearList:
    def test_a_gear_answer_is_the_list_garmin_sent(self):
        assert garmin_gear_service.gear_list([{"uuid": "a"}]) == [{"uuid": "a"}]

    def test_a_gear_answer_that_is_not_a_list_is_a_garmin_failure(self):
        with pytest.raises(core_exceptions.DependencyFailedError):
            garmin_gear_service.gear_list({"uuid": "a"})


class TestSetActivitiesGear:
    def test_gear_the_activity_type_does_not_take_is_not_counted(self, db):
        user = make_user(db)
        gears_integration.create_multiple_gears(
            [gear_payload("Bike", user_id=user.id, garminconnect_gear_id="g-bike")], user.id, db
        )
        make_activity(db, user.id, garminconnect_gear_ids=["g-bike"])

        assert garmin_gear_service.set_activities_gear(user.id, db) == 0

    def test_every_garmin_gear_of_an_activity_is_linked_the_first_of_each_type_it_takes(self, db):
        user = make_user(db)
        gears_integration.create_multiple_gears(
            [
                gear_payload("Shoes", user_id=user.id, garminconnect_gear_id="g-shoes", gear_type="shoes"),
                gear_payload("Treadmill", user_id=user.id, garminconnect_gear_id="g-mill", gear_type="treadmill"),
                gear_payload("Spare", user_id=user.id, garminconnect_gear_id="g-spare", gear_type="shoes"),
            ],
            user.id,
            db,
        )
        by_garmin_id = {gear.garminconnect_gear_id: gear.id for gear in gears_integration.get_gear_user(user.id, db)}
        activity = make_activity(
            db,
            user.id,
            activity_type=activity_constants.ActivityType.TREADMILL_RUN.stored,
            garminconnect_gear_ids=["g-shoes", "g-mill", "g-spare"],
        )

        assert garmin_gear_service.set_activities_gear(user.id, db) == 1

        db.expire_all()
        assert sorted(db.get(activity_models.Activity, activity.id).gear_ids) == sorted(
            [by_garmin_id["g-shoes"], by_garmin_id["g-mill"]]
        )
