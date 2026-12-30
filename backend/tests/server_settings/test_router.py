"""The admin server-settings routes on the production application: read, edit, step-up, secrets and the tile source."""

import threading

import jasil.runtime as jasil_runtime
import pytest
import sqlalchemy as sa
from jasil.audit.models import AuditLog

import modules.server_settings.change_utils as server_settings_change_utils
import modules.server_settings.constants as server_settings_constants
import modules.server_settings.crud as server_settings_crud
import modules.server_settings.events as server_settings_events
import modules.server_settings.integration_service as server_settings_integration
import modules.server_settings.models as server_settings_models
from tests._factories.server_settings import edit_server_settings
from tests.server_settings.conftest import INTERNAL_HOST, SETTINGS_URL, STEP_UP, editable_settings, put_settings

#: Every privacy default of a new account, changed.
_PRIVACY_DEFAULTS = {
    "default_activity_visibility": "public",
    "default_hide_activity_start_time": True,
    "default_hide_activity_location": True,
    "default_hide_activity_map": True,
    "default_hide_activity_hr": True,
    "default_hide_activity_calories": True,
    "default_hide_activity_power": True,
    "default_hide_activity_cadence": True,
    "default_hide_activity_elevation": True,
    "default_hide_activity_speed": True,
    "default_hide_activity_pace": True,
    "default_hide_activity_laps": True,
    "default_hide_activity_workout_sets_steps": True,
    "default_hide_activity_gear": True,
    "default_hide_activity_photos": True,
    "default_discoverable": False,
    "default_goal_completions_shared": True,
    "default_streak_shared": True,
}

#: A value that differs from the seeded one, for each setting whose change needs the administrator's step-up.
_SECURITY_CHANGES: dict[str, object] = {
    "signup_enabled": True,
    "signup_sso_enabled": True,
    "signup_require_admin_approval": True,
    "signup_require_email_verification": True,
    "sso_enabled": True,
    "sso_auto_redirect": True,
    "local_login_enabled": False,
    "password_length_regular_users": 12,
    "password_length_admin_users": 16,
    "password_breach_check_enabled": True,
    "require_mfa": "administrators",
    "session_idle_timeout_enabled": False,
    "session_idle_timeout_hours": 4,
    "session_absolute_timeout_hours": 100,
    "access_token_expire_minutes": 30,
    "refresh_token_expire_days": 14,
    "api_key_max_lifetime_days": 30,
    "public_shareable_links_user_info": True,
    "geocoding_service": "photon",
    "geocoding_host": "photon.example.org",
    "geocoding_path": "/v1/photon",
    "geocoding_api_key_header": "X-Api-Key",
    "geocoding_use_https": False,
    "tileserver_url": "https://tiles.example.org/{z}/{x}/{y}.png",
    "activity_file_retention": "days",
    "activity_file_retention_days": 30,
    "audit_retention_days": 30,
    "audit_legal_hold": True,
    "jobs_retention_days": 30,
    "activity_photos_webp_enabled": True,
    "activity_detail_days": 30,
    "health_detail_days": 60,
    "media_quota_bytes": 5_000_000_000,
    "bulk_import_allowed": False,
    **_PRIVACY_DEFAULTS,
}


def _stored(committed_sessions):
    with committed_sessions() as db:
        stored = server_settings_crud.get_server_settings(db)
    assert stored is not None
    return stored


#: A hosted Photon that serves under a path and reads its key from a header.
_HOSTED_PHOTON = {
    "geocoding_service": "photon",
    "geocoding_host": "photon.example.org",
    "geocoding_path": "/v1/photon",
    "geocoding_api_key_header": "X-Api-Key",
}


def _store_hosted_photon(committed_sessions) -> None:
    """Commit the hosted Photon with a key, as version 2 of the settings."""
    with committed_sessions() as db:
        edit_server_settings(db, **_HOSTED_PHOTON, geocoding_api_key="geo-key")
        db.commit()


def _audit_rows(committed_sessions, action_id: str) -> list[AuditLog]:
    with committed_sessions() as db:
        rows = list(db.scalars(sa.select(AuditLog).where(AuditLog.action_id == action_id)))
        db.expunge_all()
    return rows


@pytest.fixture
def tile_events() -> list[dict]:
    """The payloads of the tile-settings events the bus delivers during the test."""
    payloads: list[dict] = []
    jasil_runtime.get_active_platform().events.subscribe(
        server_settings_events.TILE_SETTINGS_CHANGED, lambda event: payloads.append(event.payload)
    )
    return payloads


@pytest.fixture
def webp_events() -> list[dict]:
    """The payloads of the switches to WebP photos the bus delivers during the test."""
    payloads: list[dict] = []
    jasil_runtime.get_active_platform().events.subscribe(
        server_settings_events.ACTIVITY_PHOTOS_WEBP_ENABLED, lambda event: payloads.append(event.payload)
    )
    return payloads


