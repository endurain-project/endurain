"""
Tests for server_settings.schema module.

This module tests Pydantic schemas for server settings,
including validation rules and field constraints.
"""

from typing import ClassVar

import jasil.settings as jasil_settings
import pytest
from jasil.backends.geocoding_http import credential_rejection_reason
from pydantic import ValidationError

import modules.server_settings.constants as server_settings_constants
import modules.server_settings.schema as server_settings_schema


class TestUnitsEnum:
    """Tests for Units enum."""

    def test_units_enum_values(self):
        """Test Units enum has correct values."""
        assert server_settings_schema.Units.METRIC.value == "metric"
        assert server_settings_schema.Units.IMPERIAL.value == "imperial"


class TestCurrencyEnum:
    """Tests for Currency enum."""

    def test_currency_enum_values(self):
        """Test Currency enum has correct values."""
        assert server_settings_schema.Currency.EURO.value == "euro"
        assert server_settings_schema.Currency.DOLLAR.value == "dollar"
        assert server_settings_schema.Currency.POUND.value == "pound"


class TestPasswordPolicyFields:
    """The password policy is length plus blocklist, so there is no policy type to choose."""

    def test_schema_has_no_password_type(self):
        assert not hasattr(server_settings_schema, "PasswordType")
        assert "password_type" not in server_settings_schema.ServerSettingsBase.model_fields
        assert "password_type" not in server_settings_schema.ServerSettingsRead.model_fields


