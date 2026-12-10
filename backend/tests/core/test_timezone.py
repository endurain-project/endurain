"""Tests for core.timezone module."""

from datetime import UTC, date, datetime, timedelta, timezone

import jasil.runtime as platform_runtime
import pytest

import core.timezone as core_timezone


class TestToUtcAware:
    """Tests for to_utc_aware function."""

    def test_none_returns_none(self):
        assert core_timezone.to_utc_aware(None) is None

    def test_naive_assumes_utc(self):
        dt = datetime(2025, 1, 15, 10, 30, 0)
        result = core_timezone.to_utc_aware(dt)
        assert result == datetime(2025, 1, 15, 10, 30, 0, tzinfo=UTC)

    def test_offset_converted_to_utc(self):
        dt = datetime(2026, 3, 28, 8, 19, 19, tzinfo=timezone(timedelta(hours=-7)))
        result = core_timezone.to_utc_aware(dt)
        assert result == datetime(2026, 3, 28, 15, 19, 19, tzinfo=UTC)

    def test_iso_string_parsed(self):
        result = core_timezone.to_utc_aware("2026-03-28T08:19:19-07:00")
        assert result == datetime(2026, 3, 28, 15, 19, 19, tzinfo=UTC)


class TestFormatUtc:
    """Tests for format_utc function."""

    def test_none_returns_empty_string(self):
        assert core_timezone.format_utc(None) == ""

    def test_naive_assumes_utc(self):
        dt = datetime(2025, 1, 15, 10, 30, 0)
        assert core_timezone.format_utc(dt) == "2025-01-15T10:30:00"

    def test_offset_converted_to_utc(self):
        dt = datetime(2026, 3, 28, 8, 19, 19, tzinfo=timezone(timedelta(hours=-7)))
        assert core_timezone.format_utc(dt) == "2026-03-28T15:19:19"

    def test_iso_string_with_offset(self):
        assert core_timezone.format_utc("2026-03-28T08:19:19-07:00") == "2026-03-28T15:19:19"


class TestTodayIn:
    """ "Which day is it?" must be answered in an explicit zone, never the server's."""

    def test_returns_a_date(self):
        assert isinstance(core_timezone.today_in("UTC"), date)

    def test_zones_either_side_of_the_dateline_can_disagree(self):
        """The whole point: two athletes can be on different calendar days."""
        east = core_timezone.today_in("Pacific/Kiritimati")  # UTC+14
        west = core_timezone.today_in("Pacific/Niue")  # UTC-11
        # The zones are 25 hours apart, so their local *datetimes* always straddle
        # a midnight and their calendar dates differ by one day — or by two for the
        # hour each day when the eastern zone has already rolled over while the
        # western one has not yet reached its own midnight.
        assert (east - west).days in (1, 2)

    def test_follows_the_platform_clock(self):
        """Today is read from the platform clock, so a test or a worker sees the day its clock says."""
        clock = platform_runtime.get_active_platform().clock
        clock.moment = datetime(2030, 6, 30, 23, 30, tzinfo=UTC)

        assert core_timezone.today_in("UTC") == date(2030, 6, 30)
        assert core_timezone.today_in("Asia/Tokyo") == date(2030, 7, 1)
        assert core_timezone.today_in("America/Los_Angeles") == date(2030, 6, 30)

    def test_rejects_an_unknown_zone(self):
        from zoneinfo import ZoneInfoNotFoundError

        with pytest.raises(ZoneInfoNotFoundError):
            core_timezone.today_in("Not/AZone")


class TestCanonical:
    """Tests for canonical function."""

    @pytest.mark.parametrize(
        ("alias", "expected"),
        [
            ("GB-Eire", "Europe/London"),
            ("Canada/Pacific", "America/Vancouver"),
            ("US/Eastern", "America/New_York"),
        ],
    )
    def test_legacy_alias_resolves(self, alias, expected):
        assert core_timezone.canonical(alias) == expected

    def test_canonical_name_unchanged(self):
        assert core_timezone.canonical("Europe/Lisbon") == "Europe/Lisbon"

    def test_none_and_empty_pass_through(self):
        assert core_timezone.canonical(None) is None
        assert core_timezone.canonical("") == ""

    def test_alias_targets_are_valid_zones(self):
        from zoneinfo import ZoneInfo

        for target in set(core_timezone._LEGACY_ALIASES.values()):
            ZoneInfo(target)


class TestKnownTimezones:
    """The IANA name set is scanned once and shared."""

    def test_names_contain_known_zones(self):
        names = core_timezone.known_names()
        assert "Europe/Lisbon" in names
        assert "Etc/GMT-9" in names
        assert "Not/AZone" not in names

    def test_names_are_computed_once(self):
        assert core_timezone.known_names() is core_timezone.known_names()

    def test_sorted_names_are_ordered_and_cover_the_set(self):
        ordered = core_timezone.known_names_sorted()
        assert list(ordered) == sorted(core_timezone.known_names())
        assert core_timezone.known_names_sorted() is ordered


class TestTimezoneFinderCache:
    """The TimezoneFinder is built once and reused (perf on the ingestion path)."""

    def test_returns_same_cached_instance(self):
        assert core_timezone._timezone_finder() is core_timezone._timezone_finder()

    def test_a_land_coordinate_resolves_to_its_zone(self):
        assert core_timezone.from_lat_lon(38.7, -9.1, "UTC") == "Europe/Lisbon"