class TestReadServerSettings:
    def test_the_admin_read_carries_the_version_as_its_etag_and_no_api_key(self, admin_client):
        response = admin_client.get(SETTINGS_URL)

        assert response.status_code == 200
        assert response.headers["ETag"] == '"1"'
        body = response.json()
        assert body["version"] == 1
        assert "tileserver_api_key" not in body
        assert "geocoding_api_key" not in body
        assert (body["tileserver_api_key_set"], body["geocoding_api_key_set"]) == (False, False)

    def test_the_read_lists_the_settings_that_need_the_step_up(self, admin_client):
        body = admin_client.get(SETTINGS_URL).json()

        assert body["step_up_fields"] == sorted(server_settings_constants.SECURITY_FIELDS)
        assert body["logs_viewer_enabled"] is True

    def test_a_stored_api_key_shows_only_as_a_flag(self, admin_client, committed_sessions):
        with committed_sessions() as db:
            edit_server_settings(db, tileserver_api_key="tile-key", geocoding_api_key="geo-key")
            db.commit()

        response = admin_client.get(SETTINGS_URL)

        body = response.json()
        assert (body["tileserver_api_key_set"], body["geocoding_api_key_set"]) == (True, True)
        assert "tile-key" not in response.text
        assert "geo-key" not in response.text

    def test_a_missing_settings_row_is_a_service_error_not_a_missing_resource(self, admin_client, committed_sessions):
        with committed_sessions() as db:
            db.execute(sa.delete(server_settings_models.ServerSettings))
            db.commit()

        response = admin_client.get(SETTINGS_URL)

        assert response.status_code == 503


class TestEditServerSettings:
    def test_a_change_that_needs_no_step_up_is_saved_with_a_new_version(self, admin_client, committed_sessions):
        response = put_settings(admin_client, num_records_per_page=50, currency="dollar")

        assert response.status_code == 200
        assert response.headers["ETag"] == '"2"'
        assert (response.json()["num_records_per_page"], response.json()["version"]) == (50, 2)
        stored = _stored(committed_sessions)
        assert (stored.num_records_per_page, stored.currency, stored.version) == (50, "dollar", 2)
        assert admin_client.get(SETTINGS_URL).json() == response.json()

    def test_a_saved_change_is_audited_by_field_name_only(self, admin_client, committed_sessions):
        put_settings(admin_client, num_records_per_page=50, units="imperial")

        (row,) = _audit_rows(committed_sessions, "server_settings.settings.update")
        assert row.details == {"changed_fields": ["num_records_per_page", "units"]}

    def test_resending_the_stored_settings_changes_and_audits_nothing(self, admin_client, committed_sessions):
        response = put_settings(admin_client)

        assert response.status_code == 200
        assert response.headers["ETag"] == '"1"'
        assert _stored(committed_sessions).version == 1
        assert _audit_rows(committed_sessions, "server_settings.settings.update") == []

    def test_a_stale_tag_is_refused_and_writes_nothing(self, admin_client, committed_sessions):
        put_settings(admin_client, num_records_per_page=50)

        response = put_settings(admin_client, at=1, num_records_per_page=75)

        assert response.status_code == 412
        assert _stored(committed_sessions).num_records_per_page == 50

    def test_a_stale_tag_is_refused_before_the_step_up_is_checked(self, admin_client, committed_sessions):
        put_settings(admin_client, num_records_per_page=50)

        response = put_settings(admin_client, at=1, signup_enabled=True, step_up={"current_password": "wrong"})

        assert response.status_code == 412

    @pytest.mark.parametrize("field", ["id", "version", "login_photo_set", "step_up_fields", "tileserver_api_key_set"])
    def test_a_field_the_server_owns_is_a_422(self, admin_client, field):
        response = put_settings(admin_client, **{field: 7})

        assert response.status_code == 422

    def test_an_access_token_lifetime_not_below_the_enforced_idle_timeout_is_a_422_naming_the_rule(
        self, admin_client, committed_sessions
    ):
        response = put_settings(
            admin_client,
            session_idle_timeout_enabled=True,
            session_idle_timeout_hours=1,
            access_token_expire_minutes=60,
            step_up=STEP_UP,
        )

        assert response.status_code == 422
        assert "idle timeout" in response.text.lower()
        assert _stored(committed_sessions).version == 1

    def test_an_unknown_mfa_requirement_is_a_422(self, admin_client):
        response = put_settings(admin_client, require_mfa="sometimes", step_up=STEP_UP)

        assert response.status_code == 422

    def test_the_mfa_requirement_is_saved_and_read_back(self, admin_client, committed_sessions):
        response = put_settings(admin_client, require_mfa="everyone", step_up=STEP_UP)

        assert response.status_code == 200
        assert response.json()["require_mfa"] == "everyone"
        assert _stored(committed_sessions).require_mfa == "everyone"

    def test_two_saves_holding_the_same_tag_apply_one_and_refuse_the_other(self, admin_client, committed_sessions):
        bodies = [editable_settings(admin_client, num_records_per_page=n) for n in (31, 32)]
        barrier = threading.Barrier(2)
        statuses: list[int] = []

        def save(body: dict) -> None:
            barrier.wait()
            statuses.append(admin_client.put(SETTINGS_URL, json=body, headers={"If-Match": '"1"'}).status_code)

        threads = [threading.Thread(target=save, args=(body,)) for body in bodies]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        stored = _stored(committed_sessions)
        assert sorted(statuses) == [200, 412]
        assert stored.version == 2
        assert stored.num_records_per_page in (31, 32)