class TestServerSettingsBase:
    """Tests for ServerSettingsBase schema."""

    def test_server_settings_base_valid(self):
        """Test valid ServerSettingsBase creation."""
        settings = server_settings_schema.ServerSettingsBase(
            units=server_settings_schema.Units.METRIC,
            public_shareable_links=False,
            public_shareable_links_user_info=False,
            currency=server_settings_schema.Currency.EURO,
            num_records_per_page=25,
            signup_enabled=False,
            sso_enabled=False,
            local_login_enabled=True,
            sso_auto_redirect=False,
            tileserver_url="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
            tileserver_attribution=(
                '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            ),
            map_background_color="#dddddd",
            tileserver_regenerate_thumbnails_on_change=False,
            password_length_regular_users=8,
            password_length_admin_users=12,
        )
        assert settings.units == server_settings_schema.Units.METRIC.value
        assert settings.public_shareable_links is False
        assert settings.tileserver_url.startswith("https://")

    def test_tileserver_url_missing_protocol(self):
        """Test validation fails when URL missing protocol."""
        with pytest.raises(ValidationError) as exc_info:
            server_settings_schema.ServerSettingsBase(
                units=server_settings_schema.Units.METRIC,
                public_shareable_links=False,
                public_shareable_links_user_info=False,
                currency=server_settings_schema.Currency.EURO,
                num_records_per_page=25,
                signup_enabled=False,
                sso_enabled=False,
                local_login_enabled=True,
                sso_auto_redirect=False,
                tileserver_url="tiles.example.com/{z}/{x}/{y}.png",
                tileserver_attribution="Test",
                map_background_color="#dddddd",
                tileserver_regenerate_thumbnails_on_change=False,
                password_length_regular_users=8,
                password_length_admin_users=12,
            )
        assert "must use http:// or https://" in str(exc_info.value)

    def test_tileserver_url_http_non_localhost(self):
        """Test validation fails for http:// on non-localhost."""
        with pytest.raises(ValidationError) as exc_info:
            server_settings_schema.ServerSettingsBase(
                units=server_settings_schema.Units.METRIC,
                public_shareable_links=False,
                public_shareable_links_user_info=False,
                currency=server_settings_schema.Currency.EURO,
                num_records_per_page=25,
                signup_enabled=False,
                sso_enabled=False,
                local_login_enabled=True,
                sso_auto_redirect=False,
                tileserver_url="http://tiles.example.com/{z}/{x}/{y}.png",
                tileserver_attribution="Test",
                map_background_color="#dddddd",
                tileserver_regenerate_thumbnails_on_change=False,
                password_length_regular_users=8,
                password_length_admin_users=12,
            )
        assert "must use https://" in str(exc_info.value)

    def test_tileserver_url_http_localhost_allowed(self):
        """Test http:// is allowed for localhost."""
        settings = server_settings_schema.ServerSettingsBase(
            units=server_settings_schema.Units.METRIC,
            public_shareable_links=False,
            public_shareable_links_user_info=False,
            currency=server_settings_schema.Currency.EURO,
            num_records_per_page=25,
            signup_enabled=False,
            sso_enabled=False,
            local_login_enabled=True,
            sso_auto_redirect=False,
            tileserver_url="http://localhost:8080/{z}/{x}/{y}.png",
            tileserver_attribution="Test",
            map_background_color="#dddddd",
            tileserver_regenerate_thumbnails_on_change=False,
            password_length_regular_users=8,
            password_length_admin_users=12,
        )
        assert settings.tileserver_url == "http://localhost:8080/{z}/{x}/{y}.png"

    def test_tileserver_url_subdomain_placeholder_allowed(self):
        """Test custom providers may still use the {s} subdomain placeholder."""
        settings = server_settings_schema.ServerSettingsBase(
            units=server_settings_schema.Units.METRIC,
            public_shareable_links=False,
            public_shareable_links_user_info=False,
            currency=server_settings_schema.Currency.EURO,
            num_records_per_page=25,
            signup_enabled=False,
            sso_enabled=False,
            local_login_enabled=True,
            sso_auto_redirect=False,
            tileserver_url="https://{s}.tiles.example.com/{z}/{x}/{y}.png",
            tileserver_attribution="Test",
            map_background_color="#dddddd",
            tileserver_regenerate_thumbnails_on_change=False,
            password_length_regular_users=8,
            password_length_admin_users=12,
        )
        assert settings.tileserver_url == "https://{s}.tiles.example.com/{z}/{x}/{y}.png"

    def test_tileserver_url_missing_placeholders(self):
        """Test validation fails when required placeholders missing."""
        with pytest.raises(ValidationError) as exc_info:
            server_settings_schema.ServerSettingsBase(
                units=server_settings_schema.Units.METRIC,
                public_shareable_links=False,
                public_shareable_links_user_info=False,
                currency=server_settings_schema.Currency.EURO,
                num_records_per_page=25,
                signup_enabled=False,
                sso_enabled=False,
                local_login_enabled=True,
                sso_auto_redirect=False,
                tileserver_url="https://tiles.example.com/test.png",
                tileserver_attribution="Test",
                map_background_color="#dddddd",
                tileserver_regenerate_thumbnails_on_change=False,
                password_length_regular_users=8,
                password_length_admin_users=12,
            )
        assert "must contain placeholders" in str(exc_info.value)

    def test_tileserver_url_dangerous_pattern_javascript(self):
        """Test validation fails for dangerous javascript: pattern."""
        with pytest.raises(ValidationError) as exc_info:
            server_settings_schema.ServerSettingsBase(
                units=server_settings_schema.Units.METRIC,
                public_shareable_links=False,
                public_shareable_links_user_info=False,
                currency=server_settings_schema.Currency.EURO,
                num_records_per_page=25,
                signup_enabled=False,
                sso_enabled=False,
                local_login_enabled=True,
                sso_auto_redirect=False,
                tileserver_url="javascript:alert(1)/{z}/{x}/{y}",
                tileserver_attribution="Test",
                map_background_color="#dddddd",
                tileserver_regenerate_thumbnails_on_change=False,
                password_length_regular_users=8,
                password_length_admin_users=12,
            )
        # javascript: gets caught by http/https protocol check first
        assert "must use http://" in str(exc_info.value) or "contains disallowed" in str(exc_info.value)

    def test_tileserver_url_dangerous_pattern_data(self):
        """Test validation fails for dangerous data: pattern."""
        with pytest.raises(ValidationError) as exc_info:
            server_settings_schema.ServerSettingsBase(
                units=server_settings_schema.Units.METRIC,
                public_shareable_links=False,
                public_shareable_links_user_info=False,
                currency=server_settings_schema.Currency.EURO,
                num_records_per_page=25,
                signup_enabled=False,
                sso_enabled=False,
                local_login_enabled=True,
                sso_auto_redirect=False,
                tileserver_url="https://example.com/data:image/{z}/{x}/{y}",
                tileserver_attribution="Test",
                map_background_color="#dddddd",
                tileserver_regenerate_thumbnails_on_change=False,
                password_length_regular_users=8,
                password_length_admin_users=12,
            )
        assert "contains disallowed" in str(exc_info.value)

    def test_map_background_color_valid(self):
        """Test valid hex color for map background."""
        settings = server_settings_schema.ServerSettingsBase(
            units=server_settings_schema.Units.METRIC,
            public_shareable_links=False,
            public_shareable_links_user_info=False,
            currency=server_settings_schema.Currency.EURO,
            num_records_per_page=25,
            signup_enabled=False,
            sso_enabled=False,
            local_login_enabled=True,
            sso_auto_redirect=False,
            tileserver_url="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
            tileserver_attribution="Test",
            map_background_color="#FF0000",
            tileserver_regenerate_thumbnails_on_change=False,
            password_length_regular_users=8,
            password_length_admin_users=12,
        )
        assert settings.map_background_color == "#FF0000"

    def test_map_background_color_invalid_format(self):
        """Test invalid hex color format."""
        with pytest.raises(ValidationError) as exc_info:
            server_settings_schema.ServerSettingsBase(
                units=server_settings_schema.Units.METRIC,
                public_shareable_links=False,
                public_shareable_links_user_info=False,
                currency=server_settings_schema.Currency.EURO,
                num_records_per_page=25,
                signup_enabled=False,
                sso_enabled=False,
                local_login_enabled=True,
                sso_auto_redirect=False,
                tileserver_url="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
                tileserver_attribution="Test",
                map_background_color="red",
                tileserver_regenerate_thumbnails_on_change=False,
                password_length_regular_users=8,
                password_length_admin_users=12,
            )
        assert "map_background_color" in str(exc_info.value)

    def test_tileserver_attribution_sanitized(self):
        """Test that tileserver attribution is sanitized."""
        settings = server_settings_schema.ServerSettingsBase(
            units=server_settings_schema.Units.METRIC,
            public_shareable_links=False,
            public_shareable_links_user_info=False,
            currency=server_settings_schema.Currency.EURO,
            num_records_per_page=25,
            signup_enabled=False,
            sso_enabled=False,
            local_login_enabled=True,
            sso_auto_redirect=False,
            tileserver_url="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
            tileserver_attribution='&copy; <a href="https://example.com">Example</a>',
            map_background_color="#dddddd",
            tileserver_regenerate_thumbnails_on_change=False,
            password_length_regular_users=8,
            password_length_admin_users=12,
        )
        # Sanitization should preserve safe HTML
        assert "href=" in settings.tileserver_attribution


class TestServerSettingsEdit:
    """Tests for ServerSettingsEdit schema."""

    @staticmethod
    def _values(**overrides):
        values = dict(
            units=server_settings_schema.Units.METRIC,
            public_shareable_links=False,
            public_shareable_links_user_info=False,
            currency=server_settings_schema.Currency.EURO,
            num_records_per_page=25,
            signup_enabled=True,
            signup_require_admin_approval=True,
            signup_require_email_verification=False,
            password_breach_check_enabled=False,
            require_mfa="off",
            signup_sso_enabled=False,
            sso_enabled=False,
            local_login_enabled=True,
            sso_auto_redirect=False,
            tileserver_url="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
            tileserver_attribution="Test",
            map_background_color="#dddddd",
            tileserver_regenerate_thumbnails_on_change=False,
            password_length_regular_users=8,
            password_length_admin_users=12,
            geocoding_service="nominatim",
            geocoding_host=None,
            geocoding_use_https=True,
            geocoding_rate_limit=1.0,
            session_idle_timeout_enabled=False,
            session_idle_timeout_hours=1,
            session_absolute_timeout_hours=24,
            access_token_expire_minutes=15,
            refresh_token_expire_days=7,
            api_key_max_lifetime_days=365,
            read_notification_retention_days=90,
            activity_file_retention="forever",
            activity_file_retention_days=365,
        )
        values.update(overrides)
        return values

    def test_server_settings_edit_with_signup_fields(self):
        """Test ServerSettingsEdit includes signup requirement fields."""
        settings = server_settings_schema.ServerSettingsEdit(**self._values())
        assert settings.signup_require_admin_approval is True
        assert settings.signup_require_email_verification is False

    @pytest.mark.parametrize(
        "field,value",
        [
            ("id", 1),
            ("login_photo_set", False),
            ("step_up_fields", ["sso_enabled"]),
            ("logs_viewer_enabled", True),
        ],
    )
    def test_edit_rejects_fields_it_does_not_own(self, field, value):
        """The row id and the login-photo flag are not writable through the edit body."""
        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**self._values(**{field: value}))

    def test_edit_api_key_is_capped_so_the_encrypted_token_fits_the_column(self):
        """A plain key over 256 characters would not fit once encrypted."""
        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**self._values(tileserver_api_key="k" * 257))


