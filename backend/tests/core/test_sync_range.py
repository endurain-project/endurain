"""Tests for cutting a provider sync's range into windows."""

import time
from datetime import UTC, date, datetime, timedelta

import pytest

import core.sync_range as core_sync_range

D = date(2026, 1, 1)
S = datetime(2026, 1, 1, tzinfo=UTC)


def _d(n: int) -> date:
    return D + timedelta(days=n)


def _s(n: int) -> datetime:
    return S + timedelta(days=n)


class _RefusedError(Exception):
    """Raised by a callback to stand in for a provider or claim failure."""


class _Recorder:
    """Records the windows fetched and the checkpoints written."""

    def __init__(self) -> None:
        self.windows: list = []
        self.checkpoints: list = []

    def window(self, a, b) -> None:
        self.windows.append((a, b))

    def chunk(self, next_start, ends) -> None:
        self.checkpoints.append((next_start, ends))


class TestWindowLimit:
    def test_a_limit_shorter_than_a_checkpoint_is_the_window(self):
        assert core_sync_range.WindowLimit(28).chunk_days() == 28

    @pytest.mark.parametrize("max_days", [None, 30, 31, 365], ids=["none", "30", "31", "365"])
    def test_no_limit_or_a_longer_one_is_cut_at_the_checkpoint(self, max_days):
        assert core_sync_range.WindowLimit(max_days).chunk_days() == core_sync_range.CHECKPOINT_DAYS

    def test_the_checkpoint_is_thirty_days(self):
        assert core_sync_range.CHECKPOINT_DAYS == 30

    @pytest.mark.parametrize("days", [0, -1])
    def test_a_limit_of_no_days_is_refused(self, days):
        with pytest.raises(ValueError):
            core_sync_range.WindowLimit(days)


class TestWalkDays:
    def test_a_range_is_fetched_in_inclusive_windows_with_a_checkpoint_between_them(self):
        rec = _Recorder()

        result = core_sync_range.walk_days(
            D, _d(59), core_sync_range.WindowLimit(28), rec.window, on_chunk=rec.chunk, deadline=None
        )

        assert result is None
        assert rec.windows == [(D, _d(27)), (_d(28), _d(55)), (_d(56), _d(59))]
        assert rec.checkpoints == [(_d(28), False), (_d(56), False)]

    def test_without_a_limit_windows_are_checkpoint_long(self):
        rec = _Recorder()

        core_sync_range.walk_days(
            D, _d(60), core_sync_range.WindowLimit(None), rec.window, on_chunk=rec.chunk, deadline=None
        )

        assert rec.windows == [(D, _d(29)), (_d(30), _d(59)), (_d(60), _d(60))]

    def test_a_range_of_one_window_has_no_checkpoint(self):
        rec = _Recorder()

        result = core_sync_range.walk_days(
            D, _d(27), core_sync_range.WindowLimit(28), rec.window, on_chunk=rec.chunk, deadline=None
        )

        assert result is None
        assert rec.windows == [(D, _d(27))]
        assert rec.checkpoints == []

    def test_a_single_day_is_one_window(self):
        rec = _Recorder()

        core_sync_range.walk_days(D, D, core_sync_range.WindowLimit(28), rec.window, on_chunk=rec.chunk, deadline=None)

        assert rec.windows == [(D, D)]
        assert rec.checkpoints == []

    def test_a_range_that_starts_after_it_ends_fetches_nothing(self):
        rec = _Recorder()

        result = core_sync_range.walk_days(
            _d(1), D, core_sync_range.WindowLimit(28), rec.window, on_chunk=rec.chunk, deadline=None
        )

        assert result is None
        assert rec.windows == []
        assert rec.checkpoints == []

    def test_a_passed_deadline_stops_after_a_window_and_says_where_to_resume(self):
        rec = _Recorder()
        past = time.monotonic() - 1

        result = core_sync_range.walk_days(
            D, _d(59), core_sync_range.WindowLimit(28), rec.window, on_chunk=rec.chunk, deadline=past
        )

        assert result == _d(28)
        assert rec.windows == [(D, _d(27))]
        assert rec.checkpoints == [(_d(28), True)]

    def test_the_last_window_ends_the_walk_even_past_the_deadline(self):
        rec = _Recorder()
        past = time.monotonic() - 1

        result = core_sync_range.walk_days(
            D, _d(27), core_sync_range.WindowLimit(28), rec.window, on_chunk=rec.chunk, deadline=past
        )

        assert result is None
        assert rec.windows == [(D, _d(27))]

    def test_without_on_chunk_every_window_is_still_fetched(self):
        rec = _Recorder()

        result = core_sync_range.walk_days(
            D, _d(59), core_sync_range.WindowLimit(28), rec.window, on_chunk=None, deadline=None
        )

        assert result is None
        assert len(rec.windows) == 3

    def test_an_error_from_a_window_propagates_with_earlier_checkpoints_kept(self):
        rec = _Recorder()

        def refusing(a, b) -> None:
            rec.window(a, b)
            if len(rec.windows) == 2:
                raise _RefusedError

        with pytest.raises(_RefusedError):
            core_sync_range.walk_days(
                D, _d(59), core_sync_range.WindowLimit(28), refusing, on_chunk=rec.chunk, deadline=None
            )

        assert len(rec.windows) == 2
        assert rec.checkpoints == [(_d(28), False)]