class TestStepUp:
    @pytest.mark.parametrize("field", sorted(_SECURITY_CHANGES))
    def test_changing_a_security_setting_without_a_step_up_is_refused_and_writes_nothing(
        self, admin_client, committed_sessions, dns, field
    ):
        response = put_settings(admin_client, **{field: _SECURITY_CHANGES[field]})

        assert response.status_code == 403
        assert response.json()["type"] == "urn:endurain:error:step-up-failed"
        assert _stored(committed_sessions).version == 1

    @pytest.mark.parametrize("field", sorted(_SECURITY_CHANGES))
    def test_changing_a_security_setting_with_the_step_up_is_saved(self, admin_client, committed_sessions, dns, field):
        response = put_settings(admin_client, step_up=STEP_UP, **{field: _SECURITY_CHANGES[field]})

        assert response.status_code == 200
        assert response.json()[field] == _SECURITY_CHANGES[field]
        assert getattr(_stored(committed_sessions), field) == _SECURITY_CHANGES[field]

    def test_the_security_changes_cover_every_setting_that_needs_a_step_up(self):
        assert set(_SECURITY_CHANGES) == server_settings_constants.SECURITY_FIELDS

    def test_a_wrong_password_is_refused_and_writes_nothing(self, admin_client, committed_sessions):
        response = put_settings(admin_client, signup_enabled=True, step_up={"current_password": "not-my-password"})

        assert response.status_code == 403
        assert response.json()["type"] == "urn:endurain:error:step-up-failed"
        assert _stored(committed_sessions).signup_enabled is False

    def test_re_sending_the_stored_security_values_needs_no_step_up(self, admin_client):
        response = put_settings(admin_client, num_records_per_page=50)

        assert response.status_code == 200

    def test_a_non_security_change_needs_no_step_up_even_when_one_is_sent(self, admin_client, committed_sessions):
        response = put_settings(admin_client, num_records_per_page=50, step_up=STEP_UP)

        assert response.status_code == 200
        assert _stored(committed_sessions).num_records_per_page == 50


class TestAuditRetention:
    def test_a_body_without_the_fields_keeps_the_stored_values_and_needs_no_step_up(
        self, admin_client, committed_sessions
    ):
        put_settings(admin_client, step_up=STEP_UP, audit_retention_days=365, audit_legal_hold=True)
        body = editable_settings(admin_client, num_records_per_page=50)
        del body["audit_retention_days"], body["audit_legal_hold"]

        response = admin_client.put(SETTINGS_URL, json=body, headers={"If-Match": '"2"'})

        assert response.status_code == 200
        assert (response.json()["audit_retention_days"], response.json()["audit_legal_hold"]) == (365, True)
        stored = _stored(committed_sessions)
        assert (stored.num_records_per_page, stored.audit_retention_days, stored.audit_legal_hold) == (50, 365, True)

    @pytest.mark.parametrize(("field", "value"), [("audit_retention_days", 29), ("audit_retention_days", None)])
    def test_a_refused_value_is_a_422_and_writes_nothing(self, admin_client, committed_sessions, field, value):
        response = put_settings(admin_client, step_up=STEP_UP, **{field: value})

        assert response.status_code == 422
        assert _stored(committed_sessions).version == 1


class TestRecordRetention:
    def test_a_body_without_the_fields_keeps_the_stored_values_and_needs_no_step_up(
        self, admin_client, committed_sessions
    ):
        put_settings(admin_client, step_up=STEP_UP, event_log_retention_days=0, jobs_retention_days=365)
        body = editable_settings(admin_client, num_records_per_page=50)
        del body["event_log_retention_days"], body["jobs_retention_days"]

        response = admin_client.put(SETTINGS_URL, json=body, headers={"If-Match": '"2"'})

        assert response.status_code == 200
        assert (response.json()["event_log_retention_days"], response.json()["jobs_retention_days"]) == (0, 365)
        stored = _stored(committed_sessions)
        assert (stored.num_records_per_page, stored.event_log_retention_days, stored.jobs_retention_days) == (
            50,
            0,
            365,
        )

    def test_the_event_log_retention_changes_without_a_step_up(self, admin_client, committed_sessions):
        response = put_settings(admin_client, event_log_retention_days=7)

        assert response.status_code == 200
        assert _stored(committed_sessions).event_log_retention_days == 7

    @pytest.mark.parametrize("field", ["event_log_retention_days", "jobs_retention_days"])
    @pytest.mark.parametrize("value", [-1, None])
    def test_a_refused_value_is_a_422_and_writes_nothing(self, admin_client, committed_sessions, field, value):
        response = put_settings(admin_client, step_up=STEP_UP, **{field: value})

        assert response.status_code == 422
        assert _stored(committed_sessions).version == 1


