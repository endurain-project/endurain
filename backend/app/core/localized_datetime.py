"""Read dates and times written for people, in whichever language they are in.

A provider that writes an export in the user's language formats its dates by the Unicode locale data (CLDR), which
``babel`` holds, so the languages need no tables here.
"""

import functools
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time

from babel import Locale
from babel.dates import get_period_id

#: A field of a CLDR pattern, a quoted literal, or any other character.
_PATTERN_TOKEN = re.compile(r"'([^']*)'|([yMLdHhKkmsaB])\2*|(.)", re.DOTALL)

_DIGITS = {"y": r"(?P<year>\d{4})", "d": r"(?P<day>\d{1,2})", "m": r"(?P<minute>\d{2})", "s": r"(?P<second>\d{2})"}

#: A date and time is never as long; a longer text is not matched at all.
_MAX_LENGTH = 100

#: Years a Buddhist calendar, in which Thai dates can be written, is ahead.
_BUDDHIST_ERA_OFFSET = 543
#: No Gregorian year of a record is as late, and every Buddhist one of the last centuries is later.
_FIRST_BUDDHIST_YEAR = 2400


@dataclass(frozen=True, slots=True)
class _Reader:
    """How one language writes a date and time.

    Attributes:
        pattern: Matches it, with a group for each field.
        months: Number of each month name.
        period_hours: The hours, 0 to 23, each word for a part of the day covers.
    """

    pattern: re.Pattern[str]
    months: dict[str, int]
    period_hours: dict[str, set[int]]

    def read(self, text: str) -> datetime | None:
        """Return the date and time a text says, as UTC, or ``None`` when it is not written this way."""
        match = self.pattern.fullmatch(text) if len(text) <= _MAX_LENGTH else None
        if match is None:
            return None
        fields = match.groupdict()
        year, hour = int(fields["year"]), int(fields["hour"])
        if year >= _FIRST_BUDDHIST_YEAR:
            year -= _BUDDHIST_ERA_OFFSET
        month = self.months[_name(fields["name"])] if fields.get("name") else int(fields["month"])
        if (period := fields.get("period")) is not None:
            hours = {hour % 12, hour % 12 + 12} & self.period_hours[_name(period)]
            if not 1 <= hour <= 12 or len(hours) != 1:
                return None
            hour = hours.pop()
        try:
            return datetime(
                year, month, int(fields["day"]), hour, int(fields["minute"]), int(fields["second"]), tzinfo=UTC
            )
        except ValueError:
            return None


def _name(text: str) -> str:
    """Return a month or half-day name as they are compared: without case, spaces and full stops."""
    return "".join(text.casefold().replace(".", "").split())


def _any_of(names: Collection[str]) -> str:
    """Return a pattern that matches any of the names, whatever the case, spacing and full stops."""
    ordered = sorted((name for name in names if name), key=len, reverse=True)
    return "|".join(r"[\s.]*".join(re.escape(letter) for letter in name) + r"\.?" for name in ordered)


def _period_hours(locale: Locale) -> dict[str, set[int]]:
    """Return the hours each of a language's words for a part of the day covers, such as AM, PM or the evening."""
    hours: dict[str, set[int]] = {}
    for hour in range(24):
        # A part that is one instant, such as noon, is not the part of the rest of its hour.
        parts = {"am" if hour < 12 else "pm"} | {get_period_id(time(hour, minute), locale=locale) for minute in (0, 30)}
        for widths in locale.day_periods.values():
            for names in widths.values():
                for part in parts & set(names):
                    hours.setdefault(_name(names[part]), set()).add(hour)
    return hours


def _reader(locale: Locale, time_pattern: str) -> _Reader:
    """Build the reader of a language's usual date with a time pattern.

    Args:
        locale: The language.
        time_pattern: The CLDR pattern of the time.

    Returns:
        The reader.
    """
    months = {
        _name(name): number
        for context in ("format", "stand-alone")
        for width in ("wide", "abbreviated")
        for number, name in locale.months[context][width].items()
    }
    period_hours = _period_hours(locale)
    template = str(locale.datetime_formats["medium"])
    pattern = template.replace("{1}", locale.date_formats["medium"].pattern).replace("{0}", time_pattern)
    parts = []
    for match in _PATTERN_TOKEN.finditer(pattern):
        literal, field, character = match.groups()
        if field in _DIGITS:
            parts.append(_DIGITS[field])
        elif field in ("M", "L"):
            is_name = len(match[0]) > 2
            parts.append(f"(?P<name>{_any_of(months)})" if is_name else r"(?P<month>\d{1,2})")
        elif field in ("a", "B"):
            parts.append(f"(?P<period>{_any_of(period_hours)})")
        elif field is not None:
            parts.append(r"(?P<hour>\d{1,2})")
        else:
            text = literal if literal is not None else character
            # A comma and the width of a space differ between versions of the locale data.
            parts.append("".join(r"\s*" if c.isspace() else r",?" if c == "," else re.escape(c) for c in text))
    return _Reader(re.compile(r"\s*" + "".join(parts) + r"\s*", re.IGNORECASE), months, period_hours)


@functools.cache
def _readers(language: str) -> tuple[_Reader, ...]:
    """Return the readers of a language: with its usual time and, where that is another, with a 24-hour one."""
    locale = Locale.parse(language)
    times = dict.fromkeys((locale.time_formats["medium"].pattern, "HH:mm:ss"))
    return tuple(_reader(locale, time_pattern) for time_pattern in times)


def read_datetimes(texts: Sequence[str], languages: Sequence[str]) -> list[datetime | None]:
    """Read the dates of one file, all written in the same language, which is not known.

    The languages that read the most of them are believed. A date those read differently is ambiguous and not guessed.

    Args:
        texts: The dates as written.
        languages: The CLDR locales the file can be in.

    Returns:
        Each date as an aware UTC instant, or ``None`` when it cannot be read.
    """
    readings = [
        [next((read for reader in _readers(language) if (read := reader.read(text))), None) for text in texts]
        for language in languages
    ]
    counts = [sum(read is not None for read in reading) for reading in readings]
    best = [reading for reading, count in zip(readings, counts, strict=True) if count == max(counts)]
    agreed = [set(answers) for answers in zip(*best, strict=True)]
    return [next(iter(answers)) if len(answers) == 1 else None for answers in agreed]
