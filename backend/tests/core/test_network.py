"""Tests for core.network module."""

import ipaddress
import socket
import threading
from unittest.mock import patch

import pytest
from starlette.requests import Request

import core.exceptions as core_exceptions
import core.network as core_network


def _request(peer: str | None, headers: dict[str, str] | None = None, *, raw: list[tuple[bytes, bytes]] | None = None):
    """A request from ``peer`` with the given headers, as the server receives it."""
    pairs = raw if raw is not None else [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": pairs,
            "client": (peer, 5000) if peer is not None else None,
            "query_string": b"",
        }
    )


class TestIsValidHostname:
    """Tests for _is_valid_hostname function."""

    def test_simple_hostname(self):
        assert core_network._is_valid_hostname("caddy") is True

    def test_dotted_hostname(self):
        assert core_network._is_valid_hostname("proxy.internal") is True

    def test_hyphenated_label(self):
        assert core_network._is_valid_hostname("reverse-proxy") is True

    def test_multi_label(self):
        assert core_network._is_valid_hostname("my.proxy.internal") is True

    def test_numeric_label(self):
        # Labels that look like numbers are valid hostnames.
        assert core_network._is_valid_hostname("proxy1") is True

    def test_url_scheme_rejected(self):
        assert core_network._is_valid_hostname("http://caddy") is False

    def test_port_suffix_rejected(self):
        assert core_network._is_valid_hostname("caddy:8080") is False

    def test_leading_hyphen_rejected(self):
        assert core_network._is_valid_hostname("-proxy") is False

    def test_trailing_hyphen_rejected(self):
        assert core_network._is_valid_hostname("proxy-") is False

    def test_empty_string_rejected(self):
        assert core_network._is_valid_hostname("") is False

    def test_too_long_rejected(self):
        long_host = "a" * 254
        assert core_network._is_valid_hostname(long_host) is False


class TestRefreshTrustedProxyHostnames:
    """Tests for refresh_trusted_proxy_hostnames function."""

    def test_returns_empty_when_no_hostnames(self):
        with patch.object(
            core_network.core_config.settings,
            "TRUSTED_PROXIES",
            ["10.0.0.0/8"],
        ):
            result = core_network.refresh_trusted_proxy_hostnames()
            assert result == {}

    def test_skips_refresh_when_cache_fresh(self):
        with (
            patch.object(
                core_network.core_config.settings,
                "TRUSTED_PROXIES",
                ["proxy.internal"],
            ),
            patch.object(
                core_network,
                "_trusted_proxy_hostname_last_refresh",
                100.0,
            ),
            patch("core.network.time.monotonic", return_value=110.0),
            patch("socket.getaddrinfo") as mock_resolve,
        ):
            result = core_network.refresh_trusted_proxy_hostnames()
            assert result == {}
            mock_resolve.assert_not_called()

    def test_force_bypasses_ttl(self):
        with (
            patch.object(
                core_network.core_config.settings,
                "TRUSTED_PROXIES",
                ["proxy.internal"],
            ),
            patch.object(
                core_network,
                "_trusted_proxy_hostname_last_refresh",
                100.0,
            ),
            patch("core.network.time.monotonic", return_value=110.0),
            patch(
                "socket.getaddrinfo",
                return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.6", 0))],
            ) as mock_resolve,
        ):
            result = core_network.refresh_trusted_proxy_hostnames(force=True)
            assert result == {"proxy.internal": ["10.0.0.6"]}
            mock_resolve.assert_called_once_with("proxy.internal", None)

    def test_replaces_old_ips_after_refresh(self):
        with (
            patch.object(
                core_network.core_config.settings,
                "TRUSTED_PROXIES",
                ["proxy.internal"],
            ),
            patch.object(
                core_network.core_config.settings,
                "_resolved_trusted_proxy_ips",
                {"10.0.0.5"},
            ),
            patch.object(
                core_network,
                "_trusted_proxy_hostname_last_refresh",
                1.0,
            ),
            patch("core.network.time.monotonic", return_value=100.0),
            patch(
                "socket.getaddrinfo",
                return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.6", 0))],
            ),
        ):
            core_network.refresh_trusted_proxy_hostnames()
            settings = core_network.core_config.settings
            assert settings._resolved_trusted_proxy_ips == {"10.0.0.6"}


