"""Tests that a stored activity is written as a GPX or TCX file the decoders read back with the stored values."""

import io
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_file_import.constants as activity_file_import_constants
import modules.activities.activity_file_import.contracts as activity_file_import_contracts
import modules.activities.activity_file_import.gpx_decoder as gpx_decoder
import modules.activities.activity_file_import.integration_service as activity_file_import_integration
import modules.activities.activity_file_import.recording as recording
import modules.activities.activity_file_import.tcx_decoder as tcx_decoder
import modules.activities.activity_laps.schema as activity_laps_schema
import modules.activities.activity_streams.contracts as activity_streams_contracts

_START = datetime(2026, 6, 20, 8, 0, 0, tzinfo=UTC)
_Format = activity_file_import_constants.ExportFormat
_Type = activity_constants.ActivityType


def _activity(activity_type: _Type = _Type.RUN, **fields: object) -> activity_schema.ActivityRead:
    values: dict[str, object] = {
        "id": uuid.uuid4(),
        "name": "Morning run",
        "description": "Easy & steady",
        "distance": 1000,
        "activity_type": activity_type.stored,
        "start_time": _START,
        "total_elapsed_time": 600.0,
        "total_timer_time": 540.0,
        "calories": 80,
        "average_hr": 150,
        "max_hr": 170,
    }
    values.update(fields)
    return activity_schema.ActivityRead.model_validate(values)


def _lap(
    activity: activity_schema.ActivityRead, start: datetime, **fields: object
) -> activity_laps_schema.ActivityLapsRead:
    return activity_laps_schema.ActivityLapsRead.model_validate(
        {"id": uuid.uuid4(), "activity_id": activity.id, "start_time": start, **fields}
    )


def _samples(**channels: list[float | None] | None) -> activity_streams_contracts.ParsedSamples:
    return activity_streams_contracts.ParsedSamples(offsets_ms=[0, 1000, 2500], **channels)


_POSITIONED = {
    "latitude": [38.7, 38.7001, 38.7002],
    "longitude": [-9.1, -9.1001, -9.1002],
    "elevation": [10.0, 11.5, 12.0],
    "heart_rate": [140.0, None, 152.0],
    "power": [200.0, 210.0, None],
    "cadence": [170.0, 172.0, 171.0],
    "speed": [3.0, 3.25, 3.5],
    "temperature": [21.0, 21.5, None],
}


def _encode(
    export_format: activity_file_import_constants.ExportFormat,
    activity: activity_schema.ActivityRead,
    sessions: list[activity_file_import_contracts.StoredSession],
) -> bytes:
    target = io.BytesIO()
    activity_file_import_integration.encode_stored_activity(export_format, activity, sessions, target)
    return target.getvalue()


def _decode(
    tmp_path: Path, export_format: activity_file_import_constants.ExportFormat, data: bytes
) -> recording.Recording:
    path = tmp_path / f"encoded.{export_format.value}"
    path.write_bytes(data)
    if export_format is _Format.GPX:
        return gpx_decoder.decode_gpx(str(path))
    return tcx_decoder.decode_tcx(str(path))


