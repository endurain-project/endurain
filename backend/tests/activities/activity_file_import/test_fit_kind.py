"""Telling a FIT file of an activity from the other files a watch writes, by its first bytes."""

import gzip
from datetime import UTC, datetime

import pytest

import modules.activities.activity_file_import.integration_service as file_import
from tests.activities.activity_file_import import fit_files

_AT = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)


def _file(**file_id) -> bytes:
    return fit_files.fit_file(fit_files.message("file_id", manufacturer=1, time_created=_AT, **file_id))


def _is_other_kind(name: str, content: bytes) -> bool:
    return file_import.is_fit_without_activity(name, content[: file_import.FILE_HEAD_BYTES])


@pytest.mark.parametrize("kind", [pytest.param(32, id="named by the profile"), pytest.param(68, id="not named")])
def test_a_file_that_says_it_is_of_another_kind_has_no_activity(kind):
    assert _is_other_kind("day.fit", _file(type=kind))
    assert _is_other_kind("DAY.FIT", _file(type=kind))
    assert _is_other_kind("day.fit.gz", gzip.compress(_file(type=kind)))


def test_the_kind_is_found_after_another_message():
    content = fit_files.fit_file(
        fit_files.message("event", timestamp=_AT, event=0, event_type=0),
        fit_files.message("file_id", type=32, manufacturer=1, time_created=_AT),
    )

    assert _is_other_kind("day.fit", content)


@pytest.mark.parametrize(
    ("name", "content"),
    [
        pytest.param("run.fit", _file(type=4), id="an activity"),
        pytest.param("run.fit.gz", gzip.compress(_file(type=4)), id="a compressed activity"),
        pytest.param("run.fit", _file(), id="says no kind"),
        pytest.param("run.fit", b"", id="empty"),
        pytest.param("run.fit", b"not a FIT file" * 9, id="damaged"),
        pytest.param("run.fit.gz", b"not gzip" * 9, id="damaged gzip"),
        pytest.param("run.gpx", _file(type=32), id="another format"),
    ],
)
def test_any_other_file_is_left_for_the_parser_to_judge(name, content):
    assert not _is_other_kind(name, content)