class TestBulkImportFolderScan:
    def test_it_is_switched_on_without_a_step_up_and_audited_by_name(self, admin_client, committed_sessions):
        response = put_settings(admin_client, bulk_import_folder_scan_enabled=True)

        assert response.status_code == 200
        assert response.json()["bulk_import_folder_scan_enabled"] is True
        assert _stored(committed_sessions).bulk_import_folder_scan_enabled is True
        [entry] = _audit_rows(committed_sessions, "server_settings.settings.update")
        assert entry.details == {"changed_fields": ["bulk_import_folder_scan_enabled"]}

    def test_a_body_without_the_field_keeps_the_stored_value(self, admin_client, committed_sessions):
        put_settings(admin_client, bulk_import_folder_scan_enabled=True)
        body = editable_settings(admin_client, num_records_per_page=50)
        del body["bulk_import_folder_scan_enabled"]

        response = admin_client.put(SETTINGS_URL, json=body, headers={"If-Match": '"2"'})

        assert response.status_code == 200
        stored = _stored(committed_sessions)
        assert (stored.num_records_per_page, stored.bulk_import_folder_scan_enabled) == (50, True)

    @pytest.mark.parametrize("value", [None, 1, "true"])
    def test_a_refused_value_is_a_422_and_writes_nothing(self, admin_client, committed_sessions, value):
        response = put_settings(admin_client, bulk_import_folder_scan_enabled=value)

        assert response.status_code == 422
        assert _stored(committed_sessions).version == 1


class TestActivityPhotosWebp:
    def test_it_is_off_until_an_administrator_asks_for_it(self, admin_client):
        assert admin_client.get(SETTINGS_URL).json()["activity_photos_webp_enabled"] is False

    def test_switching_it_on_is_audited_by_name_and_announced_once(self, admin_client, committed_sessions, webp_events):
        response = put_settings(admin_client, step_up=STEP_UP, activity_photos_webp_enabled=True)
        resent = put_settings(admin_client, at=2, num_records_per_page=50)

        assert (response.status_code, resent.status_code) == (200, 200)
        assert len(webp_events) == 1
        audited = [row.details for row in _audit_rows(committed_sessions, "server_settings.settings.update")]
        assert {"changed_fields": ["activity_photos_webp_enabled"]} in audited

    def test_it_is_announced_beside_a_new_tile_source(self, admin_client, dns, webp_events, tile_events):
        response = put_settings(
            admin_client, step_up=STEP_UP, activity_photos_webp_enabled=True, map_background_color="#101010"
        )

        assert response.status_code == 200
        assert (len(webp_events), len(tile_events)) == (1, 1)

    @pytest.mark.parametrize("step_up", [STEP_UP, None])
    def test_switching_it_off_is_a_conflict_and_writes_nothing(
        self, admin_client, committed_sessions, webp_events, step_up
    ):
        put_settings(admin_client, step_up=STEP_UP, activity_photos_webp_enabled=True)

        response = put_settings(
            admin_client, at=2, step_up=step_up, activity_photos_webp_enabled=False, num_records_per_page=50
        )

        assert response.status_code == 409
        stored = _stored(committed_sessions)
        assert (stored.activity_photos_webp_enabled, stored.num_records_per_page, stored.version) == (True, 25, 2)
        assert len(webp_events) == 1

    def test_a_body_without_the_field_keeps_it_on(self, admin_client, committed_sessions):
        put_settings(admin_client, step_up=STEP_UP, activity_photos_webp_enabled=True)
        body = editable_settings(admin_client, num_records_per_page=50)
        del body["activity_photos_webp_enabled"]

        response = admin_client.put(SETTINGS_URL, json=body, headers={"If-Match": '"2"'})

        assert response.status_code == 200
        stored = _stored(committed_sessions)
        assert (stored.num_records_per_page, stored.activity_photos_webp_enabled) == (50, True)

    @pytest.mark.parametrize("value", [None, 1, "true"])
    def test_a_refused_value_is_a_422_and_writes_nothing(self, admin_client, committed_sessions, value):
        response = put_settings(admin_client, step_up=STEP_UP, activity_photos_webp_enabled=value)

        assert response.status_code == 422
        assert _stored(committed_sessions).version == 1


_LIMIT_DEFAULTS = {
    "activity_detail_days": 30,
    "health_detail_days": 60,
    "media_quota_bytes": 5_000_000_000,
    "bulk_import_allowed": False,
}


