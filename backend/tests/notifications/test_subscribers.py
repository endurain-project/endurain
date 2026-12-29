"""The event consumers that raise notifications, on the real database.

Each is driven the two ways production does: published on the bus, where a failure is absorbed, and called through the
durable registry, where it propagates so the job retries. The outcome is the stored notification rows and the
realtime hint the recipient's browser would get.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jasil.runtime as platform_runtime
import pytest
from jasil.events import Event, new_event
from jasil.jobs.registry import JobHandlerRegistry
from jasil.testing import capture_hints
from sqlalchemy import select

import modules.activities.activity.constants as activity_constants
import modules.activities.activity.events as activity_events
import modules.activities.activity.service as activity_service
import modules.activities.activity_ingestion.events as activity_ingestion_events
import modules.activities.activity_social.crud as activity_social_crud
import modules.activities.activity_social.events as activity_social_events
import modules.activities.activity_social.service as activity_social_service
import modules.auth.account_security.events as account_security_events
import modules.auth.authentication.events as authentication_events
import modules.auth.identity_providers.events as idp_events
import modules.auth.known_devices.events as known_devices_events
import modules.auth.mfa_backup_codes.events as backup_codes_events
import modules.auth.password_reset_tokens.events as password_reset_events
import modules.auth.sign_up_tokens.events as sign_up_events
import modules.followers.events as followers_events
import modules.followers.integration_service as followers_integration
import modules.followers.service as followers_service
import modules.notifications.constants as notifications_constants
import modules.notifications.models as notifications_models
import modules.notifications.subscriber_registry as notifications_subscriber_registry
import modules.notifications.subscribers as notifications_subscribers
import modules.users.users.events as users_events
import modules.users.users.schema as users_schema
import modules.websocket.keys as websocket_keys
from modules.activities.activity_streams.constants import EffortKind
from tests._factories.activities import (
    DEFAULT_START,
    make_activity,
    make_activity_at,
    make_best_efforts,
    make_comment,
    make_like,
    make_parsed_activity,
)
from tests._factories.followers import make_follow
from tests._factories.identity_links import make_identity_provider
from tests._factories.notifications import make_notification_of
from tests._factories.users import make_user
from tests._helpers.concurrency import run_while_held

_TYPES = notifications_constants.NotificationType
_CHANGE = account_security_events.AccountSecurityChange


@dataclass(frozen=True)
class Delivery:
    """One event a notification consumer reacts to.

    Attributes:
        event_type: The event's type.
        subscriber_id: The consumer's durable subscriber id.
        payload: Builds the event payload from the recipient's id, the named user's id and a provider id.
        notification_type: The notification the consumer stores.
        ws_message: The realtime message it pushes.
        options: The options it stores, given the named user and the provider's name.
    """

    event_type: str
    subscriber_id: str
    payload: Callable[[str, str, str], dict]
    notification_type: notifications_constants.NotificationType
    ws_message: str
    options: Callable[[users_schema.UserRead, str], dict]


def _naming(named: users_schema.UserRead, _idp_name: str) -> dict:
    return {"user_id": str(named.id), "user_name": named.name, "user_username": named.username}


def _change(change: _CHANGE, **extra: object) -> Callable[[users_schema.UserRead, str], dict]:
    return lambda _named, _idp_name: {"change": change.value, **extra}


_ACTIVITY_ID = "11111111-1111-4111-8111-111111111111"
_SECURITY = notifications_constants.ACCOUNT_SECURITY_CHANGED_WS_MESSAGE

_DELIVERIES = {
    "new-activity": Delivery(
        activity_events.ACTIVITY_CREATED,
        notifications_subscribers.ACTIVITY_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, _idp: {"activity_id": _ACTIVITY_ID, "user_id": me},
        _TYPES.NEW_ACTIVITY,
        notifications_constants.NEW_ACTIVITY_WS_MESSAGE,
        lambda _named, _idp_name: {"activity_id": _ACTIVITY_ID},
    ),
    "follow-requested": Delivery(
        followers_events.FOLLOWER_REQUESTED,
        notifications_subscribers.FOLLOWER_REQUESTED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, other, _idp: {"requester_user_id": other, "target_user_id": me},
        _TYPES.NEW_FOLLOWER_REQUEST,
        notifications_constants.NEW_FOLLOWER_REQUEST_WS_MESSAGE,
        _naming,
    ),
    "follow-accepted": Delivery(
        followers_events.FOLLOWER_ACCEPTED,
        notifications_subscribers.FOLLOWER_ACCEPTED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, other, _idp: {"accepter_user_id": other, "requester_user_id": me},
        _TYPES.NEW_FOLLOWER_REQUEST_ACCEPTED,
        notifications_constants.NEW_FOLLOWER_REQUEST_ACCEPTED_WS_MESSAGE,
        _naming,
    ),
    "idp-linked": Delivery(
        idp_events.IDP_LINKED,
        notifications_subscribers.IDP_LINKED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, idp: {"user_id": me, "idp_id": idp},
        _TYPES.IDP_LINKED,
        notifications_constants.IDP_LINKED_WS_MESSAGE,
        lambda _named, idp_name: {"idp_id": "", "idp_name": idp_name},
    ),
    "account-security-changed": Delivery(
        account_security_events.ACCOUNT_SECURITY_CHANGED,
        notifications_subscribers.ACCOUNT_SECURITY_CHANGED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, _idp: {
            "user_id": me,
            "change": _CHANGE.ROLE_CHANGED_BY_ADMIN.value,
            "access_type": "admin",
        },
        _TYPES.ACCOUNT_SECURITY_CHANGED,
        _SECURITY,
        _change(_CHANGE.ROLE_CHANGED_BY_ADMIN, access_type="admin"),
    ),
    "account-security-idp-unlinked": Delivery(
        account_security_events.ACCOUNT_SECURITY_CHANGED,
        notifications_subscribers.ACCOUNT_SECURITY_CHANGED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, idp: {"user_id": me, "change": _CHANGE.IDENTITY_PROVIDER_UNLINKED.value, "idp_id": idp},
        _TYPES.ACCOUNT_SECURITY_CHANGED,
        _SECURITY,
        lambda _named, idp_name: {
            "change": _CHANGE.IDENTITY_PROVIDER_UNLINKED.value,
            "idp_id": "",
            "idp_name": idp_name,
        },
    ),
    "password-reset-completed": Delivery(
        password_reset_events.PASSWORD_RESET_COMPLETED,
        notifications_subscribers.PASSWORD_RESET_COMPLETED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, _idp: {"user_id": me},
        _TYPES.ACCOUNT_SECURITY_CHANGED,
        _SECURITY,
        _change(_CHANGE.PASSWORD_RESET),
    ),
    "password-reset-completed-links-removed": Delivery(
        password_reset_events.PASSWORD_RESET_COMPLETED,
        notifications_subscribers.PASSWORD_RESET_COMPLETED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, _idp: {"user_id": me, "identity_links_removed": True},
        _TYPES.ACCOUNT_SECURITY_CHANGED,
        _SECURITY,
        _change(_CHANGE.PASSWORD_RESET, identity_links_removed=True),
    ),
    "password-set-by-admin-links-removed": Delivery(
        account_security_events.ACCOUNT_SECURITY_CHANGED,
        notifications_subscribers.ACCOUNT_SECURITY_CHANGED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, _idp: {
            "user_id": me,
            "change": _CHANGE.PASSWORD_SET_BY_ADMIN.value,
            "identity_links_removed": True,
        },
        _TYPES.ACCOUNT_SECURITY_CHANGED,
        _SECURITY,
        _change(_CHANGE.PASSWORD_SET_BY_ADMIN, identity_links_removed=True),
    ),
    "account-locked": Delivery(
        authentication_events.ACCOUNT_LOCKED,
        notifications_subscribers.ACCOUNT_LOCKED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, _idp: {"user_id": me},
        _TYPES.ACCOUNT_SECURITY_CHANGED,
        _SECURITY,
        _change(_CHANGE.ACCOUNT_LOCKED),
    ),
    "mfa-locked": Delivery(
        authentication_events.MFA_LOCKED,
        notifications_subscribers.MFA_LOCKED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, _idp: {"user_id": me},
        _TYPES.ACCOUNT_SECURITY_CHANGED,
        _SECURITY,
        _change(_CHANGE.MFA_LOCKED),
    ),
    "step-up-session-ended": Delivery(
        account_security_events.STEP_UP_SESSION_ENDED,
        notifications_subscribers.STEP_UP_SESSION_ENDED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, _idp: {"user_id": me},
        _TYPES.ACCOUNT_SECURITY_CHANGED,
        _SECURITY,
        _change(_CHANGE.STEP_UP_SESSION_ENDED),
    ),
    "step-up-locked": Delivery(
        account_security_events.STEP_UP_LOCKED,
        notifications_subscribers.STEP_UP_LOCKED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, _idp: {"user_id": me},
        _TYPES.ACCOUNT_SECURITY_CHANGED,
        _SECURITY,
        _change(_CHANGE.STEP_UP_LOCKED),
    ),
    "refresh-reuse": Delivery(
        authentication_events.REFRESH_REUSE_DETECTED,
        notifications_subscribers.REFRESH_REUSE_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, _idp: {"user_id": me},
        _TYPES.ACCOUNT_SECURITY_CHANGED,
        _SECURITY,
        _change(_CHANGE.REFRESH_TOKEN_REUSE_DETECTED),
    ),
    "backup-code-used": Delivery(
        backup_codes_events.BACKUP_CODE_USED,
        notifications_subscribers.BACKUP_CODE_USED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, _idp: {"user_id": me, "backup_codes_remaining": 4},
        _TYPES.ACCOUNT_SECURITY_CHANGED,
        _SECURITY,
        _change(_CHANGE.BACKUP_CODE_USED, backup_codes_remaining=4),
    ),
    "new-device-sign-in": Delivery(
        known_devices_events.NEW_DEVICE_SIGN_IN,
        notifications_subscribers.NEW_DEVICE_SIGN_IN_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, _idp: {
            "user_id": me,
            "browser": "Firefox",
            "operating_system": "Linux",
            "device_type": "PC",
            "ip_address": "10.0.0.1",
            "method": "password",
            "signed_in_at": "2026-01-01T10:00:00Z",
        },
        _TYPES.NEW_DEVICE_SIGN_IN,
        notifications_constants.NEW_DEVICE_SIGN_IN_WS_MESSAGE,
        lambda _named, _idp_name: {"browser": "Firefox", "operating_system": "Linux", "ip_address": "10.0.0.1"},
    ),
    "sign-up-approval": Delivery(
        sign_up_events.SIGN_UP_APPROVAL_REQUESTED,
        notifications_subscribers.ADMIN_SIGN_UP_APPROVAL_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, other, _idp: {"user_id": other, "admin_user_id": me},
        _TYPES.ADMIN_NEW_SIGN_UP_APPROVAL_REQUEST,
        notifications_constants.ADMIN_NEW_SIGN_UP_APPROVAL_REQUEST_WS_MESSAGE,
        _naming,
    ),
    "admin-promoted": Delivery(
        users_events.USERS_ADMIN_PROMOTED,
        notifications_subscribers.ADMIN_USER_PROMOTED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, other, _idp: {"user_id": other, "admin_user_id": me},
        _TYPES.ADMIN_USER_PROMOTED,
        notifications_constants.ADMIN_USER_PROMOTED_WS_MESSAGE,
        _naming,
    ),
    "range-refresh-finished": Delivery(
        activity_ingestion_events.ACTIVITY_RANGE_REFRESH_FINISHED,
        notifications_subscribers.RANGE_REFRESH_FINISHED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, _idp: {
            "user_id": me,
            "job_id": "22222222-2222-4222-8222-222222222222",
            "provider": "strava",
            "start_date": "2026-01-01",
            "end_date": "2026-02-01",
            "outcome": "failed",
            "error_code": "provider_unavailable",
        },
        _TYPES.PROVIDER_SYNC_FINISHED,
        notifications_constants.PROVIDER_SYNC_FINISHED_WS_MESSAGE,
        lambda _named, _idp_name: {
            "provider": "strava",
            "data": "activities",
            "start_date": "2026-01-01",
            "end_date": "2026-02-01",
            "outcome": "failed",
            "error_code": "provider_unavailable",
        },
    ),
    # A Garmin Connect refresh job names its provider garminconnect, and the notification carries the same name
    "garmin-range-refresh-finished": Delivery(
        activity_ingestion_events.ACTIVITY_RANGE_REFRESH_FINISHED,
        notifications_subscribers.RANGE_REFRESH_FINISHED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, _idp: {
            "user_id": me,
            "job_id": "33333333-3333-4333-8333-333333333333",
            "provider": "garmin",
            "start_date": "2024-03-24",
            "end_date": "2026-12-18",
            "outcome": "succeeded",
        },
        _TYPES.PROVIDER_SYNC_FINISHED,
        notifications_constants.PROVIDER_SYNC_FINISHED_WS_MESSAGE,
        lambda _named, _idp_name: {
            "provider": "garmin",
            "data": "activities",
            "start_date": "2024-03-24",
            "end_date": "2026-12-18",
            "outcome": "succeeded",
            "error_code": None,
        },
    ),
    "bulk-import-finished": Delivery(
        activity_ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED,
        notifications_subscribers.BULK_IMPORT_FINISHED_NOTIFICATION_SUBSCRIBER_ID,
        lambda me, _other, _idp: {
            "user_id": me,
            "job_id": "44444444-4444-4444-8444-444444444444",
            "import_source": "garmin",
            "outcome": "succeeded",
            "error_code": None,
            "files_imported": 12,
            "files_skipped": 3,
            "files_failed": 1,
        },
        _TYPES.BULK_IMPORT_FINISHED,
        notifications_constants.BULK_IMPORT_FINISHED_WS_MESSAGE,
        lambda _named, _idp_name: {
            "import_source": "garmin",
            "outcome": "succeeded",
            "error_code": None,
            "files_imported": 12,
            "files_skipped": 3,
            "files_failed": 1,
        },
    ),
}


@dataclass(frozen=True)
class Scene:
    """The users and provider a delivery's event names.

    Attributes:
        me: The recipient.
        other: The user the notification names, where it names one.
        idp_id: A stored provider.
        idp_name: That provider's name.
    """

    me: users_schema.UserRead
    other: users_schema.UserRead
    idp_id: uuid.UUID
    idp_name: str

    def event(self, delivery: Delivery, *, event_id: str | None = None, recipient_id: uuid.UUID | None = None) -> Event:
        """Build the delivery's event; ``recipient_id`` replaces the recipient, to name a user that is gone."""
        payload = delivery.payload(str(recipient_id or self.me.id), str(self.other.id), str(self.idp_id))
        return new_event(delivery.event_type, payload, source="test", event_id=event_id)

    def expected_options(self, delivery: Delivery) -> dict:
        """The options the consumer is expected to store."""
        options = delivery.options(self.other, self.idp_name)
        return {**options, "idp_id": str(self.idp_id)} if "idp_id" in options else options