class TestResolveHostname:
    """Tests for _resolve_hostname function."""

    def test_resolve_hostname_single_ip(self):
        with patch("socket.getaddrinfo") as mock_getaddrinfo:
            # Simulate getaddrinfo return format: (family, type, proto, canonname, sockaddr)
            mock_getaddrinfo.return_value = [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 0)),
            ]
            result = core_network._resolve_hostname("proxy.internal")
            assert result == ["10.0.0.5"]
            mock_getaddrinfo.assert_called_once_with("proxy.internal", None)

    def test_resolve_hostname_multiple_ips(self):
        with patch("socket.getaddrinfo") as mock_getaddrinfo:
            mock_getaddrinfo.return_value = [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 0)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.6", 0)),
            ]
            result = core_network._resolve_hostname("proxy.internal")
            assert set(result) == {"10.0.0.5", "10.0.0.6"}

    def test_resolve_hostname_deduplicates(self):
        with patch("socket.getaddrinfo") as mock_getaddrinfo:
            mock_getaddrinfo.return_value = [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 0)),
                (socket.AF_INET, socket.SOCK_DGRAM, 17, "", ("10.0.0.5", 0)),
            ]
            result = core_network._resolve_hostname("proxy.internal")
            assert result == ["10.0.0.5"]

    def test_resolve_hostname_dns_failure(self, app_log):
        with patch("socket.getaddrinfo") as mock_getaddrinfo:
            mock_getaddrinfo.side_effect = socket.gaierror("Name resolution failed")
            result = core_network._resolve_hostname("nonexistent.hostname")
            assert result == []

        # The minute-by-minute refresh repeats this line, so its text stays fixed and the details are fields.
        [record] = [r for r in app_log.records if r.levelname == "WARNING"]
        assert record.getMessage() == "Could not resolve a TRUSTED_PROXIES hostname"
        assert (record.hostname, record.error, record.reason) == (
            "nonexistent.hostname",
            "gaierror",
            "Name resolution failed",
        )

    @pytest.mark.parametrize("hostname", ["proxy..internal", f"{'a' * 64}.internal"])
    def test_resolve_hostname_malformed_label_is_skipped(self, hostname):
        """An empty or over-long label fails IDNA encoding inside getaddrinfo, which raises UnicodeError."""
        assert core_network._resolve_hostname(hostname) == []

    def test_resolve_hostname_ipv6(self):
        with patch("socket.getaddrinfo") as mock_getaddrinfo:
            mock_getaddrinfo.return_value = [
                (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::1", 0, 0, 0)),
            ]
            result = core_network._resolve_hostname("ipv6proxy.internal")
            assert result == ["2001:db8::1"]

    def test_resolve_hostname_mixed_ipv4_ipv6(self):
        with patch("socket.getaddrinfo") as mock_getaddrinfo:
            mock_getaddrinfo.return_value = [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 0)),
                (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::1", 0, 0, 0)),
            ]
            result = core_network._resolve_hostname("proxy.internal")
            assert set(result) == {"10.0.0.5", "2001:db8::1"}


class TestIsTrustedPeer:
    """Tests for _is_trusted_peer function."""

    def test_wildcard_trusts_all(self):
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["*"]):
            assert core_network._is_trusted_peer("192.168.1.1") is True
            assert core_network._is_trusted_peer("10.0.0.1") is True

    def test_exact_ip_match(self):
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["192.168.1.1"]):
            assert core_network._is_trusted_peer("192.168.1.1") is True

    def test_exact_ip_no_match(self):
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.1"]):
            assert core_network._is_trusted_peer("192.168.1.1") is False

    def test_cidr_match(self):
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            assert core_network._is_trusted_peer("10.0.0.1") is True
            assert core_network._is_trusted_peer("10.255.255.255") is True

    def test_cidr_no_match(self):
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            assert core_network._is_trusted_peer("192.168.1.1") is False

    def test_empty_trusted_proxies(self):
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", []):
            assert core_network._is_trusted_peer("10.0.0.1") is False

    def test_invalid_peer_ip(self):
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            assert core_network._is_trusted_peer("not-an-ip") is False

    def test_resolved_hostname_ip_match(self):
        """Test that _is_trusted_peer checks resolved hostname IPs."""
        with (
            patch.object(
                core_network.core_config.settings,
                "TRUSTED_PROXIES",
                ["proxy.internal"],
            ),
            patch.object(
                core_network.core_config.settings,
                "_resolved_trusted_proxy_ips",
                {"10.0.0.5"},
            ),
        ):
            assert core_network._is_trusted_peer("10.0.0.5") is True

    def test_resolved_hostname_ip_no_match(self):
        """Test that unresolved IPs don't match."""
        with (
            patch.object(
                core_network.core_config.settings,
                "TRUSTED_PROXIES",
                ["proxy.internal"],
            ),
            patch.object(
                core_network.core_config.settings,
                "_resolved_trusted_proxy_ips",
                {"10.0.0.5"},
            ),
        ):
            assert core_network._is_trusted_peer("10.0.0.6") is False

    def test_resolved_hostname_multiple_ips(self):
        """Test that multiple resolved IPs are all trusted."""
        with (
            patch.object(
                core_network.core_config.settings,
                "TRUSTED_PROXIES",
                ["proxy.internal"],
            ),
            patch.object(
                core_network.core_config.settings,
                "_resolved_trusted_proxy_ips",
                {"10.0.0.5", "10.0.0.6", "2001:db8::1"},
            ),
        ):
            assert core_network._is_trusted_peer("10.0.0.5") is True
            assert core_network._is_trusted_peer("10.0.0.6") is True
            assert core_network._is_trusted_peer("2001:db8::1") is True

    @pytest.mark.parametrize("entry", ["10.0.0.5", "10.0.0.0/8", "::ffff:10.0.0.5", "proxy.internal"])
    def test_an_ipv4_mapped_peer_is_trusted_as_its_ipv4_address(self, entry):
        """A dual-stack socket reports an IPv4 proxy as ::ffff:a.b.c.d."""
        with (
            patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", [entry]),
            patch.object(core_network.core_config.settings, "_resolved_trusted_proxy_ips", {"10.0.0.5"}),
        ):
            assert core_network._is_trusted_peer("::ffff:10.0.0.5") is True
            assert core_network._is_trusted_peer("::ffff:192.168.1.1") is False


