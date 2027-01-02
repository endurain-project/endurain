"""Re-analysing a stored activity, or a stretch cut out of its recording, with today's analysis.

No trim route and no database here: the seam is a stored session in and the values to store out, so what it owes is
that a stretch is measured by the samples inside it and never by what the activity's row still holds from before.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.schema as activity_schema
import modules.activities.activity_file_import.contracts as activity_file_import_contracts
import modules.activities.activity_file_import.integration_service as activity_file_import_integration
import modules.activities.activity_laps.schema as activity_laps_schema
import modules.activities.activity_streams.contracts as activity_streams_contracts

_START = datetime(2026, 6, 20, 8, 0, 0, tzinfo=UTC)
_Type = activity_constants.ActivityType

#: A recording of 60 s that counted 500 m and averaged 149 bpm, values a cut stretch must not read as its own.
_STORED_VALUES: dict[str, object] = {
    "id": uuid.uuid4(),
    "user_id": uuid.uuid4(),
    "name": "Morning run",
    "description": None,
    "activity_type": _Type.RUN.stored,
    "start_time": _START,
    "end_time": _START + timedelta(seconds=50),
    "distance": 500,
    "total_elapsed_time": 50.0,
    "total_timer_time": 50.0,
    "average_hr": 149,
    "max_hr": 160,
    "calories": 90,
    "timezone": "Europe/Lisbon",
}


def _stored(**fields: object) -> activity_schema.ActivityRead:
    return activity_schema.ActivityRead.model_validate({**_STORED_VALUES, **fields})


def _samples() -> activity_streams_contracts.ParsedSamples:
    """Six samples, 10 s apart, rising every one of them: 80 m, 1 bpm and 0.5 m of altitude per step."""
    return activity_streams_contracts.ParsedSamples(
        offsets_ms=[0, 10_000, 20_000, 30_000, 40_000, 50_000],
        latitude=[38.7, 38.7001, 38.7002, 38.7003, 38.7004, 38.7005],
        longitude=[-9.1, -9.1001, -9.1002, -9.1003, -9.1004, -9.1005],
        elevation=[10.0, 11.0, 12.0, 13.0, 14.0, 15.0],
        heart_rate=[140.0, 142.0, 145.0, 150.0, 155.0, 160.0],
        power=[200.0] * 6,
        cadence=[170.0] * 6,
        speed=[3.0] * 6,
        distance=[0.0, 80.0, 160.0, 240.0, 320.0, 400.0],
    )


def _analyse(activity: activity_schema.ActivityRead, window: tuple[int, int] | None, laps=()):
    session = activity_file_import_contracts.StoredSession(activity=activity, samples=_samples(), laps=laps)
    return activity_file_import_integration.analyse_stored_activity(session, window, "Europe/Lisbon", 1.0)


class TestAnalysingAStoredSession:
    def test_a_stretch_is_measured_by_its_samples_rather_than_by_what_the_activity_still_holds(self):
        activity = _stored()

        analysed = _analyse(activity, (20_000, 50_000)).activity

        # The row carries the whole recording's 500 m and 149 bpm at the time of the analysis: those are the values
        # being replaced, so a stretch must not be able to read them as its own.
        assert analysed.start_time == _START + timedelta(seconds=20)
        assert analysed.end_time == _START + timedelta(seconds=50)
        assert analysed.total_elapsed_time == 30.0
        assert analysed.distance == 240
        assert analysed.average_hr is not None and analysed.average_hr > 149

    def test_a_session_without_a_window_is_read_from_every_sample(self):
        """This is what putting a trim right does: the recording's values are computed again from the samples that
        were always stored, so a row and its series agree whatever wrote them before.
        """
        activity = _stored()

        analysed = _analyse(activity, None).activity

        assert analysed.start_time == _START
        assert analysed.total_elapsed_time == 50.0
        assert analysed.distance == 400
        assert analysed.calories is None

    def test_a_lap_the_stretch_cuts_into_keeps_its_start_and_computes_the_rest_from_what_is_left(self):
        activity = _stored()
        lap = activity_laps_schema.ActivityLapsRead.model_validate(
            {
                "id": uuid.uuid4(),
                "activity_id": activity.id,
                "start_time": _START,
                "total_elapsed_time": 30.0,
                "total_timer_time": 30.0,
                "total_distance": 300.0,
                "avg_heart_rate": 143,
            }
        )

        rows = _analyse(activity, (10_000, 50_000), [lap]).laps

        assert len(rows) == 1
        # Its elapsed time is the part inside the window; its distance and rates are what the kept samples say, so they
        # can no longer be the whole lap's.
        assert rows[0]["start_time"] == _START + timedelta(seconds=10)
        assert rows[0]["total_elapsed_time"] == 20.0
        assert rows[0]["avg_heart_rate"] is not None and rows[0]["avg_heart_rate"] > 143

    def test_a_window_outside_the_recording_is_refused(self):
        with pytest.raises(core_exceptions.InvalidInputError):
            _analyse(_stored(), (600_000, 700_000))

    def test_a_session_without_samples_is_refused(self):
        session = activity_file_import_contracts.StoredSession(activity=_stored(), samples=None, laps=[])

        with pytest.raises(core_exceptions.InvalidInputError):
            activity_file_import_integration.analyse_stored_activity(session, None, "Europe/Lisbon", 1.0)