@pytest.fixture
def scene(db) -> Scene:
    idp_id = make_identity_provider(db, "keycloak")
    me, other = make_user(db), make_user(db)
    make_follow(db, other.id, me.id, accepted=False)
    return Scene(me, other, idp_id, "Provider keycloak")


@pytest.fixture
def hints():
    return capture_hints(platform_runtime.get_active_platform())


@pytest.fixture
def durable() -> JobHandlerRegistry:
    registry = JobHandlerRegistry()
    notifications_subscriber_registry.register_durable_handlers(registry)
    return registry


@pytest.fixture
def bus():
    events = platform_runtime.get_active_platform().events
    notifications_subscriber_registry.register_bus_subscribers(events)
    return events


def _stored(db) -> list[notifications_models.Notification]:
    return list(db.scalars(select(notifications_models.Notification)))


_EVERY_DELIVERY = pytest.mark.parametrize("delivery", _DELIVERIES.values(), ids=_DELIVERIES.keys())


@_EVERY_DELIVERY
def test_an_event_published_on_the_bus_stores_the_notification_and_pushes_it(db, scene, hints, bus, delivery):
    bus.publish(scene.event(delivery))

    (row,) = _stored(db)
    assert (row.user_id, row.type, row.read) == (scene.me.id, delivery.notification_type.stored, False)
    assert row.options == scene.expected_options(delivery)
    assert hints == [
        (
            websocket_keys.user_key(scene.me.id),
            {"message": delivery.ws_message, "notification_id": str(row.id)},
        )
    ]


