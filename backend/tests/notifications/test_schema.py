"""Tests for notification Pydantic schemas."""

import typing
import uuid
from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

import modules.notifications.schema as notifications_schema

_ID_1 = uuid.uuid4()
_ID_2 = uuid.uuid4()

IDP_ID = uuid.UUID(int=4)


class TestNotificationReadCreatedAt:
    """created_at is normalized to UTC and serializes as a full ISO 8601 timestamp."""

    def _notification(self, created_at):
        return notifications_schema.NOTIFICATION_READ_ADAPTER.validate_python(
            {
                "id": uuid.UUID(int=1),
                "user_id": str(_ID_1),
                "type": "new_activity",
                "options": {"activity_id": "11111111-1111-4111-8111-111111111111"},
                "read": False,
                "created_at": created_at,
            }
        )

    def test_json_dump_is_full_iso_with_utc_offset(self):
        value = datetime(2026, 7, 16, 10, 30, 0, tzinfo=UTC)

        dumped = self._notification(value).model_dump(mode="json")

        assert dumped["created_at"] == "2026-07-16T10:30:00Z"

    def test_python_dump_keeps_datetime(self):
        value = datetime(2026, 7, 16, 10, 30, 0, tzinfo=UTC)

        dumped = self._notification(value).model_dump()

        assert dumped["created_at"] == value
        assert isinstance(dumped["created_at"], datetime)

    def test_naive_datetime_assumed_utc(self):
        value = datetime(2026, 7, 16, 10, 30, 0)

        notification = self._notification(value)

        assert notification.created_at == datetime(2026, 7, 16, 10, 30, 0, tzinfo=UTC)

    def test_non_utc_offset_normalized_to_utc(self):
        value = datetime(2026, 7, 16, 8, 19, 0, tzinfo=timezone(timedelta(hours=-7)))

        dumped = self._notification(value).model_dump(mode="json")

        assert dumped["created_at"] == "2026-07-16T15:19:00Z"


class TestTypedOptions:
    """Each type carries the options its producer stores, and only those."""

    @staticmethod
    def _read(notification_type, options):
        return notifications_schema.NOTIFICATION_READ_ADAPTER.validate_python(
            {
                "id": uuid.UUID(int=1),
                "user_id": str(_ID_1),
                "type": notification_type,
                "options": options,
                "created_at": datetime(2026, 7, 16, tzinfo=UTC),
            }
        )

    @pytest.mark.parametrize(
        ("notification_type", "options"),
        [
            ("new_activity", {"activity_id": "11111111-1111-4111-8111-111111111111"}),
            ("new_follower_request", {"user_id": str(_ID_2), "user_name": "A", "user_username": "a"}),
            ("new_follower_request_accepted", {"user_id": str(_ID_2), "user_name": "A", "user_username": "a"}),
            ("admin_new_sign_up_approval_request", {"user_id": str(_ID_2), "user_name": "A", "user_username": "a"}),
            ("garmin_token_expired", {}),
            ("garmin_token_expired", {"method": "password"}),
            ("garmin_token_expired", {"method": "personal_api_key"}),
            ("garmin_token_expired", {"method": None}),
            ("strava_token_expired", {}),
            ("strava_token_expired", {"delete_on": "2026-12-01"}),
            ("strava_data_deleted", {}),
            (
                "provider_sync_finished",
                {
                    "provider": "garminconnect",
                    "data": "health",
                    "start_date": "2026-01-01",
                    "end_date": "2026-02-01",
                    "outcome": "failed",
                    "error_code": "too_many_requests",
                },
            ),
            (
                "provider_sync_finished",
                {
                    "provider": "strava",
                    "data": "activities",
                    "start_date": "2026-01-01",
                    "end_date": "2026-02-01",
                    "outcome": "succeeded",
                    "error_code": None,
                },
            ),
            (
                "bulk_import_finished",
                {
                    "import_source": "generic",
                    "outcome": "failed",
                    "error_code": "no_activities_found",
                    "files_imported": 0,
                    "files_skipped": 0,
                    "files_failed": 0,
                },
            ),
            ("idp_linked", {"idp_id": str(IDP_ID), "idp_name": None}),
            ("account_security_changed", {"change": "password"}),
            ("account_security_changed", {"change": "idp_unlinked", "idp_id": str(IDP_ID), "idp_name": "Keycloak"}),
            ("new_device_sign_in", {"browser": "Firefox", "operating_system": "Linux", "ip_address": "10.0.0.1"}),
        ],
    )
    def test_what_each_producer_stores_is_valid(self, notification_type, options):
        read = self._read(notification_type, options)

        assert read.model_dump(mode="json")["type"] == notification_type

    def test_every_notification_type_has_an_options_schema(self):
        import modules.notifications.constants as notifications_constants

        covered = {
            member
            for variant in typing.get_args(typing.get_args(notifications_schema.NotificationRead)[0])
            for member in typing.get_args(variant.model_fields["type"].annotation)
        }
        assert covered == set(notifications_constants.NotificationType)

    @pytest.mark.parametrize(
        ("notification_type", "options"),
        [
            ("new_activity", {}),
            ("new_activity", {"activity_id": "x"}),
            ("new_activity", {"activity_id": 3}),
            ("new_follower_request", {"user_id": str(_ID_2)}),
        ],
    )
    def test_options_of_the_wrong_shape_are_refused(self, notification_type, options):
        with pytest.raises(ValidationError):
            self._read(notification_type, options)

    def test_the_type_decides_the_options(self):
        read = self._read("idp_linked", {"idp_id": str(IDP_ID), "idp_name": "Keycloak"})

        assert isinstance(read.options, notifications_schema.IdpLinkedNotificationOptions)
        assert read.options.idp_name == "Keycloak"
        assert read.options.idp_id == IDP_ID

    def test_a_garmin_notice_stored_before_the_method_was_kept_reads_as_a_null_method(self):
        read = self._read("garmin_token_expired", {})

        assert isinstance(read.options, notifications_schema.GarminTokenExpiredNotificationOptions)
        assert read.options.method is None
        assert read.model_dump(mode="json")["options"] == {"method": None}

    def test_a_garmin_notice_refuses_a_method_it_does_not_know(self):
        with pytest.raises(ValidationError):
            self._read("garmin_token_expired", {"method": "oauth"})

    def test_a_provider_sync_finished_notice_round_trips(self):
        options = {
            "provider": "garminconnect",
            "data": "activities",
            "start_date": "2026-01-01",
            "end_date": "2026-02-01",
            "outcome": "succeeded",
            "error_code": None,
        }

        read = self._read("provider_sync_finished", options)

        assert isinstance(read.options, notifications_schema.ProviderSyncFinishedNotificationOptions)
        assert (read.options.start_date, read.options.end_date) == (date(2026, 1, 1), date(2026, 2, 1))
        assert read.model_dump(mode="json")["options"] == options
        assert notifications_schema.NOTIFICATION_READ_ADAPTER.validate_python(read.model_dump(mode="json")) == read

    @pytest.mark.parametrize(
        "change",
        [
            {"provider": "polar"},
            {"data": "gear"},
            {"outcome": "running"},
            {"start_date": "not a date"},
            {"provider": None},
        ],
    )
    def test_a_provider_sync_finished_notice_refuses_a_value_it_does_not_know(self, change):
        options = {
            "provider": "garminconnect",
            "data": "health",
            "start_date": "2026-01-01",
            "end_date": "2026-02-01",
            "outcome": "succeeded",
        } | change

        with pytest.raises(ValidationError):
            self._read("provider_sync_finished", options)

    @pytest.mark.parametrize(
        "change", [{"import_source": "polar"}, {"outcome": "running"}, {"files_imported": -1}, {"files_failed": None}]
    )
    def test_a_bulk_import_finished_notice_refuses_a_value_it_does_not_know(self, change):
        options = {
            "import_source": "strava",
            "outcome": "succeeded",
            "files_imported": 1,
            "files_skipped": 0,
            "files_failed": 0,
        } | change

        with pytest.raises(ValidationError):
            self._read("bulk_import_finished", options)

    def test_the_retired_duplicate_activity_type_is_gone(self):
        import modules.notifications.constants as notifications_constants

        assert "duplicate_activity" not in {member.value for member in notifications_constants.NotificationType}
        assert 2 not in {member.stored for member in notifications_constants.NotificationType}
        assert not hasattr(notifications_constants, "DUPLICATE_ACTIVITY_WS_MESSAGE")
        with pytest.raises(ValidationError):
            self._read("duplicate_activity", {"activity_id": "11111111-1111-4111-8111-111111111111"})

    def test_an_unknown_type_is_refused(self):
        with pytest.raises(ValidationError):
            self._read("nope", {})


