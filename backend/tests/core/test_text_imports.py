"""Tests for the bounded readers of ``core.text_imports``."""

import csv
import tracemalloc
from pathlib import Path

import pytest

import core.exceptions as core_exceptions
import core.text_imports as core_text_imports


def _write_csv(path: Path, rows: int, header: str = "name,value") -> None:
    """Write a tiny CSV file with ``rows`` data rows."""
    lines = [header]
    for i in range(rows):
        lines.append(f"row{i},val{i}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_read_bounded_csv_yields_rows(tmp_path: Path):
    """Well-formed CSV yields a dict per data row."""
    csv_path = tmp_path / "ok.csv"
    _write_csv(csv_path, rows=3)

    rows = list(core_text_imports.read_bounded_csv(csv_path))

    assert [r["name"] for r in rows] == ["row0", "row1", "row2"]
    assert rows[0]["value"] == "val0"


def test_read_bounded_csv_handles_utf8_bom(tmp_path: Path):
    """UTF-8 BOM headers are normalized by default."""
    csv_path = tmp_path / "bom.csv"
    csv_path.write_text("\ufeffname,value\nrow0,val0\n", encoding="utf-8")

    rows = list(core_text_imports.read_bounded_csv(csv_path))

    assert [row.to_dict() for row in rows] == [{"name": "row0", "value": "val0"}]


def test_read_bounded_csv_rejects_oversized_file(tmp_path: Path):
    """File larger than max_bytes raises 413 before any rows yielded."""
    csv_path = tmp_path / "big.csv"
    _write_csv(csv_path, rows=10)

    with pytest.raises(core_exceptions.DomainError) as exc:
        list(core_text_imports.read_bounded_csv(csv_path, max_bytes=10))
    assert exc.value.status_code == 413


def test_read_bounded_csv_enforces_row_cap(tmp_path: Path):
    """File exceeding max_rows raises 413 mid-iteration."""
    csv_path = tmp_path / "many.csv"
    _write_csv(csv_path, rows=20)

    with pytest.raises(core_exceptions.DomainError) as exc:
        list(core_text_imports.read_bounded_csv(csv_path, max_rows=5))
    assert exc.value.status_code == 413


def test_read_bounded_csv_missing_file_raises_424(tmp_path: Path):
    """A missing file is reported as failed dependency."""
    missing = tmp_path / "nope.csv"
    with pytest.raises(core_exceptions.DomainError) as exc:
        list(core_text_imports.read_bounded_csv(missing))
    assert exc.value.status_code == 424


def test_a_header_wider_than_the_cap_is_refused(tmp_path: Path):
    """A header with more than 512 columns is invalid input, whatever the rows hold."""
    csv_path = tmp_path / "wide.csv"
    csv_path.write_text(",".join(f"c{i}" for i in range(513)) + "\n", encoding="utf-8")

    with pytest.raises(core_exceptions.InvalidInputError):
        list(core_text_imports.read_bounded_csv(csv_path))


def test_a_header_at_the_cap_is_accepted(tmp_path: Path):
    """A header of exactly 512 columns is readable."""
    csv_path = tmp_path / "edge.csv"
    header = ",".join(f"c{i}" for i in range(512))
    csv_path.write_text(f"{header}\n{','.join('x' for _ in range(512))}\n", encoding="utf-8")

    rows = list(core_text_imports.read_bounded_csv(csv_path))

    assert rows[0]["c511"] == "x"


@pytest.mark.parametrize("bad_row", ["only", "a,b,c"], ids=["short", "long"])
def test_a_row_whose_length_differs_from_the_header_is_refused_naming_its_number(tmp_path: Path, bad_row: str):
    """A ragged row raises InvalidInputError with the row number and no cell content."""
    csv_path = tmp_path / "ragged.csv"
    csv_path.write_text(f"name,value\nrow0,val0\n{bad_row}\n", encoding="utf-8")

    with pytest.raises(core_exceptions.InvalidInputError) as exc:
        list(core_text_imports.read_bounded_csv(csv_path))

    assert "row 2" in exc.value.detail
    assert "only" not in exc.value.detail and "a,b" not in exc.value.detail


def test_blank_lines_are_skipped(tmp_path: Path):
    """Blank lines are neither rows nor length errors."""
    csv_path = tmp_path / "blank.csv"
    csv_path.write_text("name,value\n\nrow0,val0\n\n", encoding="utf-8")

    assert [row["name"] for row in core_text_imports.read_bounded_csv(csv_path)] == ["row0"]


def test_an_empty_file_yields_nothing(tmp_path: Path):
    """A file without a header yields no rows."""
    csv_path = tmp_path / "empty.csv"
    csv_path.write_text("", encoding="utf-8")

    assert list(core_text_imports.read_bounded_csv(csv_path)) == []


def test_duplicate_headers_are_readable_by_occurrence(tmp_path: Path):
    """The first copy is the default, later copies are read by occurrence."""
    csv_path = tmp_path / "dup.csv"
    csv_path.write_text("Distance,Name,Distance\n1.5,Run,1500\n", encoding="utf-8")

    row = next(core_text_imports.read_bounded_csv(csv_path))

    assert row["Distance"] == "1.5"
    assert row.get("Distance") == "1.5"
    assert row.get("Distance", 1) == "1500"
    assert row.get("Distance", 2) is None
    assert row.get("Missing") is None
    assert "Name" in row
    assert row.headers == ("Distance", "Name")
    assert row.to_dict() == {"Distance": "1.5", "Name": "Run"}
    with pytest.raises(KeyError):
        row["Missing"]


def test_a_field_over_the_size_limit_raises_csv_error(tmp_path: Path):
    """A single field above 64 KiB is a csv.Error."""
    csv_path = tmp_path / "field.csv"
    csv_path.write_text("name\n" + "x" * (64 * 1024 + 1) + "\n", encoding="utf-8")

    with pytest.raises(csv.Error):
        list(core_text_imports.read_bounded_csv(csv_path))


def test_a_wide_header_with_many_short_rows_is_refused_cheaply(tmp_path: Path):
    """20,000 header columns and 2000 one-field rows peak far below the old 794 MiB."""
    csv_path = tmp_path / "amp.csv"
    csv_path.write_text(",".join(f"c{i}" for i in range(20_000)) + "\n" + "x\n" * 2000, encoding="utf-8")

    tracemalloc.start()
    try:
        with pytest.raises(core_exceptions.InvalidInputError):
            list(core_text_imports.read_bounded_csv(csv_path))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert peak < 20 * 1024 * 1024


class TestJsonBudget:
    def test_files_within_the_budget_are_parsed(self):
        budget = core_text_imports.JsonBudget(6)

        assert budget.load(b'[{"a": 1}]') == [{"a": 1}]
        assert budget.load(b"[1, 2, 3]") == [1, 2, 3]

    def test_a_file_beyond_what_earlier_ones_left_is_refused_and_takes_nothing(self):
        budget = core_text_imports.JsonBudget(4)
        budget.load(b"[1, 2]")

        with pytest.raises(core_exceptions.PayloadTooLargeError):
            budget.load(b"[1, 2, 3]")

        assert budget.load(b"[1, 2]") == [1, 2]

    @pytest.mark.parametrize("encoding", ["utf-8", "utf-16", "utf-32"])
    def test_every_encoding_json_may_have_is_counted(self, encoding: str):
        content = "[{}, [], 1]".encode(encoding)

        assert core_text_imports.JsonBudget(20).load(content) == [{}, [], 1]
        with pytest.raises(core_exceptions.PayloadTooLargeError):
            core_text_imports.JsonBudget(4).load(content)

    def test_content_that_is_not_json_raises_value_error(self):
        with pytest.raises(ValueError, match="Expecting"):
            core_text_imports.JsonBudget(10).load(b"{")

    @pytest.mark.parametrize(("opening", "closing"), [(b"[", b"]"), (b'{"a":', b"}")])
    def test_content_nested_too_deeply_to_parse_raises_value_error(self, opening: bytes, closing: bytes):
        content = opening * 1_000_000 + b"1" + closing * 1_000_000

        with pytest.raises(ValueError, match="nested too deeply"):
            core_text_imports.JsonBudget(1_000_000).load(content)