@_EVERY_DELIVERY
def test_a_redelivered_event_stores_and_pushes_once(db, scene, hints, durable, delivery):
    handler = durable.get(delivery.subscriber_id)
    event = scene.event(delivery)

    handler(event)
    handler(event)

    assert len(_stored(db)) == 1
    assert len(hints) == 1


@_EVERY_DELIVERY
def test_an_event_for_a_user_that_is_gone_is_dropped_without_failing_the_job(db, scene, hints, durable, delivery):
    durable.get(delivery.subscriber_id)(scene.event(delivery, recipient_id=uuid.uuid4()))

    assert _stored(db) == []
    assert hints == []


def test_a_leg_of_a_multisport_activity_creates_no_notification_while_its_parent_does(db, scene, hints, durable):
    handler = durable.get(notifications_subscribers.ACTIVITY_NOTIFICATION_SUBSCRIBER_ID)
    parent_id = str(uuid.uuid4())

    def created(activity_id: str, parent: str | None) -> Event:
        payload = {"activity_id": activity_id, "user_id": str(scene.me.id), "parent_activity_id": parent}
        return new_event(activity_events.ACTIVITY_CREATED, payload, source="test")

    for _ in range(3):
        handler(created(str(uuid.uuid4()), parent_id))
    assert _stored(db) == []
    assert hints == []

    handler(created(parent_id, None))

    (row,) = _stored(db)
    assert (row.user_id, row.type, row.options) == (
        scene.me.id,
        _TYPES.NEW_ACTIVITY.stored,
        {"activity_id": parent_id},
    )