class TestPersonalRecordNotificationRead:
    """A personal record names the activity, the record and how many there were, and never the effort itself."""

    @staticmethod
    def _read(**options):
        return notifications_schema.NOTIFICATION_READ_ADAPTER.validate_python(
            {
                "id": uuid.UUID(int=1),
                "user_id": str(_ID_1),
                "type": "personal_record",
                "options": {
                    "activity_id": str(uuid.UUID(int=7)),
                    "record_type": "run_5k",
                    "record_count": 2,
                    **options,
                },
                "read": False,
                "created_at": datetime(2026, 7, 16, tzinfo=UTC),
            }
        )

    def test_it_validates_through_the_union(self):
        notification = self._read()

        assert isinstance(notification, notifications_schema.PersonalRecordNotificationRead)
        assert notification.model_dump(mode="json")["options"] == {
            "activity_id": str(uuid.UUID(int=7)),
            "record_type": "run_5k",
            "record_count": 2,
        }

    @pytest.mark.parametrize("options", [{"record_type": "nope"}, {"record_count": 0}])
    def test_an_unknown_record_and_a_count_of_none_are_refused(self, options):
        with pytest.raises(ValidationError):
            self._read(**options)


class TestActivityInteractionNotificationRead:
    """Likes and comment notifications read back with the actor and the activity."""

    @pytest.mark.parametrize("notification_type", ["activity_like", "activity_comment"])
    def test_both_types_validate_through_the_union(self, notification_type):
        notification = notifications_schema.NOTIFICATION_READ_ADAPTER.validate_python(
            {
                "id": uuid.UUID(int=1),
                "user_id": str(_ID_1),
                "type": notification_type,
                "options": {
                    "user_id": str(_ID_2),
                    "user_name": "Ada",
                    "user_username": "ada",
                    "activity_id": str(uuid.UUID(int=7)),
                },
                "read": False,
                "created_at": datetime(2026, 7, 16, tzinfo=UTC),
            }
        )

        assert isinstance(notification, notifications_schema.ActivityInteractionNotificationRead)
        assert notification.options.activity_id == uuid.UUID(int=7)
        assert notification.options.user_id == _ID_2
