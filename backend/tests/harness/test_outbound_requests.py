"""The harness keeps the breached-password check offline and leaves every other request alone."""

import httpx2
import pytest

import modules.auth.credentials.password_breach as password_breach
from tests._helpers import probes as probe_client


def test_a_breach_range_request_is_answered_without_the_network():
    response = httpx2.get(f"{password_breach.RANGE_API_URL}00000")

    assert (response.status_code, response.text) == (200, "")


def test_a_request_to_any_other_address_is_sent():
    """A stubbed answer would let a test of a real server pass while the server is down."""
    with pytest.raises(httpx2.ConnectError):
        httpx2.get(f"http://127.0.0.1:{probe_client.free_port()}/api/v1/health", timeout=10)