def _created_with_channel(user_id: uuid.UUID, channel: str | None, *, with_channel: bool = True) -> Event:
    payload = {"activity_id": str(uuid.uuid4()), "user_id": str(user_id), "parent_activity_id": None}
    if with_channel:
        payload["channel"] = channel
    return new_event(activity_events.ACTIVITY_CREATED, payload, source="test")


@pytest.mark.parametrize(
    "channel",
    [
        activity_constants.SOURCE_CHANNEL_UPLOAD,
        activity_constants.SOURCE_CHANNEL_STRAVA_SYNC,
        activity_constants.SOURCE_CHANNEL_GARMIN_SYNC,
        activity_constants.SOURCE_CHANNEL_MANUAL,
        None,
    ],
)
def test_an_activity_that_did_not_come_from_a_bulk_import_creates_its_notification(db, scene, hints, durable, channel):
    durable.get(notifications_subscribers.ACTIVITY_NOTIFICATION_SUBSCRIBER_ID)(
        _created_with_channel(scene.me.id, channel)
    )

    (row,) = _stored(db)
    assert (row.user_id, row.type) == (scene.me.id, _TYPES.NEW_ACTIVITY.stored)
    assert len(hints) == 1


def test_a_bulk_imported_activity_creates_no_notification_and_no_push(db, scene, hints, durable, bus):
    event = _created_with_channel(scene.me.id, activity_constants.SOURCE_CHANNEL_BULK_IMPORT)

    durable.get(notifications_subscribers.ACTIVITY_NOTIFICATION_SUBSCRIBER_ID)(event)
    bus.publish(event)

    assert _stored(db) == []
    assert hints == []


def test_a_created_event_written_before_the_channel_existed_still_notifies(db, scene, hints, durable):
    event = _created_with_channel(scene.me.id, None, with_channel=False)

    durable.get(notifications_subscribers.ACTIVITY_NOTIFICATION_SUBSCRIBER_ID)(event)

    (row,) = _stored(db)
    assert row.type == _TYPES.NEW_ACTIVITY.stored
    assert len(hints) == 1


def test_every_consumer_is_registered_for_both_delivery_paths(durable):
    registered = durable.subscriber_ids()

    assert {d.subscriber_id for d in _DELIVERIES.values()} < registered
    assert notifications_subscribers.FOLLOWER_REQUEST_REMOVED_NOTIFICATION_SUBSCRIBER_ID in registered
    assert {
        notifications_subscribers.ACTIVITY_LIKE_NOTIFICATION_SUBSCRIBER_ID,
        notifications_subscribers.ACTIVITY_COMMENT_NOTIFICATION_SUBSCRIBER_ID,
    } < registered
    assert notifications_subscribers.PERSONAL_RECORD_NOTIFICATION_SUBSCRIBER_ID in registered
    assert len(registered) == 21


def test_a_malformed_event_fails_the_durable_job_and_is_absorbed_on_the_bus(db, hints, durable, bus):
    event = new_event(activity_events.ACTIVITY_CREATED, {"activity_id": "x"}, source="test")

    with pytest.raises(ValueError, match="activity_id"):
        durable.get(notifications_subscribers.ACTIVITY_NOTIFICATION_SUBSCRIBER_ID)(event)
    bus.publish(event)

    assert _stored(db) == []
    assert hints == []