class TestGetIpAddress:
    """Tests for get_ip_address function."""

    def test_no_client_returns_unknown(self):
        request = _request(None)
        result = core_network.get_ip_address(request)
        assert result == "unknown"

    def test_untrusted_peer_uses_direct_ip(self):
        request = _request("203.0.113.5", {"X-Forwarded-For": "1.2.3.4"})
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            result = core_network.get_ip_address(request)
            assert result == "203.0.113.5"

    def test_trusted_proxy_x_forwarded_for(self):
        request = _request("10.0.0.1", {"X-Forwarded-For": "1.2.3.4, 10.0.0.1"})
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            result = core_network.get_ip_address(request)
            assert result == "1.2.3.4"

    def test_trusted_proxy_on_a_dual_stack_socket(self):
        request = _request("::ffff:10.0.0.1", {"X-Forwarded-For": "1.2.3.4"})
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            assert core_network.get_ip_address(request) == "1.2.3.4"

    def test_trusted_proxy_ignores_forged_prepended_hop(self):
        request = _request("10.0.0.1", {"X-Forwarded-For": "198.51.100.1, 203.0.113.9"})
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            result = core_network.get_ip_address(request)
            assert result == "203.0.113.9"

    def test_trusted_proxy_chain_skips_trusted_hops(self):
        request = _request("10.0.0.2", {"X-Forwarded-For": "198.51.100.1, 203.0.113.9, 10.0.0.1"})
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            result = core_network.get_ip_address(request)
            assert result == "203.0.113.9"

    def test_trusted_proxy_all_hops_trusted_returns_leftmost(self):
        request = _request("10.0.0.2", {"X-Forwarded-For": "10.0.0.3, 10.0.0.1"})
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            result = core_network.get_ip_address(request)
            assert result == "10.0.0.3"

    def test_wildcard_trusts_every_hop_and_returns_leftmost(self):
        request = _request("10.0.0.1", {"X-Forwarded-For": "1.2.3.4, 5.6.7.8"})
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["*"]):
            result = core_network.get_ip_address(request)
            assert result == "1.2.3.4"

    def test_development_default_ignores_a_forged_forwarded_for(self, monkeypatch):
        monkeypatch.delenv("TRUSTED_PROXIES", raising=False)
        settings = core_network.core_config.Settings(_env_file=None, ENVIRONMENT="development")
        request = _request("203.0.113.5", {"X-Forwarded-For": "198.51.100.1"})
        with patch.object(core_network.core_config, "settings", settings):
            result = core_network.get_ip_address(request)
        assert result == "203.0.113.5"

    def test_empty_x_forwarded_for_falls_back_to_x_real_ip(self):
        request = _request("10.0.0.1", {"X-Forwarded-For": " , ", "X-Real-IP": "5.6.7.8"})
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            result = core_network.get_ip_address(request)
            assert result == "5.6.7.8"

    def test_trusted_proxy_x_real_ip(self):
        request = _request("10.0.0.1", {"X-Real-IP": "5.6.7.8"})
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            result = core_network.get_ip_address(request)
            assert result == "5.6.7.8"

    def test_trusted_proxy_prefers_x_forwarded_for(self):
        request = _request("10.0.0.1", {"X-Forwarded-For": "1.2.3.4", "X-Real-IP": "5.6.7.8"})
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["*"]):
            result = core_network.get_ip_address(request)
            assert result == "1.2.3.4"

    def test_trusted_proxy_no_headers_returns_direct_ip(self):
        request = _request("10.0.0.1", {})
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            result = core_network.get_ip_address(request)
            assert result == "10.0.0.1"