class TestServerSettingsRead:
    """Tests for ServerSettingsRead schema."""

    def test_read_carries_id_and_login_photo_flag(self):
        """The read view adds the singleton id and the login-photo flag."""
        values = TestServerSettingsEdit._values(id=1, login_photo_set=True)
        settings = server_settings_schema.ServerSettingsRead(**values)
        assert settings.id == 1
        assert settings.login_photo_set is True


class TestTileMapsTemplate:
    """Tests for TileMapsTemplate schema."""

    def test_tile_maps_template_valid(self):
        """Test valid TileMapsTemplate creation."""
        template = server_settings_schema.TileMapsTemplate(
            template_id="openstreetmap",
            name="OpenStreetMap",
            url_template="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
            map_background_color="#e8e8e8",
            requires_api_key_frontend=False,
            requires_api_key_backend=False,
        )
        assert template.template_id == "openstreetmap"
        assert template.name == "OpenStreetMap"
        assert template.requires_api_key_frontend is False
        assert template.requires_api_key_backend is False

    def test_tile_maps_template_invalid_background_color(self):
        """Test TileMapsTemplate with invalid background color."""
        with pytest.raises(ValidationError) as exc_info:
            server_settings_schema.TileMapsTemplate(
                template_id="test",
                name="Test",
                url_template="https://example.com/{z}/{x}/{y}.png",
                attribution="Test",
                map_background_color="invalid",
                requires_api_key_frontend=False,
                requires_api_key_backend=False,
            )
        assert "map_background_color" in str(exc_info.value)