class TestAccountLimitDefaults:
    def test_nothing_is_limited_until_an_administrator_asks_for_it(self, admin_client):
        body = admin_client.get(SETTINGS_URL).json()

        assert {field: body[field] for field in _LIMIT_DEFAULTS} == {
            "activity_detail_days": 0,
            "health_detail_days": 0,
            "media_quota_bytes": 0,
            "bulk_import_allowed": True,
        }

    def test_a_body_without_the_fields_keeps_the_stored_values(self, admin_client, committed_sessions):
        put_settings(admin_client, step_up=STEP_UP, **_LIMIT_DEFAULTS)
        body = editable_settings(admin_client, num_records_per_page=50)
        for field in _LIMIT_DEFAULTS:
            del body[field]

        response = admin_client.put(SETTINGS_URL, json=body, headers={"If-Match": '"2"'})

        assert response.status_code == 200
        stored = _stored(committed_sessions)
        assert {field: getattr(stored, field) for field in _LIMIT_DEFAULTS} == _LIMIT_DEFAULTS

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("activity_detail_days", None),
            ("activity_detail_days", -1),
            ("activity_detail_days", 36501),
            ("health_detail_days", None),
            ("health_detail_days", -1),
            ("health_detail_days", 36501),
            ("media_quota_bytes", None),
            ("media_quota_bytes", -1),
            ("media_quota_bytes", 2**53),
            ("bulk_import_allowed", None),
            ("bulk_import_allowed", 1),
        ],
    )
    def test_a_refused_value_is_a_422_and_writes_nothing(self, admin_client, committed_sessions, field, value):
        response = put_settings(admin_client, step_up=STEP_UP, **{field: value})

        assert response.status_code == 422
        assert _stored(committed_sessions).version == 1


class TestPrivacyDefaults:
    def test_a_new_account_is_private_until_an_administrator_changes_the_defaults(self, admin_client):
        body = admin_client.get(SETTINGS_URL).json()

        assert body["default_activity_visibility"] == "private"
        assert [field for field in _PRIVACY_DEFAULTS if body[field] is True] == ["default_discoverable"]

    def test_the_defaults_are_stored_and_the_audit_row_names_them_without_their_values(
        self, admin_client, committed_sessions
    ):
        response = put_settings(admin_client, step_up=STEP_UP, **_PRIVACY_DEFAULTS)

        assert response.status_code == 200
        assert {field: response.json()[field] for field in _PRIVACY_DEFAULTS} == _PRIVACY_DEFAULTS
        (row,) = _audit_rows(committed_sessions, "server_settings.settings.update")
        assert row.details == {"changed_fields": sorted(_PRIVACY_DEFAULTS)}

    def test_a_body_without_the_fields_keeps_the_stored_values(self, admin_client, committed_sessions):
        put_settings(admin_client, step_up=STEP_UP, **_PRIVACY_DEFAULTS)
        body = editable_settings(admin_client, num_records_per_page=50)
        for field in _PRIVACY_DEFAULTS:
            del body[field]

        response = admin_client.put(SETTINGS_URL, json=body, headers={"If-Match": '"2"'})

        assert response.status_code == 200
        stored = _stored(committed_sessions)
        assert {field: getattr(stored, field) for field in _PRIVACY_DEFAULTS} == _PRIVACY_DEFAULTS

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("default_activity_visibility", None),
            ("default_activity_visibility", "everyone"),
            ("default_hide_activity_map", None),
            ("default_discoverable", 1),
        ],
    )
    def test_a_refused_value_is_a_422_and_writes_nothing(self, admin_client, committed_sessions, field, value):
        response = put_settings(admin_client, step_up=STEP_UP, **{field: value})

        assert response.status_code == 422
        assert _stored(committed_sessions).version == 1


class TestTheTileServerKey:
    """A stored key belongs to the tile server it was entered for."""

    _URL = "https://tiles.example.org/{z}/{x}/{y}.png"
    _OTHER = "https://other.example.org/{z}/{x}/{y}.png"

    @pytest.fixture(autouse=True)
    def keyed_tile_server(self, admin_client, dns):
        response = put_settings(admin_client, step_up=STEP_UP, tileserver_url=self._URL, tileserver_api_key="tile-key")
        assert response.status_code == 200

    @pytest.mark.parametrize(
        "url",
        [_OTHER, "https://tiles.example.org:8443/{z}/{x}/{y}.png", "https://other.example.org/style.json"],
        ids=["host", "port", "style"],
    )
    def test_a_stored_key_does_not_follow_a_change_of_server(self, admin_client, committed_sessions, url):
        refused = put_settings(admin_client, at=2, step_up=STEP_UP, tileserver_url=url)

        assert refused.status_code == 400
        assert "API key" in refused.text
        stored = _stored(committed_sessions)
        assert (stored.version, stored.tileserver_url) == (2, self._URL)

    @pytest.mark.parametrize("key", ["tile-key", "new-key", None], ids=["the-same-key", "a-new-key", "removed"])
    def test_a_change_of_server_with_the_key_entered_again_or_removed_is_saved(
        self, admin_client, committed_sessions, key
    ):
        response = put_settings(admin_client, at=2, step_up=STEP_UP, tileserver_url=self._OTHER, tileserver_api_key=key)

        assert response.status_code == 200
        stored = _stored(committed_sessions)
        assert stored.tileserver_url == self._OTHER
        assert server_settings_change_utils.decrypt_secret(stored.tileserver_api_key, "key") == key

    def test_a_stored_key_stays_with_another_map_of_the_same_server(self, admin_client):
        response = put_settings(
            admin_client, at=2, step_up=STEP_UP, tileserver_url="https://Tiles.example.org/dark/{z}/{x}/{y}.png"
        )

        assert response.status_code == 200
        assert response.json()["tileserver_api_key_set"] is True