def _forwarded_request(*forwarded_for_lines: str, peer: str = "10.0.0.1"):
    """Build a request from ``peer`` that carries one ``X-Forwarded-For`` header line per argument."""
    return _request(peer, raw=[(b"x-forwarded-for", line.encode()) for line in forwarded_for_lines])


class TestForwardedForLines:
    """Repeated X-Forwarded-For lines are one list, as RFC 9110 section 5.3 combines repeated fields."""

    def test_a_proxy_that_adds_its_own_line_does_not_let_the_clients_line_win(self):
        request = _forwarded_request("198.51.100.1", "203.0.113.9")
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            assert core_network.get_ip_address(request) == "203.0.113.9"

    def test_lines_and_commas_walk_the_same_chain(self):
        lines = _forwarded_request("198.51.100.1", "203.0.113.9, 10.0.0.2")
        joined = _forwarded_request("198.51.100.1, 203.0.113.9, 10.0.0.2")
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            assert core_network.get_ip_address(lines) == core_network.get_ip_address(joined) == "203.0.113.9"

    def test_a_trusted_hop_on_a_later_line_is_skipped(self):
        request = _forwarded_request("203.0.113.9", "10.0.0.2")
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            assert core_network.get_ip_address(request) == "203.0.113.9"


class TestForwardedForHopsAreIpAddresses:
    """A hop is accepted only when it is an IP address, with or without a port."""

    @pytest.mark.parametrize(
        ("hop", "expected"),
        [
            ("203.0.113.9:5678", "203.0.113.9"),
            ("[2001:db8::1]:443", "2001:db8::1"),
            ("[2001:db8::1]", "2001:db8::1"),
            ("2001:db8::1", "2001:db8::1"),
        ],
    )
    def test_a_hop_is_read_without_its_port(self, hop, expected):
        request = _forwarded_request(hop)
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            assert core_network.get_ip_address(request) == expected

    def test_a_trusted_hop_with_a_port_is_still_skipped(self):
        request = _forwarded_request("203.0.113.9, 10.0.0.2:4433")
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            assert core_network.get_ip_address(request) == "203.0.113.9"

    @pytest.mark.parametrize(
        "line",
        [
            "evil<b>",
            "unknown",
            "x" * 500,
            "203.0.113.9:port",
            "203.0.113.9:99999",
            "203.0.113.9:",
            "[2001:db8::1",
            "[2001:db8::1]:",
            "[2001:db8::1]x",
            "[203.0.113.9",
            "203.0.113.9:80:80",
        ],
    )
    def test_a_hop_that_is_not_an_address_falls_back_to_the_peer(self, line):
        request = _forwarded_request(line)
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            assert core_network.get_ip_address(request) == "10.0.0.1"

    def test_a_junk_hop_in_wildcard_mode_falls_back_to_the_peer(self):
        request = _forwarded_request("evil<b>, 1.2.3.4")
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["*"]):
            assert core_network.get_ip_address(request) == "10.0.0.1"

    def test_a_junk_hop_a_proxy_appended_falls_back_to_the_peer(self):
        request = _forwarded_request("198.51.100.1, garbage")
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            assert core_network.get_ip_address(request) == "10.0.0.1"

    def test_junk_a_client_prepended_beyond_the_client_hop_is_not_read(self):
        request = _forwarded_request("evil<b>, 203.0.113.9")
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            assert core_network.get_ip_address(request) == "203.0.113.9"


class TestIsPrivateOrReserved:
    """Tests for _is_private_or_reserved function."""

    def test_private_ip(self):
        addr = ipaddress.ip_address("10.0.0.1")
        assert core_network._is_private_or_reserved(addr) is True

    def test_loopback(self):
        addr = ipaddress.ip_address("127.0.0.1")
        assert core_network._is_private_or_reserved(addr) is True

    def test_public_ip(self):
        addr = ipaddress.ip_address("8.8.8.8")
        assert core_network._is_private_or_reserved(addr) is False

    @pytest.mark.parametrize("address", ["100.64.0.1", "100.127.255.254", "192.0.0.8", "2001:db8::1"])
    def test_any_address_that_is_not_globally_routable(self, address):
        """Shared address space (CGNAT) and documentation ranges are neither private nor reserved to ``ipaddress``."""
        assert core_network._is_private_or_reserved(ipaddress.ip_address(address)) is True

    def test_link_local(self):
        addr = ipaddress.ip_address("169.254.1.1")
        assert core_network._is_private_or_reserved(addr) is True

    def test_multicast(self):
        addr = ipaddress.ip_address("224.0.0.1")
        assert core_network._is_private_or_reserved(addr) is True

    def test_unspecified(self):
        addr = ipaddress.ip_address("0.0.0.0")  # noqa: S104
        assert core_network._is_private_or_reserved(addr) is True

    def test_ipv6_private(self):
        addr = ipaddress.ip_address("fc00::1")
        assert core_network._is_private_or_reserved(addr) is True

    def test_ipv6_loopback(self):
        addr = ipaddress.ip_address("::1")
        assert core_network._is_private_or_reserved(addr) is True