class TestGeocodingFields:
    @pytest.mark.parametrize(
        ("host", "expected"),
        [
            (None, None),
            ("", None),
            ("  ", None),
            ("Nominatim.Example.org", "nominatim.example.org"),
            ("nominatim.example.org:8080", "nominatim.example.org:8080"),
            ("10.0.0.5:2322", "10.0.0.5:2322"),
            ("[::1]:8080", "[::1]:8080"),
        ],
    )
    def test_host_is_normalised(self, host, expected):
        values = TestServerSettingsEdit._values(geocoding_host=host)

        assert server_settings_schema.ServerSettingsEdit(**values).geocoding_host == expected

    @pytest.mark.parametrize("host", ["https://example.org", "example.org/path", "exa mple.org", "a@b.org", "-bad.org"])
    def test_host_with_a_scheme_path_or_junk_is_rejected(self, host):
        values = TestServerSettingsEdit._values(geocoding_host=host)

        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**values)

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            (None, None),
            ("", None),
            (" / ", None),
            ("/v1/photon", "/v1/photon"),
            ("v1/photon/", "/v1/photon"),
            ("/V1/a.b_c~d-e", "/V1/a.b_c~d-e"),
        ],
    )
    def test_path_is_normalised(self, path, expected):
        values = TestServerSettingsEdit._values(geocoding_path=path)

        assert server_settings_schema.ServerSettingsEdit(**values).geocoding_path == expected

    @pytest.mark.parametrize(
        "path", ["/v1?key=x", "/v1#x", "/a b", "/a//b", "/../admin", "/a/.", "/%2e", "https://a.b"]
    )
    def test_path_the_platform_would_refuse_is_rejected(self, path):
        values = TestServerSettingsEdit._values(geocoding_path=path)

        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**values)

    @pytest.mark.parametrize(("header", "expected"), [(None, None), ("  ", None), (" X-Api-Key ", "X-Api-Key")])
    def test_api_key_header_is_normalised(self, header, expected):
        values = TestServerSettingsEdit._values(geocoding_api_key_header=header)

        assert server_settings_schema.ServerSettingsEdit(**values).geocoding_api_key_header == expected

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("geocoding_api_key_header", "X Api Key"),
            ("geocoding_api_key_header", "X-Api-Key:"),
            ("geocoding_api_key_header", "host"),
            ("geocoding_api_key_header", "User-Agent"),
            ("geocoding_api_key_header", "Content-Length"),
            ("geocoding_api_key_header", "Transfer-Encoding"),
            ("geocoding_api_key_header", "Connection"),
            ("geocoding_api_key", " key"),
            ("geocoding_api_key", "key\r\nX-Other: 1"),
            ("geocoding_api_key", "clé"),
        ],
    )
    def test_a_credential_the_platform_would_refuse_is_rejected(self, field, value):
        name, key = (value, "key") if field == "geocoding_api_key_header" else ("X-Api-Key", value)
        credential = jasil_settings.GeocodingCredential(placement="header", name=name, value=key)
        assert credential_rejection_reason(credential, use_https=True) is not None

        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(**{field: value}))

    @pytest.mark.parametrize(("field", "value"), [("geocoding_service", "bing"), ("geocoding_rate_limit", -1)])
    def test_invalid_values_are_rejected(self, field, value):
        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(**{field: value}))

    def test_rate_limit_zero_is_allowed_and_101_is_not(self):
        server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(geocoding_rate_limit=0))
        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(geocoding_rate_limit=101))

    def test_the_api_key_is_capped_for_the_encrypted_column(self):
        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(geocoding_api_key="k" * 257))

    def test_the_public_settings_do_not_carry_geocoding(self):
        assert not any(
            name.startswith("geocoding") for name in server_settings_schema.ServerSettingsReadPublic.model_fields
        )