class TestOneActivity:
    @pytest.mark.parametrize("export_format", list(_Format))
    def test_the_samples_come_back_at_their_instants_with_a_runs_cadence_as_one_legs_rate(
        self, tmp_path, export_format
    ):
        activity = _activity()
        stored = activity_file_import_contracts.StoredSession(
            activity=activity, samples=_samples(**_POSITIONED), laps=()
        )

        decoded = _decode(tmp_path, export_format, _encode(export_format, activity, [stored]))

        (session,) = decoded.sessions
        samples = session.samples
        assert list(samples.time) == [_START, _START + timedelta(seconds=1), _START + timedelta(seconds=2.5)]
        assert list(samples.lat) == _POSITIONED["latitude"]
        assert list(samples.lon) == _POSITIONED["longitude"]
        assert list(samples.altitude) == _POSITIONED["elevation"]
        assert list(samples.heart_rate) == [140, None, 152]
        assert list(samples.power) == [200, 210, None]
        # Stored as steps per minute; a file holds one leg's rate, which the encoders write as a whole number.
        assert list(samples.cadence) == [85, 86, 86]
        assert list(samples.speed) == _POSITIONED["speed"]
        assert session.sport is not None
        assert (
            activity_constants.define_activity_type(session.sport) in activity_constants.ACTIVITY_TYPES_BY_SPORT["run"]
        )

    def test_a_gpx_carries_the_name_description_and_temperature(self, tmp_path):
        activity = _activity()
        stored = activity_file_import_contracts.StoredSession(
            activity=activity, samples=_samples(**_POSITIONED), laps=()
        )

        decoded = _decode(tmp_path, _Format.GPX, _encode(_Format.GPX, activity, [stored]))

        assert (decoded.name, decoded.description) == ("Morning run", "Easy & steady")
        assert list(decoded.sessions[0].samples.temperature) == [21.0, 21.5, None]

    def test_a_walks_cadence_is_written_as_one_legs_rate(self, tmp_path):
        activity = _activity(_Type.WALK, name="Walk")
        stored = activity_file_import_contracts.StoredSession(
            activity=activity, samples=_samples(**{**_POSITIONED, "cadence": [110.0, 112.0, 116.0]}), laps=()
        )

        decoded = _decode(tmp_path, _Format.GPX, _encode(_Format.GPX, activity, [stored]))

        assert list(decoded.sessions[0].samples.cadence) == [55, 56, 58]

    def test_a_ride_keeps_its_cadence_as_stored(self, tmp_path):
        activity = _activity(_Type.RIDE, name="Ride")
        stored = activity_file_import_contracts.StoredSession(
            activity=activity, samples=_samples(cadence=[80.0, 90.0, 95.0]), laps=()
        )

        decoded = _decode(tmp_path, _Format.TCX, _encode(_Format.TCX, activity, [stored]))

        assert list(decoded.sessions[0].samples.cadence) == [80, 90, 95]
        assert decoded.description == "Easy & steady"

    def test_a_tcx_writes_the_stored_laps_with_their_totals(self, tmp_path):
        activity = _activity()
        laps = (
            _lap(activity, _START, total_timer_time=1.0, total_distance=3.0, avg_heart_rate=140, avg_cadence=170),
            _lap(activity, _START + timedelta(seconds=1), total_timer_time=1.5, total_distance=5.0, max_heart_rate=152),
        )
        stored = activity_file_import_contracts.StoredSession(
            activity=activity, samples=_samples(**_POSITIONED), laps=laps
        )

        decoded = _decode(tmp_path, _Format.TCX, _encode(_Format.TCX, activity, [stored]))

        first, second = decoded.sessions[0].laps
        assert (first.start_time, first.total_timer_time, first.total_distance) == (_START, 1.0, 3.0)
        assert (first.avg_heart_rate, first.avg_cadence) == (140, 85)
        assert (second.start_time, second.total_timer_time, second.max_heart_rate) == (
            _START + timedelta(seconds=1),
            1.5,
            152,
        )

    def test_a_tcx_of_an_activity_without_laps_or_samples_is_one_lap_of_the_activitys_totals(self):
        activity = _activity()
        stored = activity_file_import_contracts.StoredSession(activity=activity, samples=None, laps=())

        # The TCX decoder refuses a file without trackpoints, so the lap is read from the text.
        written = _encode(_Format.TCX, activity, [stored]).decode("utf-8")

        assert '<Lap StartTime="2026-06-20T08:00:00Z">' in written
        assert "<TotalTimeSeconds>540.0</TotalTimeSeconds><DistanceMeters>1000.0</DistanceMeters>" in written
        assert "<Calories>80</Calories>" in written
        assert "<AverageHeartRateBpm><Value>150</Value></AverageHeartRateBpm>" in written
        assert "<MaximumHeartRateBpm><Value>170</Value></MaximumHeartRateBpm>" in written

    def test_a_gpx_of_an_activity_without_a_position_is_refused(self):
        activity = _activity()
        stored = activity_file_import_contracts.StoredSession(
            activity=activity, samples=_samples(heart_rate=[140.0, 141.0, 142.0]), laps=()
        )

        with pytest.raises(core_exceptions.InvalidInputError):
            _encode(_Format.GPX, activity, [stored])


class TestMultisport:
    def test_each_leg_is_a_session_of_its_own_sport_under_the_parents_name(self, tmp_path):
        parent = _activity(_Type.MULTISPORT, name="Triathlon")
        ride = _activity(_Type.RIDE, name="Ride leg", start_time=_START)
        run = _activity(_Type.RUN, name="Run leg", start_time=_START + timedelta(minutes=10))
        sessions = [
            activity_file_import_contracts.StoredSession(activity=leg, samples=_samples(**_POSITIONED), laps=())
            for leg in (ride, run)
        ]

        gpx = _decode(tmp_path, _Format.GPX, _encode(_Format.GPX, parent, sessions))
        tcx = _decode(tmp_path, _Format.TCX, _encode(_Format.TCX, parent, sessions))

        assert gpx.name == "Triathlon"
        assert [session.start_time for session in tcx.sessions] == [_START, _START + timedelta(minutes=10)]
        sports = [activity_constants.define_activity_type(session.sport or "") for session in tcx.sessions]
        assert sports[0] in activity_constants.ACTIVITY_TYPES_BY_SPORT["bike"]
        assert sports[1] in activity_constants.ACTIVITY_TYPES_BY_SPORT["run"]
