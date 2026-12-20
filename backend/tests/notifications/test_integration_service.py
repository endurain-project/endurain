"""The notifications surface other modules consume: staged notices, the cleanup of an erased user and the push."""

import uuid
from datetime import date

import jasil.runtime as platform_runtime
import pytest
from jasil.testing import capture_hints
from pydantic import ValidationError
from sqlalchemy import select

import modules.notifications.constants as notifications_constants
import modules.notifications.crud as notifications_crud
import modules.notifications.integration_service as notifications_integration
import modules.notifications.models as notifications_models
import modules.websocket.keys as websocket_keys
from tests._factories.notifications import make_notification_of
from tests._factories.users import make_user

_TYPES = notifications_constants.NotificationType


def _stored(db) -> list[notifications_models.Notification]:
    return list(db.scalars(select(notifications_models.Notification)))


class TestStagedNotices:
    def test_a_garmin_notice_is_staged_for_the_user_and_not_committed(self, committed_sessions):
        with committed_sessions() as db:
            user = make_user(db)
            db.commit()

        with committed_sessions() as db:
            notification, ws_message = notifications_integration.create_garmin_token_expired_notification(
                user.id, db, method="password"
            )
            assert [(n.id, n.user_id, n.type) for n in _stored(db)] == [
                (notification.id, user.id, _TYPES.GARMIN_TOKEN_EXPIRED.stored)
            ]
            db.rollback()
            assert _stored(db) == []
        assert ws_message == notifications_constants.GARMIN_UNLINKED_WS_MESSAGE

    @pytest.mark.parametrize("method", ["password", "personal_api_key", None])
    def test_a_garmin_notice_carries_how_the_account_was_linked(self, db, method):
        user = make_user(db)

        notification, _ = notifications_integration.create_garmin_token_expired_notification(user.id, db, method=method)

        assert notification.options.method == method
        (row,) = _stored(db)
        assert row.options == {"method": method}

    def test_a_garmin_notice_stored_with_no_options_reads_from_the_database_as_a_null_method(self, db):
        user = make_user(db)
        stored = make_notification_of(db, user.id, _TYPES.GARMIN_TOKEN_EXPIRED)

        read = notifications_crud.get_user_notification_by_id(stored.id, user.id, db)

        assert read is not None and read.options.method is None

    def test_a_garmin_notice_refuses_a_method_it_does_not_know(self, db):
        user = make_user(db)

        with pytest.raises(ValidationError):
            notifications_integration.create_garmin_token_expired_notification(user.id, db, method="oauth")

    def test_a_strava_notice_carries_no_day_when_the_token_was_only_rejected(self, db):
        user = make_user(db)

        notification, ws_message = notifications_integration.create_strava_token_expired_notification(user.id, db)

        assert notification.type == _TYPES.STRAVA_TOKEN_EXPIRED
        assert notification.options.delete_on is None
        assert ws_message == notifications_constants.STRAVA_UNLINKED_WS_MESSAGE

    def test_a_revoked_strava_notice_carries_the_day_the_data_is_deleted(self, db):
        user = make_user(db)

        notification, _ = notifications_integration.create_strava_token_expired_notification(
            user.id, db, delete_on=date(2026, 11, 12)
        )

        assert notification.options.delete_on == date(2026, 11, 12)
        (row,) = _stored(db)
        assert row.options == {"delete_on": "2026-11-12"}

    def test_a_strava_data_deleted_notice_is_staged_for_the_user(self, db):
        user = make_user(db)

        notification, ws_message = notifications_integration.create_strava_data_deleted_notification(user.id, db)

        assert (notification.user_id, notification.type) == (user.id, _TYPES.STRAVA_DATA_DELETED)
        assert ws_message == notifications_constants.STRAVA_DATA_DELETED_WS_MESSAGE