class TestPersonalRecord:
    """A new activity that beats records notifies its owner once, whatever the number of records."""

    @pytest.fixture
    def owner(self, db):
        return make_user(db)

    @pytest.fixture
    def run(self, db, owner):
        """Return a function that stores a run of the owner with a best 5 km and 10 km, some days ago."""

        def make(five_k: float, ten_k: float, *, days_ago: int = 0):
            start = datetime.now(UTC) - timedelta(days=days_ago, hours=1)
            activity = make_activity(db, owner.id, start_time=start, end_time=start + timedelta(minutes=50), distance=0)
            make_best_efforts(db, activity, {EffortKind.DISTANCE_5K: five_k, EffortKind.DISTANCE_10K: ten_k})
            return activity

        return make

    @staticmethod
    def _event(activity, **payload) -> Event:
        return new_event(
            activity_events.ACTIVITY_CREATED,
            {"activity_id": str(activity.id), "user_id": str(activity.user_id), **payload},
            source="test",
        )

    @staticmethod
    def _told(db) -> list[notifications_models.Notification]:
        return [row for row in _stored(db) if row.type == _TYPES.PERSONAL_RECORD.stored]

    def test_the_owner_is_told_of_the_first_record_and_how_many_there_are(self, db, hints, bus, owner, run):
        run(1300.0, 2700.0, days_ago=30)
        new = run(1200.0, 2600.0)

        bus.publish(self._event(new, channel=activity_constants.SOURCE_CHANNEL_GARMIN_SYNC))

        (row,) = self._told(db)
        assert (row.user_id, row.read) == (owner.id, False)
        assert row.options == {"activity_id": str(new.id), "record_type": "run_10k", "record_count": 2}
        assert (
            websocket_keys.user_key(owner.id),
            {"message": notifications_constants.PERSONAL_RECORD_WS_MESSAGE, "notification_id": str(row.id)},
        ) in hints

    def test_a_redelivered_event_stores_and_pushes_once(self, db, hints, durable, run):
        run(1300.0, 2700.0, days_ago=30)
        event = self._event(run(1200.0, 2600.0))
        handler = durable.get(notifications_subscribers.PERSONAL_RECORD_NOTIFICATION_SUBSCRIBER_ID)

        handler(event)
        handler(event)

        assert len(self._told(db)) == len(hints) == 1

    @pytest.mark.parametrize(
        "payload",
        [
            {"channel": activity_constants.SOURCE_CHANNEL_BULK_IMPORT},
            {"parent_activity_id": "11111111-1111-4111-8111-111111111111"},
        ],
        ids=["bulk import", "leg"],
    )
    def test_a_bulk_import_and_a_leg_tell_of_no_record(self, db, hints, durable, run, payload):
        run(1300.0, 2700.0, days_ago=30)

        durable.get(notifications_subscribers.PERSONAL_RECORD_NOTIFICATION_SUBSCRIBER_ID)(
            self._event(run(1200.0, 2600.0), **payload)
        )

        assert self._told(db) == []
        assert hints == []

    def test_an_activity_that_beats_no_record_tells_nothing(self, db, hints, durable, run):
        run(1100.0, 2500.0, days_ago=30)

        durable.get(notifications_subscribers.PERSONAL_RECORD_NOTIFICATION_SUBSCRIBER_ID)(
            self._event(run(1200.0, 2600.0))
        )

        assert self._told(db) == []
        assert hints == []


class TestFollowRequested:
    """The target is told of a request, unless it was removed before the event is delivered."""

    @staticmethod
    def _event(requester_id: uuid.UUID, target_id: uuid.UUID) -> Event:
        return new_event(
            followers_events.FOLLOWER_REQUESTED,
            {"requester_user_id": str(requester_id), "target_user_id": str(target_id)},
            source="test",
        )

    @pytest.mark.parametrize(
        "end",
        [
            lambda requester, target, db: followers_service.reject_follow_request(target, requester, db),
            lambda requester, target, db: followers_service.block_user(target, requester, db),
        ],
        ids=["removed", "blocked"],
    )
    def test_a_request_removed_before_delivery_creates_nothing(self, db, hints, durable, end):
        requester, target = make_user(db), make_user(db)
        make_follow(db, requester.id, target.id, accepted=False)
        end(requester.id, target.id, db)
        hints.clear()

        durable.get(notifications_subscribers.FOLLOWER_REQUESTED_NOTIFICATION_SUBSCRIBER_ID)(
            self._event(requester.id, target.id)
        )

        assert _stored(db) == []
        assert hints == []

    def test_a_request_accepted_before_delivery_still_notifies_the_target(self, db, durable):
        requester, target = make_user(db), make_user(db)
        make_follow(db, requester.id, target.id, accepted=False)
        followers_service.accept_follow_request(target.id, requester.id, db)

        durable.get(notifications_subscribers.FOLLOWER_REQUESTED_NOTIFICATION_SUBSCRIBER_ID)(
            self._event(requester.id, target.id)
        )

        assert [(row.user_id, row.type) for row in _stored(db)] == [(target.id, _TYPES.NEW_FOLLOWER_REQUEST.stored)]

    def test_a_request_removed_while_it_is_notified_waits_and_finds_the_notification(
        self, committed_sessions, durable, monkeypatch
    ):
        with committed_sessions() as db:
            requester, target = make_user(db), make_user(db)
            make_follow(db, requester.id, target.id, accepted=False)
            db.commit()

        def remove(db):
            followers_service.reject_follow_request(target.id, requester.id, db)
            return len(_stored(db))

        notified, removed = run_while_held(
            committed_sessions,
            monkeypatch,
            followers_integration,
            "lock_follow",
            lambda _db: durable.get(notifications_subscribers.FOLLOWER_REQUESTED_NOTIFICATION_SUBSCRIBER_ID)(
                self._event(requester.id, target.id)
            ),
            remove,
        )

        assert (notified.error, removed.error) == (None, None)
        assert removed.result == 1


