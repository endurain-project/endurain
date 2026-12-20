"""Cutting a provider sync's range into the windows one provider call may cover.

A sync over a range longer than one call may cover walks it here: the range is cut into windows no longer than the
provider's ``WindowLimit`` for that data kind and never longer than ``CHECKPOINT_DAYS``, the caller fetches each
window, and after every window but the last the caller is told where the next one starts, so it can record a cursor
and stop at its pass budget. Only time windows belong here: paging inside a window, error translation and payloads
stay with the provider. Nothing is caught: whatever the caller's callbacks raise propagates.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

#: The longest stretch between two checkpoints, whatever a provider call allows, so a pass that stops or fails
#: repeats at most this many days.
CHECKPOINT_DAYS = 30


@dataclass(frozen=True)
class WindowLimit:
    """How many days one provider call may cover, for one data kind.

    Attributes:
        max_days: The most days one call may cover; ``None`` when the provider takes any span.
    """

    max_days: int | None

    def __post_init__(self) -> None:
        """Refuse a limit of no days, which would never move a walk forward.

        Raises:
            ValueError: When ``max_days`` is below 1.
        """
        if self.max_days is not None and self.max_days < 1:
            raise ValueError("max_days must be at least 1")

    def chunk_days(self) -> int:
        """Return how many days one window covers: the limit, never more than ``CHECKPOINT_DAYS``.

        Returns:
            The window length in days.
        """
        return CHECKPOINT_DAYS if self.max_days is None else min(self.max_days, CHECKPOINT_DAYS)


def _out_of_time(deadline: float | None) -> bool:
    """Return whether the pass budget has run out.

    Args:
        deadline: The ``time.monotonic()`` instant the pass ends, or ``None`` for a pass that runs to the end.

    Returns:
        True once ``deadline`` has passed; never without one.
    """
    return deadline is not None and time.monotonic() >= deadline


def walk_days(
    first_day: date,
    last_day: date,
    limit: WindowLimit,
    sync_window: Callable[[date, date], None],
    *,
    on_chunk: Callable[[date, bool], None] | None,
    deadline: float | None,
) -> date | None:
    """Fetch whole days from ``first_day`` to ``last_day`` inclusive, one window at a time.

    Each window covers ``limit.chunk_days()`` days, both ends inclusive, and the next one starts the day after. After
    every window but the last, ``on_chunk`` is called with the first day still to fetch and whether the pass ends
    there because ``deadline`` has passed. The last window ends the walk even past the deadline. A range whose first
    day is after its last fetches nothing.

    Args:
        first_day: First day to fetch.
        last_day: Last day to fetch, inclusive.
        limit: How many days one call may cover.
        sync_window: Fetches one window; called with its first and last day, inclusive.
        on_chunk: Records a checkpoint; called with the next window's first day and whether the pass ends there.
        deadline: The ``time.monotonic()`` instant after which no further window starts, or ``None`` to fetch all.

    Returns:
        The first day still to fetch when the deadline stopped the walk, or ``None`` when the whole range is fetched.
    """
    window_days = limit.chunk_days()
    chunk_start = first_day
    while chunk_start <= last_day:
        chunk_end = min(chunk_start + timedelta(days=window_days - 1), last_day)
        sync_window(chunk_start, chunk_end)
        if chunk_end >= last_day:
            return None
        chunk_start = chunk_end + timedelta(days=1)
        out_of_time = _out_of_time(deadline)
        if on_chunk is not None:
            on_chunk(chunk_start, out_of_time)
        if out_of_time:
            return chunk_start
    return None


def walk_instants(
    start: datetime,
    end: datetime,
    limit: WindowLimit,
    sync_window: Callable[[datetime, datetime], None],
    *,
    on_chunk: Callable[[datetime, bool], None],
    deadline: float | None,
) -> datetime | None:
    """Fetch the window from ``start`` to ``end`` in chunks that share their boundary instants.

    Each chunk covers ``limit.chunk_days()`` days and the next one starts where it ended. After every chunk but the
    last, ``on_chunk`` is called with the next chunk's start and whether the pass ends there because ``deadline``
    has passed. The last chunk ends the walk even past the deadline. The first chunk is always fetched, so a
    ``start`` at or after ``end`` is fetched as the one window ``(start, end)``.

    Args:
        start: Start of the window.
        end: End of the window.
        limit: How many days one call may cover.
        sync_window: Fetches one chunk; called with its start and end.
        on_chunk: Records a checkpoint; called with the next chunk's start and whether the pass ends there.
        deadline: The ``time.monotonic()`` instant after which no further chunk starts, or ``None`` to fetch all.

    Returns:
        Where the next chunk starts when the deadline stopped the walk, or ``None`` when the whole window is fetched.
    """
    window = timedelta(days=limit.chunk_days())
    chunk_start = start
    while True:
        chunk_end = min(chunk_start + window, end)
        sync_window(chunk_start, chunk_end)
        if chunk_end >= end:
            return None
        chunk_start = chunk_end
        out_of_time = _out_of_time(deadline)
        on_chunk(chunk_start, out_of_time)
        if out_of_time:
            return chunk_start
