"""The id of an app, read from its redirect address, and the id its versions share."""

import pytest

import modules.auth.client_apps.integration_service as client_apps_integration


@pytest.mark.parametrize(
    ("address", "app_id"),
    [
        ("com.endurain.endurain:/auth/sso/callback", "com.endurain.endurain"),
        ("org.example.never-heard-of:/callback", "org.example.never-heard-of"),
        ("Org.Example.App://callback?x=1", "org.example.app"),
        ("https://app.example.org/endurain/callback", "org.example.app"),
        ("https://APP.example.org:8443/callback", "org.example.app"),
    ],
)
def test_a_redirect_address_gives_the_id_of_its_app(address, app_id):
    assert client_apps_integration.app_id_for_redirect(address) == app_id


@pytest.mark.parametrize(
    "address",
    [
        "myapp:/callback",
        "org.example.app+beta:/callback",
        "https://localhost/callback",
        "https://192.0.2.10/callback",
        "https://[2001:db8::1]/callback",
        f"org.{'a' * 255}:/callback",
    ],
)
def test_an_address_that_holds_no_reverse_domain_name_gives_no_id(address):
    assert client_apps_integration.app_id_for_redirect(address) is None


@pytest.mark.parametrize(
    ("app_id", "shared"),
    [
        ("nodomain.freeyourgadget.gadgetbridge", "nodomain.freeyourgadget.gadgetbridge"),
        ("nodomain.freeyourgadget.gadgetbridge.nightly-nopebble", "nodomain.freeyourgadget.gadgetbridge"),
        ("com.espruino.gadgetbridge.banglejs", "nodomain.freeyourgadget.gadgetbridge"),
        ("org.example.app.nightly", "org.example.app.nightly"),
        ("org.example.notgadgetbridge", "org.example.notgadgetbridge"),
        (None, None),
    ],
)
def test_every_version_of_gadgetbridge_counts_as_one_app(app_id, shared):
    assert client_apps_integration.shared_app_id(app_id) == shared