class TestApiKeys:
    def test_a_new_api_key_is_stored_encrypted_and_never_returned(self, admin_client, committed_sessions):
        response = put_settings(admin_client, tileserver_api_key="tile-key")

        assert response.status_code == 200
        assert response.json()["tileserver_api_key_set"] is True
        assert "tile-key" not in response.text
        stored_token = _stored(committed_sessions).tileserver_api_key
        assert stored_token not in (None, "tile-key")
        assert server_settings_change_utils.decrypt_secret(stored_token, "key") == "tile-key"

    def test_a_key_audit_row_names_the_field_and_never_the_key(self, admin_client, committed_sessions):
        with committed_sessions() as db:
            edit_server_settings(db, geocoding_api_key_header="X-Api-Key")
            db.commit()

        put_settings(admin_client, at=2, geocoding_api_key="geo-key")

        (row,) = _audit_rows(committed_sessions, "server_settings.settings.update")
        assert row.details == {"changed_fields": ["geocoding_api_key"]}

    def test_a_save_that_omits_the_key_keeps_the_stored_token(self, admin_client, committed_sessions):
        put_settings(admin_client, tileserver_api_key="tile-key")
        token = _stored(committed_sessions).tileserver_api_key

        response = put_settings(admin_client, at=2, num_records_per_page=50)

        assert response.status_code == 200
        assert _stored(committed_sessions).tileserver_api_key == token

    def test_re_sending_the_same_key_keeps_the_token_and_the_version(self, admin_client, committed_sessions):
        put_settings(admin_client, tileserver_api_key="tile-key")
        token = _stored(committed_sessions).tileserver_api_key

        response = put_settings(admin_client, at=2, tileserver_api_key="tile-key")

        assert response.headers["ETag"] == '"2"'
        assert _stored(committed_sessions).tileserver_api_key == token

    @pytest.mark.parametrize("cleared", [None, ""])
    def test_clearing_the_key_removes_it(self, admin_client, committed_sessions, cleared):
        put_settings(admin_client, tileserver_api_key="tile-key")

        response = put_settings(admin_client, at=2, tileserver_api_key=cleared)

        assert response.status_code == 200
        assert response.json()["tileserver_api_key_set"] is False
        assert _stored(committed_sessions).tileserver_api_key is None

    def test_a_stored_key_that_cannot_be_decrypted_can_be_replaced(self, admin_client, committed_sessions):
        with committed_sessions() as db:
            db.execute(sa.update(server_settings_models.ServerSettings).values(tileserver_api_key="not-a-token"))
            db.commit()

        response = put_settings(admin_client, at=1, tileserver_api_key="fresh-key")

        assert response.status_code == 200
        token = _stored(committed_sessions).tileserver_api_key
        assert server_settings_change_utils.decrypt_secret(token, "key") == "fresh-key"

    def test_the_two_keys_are_independent(self, admin_client, committed_sessions):
        put_settings(admin_client, tileserver_api_key="tile-key", geocoding_api_key="geo-key")
        geocoding_token = _stored(committed_sessions).geocoding_api_key

        put_settings(admin_client, at=2, tileserver_api_key=None)

        stored = _stored(committed_sessions)
        assert stored.tileserver_api_key is None
        assert stored.geocoding_api_key == geocoding_token


