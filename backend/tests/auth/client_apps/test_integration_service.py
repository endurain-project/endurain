"""The id of an app, read from its redirect address, and the id its versions share."""

import pytest

import core.exceptions as core_exceptions
import modules.auth.client_apps.integration_service as client_apps_integration
import modules.auth.contracts as auth_contracts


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
    assert client_apps_integration.native_client_app(address, auth_contracts.ClientApp()).app_id == app_id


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
    assert client_apps_integration.native_client_app(address, auth_contracts.ClientApp()).app_id is None


_SCHEME = "org.example.app:/callback"
_HTTPS = "https://apps.example.org/callback"


@pytest.mark.parametrize(
    ("address", "named", "recorded"),
    [
        (_SCHEME, (None, None), ("org.example.app", None)),
        (_SCHEME, ("org.example.app", "Example"), ("org.example.app", "Example")),
        (_HTTPS, (None, None), ("org.example.apps", None)),
        (_HTTPS, ("org.example.runner", "Runner"), ("org.example.runner", "Runner")),
        ("myapp:/callback", (None, None), (None, None)),
        ("myapp:/callback", ("org.example.app", None), ("org.example.app", None)),
    ],
)
def test_a_native_app_is_the_one_it_names_or_the_one_its_address_holds(address, named, recorded):
    app = client_apps_integration.native_client_app(address, auth_contracts.ClientApp(*named))

    assert (app.app_id, app.app_name) == recorded


@pytest.mark.parametrize(
    ("address", "app_id"),
    [(_SCHEME, "org.example.other"), (_HTTPS, "com.endurain.web"), ("myapp:/callback", "com.endurain.web")],
)
def test_a_native_app_cannot_name_the_app_of_another_address_or_the_web_app(address, app_id):
    with pytest.raises(core_exceptions.InvalidInputError):
        client_apps_integration.native_client_app(address, auth_contracts.ClientApp(app_id))


@pytest.mark.parametrize("app_id", [None, "com.endurain.web"])
def test_a_native_address_that_holds_the_web_apps_id_is_refused(app_id):
    with pytest.raises(core_exceptions.InvalidInputError):
        client_apps_integration.native_client_app("com.endurain.web:/callback", auth_contracts.ClientApp(app_id))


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