class TestLoadSsrfAllowlist:
    """Tests for _load_ssrf_allowlist function."""

    def test_hostname_entries(self):
        with patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", ["example.com", "test.example.org"]):
            hosts, networks = core_network._load_ssrf_allowlist()
            assert "example.com" in hosts
            assert "test.example.org" in hosts
            assert not networks

    def test_cidr_entries(self):
        with patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", ["10.0.0.0/8", "192.168.0.0/16"]):
            hosts, networks = core_network._load_ssrf_allowlist()
            assert not hosts
            assert len(networks) == 2

    def test_mixed_entries(self):
        with patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", ["example.com", "10.0.0.0/8"]):
            hosts, networks = core_network._load_ssrf_allowlist()
            assert "example.com" in hosts
            assert len(networks) == 1

    def test_empty_allowlist(self):
        with patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", []):
            hosts, networks = core_network._load_ssrf_allowlist()
            assert not hosts
            assert not networks


class TestIsSsrfAllowlisted:
    """Tests for _is_ssrf_allowlisted function."""

    def test_hostname_match(self):
        with patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", ["internal.example.com"]):
            assert core_network._is_ssrf_allowlisted("internal.example.com", ipaddress.ip_address("10.0.0.1")) is True

    def test_hostname_case_insensitive(self):
        with patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", ["Internal.Example.Com"]):
            assert core_network._is_ssrf_allowlisted("internal.example.com", ipaddress.ip_address("10.0.0.1")) is True

    def test_network_match(self):
        with patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", ["10.0.0.0/8"]):
            assert core_network._is_ssrf_allowlisted("anyhost", ipaddress.ip_address("10.10.10.10")) is True

    def test_no_match(self):
        with patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", ["example.com"]):
            assert core_network._is_ssrf_allowlisted("other.com", ipaddress.ip_address("10.0.0.1")) is False


class TestRejectPrivateUrl:
    """Tests for reject_private_url function."""

    def test_bad_scheme_raises(self):
        with pytest.raises(core_exceptions.InvalidInputError) as exc:
            core_network.reject_private_url("file:///etc/passwd")
        assert exc.value.status_code == 400
        assert "scheme" in exc.value.detail.lower()

    def test_malformed_url_raises(self):
        with pytest.raises(core_exceptions.InvalidInputError) as exc:
            core_network.reject_private_url(":::not-a-url:::")
        assert exc.value.status_code == 400

    def test_no_hostname_raises(self):
        with pytest.raises(core_exceptions.InvalidInputError) as exc:
            core_network.reject_private_url("http:///path")
        assert exc.value.status_code == 400
        assert "hostname" in exc.value.detail.lower()

    def test_unresolvable_hostname_raises(self):
        with patch("core.network.socket.getaddrinfo") as mock_gai:
            mock_gai.side_effect = socket.gaierror("Name or service not known")
            with pytest.raises(core_exceptions.InvalidInputError) as exc:
                core_network.reject_private_url("http://nonexistent.example.com")
            assert exc.value.status_code == 400
            assert "resolve" in exc.value.detail.lower()

    @pytest.mark.parametrize(
        "url",
        ["https://idp..example.com/", f"https://{'a' * 64}.example.com/", "https://.example.com/"],
        ids=["empty-label", "label-too-long", "leading-dot"],
    )
    def test_a_hostname_with_a_malformed_label_is_refused_as_unresolvable(self, url):
        with pytest.raises(core_exceptions.InvalidInputError) as exc:
            core_network.reject_private_url(url, require_tls=True)
        assert exc.value.status_code == 400
        assert "resolve" in exc.value.detail.lower()

    def test_unparseable_address_raises(self):
        with patch("core.network.socket.getaddrinfo") as mock_gai:
            mock_gai.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("not-an-ip", 0))]
            with pytest.raises(core_exceptions.InvalidInputError) as exc:
                core_network.reject_private_url("http://example.com")
            assert exc.value.status_code == 400
            assert "unparseable" in exc.value.detail.lower()

    def test_private_ip_ssrf_raises(self):
        with patch("core.network.socket.getaddrinfo") as mock_gai:
            mock_gai.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("10.0.0.1", 0))]
            with patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", []):
                with pytest.raises(core_exceptions.InvalidInputError) as exc:
                    core_network.reject_private_url("http://internal.example.com")
                assert exc.value.status_code == 400
                assert "non-public" in exc.value.detail.lower()

    def test_private_ip_allowlisted_ok(self):
        with patch("core.network.socket.getaddrinfo") as mock_gai:
            mock_gai.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("10.0.0.1", 0))]
            with patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", ["10.0.0.0/8"]):
                core_network.reject_private_url("http://internal.example.com")

    def test_public_ip_success(self):
        with patch("core.network.socket.getaddrinfo") as mock_gai:
            mock_gai.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("8.8.8.8", 0))]
            core_network.reject_private_url("http://google.com")

    def test_allowlisted_private_url_logs(self, caplog):
        with (
            patch("core.network.socket.getaddrinfo") as mock_gai,
            patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", ["10.0.0.0/8"]),
            caplog.at_level("INFO", logger=core_network.logger.name),
        ):
            mock_gai.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("10.0.0.1", 0))]
            core_network.reject_private_url("http://internal.example.com", purpose="test")

        [hit] = [r for r in caplog.records if r.levelname == "INFO"]
        assert hit.getMessage() == "SSRF allowlist hit: dialing a private address"
        assert (hit.hostname, hit.address, hit.purpose) == ("internal.example.com", "10.0.0.1", "test")