class TestTileServer:
    def test_a_url_resolving_to_a_private_address_is_refused_and_writes_nothing(
        self, admin_client, committed_sessions, dns
    ):
        response = put_settings(
            admin_client, step_up=STEP_UP, tileserver_url=f"https://{INTERNAL_HOST}/{{z}}/{{x}}/{{y}}.png"
        )

        assert response.status_code == 400
        assert _stored(committed_sessions).version == 1

    def test_a_url_with_a_placeholder_that_cannot_be_filled_is_a_422(self, admin_client, committed_sessions, dns):
        response = put_settings(
            admin_client, step_up=STEP_UP, tileserver_url="https://tiles.example.org/{z}/{x}/{q}.png"
        )

        assert response.status_code == 422
        assert _stored(committed_sessions).version == 1

    @pytest.mark.parametrize("template_id", sorted(server_settings_constants.TILE_MAPS_TEMPLATES))
    def test_every_built_in_template_can_be_saved(self, admin_client, committed_sessions, dns, template_id):
        template = server_settings_constants.TILE_MAPS_TEMPLATES[template_id]

        response = put_settings(
            admin_client,
            step_up=STEP_UP,
            tileserver_url=template["url_template"],
            tileserver_attribution=template["attribution"],
            map_background_color=template["map_background_color"],
        )

        assert response.status_code == 200
        assert _stored(committed_sessions).tileserver_url == template["url_template"]

    def test_a_tile_change_publishes_one_event_naming_only_the_changed_map_fields(self, admin_client, tile_events, dns):
        put_settings(admin_client, step_up=STEP_UP, tileserver_url="https://tiles.example.org/{z}/{x}/{y}.png")

        (payload,) = tile_events
        assert payload["changed_fields"] == ["tileserver_url"]
        assert payload["regenerate_thumbnails"] is False

    def test_the_event_asks_for_new_thumbnails_when_the_setting_says_so(self, admin_client, tile_events):
        put_settings(admin_client, tileserver_regenerate_thumbnails_on_change=True)

        put_settings(admin_client, at=2, map_background_color="#101010")

        (payload,) = tile_events
        assert payload["changed_fields"] == ["map_background_color"]
        assert payload["regenerate_thumbnails"] is True

    def test_a_change_outside_the_tile_source_publishes_nothing(self, admin_client, tile_events):
        put_settings(admin_client, num_records_per_page=50)

        assert tile_events == []

    def test_the_new_tile_domain_is_allowed_at_once_in_this_process(self, admin_client, app, dns):
        put_settings(admin_client, step_up=STEP_UP, tileserver_url="https://tiles.example.org/{z}/{x}/{y}.png")

        assert "https://tiles.example.org" in app.state.allowed_tile_domains

    def test_the_dns_check_does_not_hold_the_settings_row_lock(self, admin_client, committed_sessions, dns):
        locked: list[bool] = []

        def try_to_lock(_name: str) -> None:
            with committed_sessions() as other:
                try:
                    other.execute(sa.text("SELECT 1 FROM server_settings WHERE id = 1 FOR UPDATE NOWAIT"))
                    locked.append(True)
                except sa.exc.OperationalError:
                    locked.append(False)

        dns.on_lookup = try_to_lock

        response = put_settings(
            admin_client, step_up=STEP_UP, tileserver_url="https://tiles.example.org/{z}/{x}/{y}.png"
        )

        assert response.status_code == 200
        assert locked == [True]