class TestProviderSyncFinished:
    def test_a_finished_sync_notice_is_staged_for_the_user_and_not_committed(self, committed_sessions):
        with committed_sessions() as db:
            user = make_user(db)
            db.commit()

        with committed_sessions() as db:
            notification, ws_message = notifications_integration.create_provider_sync_finished_notification(
                user.id,
                db,
                provider="garminconnect",
                data="health",
                start_date=date(2026, 1, 1),
                end_date=date(2026, 2, 1),
                outcome="succeeded",
                error_code=None,
            )
            assert [(n.id, n.user_id, n.type) for n in _stored(db)] == [
                (notification.id, user.id, _TYPES.PROVIDER_SYNC_FINISHED.stored)
            ]
            db.rollback()
            assert _stored(db) == []
        assert ws_message == notifications_constants.PROVIDER_SYNC_FINISHED_WS_MESSAGE

    def test_the_options_are_stored_and_read_back_from_the_database(self, db):
        user = make_user(db)

        notification, _ = notifications_integration.create_provider_sync_finished_notification(
            user.id,
            db,
            provider="strava",
            data="activities",
            start_date=date(2026, 1, 1),
            end_date=date(2026, 2, 1),
            outcome="failed",
            error_code="provider_unavailable",
        )

        (row,) = _stored(db)
        assert row.options == {
            "provider": "strava",
            "data": "activities",
            "start_date": "2026-01-01",
            "end_date": "2026-02-01",
            "outcome": "failed",
            "error_code": "provider_unavailable",
        }
        read = notifications_crud.get_user_notification_by_id(notification.id, user.id, db)
        assert read == notification
        assert read.options.end_date == date(2026, 2, 1)

    def test_a_provider_it_does_not_know_is_refused(self, db):
        user = make_user(db)

        with pytest.raises(ValidationError):
            notifications_integration.create_provider_sync_finished_notification(
                user.id,
                db,
                provider="polar",
                data="health",
                start_date=date(2026, 1, 1),
                end_date=date(2026, 2, 1),
                outcome="succeeded",
                error_code=None,
            )


def test_erasing_a_user_removes_the_notifications_that_name_them(db):
    owner, erased = make_user(db), make_user(db)
    make_notification_of(
        db,
        owner.id,
        _TYPES.NEW_FOLLOWER_REQUEST,
        {"user_id": str(erased.id), "user_name": erased.name, "user_username": erased.username},
    )
    kept = make_notification_of(db, owner.id, _TYPES.GARMIN_TOKEN_EXPIRED)

    notifications_integration.delete_notifications_naming_user(erased.id, db)

    assert [n.id for n in _stored(db)] == [kept.id]


def test_the_push_reaches_the_users_channel_with_the_message_and_the_notification_id(db):
    user = make_user(db)
    notification = make_notification_of(db, user.id, _TYPES.GARMIN_TOKEN_EXPIRED)
    hints = capture_hints(platform_runtime.get_active_platform())

    notifications_integration.push_notification(user.id, notification, "GARMIN_TOKEN_EXPIRED_NOTIFICATION")

    assert hints == [
        (
            websocket_keys.user_key(user.id),
            {"message": "GARMIN_TOKEN_EXPIRED_NOTIFICATION", "notification_id": str(notification.id)},
        )
    ]


def _interaction(db, owner, actor, notification_type):
    options = {
        "user_id": str(actor.id),
        "user_name": actor.name,
        "user_username": actor.username,
        "activity_id": str(uuid.uuid4()),
    }
    return make_notification_of(db, owner.id, notification_type, options)


def test_erasing_a_user_removes_the_interaction_notifications_that_name_them(db):
    owner, erased = make_user(db), make_user(db)
    _interaction(db, owner, erased, _TYPES.ACTIVITY_LIKE)
    _interaction(db, owner, erased, _TYPES.ACTIVITY_COMMENT)
    kept = make_notification_of(db, owner.id, _TYPES.GARMIN_TOKEN_EXPIRED)

    notifications_integration.delete_notifications_naming_user(erased.id, db)

    assert [n.id for n in _stored(db)] == [kept.id]


def test_a_block_cleaner_stages_deleting_the_interaction_notifications_between_two_users(db):
    a, b, third = make_user(db), make_user(db), make_user(db)
    _interaction(db, a, b, _TYPES.ACTIVITY_LIKE)
    _interaction(db, b, a, _TYPES.ACTIVITY_COMMENT)
    kept = _interaction(db, a, third, _TYPES.ACTIVITY_LIKE)

    notifications_integration.delete_interaction_notifications_between(a.id, b.id, db)

    assert [n.id for n in _stored(db)] == [kept.id]
