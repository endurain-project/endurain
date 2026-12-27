"""Who gets an activity's best efforts on each route, by who they are and what the activity is.

With ``test_records.py``, ``test_router.py`` and ``test_history.py``, pins "Records and best efforts" of
docs/features/sharing-and-privacy.md.
"""

import pytest

import modules.activities.activity.constants as activity_constants
from modules.activities.activity_streams.constants import EffortKind

_Visibility = activity_constants.ActivityVisibility

#: The fields of each activity of the matrix. A Strava id with no other source is live Strava API data.
_ACTIVITIES: dict[str, dict[str, object]] = {
    "public": {"visibility": _Visibility.PUBLIC},
    "followers": {"visibility": _Visibility.FOLLOWERS},
    "private": {"visibility": _Visibility.PRIVATE},
    "hidden": {"visibility": _Visibility.PUBLIC, "is_hidden": True},
    "live_strava": {"visibility": _Visibility.PUBLIC, "strava_activity_id": 12345},
}

#: Which activities each viewer reads on the activity's own routes.
_READABLE = {
    "owner": {"public", "followers", "private", "hidden", "live_strava"},
    "follower": {"public", "followers"},
    "pending": {"public"},
    "stranger": {"public"},
}


@pytest.mark.parametrize("kind", _ACTIVITIES)
@pytest.mark.parametrize("viewer", _READABLE)
class TestOwnership:
    def test_the_activity_routes_answer_those_who_may_read_the_activity(self, read, stored, viewer, kind):
        activity = stored({EffortKind.DISTANCE_10K: 2600.0}, **_ACTIVITIES[kind])

        page = read.activity(viewer, activity.id)
        detail = read.detail(viewer, activity.id)

        if kind not in _READABLE[viewer]:
            assert (page.status_code, detail.status_code) == (404, 404)
            return
        assert (page.status_code, detail.status_code) == (200, 200)
        assert detail.json()["best_efforts"] == page.json()
        rows = {row["record_type"]: row["rank_when_set"] for row in page.json()["items"]}
        if viewer != "owner" or kind == "hidden":
            assert rows == {"run_10k": None}
        else:
            assert rows == {"run_10k": 1, "run_longest": 1}

    def test_the_records_and_history_count_those_the_viewer_may_read_that_are_not_hidden(
        self, read, stored, viewer, kind
    ):
        activity = stored({EffortKind.DISTANCE_10K: 2600.0}, **_ACTIVITIES[kind])
        counted = kind in _READABLE[viewer] and kind != "hidden"
        expected = [str(activity.id)] if counted else []

        records = read.top(viewer)

        for record_type in ("run_10k", "run_longest"):
            assert [effort["activity_id"] for effort in records[record_type]] == expected
            assert read.listed(viewer, record_type) == expected