class TestSessionPolicyFields:
    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("session_idle_timeout_hours", 0),
            ("session_idle_timeout_hours", 8761),
            ("session_absolute_timeout_hours", 8761),
            ("access_token_expire_minutes", 0),
            ("access_token_expire_minutes", 1441),
            ("refresh_token_expire_days", 0),
            ("refresh_token_expire_days", 366),
            ("api_key_max_lifetime_days", 0),
            ("api_key_max_lifetime_days", 3651),
        ],
    )
    def test_out_of_range_values_are_rejected(self, field, value):
        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(**{field: value}))

    def test_the_bounds_themselves_are_accepted(self):
        server_settings_schema.ServerSettingsEdit(
            **TestServerSettingsEdit._values(
                session_idle_timeout_hours=1,
                session_absolute_timeout_hours=8760,
                access_token_expire_minutes=1440,
                refresh_token_expire_days=365,
                api_key_max_lifetime_days=3650,
            )
        )

    def test_absolute_timeout_shorter_than_idle_is_rejected(self):
        with pytest.raises(ValidationError, match="absolute"):
            server_settings_schema.ServerSettingsEdit(
                **TestServerSettingsEdit._values(session_idle_timeout_hours=10, session_absolute_timeout_hours=5)
            )

    def test_equal_timeouts_are_accepted(self):
        server_settings_schema.ServerSettingsEdit(
            **TestServerSettingsEdit._values(session_idle_timeout_hours=5, session_absolute_timeout_hours=5)
        )

    @staticmethod
    def _request(**overrides):
        return server_settings_schema.ServerSettingsEditRequest(
            **TestServerSettingsEdit._values(**overrides), step_up=None
        )

    @pytest.mark.parametrize("minutes", [60, 61, 1440])
    def test_an_access_token_lifetime_at_or_above_the_enforced_idle_timeout_is_rejected(self, minutes):
        with pytest.raises(ValidationError, match="shorter than the idle timeout"):
            self._request(
                session_idle_timeout_enabled=True, session_idle_timeout_hours=1, access_token_expire_minutes=minutes
            )

    def test_an_access_token_lifetime_below_the_enforced_idle_timeout_is_accepted(self):
        self._request(session_idle_timeout_enabled=True, session_idle_timeout_hours=1, access_token_expire_minutes=59)

    def test_a_longer_idle_timeout_allows_a_longer_access_token_lifetime(self):
        self._request(
            session_idle_timeout_enabled=True, session_idle_timeout_hours=24, access_token_expire_minutes=1440 - 1
        )

    def test_a_disabled_idle_timeout_does_not_limit_the_access_token_lifetime(self):
        self._request(
            session_idle_timeout_enabled=False, session_idle_timeout_hours=1, access_token_expire_minutes=1440
        )

    def test_a_stored_row_that_breaks_the_rule_still_reads(self):
        values = TestServerSettingsEdit._values(
            session_idle_timeout_enabled=True, session_idle_timeout_hours=1, access_token_expire_minutes=90
        )

        read = server_settings_schema.ServerSettingsRead(id=1, login_photo_set=False, **values)

        assert read.access_token_expire_minutes == 90

    def test_a_stored_row_that_breaks_the_rule_can_be_edited_into_validity(self):
        stored = TestServerSettingsEdit._values(
            session_idle_timeout_enabled=True, session_idle_timeout_hours=1, access_token_expire_minutes=90
        )
        server_settings_schema.ServerSettingsRead(id=1, login_photo_set=False, **stored)

        self._request(session_idle_timeout_enabled=True, session_idle_timeout_hours=2, access_token_expire_minutes=90)
        self._request(session_idle_timeout_enabled=True, session_idle_timeout_hours=1, access_token_expire_minutes=30)

    def test_the_public_settings_do_not_carry_the_session_policy(self):
        public = server_settings_schema.ServerSettingsReadPublic.model_fields
        assert not {"access_token_expire_minutes", "session_idle_timeout_enabled"} & set(public)


