"""Tests that parsing costs time linear in a file's samples, so a file at the sample cap stays within the timeout.

A file at the cap takes tens of seconds, too long for every test run, so the guard is the growth instead: doubling
the samples must not much more than double the time, on any machine. A path that grows with the square of the samples
(as GPS-glitch cleaning once did) would quadruple it.
"""

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import modules.activities.activity_file_import.parser_registry as registry
from tests._helpers.auth import MOCK_USER_ID
from tests.activities.activity_file_import import fit_files

_T0 = datetime(2026, 6, 20, 8, tzinfo=UTC)
_FIT_EPOCH = datetime(1989, 12, 31, tzinfo=UTC)
_SMALL = 15_000


def _stamp(second: int) -> str:
    return (_T0 + timedelta(seconds=second)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _gpx(count: int) -> bytes:
    points = "".join(
        f"<trkpt lat='{41 + i * 3e-5:.7f}' lon='10.0'><ele>{100 + i % 50}</ele><time>{_stamp(i)}</time>"
        f"<extensions><hr>{120 + i % 40}</hr></extensions></trkpt>"
        for i in range(count)
    )
    return f"<gpx creator='t'><trk><trkseg>{points}</trkseg></trk></gpx>".encode()


def _tcx(count: int) -> bytes:
    points = "".join(
        f"<Trackpoint><Time>{_stamp(i)}</Time><Position><LatitudeDegrees>{41 + i * 3e-5:.7f}</LatitudeDegrees>"
        f"<LongitudeDegrees>10.0</LongitudeDegrees></Position><AltitudeMeters>{100 + i % 50}</AltitudeMeters>"
        f"<DistanceMeters>{i * 3.3}</DistanceMeters><HeartRateBpm><Value>{120 + i % 40}</Value></HeartRateBpm>"
        "</Trackpoint>"
        for i in range(count)
    )
    return (
        '<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2"><Activities>'
        f'<Activity Sport="Running"><Id>{_stamp(0)}</Id><Lap StartTime="{_stamp(0)}"><Track>{points}</Track></Lap>'
        "</Activity></Activities></TrainingCenterDatabase>"
    ).encode()


def _fit(count: int) -> bytes:
    start = int((_T0 - _FIT_EPOCH).total_seconds())
    records = [
        fit_files.raw_message(
            20,
            [
                (253, 0x86, start + i),
                (0, 0x85, round((41 + i * 3e-5) * 2**31 / 180)),
                (1, 0x85, round(10 * 2**31 / 180)),
                (3, 0x02, 120 + i % 40),
                (5, 0x86, i * 330),
            ],
            local_type=1,
            with_definition=i == 0,
        )
        for i in range(count)
    ]
    session = fit_files.raw_message(
        18, [(253, 0x86, start + count), (2, 0x86, start), (7, 0x86, count * 1000), (5, 0x00, 1)], local_type=2
    )
    return fit_files.fit_file(*records, session)


def _parse_seconds(tmp_path: Path, extension: str, content: bytes) -> float:
    """Return the CPU time of the fastest of two parses of the file.

    CPU time leaves out the time the process waits while other processes run, so a busy machine (a parallel test run)
    does not make a linear parse look superlinear.
    """
    path = tmp_path / f"activity{extension}"
    path.write_bytes(content)
    parser = registry.get_parser(extension)
    assert parser is not None
    timings = []
    for _ in range(2):
        started = time.process_time()
        parser(str(path), MOCK_USER_ID, None, "UTC", 1.0)
        timings.append(time.process_time() - started)
    return min(timings)


@pytest.mark.parametrize(("extension", "build"), [(".gpx", _gpx), (".tcx", _tcx), (".fit", _fit)])
def test_doubling_the_samples_does_not_much_more_than_double_the_parse_time(
    tmp_path: Path, extension: str, build: Callable[[int], bytes]
) -> None:
    small = _parse_seconds(tmp_path, extension, build(_SMALL))
    large = _parse_seconds(tmp_path, extension, build(2 * _SMALL))

    assert large / small < 3.0, f"{_SMALL} samples took {small:.2f} s, {2 * _SMALL} took {large:.2f} s"