class TestFollowRequestRemoved:
    @staticmethod
    def _event(requester, target) -> Event:
        return new_event(
            followers_events.FOLLOWER_REQUEST_REMOVED,
            {"requester_user_id": str(requester.id), "target_user_id": str(target.id)},
            source="test",
        )

    @staticmethod
    def _request_notification(db, requester, target):
        return make_notification_of(
            db,
            target.id,
            _TYPES.NEW_FOLLOWER_REQUEST,
            {"user_id": str(requester.id), "user_name": requester.name, "user_username": requester.username},
        )

    def test_the_request_notification_is_taken_back_and_the_target_told_once(self, db, hints, bus):
        requester, target, other = make_user(db), make_user(db), make_user(db)
        self._request_notification(db, requester, target)
        kept = self._request_notification(db, other, target)
        event = self._event(requester, target)

        bus.publish(event)
        bus.publish(event)

        assert [n.id for n in _stored(db)] == [kept.id]
        assert hints == [
            (
                websocket_keys.user_key(target.id),
                {"message": notifications_constants.NEW_FOLLOWER_REQUEST_REMOVED_WS_MESSAGE},
            )
        ]

    def test_nothing_is_pushed_when_there_was_nothing_to_take_back(self, db, hints, durable):
        requester, target = make_user(db), make_user(db)

        durable.get(notifications_subscribers.FOLLOWER_REQUEST_REMOVED_NOTIFICATION_SUBSCRIBER_ID)(
            self._event(requester, target)
        )

        assert hints == []