class TestPasswordBreachCheckField:
    def test_edit_requires_the_switch(self):
        values = TestServerSettingsEdit._values()
        del values["password_breach_check_enabled"]
        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**values)

    def test_edit_rejects_a_non_boolean(self):
        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(password_breach_check_enabled=1))

    def test_the_admin_read_carries_it_and_the_public_read_does_not(self):
        assert "password_breach_check_enabled" in server_settings_schema.ServerSettingsAdminRead.model_fields
        assert "password_breach_check_enabled" not in server_settings_schema.ServerSettingsReadPublic.model_fields


class TestRetentionField:
    @pytest.mark.parametrize("value", [-1, 3651])
    def test_out_of_range_values_are_rejected(self, value):
        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(
                **TestServerSettingsEdit._values(read_notification_retention_days=value)
            )

    @pytest.mark.parametrize("value", [0, 3650])
    def test_the_bounds_are_accepted(self, value):
        server_settings_schema.ServerSettingsEdit(
            **TestServerSettingsEdit._values(read_notification_retention_days=value)
        )

    def test_the_public_settings_do_not_carry_it(self):
        assert "read_notification_retention_days" not in server_settings_schema.ServerSettingsReadPublic.model_fields


class TestActivityFileRetentionFields:
    @pytest.mark.parametrize("value", [0, 3651])
    def test_days_out_of_range_are_rejected(self, value):
        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(
                **TestServerSettingsEdit._values(activity_file_retention_days=value)
            )

    @pytest.mark.parametrize("value", [1, 3650])
    def test_the_day_bounds_are_accepted(self, value):
        server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(activity_file_retention_days=value))

    @pytest.mark.parametrize("mode", ["forever", "days", "none"])
    def test_every_mode_is_accepted(self, mode):
        edit = server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(activity_file_retention=mode))
        assert edit.activity_file_retention == mode

    def test_an_unknown_mode_is_rejected(self):
        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(activity_file_retention="week"))

    def test_the_public_settings_do_not_carry_them(self):
        public = server_settings_schema.ServerSettingsReadPublic.model_fields
        assert "activity_file_retention" not in public
        assert "activity_file_retention_days" not in public


