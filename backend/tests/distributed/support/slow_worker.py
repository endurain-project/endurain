"""The real worker entry point, with upload processing delayed.

Keeps an upload job in flight for ``SLOW_SECONDS`` so a test can kill the worker
mid-job or let the job outlive its lease. Everything after the delay is the
unmodified import.
"""

# ruff: noqa: T201 - a process entry point: it prints for its parent.

import os
import sys
import time

sys.path.insert(0, ".")

import modules.activities.activity_ingestion.upload_entry_service as upload_entry_service

_original = upload_entry_service.process_staged_upload
_delay = float(os.environ["SLOW_SECONDS"])


def _delayed(*args, **kwargs):
    print(f"SLOW-START pid={os.getpid()} delay={_delay}", flush=True)
    time.sleep(_delay)
    return _original(*args, **kwargs)


# Guarded: the fork server that starts the parse children imports this script too, as ``__mp_main__``.
if __name__ == "__main__":
    upload_entry_service.process_staged_upload = _delayed

    import worker

    worker.main()