class TestActivityInteractions:
    """A like or a comment notifies the activity owner once per unread (type, actor, activity)."""

    @pytest.fixture
    def owner(self, db):
        return make_user(db)

    @pytest.fixture
    def actor(self, db):
        return make_user(db)

    @pytest.fixture
    def activity(self, db, owner):
        return make_activity(db, owner.id)

    @staticmethod
    def _payload(owner, actor, activity, **ids) -> dict:
        return {
            "activity_id": str(activity.id),
            "activity_owner_id": str(owner.id),
            "user_id": str(actor.id),
            **{key: str(value) for key, value in ids.items()},
        }

    def _like_event(self, owner, actor, activity, like_id) -> Event:
        payload = self._payload(owner, actor, activity, like_id=like_id)
        return new_event(activity_social_events.ACTIVITY_LIKE_CREATED, payload, source="test")

    def _comment_event(self, owner, actor, activity, comment_id) -> Event:
        payload = self._payload(owner, actor, activity, comment_id=comment_id)
        return new_event(activity_social_events.ACTIVITY_COMMENT_CREATED, payload, source="test")

    @staticmethod
    def _options(actor, activity) -> dict:
        return {
            "user_id": str(actor.id),
            "user_name": actor.name,
            "user_username": actor.username,
            "activity_id": str(activity.id),
        }

    def test_a_like_event_on_the_bus_notifies_the_owner_and_pushes(self, db, hints, bus, owner, actor, activity):
        like = make_like(db, activity, actor.id)

        bus.publish(self._like_event(owner, actor, activity, like.id))

        (row,) = _stored(db)
        assert (row.user_id, row.type, row.read) == (owner.id, _TYPES.ACTIVITY_LIKE.stored, False)
        assert row.options == self._options(actor, activity)
        assert hints == [
            (
                websocket_keys.user_key(owner.id),
                {
                    "message": notifications_constants.ACTIVITY_LIKE_WS_MESSAGE,
                    "notification_id": str(row.id),
                },
            )
        ]

    def test_a_comment_event_on_the_bus_notifies_the_owner_without_the_text(
        self, db, hints, bus, owner, actor, activity
    ):
        comment = make_comment(db, activity, actor.id, "a private remark")

        bus.publish(self._comment_event(owner, actor, activity, comment.id))

        (row,) = _stored(db)
        assert (row.user_id, row.type) == (owner.id, _TYPES.ACTIVITY_COMMENT.stored)
        assert row.options == self._options(actor, activity)
        assert "a private remark" not in str(row.options)
        assert [message["message"] for _, message in hints] == [notifications_constants.ACTIVITY_COMMENT_WS_MESSAGE]

    def test_a_redelivered_like_event_stores_and_pushes_once(self, db, hints, durable, owner, actor, activity):
        handler = durable.get(notifications_subscribers.ACTIVITY_LIKE_NOTIFICATION_SUBSCRIBER_ID)
        event = self._like_event(owner, actor, activity, make_like(db, activity, actor.id).id)

        handler(event)
        handler(event)

        assert len(_stored(db)) == 1
        assert len(hints) == 1

    def test_a_redelivered_comment_event_stores_and_pushes_once(self, db, hints, durable, owner, actor, activity):
        handler = durable.get(notifications_subscribers.ACTIVITY_COMMENT_NOTIFICATION_SUBSCRIBER_ID)
        event = self._comment_event(owner, actor, activity, make_comment(db, activity, actor.id).id)

        handler(event)
        handler(event)

        assert len(_stored(db)) == 1
        assert len(hints) == 1

    def test_a_second_like_event_creates_nothing_while_the_first_is_unread(
        self, db, hints, durable, owner, actor, activity
    ):
        handler = durable.get(notifications_subscribers.ACTIVITY_LIKE_NOTIFICATION_SUBSCRIBER_ID)
        first = make_like(db, activity, actor.id)
        handler(self._like_event(owner, actor, activity, first.id))
        activity_social_crud.delete_like(activity.id, first.id, actor.id, db)
        second = make_like(db, activity, actor.id)

        handler(self._like_event(owner, actor, activity, second.id))

        assert len(_stored(db)) == 1
        assert len(hints) == 1

    def test_after_the_first_is_read_a_new_like_event_notifies_again(self, db, hints, durable, owner, actor, activity):
        handler = durable.get(notifications_subscribers.ACTIVITY_LIKE_NOTIFICATION_SUBSCRIBER_ID)
        like = make_like(db, activity, actor.id)
        handler(self._like_event(owner, actor, activity, like.id))
        (first,) = _stored(db)
        first.read = True
        db.commit()
        activity_social_crud.delete_like(activity.id, like.id, actor.id, db)

        handler(self._like_event(owner, actor, activity, make_like(db, activity, actor.id).id))

        assert len(_stored(db)) == 2
        assert len(hints) == 2

    def test_a_second_comment_by_the_same_actor_creates_nothing_while_the_first_is_unread(
        self, db, hints, durable, owner, actor, activity
    ):
        handler = durable.get(notifications_subscribers.ACTIVITY_COMMENT_NOTIFICATION_SUBSCRIBER_ID)
        handler(self._comment_event(owner, actor, activity, make_comment(db, activity, actor.id).id))

        handler(self._comment_event(owner, actor, activity, make_comment(db, activity, actor.id).id))

        assert len(_stored(db)) == 1
        assert len(hints) == 1

    def test_after_the_first_is_read_a_new_comment_event_notifies_again(
        self, db, hints, durable, owner, actor, activity
    ):
        handler = durable.get(notifications_subscribers.ACTIVITY_COMMENT_NOTIFICATION_SUBSCRIBER_ID)
        handler(self._comment_event(owner, actor, activity, make_comment(db, activity, actor.id).id))
        (first,) = _stored(db)
        first.read = True
        db.commit()

        handler(self._comment_event(owner, actor, activity, make_comment(db, activity, actor.id).id))

        assert len(_stored(db)) == 2
        assert len(hints) == 2

    def test_a_like_does_not_hold_back_a_comment_notification(self, db, hints, durable, owner, actor, activity):
        like = make_like(db, activity, actor.id)
        durable.get(notifications_subscribers.ACTIVITY_LIKE_NOTIFICATION_SUBSCRIBER_ID)(
            self._like_event(owner, actor, activity, like.id)
        )

        durable.get(notifications_subscribers.ACTIVITY_COMMENT_NOTIFICATION_SUBSCRIBER_ID)(
            self._comment_event(owner, actor, activity, make_comment(db, activity, actor.id).id)
        )

        assert sorted(row.type for row in _stored(db)) == [_TYPES.ACTIVITY_LIKE.stored, _TYPES.ACTIVITY_COMMENT.stored]

    def test_a_delivered_like_notification_stays_after_the_like_is_removed(
        self, db, hints, durable, owner, actor, activity
    ):
        like = make_like(db, activity, actor.id)
        durable.get(notifications_subscribers.ACTIVITY_LIKE_NOTIFICATION_SUBSCRIBER_ID)(
            self._like_event(owner, actor, activity, like.id)
        )

        activity_social_service.remove_like(activity.id, like.id, actor.id, db)

        (row,) = _stored(db)
        assert (row.user_id, row.type) == (owner.id, _TYPES.ACTIVITY_LIKE.stored)

    @pytest.mark.parametrize("deleted_by", ["author", "owner"])
    def test_a_delivered_comment_notification_stays_after_the_comment_is_deleted(
        self, db, hints, durable, owner, actor, activity, deleted_by
    ):
        comment = make_comment(db, activity, actor.id)
        durable.get(notifications_subscribers.ACTIVITY_COMMENT_NOTIFICATION_SUBSCRIBER_ID)(
            self._comment_event(owner, actor, activity, comment.id)
        )

        activity_social_service.delete_comment(
            activity.id, comment.id, actor.id if deleted_by == "author" else owner.id, db
        )

        (row,) = _stored(db)
        assert (row.user_id, row.type) == (owner.id, _TYPES.ACTIVITY_COMMENT.stored)

    def test_another_actor_or_activity_is_not_coalesced(self, db, hints, durable, owner, actor, activity):
        handler = durable.get(notifications_subscribers.ACTIVITY_COMMENT_NOTIFICATION_SUBSCRIBER_ID)
        other_actor, other_activity = make_user(db), make_activity(db, owner.id)
        for who, where in ((actor, activity), (other_actor, activity), (actor, other_activity)):
            handler(self._comment_event(owner, who, where, make_comment(db, where, who.id).id))

        assert len(_stored(db)) == 3
        assert len(hints) == 3

    def test_a_removed_like_creates_nothing(self, db, hints, durable, owner, actor, activity):
        like = make_like(db, activity, actor.id)
        activity_social_crud.delete_like(activity.id, like.id, actor.id, db)

        durable.get(notifications_subscribers.ACTIVITY_LIKE_NOTIFICATION_SUBSCRIBER_ID)(
            self._like_event(owner, actor, activity, like.id)
        )

        assert _stored(db) == []
        assert hints == []

    def test_a_deleted_comment_creates_nothing(self, db, hints, durable, owner, actor, activity):
        comment = make_comment(db, activity, actor.id)
        activity_social_crud.delete_comment(activity.id, comment.id, db)

        durable.get(notifications_subscribers.ACTIVITY_COMMENT_NOTIFICATION_SUBSCRIBER_ID)(
            self._comment_event(owner, actor, activity, comment.id)
        )

        assert _stored(db) == []
        assert hints == []

    def test_interactions_removed_by_a_block_before_delivery_create_nothing(
        self, db, hints, durable, owner, actor, activity
    ):
        like = make_like(db, activity, actor.id)
        comment = make_comment(db, activity, actor.id)
        activity_social_crud.delete_between(owner.id, actor.id, db)

        durable.get(notifications_subscribers.ACTIVITY_LIKE_NOTIFICATION_SUBSCRIBER_ID)(
            self._like_event(owner, actor, activity, like.id)
        )
        durable.get(notifications_subscribers.ACTIVITY_COMMENT_NOTIFICATION_SUBSCRIBER_ID)(
            self._comment_event(owner, actor, activity, comment.id)
        )

        assert _stored(db) == []
        assert hints == []

    @staticmethod
    def _by_regroup(db, owner):
        """An activity that is regrouped into a multisport activity, and the function that does it."""
        legs = [
            make_activity_at(db, owner.id, DEFAULT_START + timedelta(minutes=20 * i), duration=timedelta(minutes=20))
            for i in range(2)
        ]

        def absorb():
            parent = activity_service.regroup_legs(
                make_parsed_activity(owner.id, activity_type=activity_constants.ActivityType.MULTISPORT.stored),
                [leg.id for leg in legs],
                db,
            )
            assert parent is not None
            return parent.id

        return legs[0], absorb

    @pytest.mark.parametrize("kind", ["like", "comment"])
    def test_an_interaction_moved_before_delivery_notifies_naming_the_surviving_activity(
        self, db, hints, durable, owner, actor, kind
    ):
        activity, absorb = self._by_regroup(db, owner)
        like, comment = make_like(db, activity, actor.id), make_comment(db, activity, actor.id)
        event = (self._like_event if kind == "like" else self._comment_event)(
            owner, actor, activity, like.id if kind == "like" else comment.id
        )
        survivor = absorb()
        subscriber = (
            notifications_subscribers.ACTIVITY_LIKE_NOTIFICATION_SUBSCRIBER_ID
            if kind == "like"
            else notifications_subscribers.ACTIVITY_COMMENT_NOTIFICATION_SUBSCRIBER_ID
        )

        durable.get(subscriber)(event)

        (row,) = _stored(db)
        assert row.options["activity_id"] == str(survivor)

    def test_the_owners_own_comment_creates_nothing(self, db, hints, durable, owner, activity):
        comment = make_comment(db, activity, owner.id)

        durable.get(notifications_subscribers.ACTIVITY_COMMENT_NOTIFICATION_SUBSCRIBER_ID)(
            self._comment_event(owner, owner, activity, comment.id)
        )

        assert _stored(db) == []
        assert hints == []

    def test_a_missing_actor_is_skipped_without_failing_the_job(self, db, hints, durable, owner, actor, activity):
        comment = make_comment(db, activity, actor.id)
        gone = type("Gone", (), {"id": uuid.uuid4()})()

        durable.get(notifications_subscribers.ACTIVITY_COMMENT_NOTIFICATION_SUBSCRIBER_ID)(
            self._comment_event(owner, gone, activity, comment.id)
        )

        assert _stored(db) == []
        assert hints == []