class TestAuditRetentionFields:
    @pytest.mark.parametrize("value", [-1, 1, 29, 3651, True, "90", None])
    def test_days_out_of_range_or_not_a_number_are_rejected(self, value):
        with pytest.raises(ValidationError) as exc_info:
            server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(audit_retention_days=value))
        assert [error["loc"] for error in exc_info.value.errors()] == [("audit_retention_days",)]

    @pytest.mark.parametrize("value", [0, 30, 3650])
    def test_the_day_bounds_and_keeping_everything_are_accepted(self, value):
        edit = server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(audit_retention_days=value))
        assert edit.audit_retention_days == value

    def test_the_shortest_retention_is_the_floor_the_database_enforces(self):
        assert jasil_settings.AuditSettings().retention_floor_days == server_settings_constants.MIN_AUDIT_RETENTION_DAYS

    @pytest.mark.parametrize("value", [None, 1, "true"])
    def test_a_legal_hold_that_is_not_a_boolean_is_rejected(self, value):
        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(audit_legal_hold=value))

    def test_a_body_may_omit_them_and_the_edit_then_leaves_them_unset(self):
        edit = server_settings_schema.ServerSettingsEditRequest(
            **TestServerSettingsEdit._values(), step_up=None
        ).to_edit()
        assert not {"audit_retention_days", "audit_legal_hold"} & edit.model_fields_set

    def test_the_request_schema_promises_no_default_for_an_omitted_field(self):
        properties = server_settings_schema.ServerSettingsEditRequest.model_json_schema()["properties"]
        assert "default" not in properties["audit_retention_days"]
        assert "default" not in properties["audit_legal_hold"]

    def test_the_admin_read_always_carries_them_and_the_public_read_never_does(self):
        required = server_settings_schema.ServerSettingsAdminRead.model_json_schema()["required"]
        assert {"audit_retention_days", "audit_legal_hold"} <= set(required)
        public = server_settings_schema.ServerSettingsReadPublic.model_fields
        assert not {"audit_retention_days", "audit_legal_hold"} & set(public)


