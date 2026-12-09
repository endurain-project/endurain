"""An ``Idempotency-Key`` is honoured across API replicas: of two simultaneous creates one runs and one is refused.

Two real API replicas share only PostgreSQL and Redis, so the claim and the stored result travel through Redis, not
through memory. The client signs in over HTTP and sends the same create, with the same key, to both at once; each
replica holds the create in flight for a few seconds so that the second request arrives while the first still runs.
"""

import threading

import httpx2
import pytest
from sqlalchemy.orm import Session

import tests.distributed.web_client as web_client
from tests._factories.users import make_user

pytestmark = pytest.mark.usefixtures("user_contributors")

_KEY = '"distributed-0001"'
_POOP = {"date_time": "2026-01-01T07:00:00Z"}


def _create(api, headers: dict[str, str]) -> httpx2.Response:
    return httpx2.post(
        web_client.url(api, "/health/poop"), json=_POOP, headers={**headers, "Idempotency-Key": _KEY}, timeout=60
    )


def test_two_replicas_racing_on_one_key_create_one_record(cluster):
    first, second = cluster.start_apis(2, distributed=True, slow_seconds=4)
    with Session(cluster.engine) as db:
        user = make_user(db)
        db.commit()
    headers = web_client.sign_in(first, user)

    start = threading.Barrier(2)
    responses: dict[str, httpx2.Response] = {}

    def race(api) -> None:
        start.wait()
        responses[api.label] = _create(api, headers)

    racers = [threading.Thread(target=race, args=(api,)) for api in (first, second)]
    for racer in racers:
        racer.start()
    for racer in racers:
        racer.join()

    statuses = sorted(response.status_code for response in responses.values())
    assert statuses == [201, 409], {label: response.text for label, response in responses.items()}
    refused = next(response for response in responses.values() if response.status_code == 409)
    assert refused.json()["type"] == "urn:endurain:error:idempotency-key-in-flight"
    assert int(refused.headers["Retry-After"]) >= 1
    assert cluster.scalar("SELECT count(*) FROM health_poop") == 1

    created = next(response for response in responses.values() if response.status_code == 201)
    for api in (first, second):
        repeat = _create(api, headers)
        assert (repeat.status_code, repeat.content) == (201, created.content), "a repeat replays the stored response"
    assert cluster.scalar("SELECT count(*) FROM health_poop") == 1
    assert cluster.error_lines() == []
