"""Tests for the ``ACCOUNT_PORTAL_LINKS`` setting."""

import json

import jasil.profile as platform_profile
import pytest
from pydantic import ValidationError

import core.config as core_config


def _settings(value: object, **overrides: object) -> core_config.Settings:
    """Settings reading ``value`` as ``ACCOUNT_PORTAL_LINKS`` from the environment, as JSON unless it is text."""
    raw = value if isinstance(value, str) else json.dumps(value)
    return core_config.Settings(_env_file=None, ACCOUNT_PORTAL_LINKS=raw, **overrides)


def _link(url: str = "/billing/", **fields: object) -> dict[str, object]:
    return {"url": url, "label": "Manage account", **fields}


@pytest.fixture(autouse=True)
def _no_ambient_links(monkeypatch) -> None:
    monkeypatch.delenv("ACCOUNT_PORTAL_LINKS", raising=False)


class TestAccountPortalLinks:
    @pytest.mark.parametrize("value", ["", "   ", "[]"])
    def test_unset_or_empty_means_no_link(self, value):
        assert _settings(value).ACCOUNT_PORTAL_LINKS == []

    def test_the_default_is_no_link(self):
        assert core_config.Settings(_env_file=None).ACCOUNT_PORTAL_LINKS == []

    @pytest.mark.parametrize(
        "url",
        [
            "/",
            "/billing/",
            "/billing/?plan=a#invoices",
            "https://billing.example.org",
            "https://billing.example.org:8443/account?from=endurain",
        ],
    )
    def test_a_same_origin_path_and_an_https_address_are_accepted(self, url):
        assert [link.url for link in _settings([_link(url)]).ACCOUNT_PORTAL_LINKS] == [url]

    def test_the_https_scheme_is_lower_cased(self):
        assert _settings([_link("HTTPS://billing.example.org/")]).ACCOUNT_PORTAL_LINKS[0].url == (
            "https://billing.example.org/"
        )

    @pytest.mark.parametrize(
        "url",
        [
            "",
            "billing/",
            "billing.example.org",
            "http://billing.example.org/",
            "javascript:alert(1)",
            "data:text/html,x",
            "mailto:billing@example.org",
            "ftp://billing.example.org/",
            "//billing.example.org/",
            "/\\billing.example.org",
            "https:\\\\billing.example.org",
            "/\t/billing.example.org",
            "/bill ing/",
            "/billing\x00",
            "https://",
            "https:/billing.example.org",
            "https://user:password@billing.example.org/",
            "https://billing.example.org:0/",
            "https://billing.example.org:99999/",
        ],
    )
    def test_any_other_address_stops_startup(self, url):
        with pytest.raises(ValidationError, match="ACCOUNT_PORTAL_LINKS"):
            _settings([_link(url)])

    def test_several_links_keep_their_order(self):
        links = _settings([_link("/b/", label="B"), _link("/a/", label="A")]).ACCOUNT_PORTAL_LINKS

        assert [(link.label, link.url) for link in links] == [("B", "/b/"), ("A", "/a/")]

    def test_translations_are_optional_and_keyed_by_language(self):
        links = _settings(
            [_link(translations={"pt-PT": " Gerir conta ", "zh-Hans": "管理账户"}), _link("/help/")]
        ).ACCOUNT_PORTAL_LINKS

        assert links[0].translations == {"pt-PT": "Gerir conta", "zh-Hans": "管理账户"}
        assert links[1].translations == {}

    @pytest.mark.parametrize(
        "value",
        [
            "not json",
            "/billing/",
            {"url": "/billing/", "label": "Manage account"},
            ["/billing/"],
            [{"url": "/billing/"}],
            [{"label": "Manage account"}],
            [_link(label="  ")],
            [_link(lable="Manage account")],
            [_link(translations={"pt-PY": "Gerir conta"})],
            [_link(translations={"pt-pt": "Gerir conta"})],
            [_link(translations={"de": " "})],
            [_link(translations=["Konto"])],
        ],
    )
    def test_a_malformed_value_stops_startup(self, value):
        with pytest.raises(ValidationError, match="ACCOUNT_PORTAL_LINKS"):
            _settings(value)


class TestResolvedAccountPortalLinks:
    def test_a_distributed_deployment_shows_the_links(self):
        settings = _settings(
            [_link()],
            DEPLOYMENT_PROFILE="distributed",
            ENVIRONMENT="development",
        )

        assert settings.resolved_account_portal_links == settings.ACCOUNT_PORTAL_LINKS
        assert len(settings.resolved_account_portal_links) == 1

    @pytest.mark.parametrize("profile", [platform_profile.DeploymentProfile.LOCAL, "custom"])
    def test_any_other_profile_shows_none_even_when_set(self, profile):
        settings = _settings([_link()], DEPLOYMENT_PROFILE=profile, ENVIRONMENT="development")

        assert settings.resolved_account_portal_links == []