@pytest.mark.parametrize("field", ["event_log_retention_days", "jobs_retention_days"])
class TestRecordRetentionFields:
    @pytest.mark.parametrize("value", [-1, 36501, True, "90", None])
    def test_days_out_of_range_or_not_a_number_are_rejected(self, field, value):
        with pytest.raises(ValidationError) as exc_info:
            server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(**{field: value}))
        assert [error["loc"] for error in exc_info.value.errors()] == [(field,)]

    @pytest.mark.parametrize("value", [0, 1, 36500])
    def test_the_bounds_are_accepted(self, field, value):
        edit = server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(**{field: value}))
        assert getattr(edit, field) == value

    def test_a_body_may_omit_it_and_the_edit_then_leaves_it_unset(self, field):
        edit = server_settings_schema.ServerSettingsEditRequest(
            **TestServerSettingsEdit._values(), step_up=None
        ).to_edit()
        assert field not in edit.model_fields_set

    def test_the_request_schema_promises_no_default_for_an_omitted_field(self, field):
        properties = server_settings_schema.ServerSettingsEditRequest.model_json_schema()["properties"]
        assert "default" not in properties[field]

    def test_the_admin_read_always_carries_it_and_the_public_read_never_does(self, field):
        assert field in server_settings_schema.ServerSettingsAdminRead.model_json_schema()["required"]
        assert field not in server_settings_schema.ServerSettingsReadPublic.model_fields


@pytest.mark.parametrize(
    "model", [server_settings_schema.ServerSettingsAdminRead, server_settings_schema.ServerSettingsEditRequest]
)
def test_the_job_retention_says_it_also_deletes_import_records_and_failed_files(model):
    description = model.model_json_schema()["properties"]["jobs_retention_days"]["description"]
    assert "import job records" in description
    assert "files that failed in a bulk import" in description


class TestPublicSignUpFlag:
    def test_the_public_settings_carry_the_email_verification_flag_but_not_admin_approval(self):
        public = server_settings_schema.ServerSettingsReadPublic.model_fields
        assert "signup_require_email_verification" in public
        assert "signup_require_admin_approval" not in public


class TestMailSettingsEditRequest:
    """The mail settings body carries the administrator's step-up apart from the settings."""

    _BODY: ClassVar[dict] = {
        "host": "mail.example.com",
        "port": 587,
        "security": "starttls",
        "username": None,
        "from_address": None,
    }

    def test_a_body_without_a_step_up_is_refused(self):
        with pytest.raises(ValidationError):
            server_settings_schema.MailSettingsEditRequest(**self._BODY)

    def test_to_edit_drops_the_step_up_and_keeps_the_fields_sent(self):
        request = server_settings_schema.MailSettingsEditRequest(**self._BODY, step_up={"current_password": "pw"})

        edit = request.to_edit()

        assert type(edit) is server_settings_schema.MailSettingsEdit
        assert "step_up" not in edit.model_dump()
        assert edit.model_fields_set == set(self._BODY)
        assert "password" not in edit.model_fields_set


class TestSsoSignUpField:
    def test_edit_requires_the_switch(self):
        values = TestServerSettingsEdit._values()
        del values["signup_sso_enabled"]
        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**values)

    def test_edit_rejects_a_non_boolean(self):
        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(signup_sso_enabled=1))

    def test_the_admin_read_carries_it_and_the_public_read_does_not(self):
        assert "signup_sso_enabled" in server_settings_schema.ServerSettingsAdminRead.model_fields
        assert "signup_sso_enabled" not in server_settings_schema.ServerSettingsReadPublic.model_fields


class TestRequireMfaField:
    def test_edit_requires_the_setting(self):
        values = TestServerSettingsEdit._values()
        del values["require_mfa"]
        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**values)

    @pytest.mark.parametrize("value", ["off", "administrators", "everyone"])
    def test_edit_accepts_each_of_the_three_values(self, value):
        edit = server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(require_mfa=value))
        assert edit.require_mfa == value

    @pytest.mark.parametrize("value", ["admins", "", True, None])
    def test_edit_rejects_any_other_value(self, value):
        with pytest.raises(ValidationError):
            server_settings_schema.ServerSettingsEdit(**TestServerSettingsEdit._values(require_mfa=value))

    def test_the_admin_read_carries_it_and_the_public_read_does_not(self):
        assert "require_mfa" in server_settings_schema.ServerSettingsAdminRead.model_fields
        assert "require_mfa" not in server_settings_schema.ServerSettingsReadPublic.model_fields