class TestInteractionNotificationsRacingAnAbsorb:
    """A regroup that commits while a handler holds the interaction row leaves a notification that names the surviving
    activity."""

    @pytest.mark.parametrize("kind", ["like", "comment"])
    def test_a_regroup_committing_after_the_handler_took_the_row_repoints_its_notification(
        self, committed_sessions, monkeypatch, kind
    ):
        with committed_sessions() as db:
            owner, actor = make_user(db, timezone="UTC"), make_user(db)
            legs = [
                make_activity_at(
                    db,
                    owner.id,
                    DEFAULT_START + timedelta(minutes=20 * index),
                    duration=timedelta(minutes=20),
                    visibility=activity_constants.ActivityVisibility.PUBLIC,
                )
                for index in range(2)
            ]
            row = make_like(db, legs[0], actor.id) if kind == "like" else make_comment(db, legs[0], actor.id)
            db.commit()
        payload = {
            "activity_id": str(legs[0].id),
            "activity_owner_id": str(owner.id),
            "user_id": str(actor.id),
            f"{kind}_id": str(row.id),
        }
        event_type = (
            activity_social_events.ACTIVITY_LIKE_CREATED
            if kind == "like"
            else activity_social_events.ACTIVITY_COMMENT_CREATED
        )
        handler = (
            notifications_subscribers.notify_activity_like_created_for_event
            if kind == "like"
            else notifications_subscribers.notify_activity_comment_created_for_event
        )

        def regroup(db):
            parent = activity_service.regroup_legs(
                make_parsed_activity(owner.id, activity_type=activity_constants.ActivityType.MULTISPORT.stored),
                [leg.id for leg in legs],
                db,
            )
            db.commit()
            return parent

        first, second = run_while_held(
            committed_sessions,
            monkeypatch,
            activity_social_crud,
            f"lock_{kind}_activity_id",
            lambda _db: handler(new_event(event_type, payload, source="test")),
            regroup,
        )

        assert (first.error, second.error) == (None, None)
        with committed_sessions() as db:
            (stored,) = _stored(db)
        assert stored.options["activity_id"] == str(second.result.id)
