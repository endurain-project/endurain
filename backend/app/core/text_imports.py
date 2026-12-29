"""Bounded readers for trusted-but-large text-import files.

CSV imports (Strava gear) read files that an operator placed in a
known directory, and a provider's export holds JSON files. They are
not "uploads" in the multipart sense, but an oversized or malformed
file could still exhaust memory. The helpers here apply byte-, row-
and value-level caps before parsing so the binary
:mod:`core.file_uploads` pipeline does not need to grow text
parsing concerns.
"""

import csv
import json
import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter, ValidationError

import core.exceptions as core_exceptions
import core.logger as core_logger
import core.types as core_types

logger = core_logger.get_logger(__name__)

# Hard ceiling on a single CSV file size (public: a reader of an archive member caps its read at it) and row
# count. Strava exports of bikes/shoes are tiny in practice (kilobytes / dozens of rows). The defaults below are
# deliberately generous so legitimate operator imports never hit them, while still preventing a runaway file from
# reading hundreds of MiB into memory.
DEFAULT_MAX_BYTES = 10 * 1024 * 1024
_DEFAULT_MAX_ROWS = 100_000

# A header wider than this is refused before any row is read: the Strava activities manifest has
# 103 columns, so the cap leaves room without letting a hostile header size every row.
_MAX_COLUMNS = 512

# Largest single CSV field the parser accepts, in characters. ``csv.field_size_limit`` is
# process-global, so it is set once here for every CSV reader in the process. The longest
# legitimate field is an activity description, capped at 2500 characters on storage.
_MAX_FIELD_SIZE = 64 * 1024
csv.field_size_limit(_MAX_FIELD_SIZE)

#: The most characters of a listed name that are kept, as :data:`core.types.DisplayName` allows.
_MAX_NAME_LENGTH = 250
_DISPLAY_NAME = TypeAdapter(core_types.DisplayName)


@dataclass(frozen=True, slots=True)
class CsvRow:
    """One CSV data row whose columns can be read by header name, duplicates included.

    Attributes:
        columns: Header name to the positions of the columns that carry it, shared by every
            row of one file.
        values: The row's cells in column order.
    """

    columns: Mapping[str, tuple[int, ...]]
    values: tuple[str, ...]

    def get(self, name: str, occurrence: int = 0) -> str | None:
        """Return one cell by header name.

        Args:
            name: Header text.
            occurrence: Which column with that header to read; 0 is the first.

        Returns:
            The cell, or ``None`` when no such column exists.
        """
        positions = self.columns.get(name, ())
        if 0 <= occurrence < len(positions):
            return self.values[positions[occurrence]]
        return None

    def __getitem__(self, name: str) -> str:
        """Return the cell of the first column named ``name``.

        Raises:
            KeyError: When no column has that header.
        """
        value = self.get(name)
        if value is None:
            raise KeyError(name)
        return value

    def __contains__(self, name: object) -> bool:
        """Return whether a column has the header ``name``."""
        return name in self.columns

    @property
    def headers(self) -> tuple[str, ...]:
        """The distinct header names, in column order."""
        return tuple(self.columns)

    def to_dict(self) -> dict[str, str]:
        """Return the first column of each header name as a dictionary."""
        return {name: self.values[positions[0]] for name, positions in self.columns.items()}


def fit_display_name(name: str, listed_for: str) -> str:
    """Cut a name an import's file lists to what a name column holds, at a word boundary where there is one.

    A name that is blank, holds a text direction control or a NUL, which the database cannot store, is refused, so
    what it names keeps the name it has without the list.

    Args:
        name: The name as listed.
        listed_for: What the list gives the name to (a file name or a provider id), for the log of a cut or refused
            name.

    Returns:
        The name unchanged when it fits, otherwise at most 250 characters, stripped; an empty string when the name
        is empty or refused.
    """
    if not name:
        return name
    if len(name) > _MAX_NAME_LENGTH:
        head = name[:_MAX_NAME_LENGTH]
        # A cut that lands exactly before a space already ends on a word; otherwise drop the partial last word.
        cut = head if name[_MAX_NAME_LENGTH].isspace() else head.rpartition(" ")[0] or head
        logger.warning(
            "Import: a listed name is too long, truncating it",
            extra=core_logger.context(console=True, listed_for=listed_for, length=len(name)),
        )
        name = cut.strip()
    reason: str | None = "nul_character" if "\x00" in name else None
    if reason is None:
        try:
            _DISPLAY_NAME.validate_python(name)
        except ValidationError as err:
            reason = err.errors()[0]["type"]
    if reason is not None:
        logger.warning(
            "Import: a listed name is refused, so it is not applied",
            extra=core_logger.context(console=True, listed_for=listed_for, reason=reason),
        )
        return ""
    return name


