"""Dates written in any language a provider writes its export in."""

import time
from datetime import UTC, datetime

import pytest
from babel.dates import format_datetime

import core.localized_datetime as localized_datetime
import modules.integrations.strava.constants as strava_constants

_LANGUAGES = strava_constants.EXPORT_LANGUAGES
#: A date in each month, with days that could be months and hours of both halves of the day.
_DATES = [datetime(2026, month, 2 * month + 1, 2 * month - 1, 5, 9, tzinfo=UTC) for month in range(1, 13)]


@pytest.mark.parametrize("language", _LANGUAGES)
def test_a_file_in_any_language_is_read(language):
    texts = [format_datetime(date, "medium", locale=language) for date in _DATES]

    assert localized_datetime.read_datetimes(texts, _LANGUAGES) == _DATES


@pytest.mark.parametrize("language", _LANGUAGES)
def test_a_date_alone_is_read_right_or_not_at_all(language):
    for date in _DATES:
        [read] = localized_datetime.read_datetimes([format_datetime(date, "medium", locale=language)], _LANGUAGES)

        assert read in (date, None)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("18 mai 2026, 05:35:05", datetime(2026, 5, 18, 5, 35, 5, tzinfo=UTC)),
        ("18 mai 2026 05:35:05", datetime(2026, 5, 18, 5, 35, 5, tzinfo=UTC)),
        ("Oct 21, 2023, 20:13:28", datetime(2023, 10, 21, 20, 13, 28, tzinfo=UTC)),
        ("12 may 2026, 12:00:00 a. m.", datetime(2026, 5, 12, 0, 0, 0, tzinfo=UTC)),
        ("18 พ.ค. 2569 05:35:05", datetime(2026, 5, 18, 5, 35, 5, tzinfo=UTC)),
    ],
    ids=["french", "no-comma", "english-24-hour", "midnight", "buddhist-year"],
)
def test_a_date_written_a_little_differently_is_read(text, expected):
    assert localized_datetime.read_datetimes([text], _LANGUAGES) == [expected]


@pytest.mark.parametrize(
    "text",
    ["", "05/03/2026, 05:35:05", "9 foo 2026, 05:35:05", "31 févr. 2026, 05:35:05", "9 mai 2026, 25:35:05"],
)
def test_a_date_that_cannot_be_read_is_not_guessed(text):
    assert localized_datetime.read_datetimes([text, "18 mai 2026, 05:35:05"], _LANGUAGES)[0] is None


def test_a_hostile_text_is_refused_at_once():
    started = time.perf_counter()

    assert localized_datetime.read_datetimes(["9 m" + ". " * 30_000, "9 " * 45], _LANGUAGES) == [None, None]
    assert time.perf_counter() - started < 2