class TestRequireTls:
    """``require_tls`` refuses plain http unless SSRF_ALLOWED_HOSTS covers the host."""

    @staticmethod
    def _resolves_to(*ips):
        return patch(
            "core.network.socket.getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, 0)) for ip in ips],
        )

    @staticmethod
    def _allowlist(*entries):
        return patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", list(entries))

    def test_http_to_a_public_host_is_refused(self):
        with (
            self._resolves_to("8.8.8.8"),
            self._allowlist(),
            pytest.raises(core_exceptions.InvalidInputError) as exc,
        ):
            core_network.reject_private_url("http://idp.example.com", require_tls=True)
        assert exc.value.detail == "URL must use https unless its host is in SSRF_ALLOWED_HOSTS"

    def test_http_to_a_host_allowlisted_by_name_is_allowed(self):
        with self._resolves_to("8.8.8.8"), self._allowlist("idp.example.com"):
            core_network.reject_private_url("http://IDP.example.com", require_tls=True)

    def test_http_to_a_host_allowlisted_by_cidr_is_allowed(self):
        with self._resolves_to("10.0.0.1", "10.0.0.2"), self._allowlist("10.0.0.0/8"):
            core_network.reject_private_url("http://idp.example.com", require_tls=True)

    def test_http_is_refused_when_only_some_addresses_are_allowlisted(self):
        with self._resolves_to("10.0.0.1", "8.8.8.8"), self._allowlist("10.0.0.0/8"):
            reason = core_network.url_rejection_reason("http://idp.example.com", require_tls=True)
        assert reason == "URL must use https unless its host is in SSRF_ALLOWED_HOSTS"

    def test_https_is_unchanged(self):
        with self._resolves_to("8.8.8.8"), self._allowlist():
            core_network.reject_private_url("https://idp.example.com", require_tls=True)

    def test_https_to_a_private_host_is_still_refused(self):
        with self._resolves_to("10.0.0.1"), self._allowlist():
            reason = core_network.url_rejection_reason("https://idp.example.com", require_tls=True)
        assert reason == "URL resolves to a non-public address"

    def test_default_allows_http_to_a_public_host(self):
        with self._resolves_to("8.8.8.8"), self._allowlist():
            core_network.reject_private_url("http://idp.example.com")
            assert core_network.url_rejection_reason("http://idp.example.com") is None