class TestGeocoding:
    def test_a_save_that_leaves_geocoding_alone_does_no_lookup(self, admin_client, dns):
        response = put_settings(admin_client, num_records_per_page=50)

        assert response.status_code == 200
        assert dns.names == []

    def test_the_default_host_is_checked_when_none_is_set(self, admin_client, dns):
        response = put_settings(admin_client, step_up=STEP_UP, geocoding_service="photon", geocoding_host=None)

        assert response.status_code == 200
        assert dns.names == ["photon.komoot.io"]

    def test_a_custom_host_is_checked_and_saved(self, admin_client, committed_sessions, dns):
        response = put_settings(
            admin_client, step_up=STEP_UP, geocoding_service="nominatim", geocoding_host="geo.example.org"
        )

        assert response.status_code == 200
        assert dns.names == ["geo.example.org"]
        assert _stored(committed_sessions).geocoding_host == "geo.example.org"

    def test_a_host_resolving_to_a_private_address_is_refused_and_writes_nothing(
        self, admin_client, committed_sessions, dns
    ):
        response = put_settings(
            admin_client, step_up=STEP_UP, geocoding_service="nominatim", geocoding_host=INTERNAL_HOST
        )

        assert response.status_code == 400
        assert "SSRF_ALLOWED_HOSTS" in response.text
        assert _stored(committed_sessions).version == 1

    def test_geocode_maps_co_without_an_api_key_is_refused(self, admin_client, committed_sessions, dns):
        response = put_settings(admin_client, step_up=STEP_UP, geocoding_service="geocode", geocoding_host=None)

        assert response.status_code == 400
        assert "API key" in response.text
        assert _stored(committed_sessions).version == 1

    def test_geocode_maps_co_with_a_new_key_is_saved_and_the_key_stored_encrypted(
        self, admin_client, committed_sessions, dns
    ):
        response = put_settings(
            admin_client, step_up=STEP_UP, geocoding_service="geocode", geocoding_host=None, geocoding_api_key="geo-key"
        )

        assert response.status_code == 200
        token = _stored(committed_sessions).geocoding_api_key
        assert server_settings_change_utils.decrypt_secret(token, "key") == "geo-key"
        assert dns.names == []

    def test_geocode_maps_co_with_a_stored_key_and_none_sent_is_saved(self, admin_client, committed_sessions, dns):
        with committed_sessions() as db:
            edit_server_settings(db, geocoding_service="geocode", geocoding_api_key="geo-key")
            db.commit()

        # The host is not used by geocode.maps.co, so the key still goes to the server it was entered for.
        response = put_settings(admin_client, at=2, step_up=STEP_UP, geocoding_host="ignored.example.org")

        assert response.status_code == 200
        assert _stored(committed_sessions).geocoding_host == "ignored.example.org"

    def test_a_hosted_photon_behind_a_path_and_a_key_is_saved(self, admin_client, committed_sessions, dns):
        response = put_settings(admin_client, step_up=STEP_UP, **_HOSTED_PHOTON, geocoding_api_key="geo-key")

        assert response.status_code == 200
        assert response.json()["geocoding_path"] == "/v1/photon"
        assert response.json()["geocoding_api_key_header"] == "X-Api-Key"
        assert "geo-key" not in response.text
        with committed_sessions() as db:
            config = server_settings_integration.get_geocoding_config(db)
        assert config is not None
        assert (config.path, config.api_key_header, config.api_key) == ("/v1/photon", "X-Api-Key", "geo-key")

    @pytest.mark.parametrize(
        "change",
        [
            {"geocoding_service": "nominatim"},
            {"geocoding_service": "geocode"},
            {"geocoding_host": "other.example.org"},
            {"geocoding_host": None},
            {"geocoding_path": "/v2/photon"},
            {"geocoding_path": None},
        ],
        ids=["service", "geocode", "host", "default-host", "path", "no-path"],
    )
    def test_a_stored_key_does_not_follow_a_change_of_server(self, admin_client, committed_sessions, dns, change):
        _store_hosted_photon(committed_sessions)

        refused = put_settings(admin_client, at=2, step_up=STEP_UP, **change)

        assert refused.status_code == 400
        assert "API key" in refused.text
        assert _stored(committed_sessions).version == 2

    @pytest.mark.parametrize("key", ["geo-key", "new-key"], ids=["the-same-key", "a-new-key"])
    def test_a_change_of_server_with_the_key_entered_again_is_saved(self, admin_client, committed_sessions, dns, key):
        _store_hosted_photon(committed_sessions)

        response = put_settings(
            admin_client, at=2, step_up=STEP_UP, geocoding_host="other.example.org", geocoding_api_key=key
        )

        assert response.status_code == 200
        stored = _stored(committed_sessions)
        assert stored.geocoding_host == "other.example.org"
        assert server_settings_change_utils.decrypt_secret(stored.geocoding_api_key, "key") == key

    def test_a_change_of_server_with_the_key_removed_is_saved(self, admin_client, committed_sessions, dns):
        _store_hosted_photon(committed_sessions)

        response = put_settings(
            admin_client, at=2, step_up=STEP_UP, geocoding_host="other.example.org", geocoding_api_key=None
        )

        assert response.status_code == 200
        assert _stored(committed_sessions).geocoding_api_key is None

    @pytest.mark.parametrize(
        "change", [{"geocoding_rate_limit": 5}, {"geocoding_api_key_header": "X-Other"}], ids=["rate", "header"]
    )
    def test_a_stored_key_stays_while_the_server_does(self, admin_client, committed_sessions, dns, change):
        _store_hosted_photon(committed_sessions)

        response = put_settings(admin_client, at=2, step_up=STEP_UP, **change)

        assert response.status_code == 200
        assert response.json()["geocoding_api_key_set"] is True

    def test_a_stored_key_that_was_never_sent_does_not_start_being_sent_with_a_header_name(
        self, admin_client, committed_sessions, dns
    ):
        with committed_sessions() as db:
            edit_server_settings(db, geocoding_service="photon", geocoding_api_key="geocode-maps-co-key")
            db.commit()

        refused = put_settings(admin_client, at=2, step_up=STEP_UP, geocoding_api_key_header="X-Api-Key")

        assert refused.status_code == 400
        assert "API key" in refused.text
        assert _stored(committed_sessions).geocoding_api_key_header is None

    def test_a_new_key_without_a_header_name_is_refused(self, admin_client, committed_sessions, dns):
        response = put_settings(admin_client, step_up=STEP_UP, geocoding_service="photon", geocoding_api_key="geo-key")

        assert response.status_code == 400
        assert "header" in response.text
        assert _stored(committed_sessions).version == 1

    def test_a_key_over_plain_http_is_refused(self, admin_client, committed_sessions, dns):
        _store_hosted_photon(committed_sessions)

        response = put_settings(admin_client, at=2, step_up=STEP_UP, geocoding_use_https=False)

        assert response.status_code == 400
        assert "HTTPS" in response.text
        assert _stored(committed_sessions).version == 2

    def test_a_client_that_does_not_know_the_path_and_the_header_keeps_them(
        self, admin_client, committed_sessions, dns
    ):
        _store_hosted_photon(committed_sessions)
        body = editable_settings(admin_client, geocoding_rate_limit=5)
        del body["geocoding_path"], body["geocoding_api_key_header"]

        response = admin_client.put(SETTINGS_URL, json=body, headers={"If-Match": '"2"'})

        assert response.status_code == 200
        stored = _stored(committed_sessions)
        assert (stored.geocoding_path, stored.geocoding_api_key_header) == ("/v1/photon", "X-Api-Key")

    def test_geocode_maps_co_with_the_key_cleared_is_refused(self, admin_client, committed_sessions, dns):
        with committed_sessions() as db:
            edit_server_settings(db, geocoding_api_key="geo-key")
            db.commit()

        response = put_settings(
            admin_client,
            at=2,
            step_up=STEP_UP,
            geocoding_service="geocode",
            geocoding_host=None,
            geocoding_api_key=None,
        )

        assert response.status_code == 400
