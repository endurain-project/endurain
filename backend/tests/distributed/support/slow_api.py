"""The real API entry point, with the health-poop create delayed.

Holds a create in flight for ``SLOW_SECONDS`` so that a second replica's request arrives while the first still runs.
Everything else, credentials and the idempotency middleware included, is the unmodified application.

    slow_api.py <port>
"""

import os
import sys
import time

sys.path.insert(0, ".")

import uvicorn

import modules.health.health_poop.service as health_poop_service

_original = health_poop_service.create_health_poop
_delay = float(os.environ["SLOW_SECONDS"])


def _delayed(*args, **kwargs):
    time.sleep(_delay)
    return _original(*args, **kwargs)


if __name__ == "__main__":
    health_poop_service.create_health_poop = _delayed

    uvicorn.run("main:app", port=int(sys.argv[1]))