class TestHostRejectionReason:
    """The host-authority SSRF guard, for config-supplied ``host[:port]`` values.

    Shares its address denylist and allowlist with ``reject_private_url``; the
    difference is that it *returns* a reason so a caller can disable an optional
    feature rather than fail a request.
    """

    def _public(self):
        return patch(
            "core.network.socket.getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("8.8.8.8", 0))],
        )

    def _resolving_to(self, ip):
        return patch(
            "core.network.socket.getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, 0))],
        )

    def test_accepts_bare_hosts(self):
        with self._public():
            assert core_network.host_rejection_reason("nominatim.openstreetmap.org") is None
            assert core_network.host_rejection_reason("nominatim.local") is None
            assert core_network.host_rejection_reason("nominatim:8080") is None

    def test_rejects_ssrf_shapes_without_resolving(self):
        # A configured value carrying a scheme/path/credentials would be
        # interpolated into a URL by the caller and redirect the request.
        with patch("core.network.socket.getaddrinfo") as mock_gai:
            for value in (None, "", "http://host", "host/reverse", "user@host", "host name", "host:notaport"):
                assert core_network.host_rejection_reason(value) is not None
            mock_gai.assert_not_called()

    def test_private_ip_is_rejected(self):
        with (
            self._resolving_to("10.0.0.1"),
            patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", []),
        ):
            assert "non-public" in core_network.host_rejection_reason("nominatim.internal")

    def test_link_local_metadata_is_rejected(self):
        with (
            self._resolving_to("169.254.169.254"),
            patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", []),
        ):
            assert "non-public" in core_network.host_rejection_reason("metadata")

    def test_loopback_is_rejected(self):
        with (
            self._resolving_to("127.0.0.1"),
            patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", []),
        ):
            assert "non-public" in core_network.host_rejection_reason("localhost:8080")

    def test_unresolvable_host_is_rejected(self):
        with patch("core.network.socket.getaddrinfo", side_effect=socket.gaierror("nxdomain")):
            assert "resolved" in core_network.host_rejection_reason("does.not.exist")

    def test_rejected_when_any_resolved_address_is_private(self):
        # DNS-rebinding shape: a name answering with both a public and a private
        # address must not be treated as public.
        with (
            patch(
                "core.network.socket.getaddrinfo",
                return_value=[
                    (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("8.8.8.8", 0)),
                    (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("10.0.0.1", 0)),
                ],
            ),
            patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", []),
        ):
            assert "non-public" in core_network.host_rejection_reason("mixed.example.com")

    def test_allowlisted_private_host_is_permitted(self):
        # A self-hosted service on a private network is a supported deployment;
        # the operator opts in through SSRF_ALLOWED_HOSTS.
        with (
            self._resolving_to("10.0.0.1"),
            patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", ["10.0.0.0/8"]),
        ):
            assert core_network.host_rejection_reason("nominatim.internal") is None

    def test_allowlisted_private_host_is_audited(self, caplog):
        with (
            self._resolving_to("10.0.0.1"),
            patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", ["10.0.0.0/8"]),
            caplog.at_level("INFO", logger=core_network.logger.name),
        ):
            core_network.host_rejection_reason("nominatim.internal", purpose="reverse_geocoding")

        record = [r for r in caplog.records if r.levelname == "INFO"][-1]
        assert record.getMessage() == "SSRF allowlist hit: dialing a private address"
        assert (record.hostname, record.purpose) == ("nominatim.internal", "reverse_geocoding")