class TestWalkInstants:
    def test_a_window_is_fetched_in_chunks_that_share_their_boundaries(self):
        rec = _Recorder()

        result = core_sync_range.walk_instants(
            S, _s(100), core_sync_range.WindowLimit(None), rec.window, on_chunk=rec.chunk, deadline=None
        )

        assert result is None
        assert rec.windows == [(S, _s(30)), (_s(30), _s(60)), (_s(60), _s(90)), (_s(90), _s(100))]
        assert rec.checkpoints == [(_s(30), False), (_s(60), False), (_s(90), False)]

    def test_a_limit_shorter_than_a_checkpoint_cuts_the_chunks(self):
        rec = _Recorder()

        core_sync_range.walk_instants(
            S, _s(10), core_sync_range.WindowLimit(7), rec.window, on_chunk=rec.chunk, deadline=None
        )

        assert rec.windows == [(S, _s(7)), (_s(7), _s(10))]

    def test_a_window_of_exactly_one_chunk_has_no_checkpoint(self):
        rec = _Recorder()

        core_sync_range.walk_instants(
            S, _s(30), core_sync_range.WindowLimit(None), rec.window, on_chunk=rec.chunk, deadline=None
        )

        assert rec.windows == [(S, _s(30))]
        assert rec.checkpoints == []

    def test_a_start_at_its_end_is_fetched_as_one_window(self):
        rec = _Recorder()

        result = core_sync_range.walk_instants(
            S, S, core_sync_range.WindowLimit(None), rec.window, on_chunk=rec.chunk, deadline=None
        )

        assert result is None
        assert rec.windows == [(S, S)]

    def test_a_passed_deadline_stops_after_a_chunk_and_says_where_to_resume(self):
        rec = _Recorder()
        past = time.monotonic() - 1

        result = core_sync_range.walk_instants(
            S, _s(100), core_sync_range.WindowLimit(None), rec.window, on_chunk=rec.chunk, deadline=past
        )

        assert result == _s(30)
        assert rec.windows == [(S, _s(30))]
        assert rec.checkpoints == [(_s(30), True)]

    def test_the_last_chunk_ends_the_walk_even_past_the_deadline(self):
        rec = _Recorder()
        past = time.monotonic() - 1

        result = core_sync_range.walk_instants(
            S, _s(10), core_sync_range.WindowLimit(None), rec.window, on_chunk=rec.chunk, deadline=past
        )

        assert result is None
        assert len(rec.windows) == 1

    def test_an_error_from_a_checkpoint_stops_the_walk(self):
        rec = _Recorder()

        def refusing(_next_start, _ends) -> None:
            raise _RefusedError

        with pytest.raises(_RefusedError):
            core_sync_range.walk_instants(
                S, _s(100), core_sync_range.WindowLimit(None), rec.window, on_chunk=refusing, deadline=None
            )

        assert len(rec.windows) == 1