class JsonBudget:
    """How many more JSON values the files of one import may hold in memory together.

    A byte cap does not bound the memory JSON takes: ``{}`` and its comma are 3 bytes in a file and some 70 once
    parsed. The values are counted before anything is parsed.
    """

    def __init__(self, max_values: int) -> None:
        """Start a budget.

        Args:
            max_values: The most values the files may hold together.
        """
        self._left = max_values

    def load(self, content: bytes) -> Any:
        """Parse a JSON file and take its values from the budget.

        Args:
            content: The file's bytes.

        Returns:
            The parsed content.

        Raises:
            PayloadTooLargeError: When the file may hold more values than are left; it is not parsed and takes none.
            ValueError: When the content is not JSON, or is nested too deeply to parse.
        """
        # Every value but the outermost follows one of these. One inside a text counts too, so this never counts low.
        values = sum(map(content.count, (b"{", b"[", b",")))
        if values > self._left:
            raise core_exceptions.PayloadTooLargeError(f"JSON file holds more than the {self._left} values allowed")
        self._left -= values
        try:
            return json.loads(content)
        except RecursionError as err:
            raise ValueError("JSON file is nested too deeply") from err


def _enforce_size(path: Path, max_bytes: int) -> None:
    """Raise a 413 error if ``path`` exceeds ``max_bytes``.

    Args:
        path: File to inspect.
        max_bytes: Maximum allowed file size in bytes.

    Raises:
        PayloadTooLargeError: When the file is too large.
        DependencyFailedError: When the file cannot be stat'd.
    """
    try:
        size = path.stat().st_size
    except OSError as err:
        raise core_exceptions.DependencyFailedError(f"Cannot stat import file {path.name}") from err
    if size > max_bytes:
        raise core_exceptions.PayloadTooLargeError(
            f"Import file {path.name} is {size} bytes, exceeds {max_bytes} byte cap"
        )


def read_bounded_csv(
    path: str | os.PathLike[str],
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_rows: int = _DEFAULT_MAX_ROWS,
    encoding: str = "utf-8-sig",
) -> Iterator[CsvRow]:
    """Stream a CSV file as rows with size, row and column caps enforced.

    The first non-blank line is the header. Blank lines are skipped. Every data row must have
    as many cells as the header.

    Args:
        path: Path to the CSV file.
        max_bytes: Hard cap on file size before parsing begins.
        max_rows: Hard cap on number of data rows yielded.
        encoding: Text encoding used to open the file.

    Yields:
        One :class:`CsvRow` per data row.

    Raises:
        PayloadTooLargeError: When the file or row count exceeds caps.
        InvalidInputError: When the header has too many columns or a row's length differs
            from the header's. The message names the row number, never its content.
        DependencyFailedError: When the file cannot be stat'd or opened.
        csv.Error: When the file is not valid CSV or a field exceeds the field size limit.
    """
    file_path = Path(os.fspath(path))
    _enforce_size(file_path, max_bytes)

    try:
        with open(file_path, encoding=encoding, newline="") as fh:
            lines = (cells for cells in csv.reader(fh) if cells)
            header = next(lines, None)
            if header is None:
                return
            if len(header) > _MAX_COLUMNS:
                raise core_exceptions.InvalidInputError(
                    f"Import file {file_path.name} has more than {_MAX_COLUMNS} columns"
                )
            positions: dict[str, list[int]] = {}
            for position, name in enumerate(header):
                positions.setdefault(name, []).append(position)
            columns = {name: tuple(found) for name, found in positions.items()}
            for rows_yielded, cells in enumerate(lines, start=1):
                if rows_yielded > max_rows:
                    raise core_exceptions.PayloadTooLargeError(
                        f"Import file {file_path.name} exceeds {max_rows} row cap"
                    )
                if len(cells) != len(header):
                    raise core_exceptions.InvalidInputError(
                        f"Import file {file_path.name} row {rows_yielded} has {len(cells)} columns, "
                        f"expected {len(header)}"
                    )
                yield CsvRow(columns, tuple(cells))
    except OSError as err:
        logger.error(
            "read_bounded_csv failed to open the file",
            exc_info=err,
            extra=core_logger.context(file_name=file_path.name),
        )
        raise core_exceptions.DependencyFailedError(f"Failed to open import file {file_path.name}") from err