class TestDnsResolutionIsBounded:
    """Every guarded lookup waits on ``getaddrinfo`` for a bounded time, on its own pool, whoever asks."""

    @pytest.fixture(autouse=True)
    def _isolated_dns_pool(self):
        """Give each test its own pool, then stop it."""
        with patch.object(core_network, "_ssrf_dns_executor", None):
            yield
            core_network.shutdown_ssrf_dns_executor()

    @staticmethod
    def _dns(monkeypatch, answer):
        """Make ``getaddrinfo`` run ``answer(host)``, which returns addresses, in whichever thread asks."""

        def getaddrinfo(host, port, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, port or 0)) for ip in answer(host)]

        monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)

    def test_a_stuck_lookup_keeps_its_slot_until_it_finishes(self, monkeypatch):
        """The caller gave up, but the lookup still runs: nothing may queue behind it."""
        release = threading.Event()
        calls: list[str] = []

        def answer(host):
            calls.append(host)
            release.wait(5)
            return ["8.8.8.8"]

        self._dns(monkeypatch, answer)
        with (
            patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", []),
            patch.object(core_network, "_SSRF_DNS_RESOLUTION_TIMEOUT_SECONDS", 0.05),
            patch.object(core_network, "_ssrf_dns_slots", threading.BoundedSemaphore(1)),
        ):
            assert core_network.url_rejection_reason("https://stuck.example.com") == (
                "URL hostname resolution timed out"
            )
            assert core_network.url_rejection_reason("https://other.example.com") == (
                "URL hostname resolution is busy, try again"
            )
            release.set()
            assert core_network._ssrf_dns_slots.acquire(timeout=5)
            core_network._ssrf_dns_slots.release()

        assert calls == ["stuck.example.com"]

    def test_shutdown_stops_the_pool_and_the_next_lookup_starts_a_new_one(self, monkeypatch):
        self._dns(monkeypatch, lambda host: ["8.8.8.8"])
        with patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", []):
            core_network.url_rejection_reason("https://idp.example.com")
            first_pool = core_network._ssrf_dns_executor
            assert first_pool is not None

            core_network.shutdown_ssrf_dns_executor()
            assert core_network._ssrf_dns_executor is None
            core_network.shutdown_ssrf_dns_executor()  # already stopped: no-op

            core_network.url_rejection_reason("https://idp.example.com")
            assert core_network._ssrf_dns_executor is not first_pool

    def test_returns_the_guard_reason_from_the_dedicated_pool(self, monkeypatch):
        seen = {}

        def answer(host):
            seen["thread"] = threading.current_thread().name
            return ["10.0.0.5"]

        self._dns(monkeypatch, answer)
        with patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", []):
            reason = core_network.url_rejection_reason("https://internal.example.com/0/0/0.png")

        assert reason == "URL resolves to a non-public address"
        assert seen["thread"].startswith("ssrf-dns")

    def test_a_lookup_that_never_returns_is_refused_not_awaited(self, monkeypatch):
        release = threading.Event()

        def answer(host):
            release.wait(5)
            return ["8.8.8.8"]

        self._dns(monkeypatch, answer)
        with (
            patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", []),
            patch.object(core_network, "_SSRF_DNS_RESOLUTION_TIMEOUT_SECONDS", 0.05),
        ):
            reason = core_network.url_rejection_reason("https://slow.example.com/0/0/0.png")
        release.set()

        assert reason == "URL hostname resolution timed out"

    def test_a_saturated_pool_is_refused_at_once(self):
        slots = [
            core_network._ssrf_dns_slots.acquire(blocking=False) for _ in range(core_network._SSRF_DNS_MAX_PENDING)
        ]
        try:
            reason = core_network.url_rejection_reason("https://idp.example.com/0/0/0.png")
        finally:
            for taken in slots:
                if taken:
                    core_network._ssrf_dns_slots.release()

        assert reason == "URL hostname resolution is busy, try again"

    def test_the_raising_guard_refuses_a_lookup_that_does_not_answer_in_time(self, monkeypatch):
        """``reject_private_url`` runs on request threads (an identity-provider sign-in), so it is bounded too."""
        release = threading.Event()

        def answer(host):
            release.wait(5)
            return ["8.8.8.8"]

        self._dns(monkeypatch, answer)
        with (
            patch.object(core_network.core_config.settings, "SSRF_ALLOWED_HOSTS", []),
            patch.object(core_network, "_SSRF_DNS_RESOLUTION_TIMEOUT_SECONDS", 0.05),
            pytest.raises(core_exceptions.InvalidInputError, match="URL hostname resolution timed out"),
        ):
            try:
                core_network.reject_private_url("https://idp.example.com/.well-known/openid-configuration")
            finally:
                release.set()

    def test_a_url_refused_without_dns_needs_no_slot(self):
        assert core_network.url_rejection_reason("ftp://example.com/x") is not None


class TestXRealIpValidation:
    """X-Real-IP is only used when it is a valid IP address."""

    def test_a_valid_address_is_used(self):
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            request = _request("10.0.0.1", {"X-Real-IP": "203.0.113.7"})

            assert core_network.get_ip_address(request) == "203.0.113.7"

    @pytest.mark.parametrize("value", ["not-an-ip", "x" * 500, "203.0.113.7, 1.1.1.1"])
    def test_an_invalid_value_falls_back_to_the_peer_address(self, value):
        with patch.object(core_network.core_config.settings, "TRUSTED_PROXIES", ["10.0.0.0/8"]):
            assert core_network.get_ip_address(_request("10.0.0.1", {"X-Real-IP": value})) == "10.0.0.1"


class TestClientNetwork:
    """client_network reduces an address to the network one client controls."""

    def test_ipv6_becomes_its_64(self):
        import core.network as core_network

        assert core_network.client_network("2001:db8:1:2:ffff:ffff:ffff:ffff") == "2001:db8:1:2::/64"

    def test_ipv4_mapped_ipv6_is_its_ipv4(self):
        import core.network as core_network

        assert core_network.client_network("::ffff:203.0.113.1") == "203.0.113.1"

    def test_ipv4_is_unchanged(self):
        import core.network as core_network

        assert core_network.client_network("203.0.113.1") == "203.0.113.1"

    def test_a_non_ip_is_kept_as_it_is(self):
        import core.network as core_network

        assert core_network.client_network("unknown") == "unknown"
