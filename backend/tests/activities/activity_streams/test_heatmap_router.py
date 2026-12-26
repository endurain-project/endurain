"""The heatmap route, through the production application: the routes a caller may see as a density grid."""

from datetime import UTC, datetime, timedelta

import pytest

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.auth.api_keys.constants as api_keys_constants
import modules.followers.service as followers_service
from tests._factories.activities import make_activity, make_multisport, make_samples
from tests._factories.api_keys import key_client, make_api_key
from tests._factories.followers import make_follow
from tests._factories.users import make_user

_URL = f"{core_config.ROOT_PATH}/activities/heatmap"
_TYPE = activity_constants.ActivityType
_VISIBILITY = activity_constants.ActivityVisibility

#: A viewport around Lisbon at zoom 12, about 580 by 750 screen pixels.
_LISBON = {"zoom": 12, "west": -9.2, "south": 38.6, "east": -9.0, "north": 38.8}
#: About 20 m in degrees of latitude.
_STEP = 20 / 111_195


def _route(db, activity, latitude=38.7, longitude=-9.1, samples=11):
    """Stage a route northwards from a point, a sample every 20 m."""
    make_samples(
        db,
        activity,
        [i * 1000 for i in range(samples)],
        latitude=[latitude + i * _STEP for i in range(samples)],
        longitude=[longitude] * samples,
    )


def _heatmap(client, **params):
    response = client.get(_URL, params={**_LISBON, **params})
    assert response.status_code == 200, response.text
    return response.json()


def _total(body) -> int:
    return sum(cell["count"] for cell in body["cells"])


class TestRead:
    def test_the_owner_gets_the_cells_of_their_route_and_its_bounds(self, sign_in, people, make_owned_activity):
        make_owned_activity(stage=_route)

        body = _heatmap(sign_in(people.owner).client)

        assert set(body) == {"zoom", "cell_size_px", "max_count", "bounds", "cells"}
        assert (body["zoom"], body["cell_size_px"], body["max_count"]) == (12, 8, 1)
        assert body["cells"]
        assert all(set(cell) == {"latitude", "longitude", "count"} for cell in body["cells"])
        assert all(38.6 <= cell["latitude"] <= 38.8 and -9.2 <= cell["longitude"] <= -9.0 for cell in body["cells"])
        bounds = body["bounds"]
        assert bounds["south"] <= 38.7 <= bounds["north"]
        assert bounds["west"] <= -9.1 <= bounds["east"]

    def test_two_activities_through_the_same_place_count_two(self, sign_in, people, make_owned_activity):
        make_owned_activity(stage=_route)
        make_owned_activity(stage=_route)

        body = _heatmap(sign_in(people.owner).client)

        assert body["max_count"] == 2

    def test_bounds_cover_every_matching_route_even_outside_the_viewport(self, sign_in, people, make_owned_activity):
        make_owned_activity(stage=_route)
        make_owned_activity(stage=lambda db, activity: _route(db, activity, latitude=48.85, longitude=2.35))

        body = _heatmap(sign_in(people.owner).client)

        assert body["bounds"]["north"] >= 48.85
        assert body["bounds"]["east"] >= 2.35

    def test_a_user_without_routes_gets_no_cells_and_no_bounds(self, sign_in, people, make_owned_activity):
        make_owned_activity()

        body = _heatmap(sign_in(people.owner).client)

        assert body == {"zoom": 12, "cell_size_px": 8, "max_count": 0, "bounds": None, "cells": []}

    def test_a_zoomed_out_view_gathers_a_route_in_one_cell(self, sign_in, people, make_owned_activity):
        make_owned_activity(stage=lambda db, activity: _route(db, activity, samples=101))

        body = _heatmap(sign_in(people.owner).client, zoom=3, west=-20, south=30, east=0, north=45)

        assert body["max_count"] == 1
        assert len(body["cells"]) == 1

    @pytest.mark.parametrize("zoom", range(11, 20))
    def test_activities_along_the_same_street_all_count_in_each_of_its_cells(
        self, sign_in, people, make_owned_activity, zoom
    ):
        # The same straight street, each recording starting 3 m further along it.
        for index in range(4):
            start = 38.7 + index * 3 / 111_195
            make_owned_activity(stage=lambda db, activity, start=start: _route(db, activity, latitude=start))

        body = _heatmap(sign_in(people.owner).client, zoom=zoom, west=-9.101, south=38.7004, east=-9.099, north=38.7014)

        assert body["cells"]
        assert {cell["count"] for cell in body["cells"]} == {4}

    @pytest.mark.parametrize(("zoom", "cell_size_px"), [(12, 8), (16, 8), (17, 16), (18, 32), (19, 64)])
    def test_a_cell_stops_shrinking_on_the_ground_at_zoom_16(self, sign_in, people, zoom, cell_size_px):
        body = _heatmap(sign_in(people.owner).client, zoom=zoom, west=-9.101, south=38.7, east=-9.099, north=38.701)

        assert (body["zoom"], body["cell_size_px"]) == (zoom, cell_size_px)

    def test_a_cell_cut_by_the_viewport_edge_is_counted_whole(self, sign_in, people, make_owned_activity):
        make_owned_activity(stage=_route)
        client = sign_in(people.owner).client

        whole = _heatmap(client)
        # The route runs along -9.1; this edge cuts the cells it passes through just east of it.
        cut = _heatmap(client, west=-9.1 + 1e-4)

        assert cut["cells"] == whole["cells"]


class TestMine:
    def test_another_users_public_route_in_the_viewport_is_not_counted_unless_asked_for(
        self, sign_in, people, committed_sessions
    ):
        # Pins "My activities" of docs/features/activities.md, the default: it reads no one else's routes.
        with committed_sessions() as db:
            _route(db, make_activity(db, people.owner.id, visibility=_VISIBILITY.PUBLIC))
            db.commit()

        assert _heatmap(sign_in(people.follower).client)["cells"] == []
        assert _heatmap(sign_in(people.stranger).client)["cells"] == []
        assert _heatmap(sign_in(people.stranger).client, scope="mine")["cells"] == []
        assert _heatmap(sign_in(people.owner).client)["max_count"] == 1

    def test_hidden_and_virtual_activities_are_not_counted(self, sign_in, people, make_owned_activity):
        make_owned_activity(stage=_route, is_hidden=True)
        make_owned_activity(stage=_route, activity_type=_TYPE.VIRTUAL_RIDE.stored)
        make_owned_activity(stage=_route, activity_type=_TYPE.VIRTUAL_RUN.stored)

        client = sign_in(people.owner).client

        assert _heatmap(client)["cells"] == []
        assert _heatmap(client, type=[_TYPE.VIRTUAL_RIDE.value])["cells"] == []


class TestVisible:
    """``scope=visible``: the caller's own routes and the ones other users let them see."""

    @pytest.mark.parametrize(
        ("visibility", "follower_count", "stranger_count"),
        [(_VISIBILITY.PUBLIC, 1, 1), (_VISIBILITY.FOLLOWERS, 1, 0), (_VISIBILITY.PRIVATE, 0, 0)],
    )
    def test_a_route_counts_for_the_users_its_visibility_admits(
        self, sign_in, people, make_owned_activity, visibility, follower_count, stranger_count
    ):
        make_owned_activity(visibility, stage=_route)

        for viewer, count in ((people.follower, follower_count), (people.stranger, stranger_count)):
            body = _heatmap(sign_in(viewer).client, scope="visible")
            assert body["max_count"] == count
            assert (body["bounds"] is not None) == bool(count)

    def test_the_callers_own_routes_count_whatever_they_hide_from_others(self, sign_in, people, make_owned_activity):
        make_owned_activity(_VISIBILITY.PRIVATE, stage=_route)
        make_owned_activity(_VISIBILITY.PUBLIC, stage=_route, hide_map=True, hide_start_time=True)

        body = _heatmap(sign_in(people.owner).client, scope="visible", start_date="2000-01-01")

        assert body["max_count"] == 2

    def test_own_and_other_routes_through_a_place_add_up(
        self, sign_in, people, committed_sessions, make_owned_activity
    ):
        make_owned_activity(_VISIBILITY.PUBLIC, stage=_route)
        with committed_sessions() as db:
            _route(db, make_activity(db, people.stranger.id))
            db.commit()

        client = sign_in(people.stranger).client

        assert _heatmap(client, scope="visible")["max_count"] == 2
        assert _heatmap(client)["max_count"] == 1

    @pytest.mark.parametrize(
        "overrides",
        [
            {"hide_map": True},
            {"is_hidden": True},
            {"activity_type": _TYPE.VIRTUAL_RIDE.stored},
            # Live Strava API data, which only its owner may see.
            {"strava_activity_id": 4711},
        ],
        ids=["map-hidden", "hidden", "virtual", "live-strava"],
    )
    def test_a_public_route_others_may_not_see_leaves_no_trace(self, sign_in, people, make_owned_activity, overrides):
        make_owned_activity(_VISIBILITY.PUBLIC, stage=_route, **overrides)

        body = _heatmap(sign_in(people.follower).client, scope="visible")

        assert body == {"zoom": 12, "cell_size_px": 8, "max_count": 0, "bounds": None, "cells": []}

    @pytest.mark.parametrize("dates", [{"start_date": "2000-01-01"}, {"end_date": "2100-01-01"}])
    def test_a_hidden_start_time_leaves_a_route_out_of_a_date_range_only(
        self, sign_in, people, make_owned_activity, dates
    ):
        # A range that matched it would give the hidden date away, one narrower range at a time.
        make_owned_activity(_VISIBILITY.PUBLIC, stage=_route, hide_start_time=True)
        client = sign_in(people.follower).client

        assert _heatmap(client, scope="visible")["max_count"] == 1
        assert _heatmap(client, scope="visible", **dates)["cells"] == []

    @pytest.mark.parametrize("account", [{"active": False}, {"pending_admin_approval": True}])
    def test_the_routes_of_an_inactive_or_unapproved_account_are_not_counted(
        self, sign_in, people, committed_sessions, account
    ):
        with committed_sessions() as db:
            owner = make_user(db, **account)
            make_follow(db, people.follower.id, owner.id, accepted=True)
            _route(db, make_activity(db, owner.id, visibility=_VISIBILITY.PUBLIC))
            _route(db, make_activity(db, owner.id, visibility=_VISIBILITY.FOLLOWERS))
            db.commit()

        assert _heatmap(sign_in(people.follower).client, scope="visible")["cells"] == []

    def test_a_follow_request_that_is_not_accepted_shows_nothing_more(
        self, sign_in, people, committed_sessions, make_owned_activity
    ):
        make_owned_activity(_VISIBILITY.FOLLOWERS, stage=_route)
        with committed_sessions() as db:
            make_follow(db, people.stranger.id, people.owner.id, accepted=False)
            db.commit()

        assert _heatmap(sign_in(people.stranger).client, scope="visible")["cells"] == []

    def test_a_block_ends_what_the_follow_showed_and_leaves_public_routes(
        self, sign_in, people, committed_sessions, make_owned_activity
    ):
        # Pins "The heatmap" of docs/features/sharing-and-privacy.md.
        make_owned_activity(_VISIBILITY.PUBLIC, stage=_route)
        make_owned_activity(_VISIBILITY.FOLLOWERS, stage=_route)
        client = sign_in(people.follower).client
        assert _heatmap(client, scope="visible")["max_count"] == 2

        with committed_sessions() as db:
            followers_service.block_user(people.owner.id, people.follower.id, db)

        assert _heatmap(client, scope="visible")["max_count"] == 1

    def test_a_type_keeps_the_legs_of_another_users_multisport_activity(self, sign_in, people, committed_sessions):
        with committed_sessions() as db:
            parent, legs = make_multisport(db, people.owner.id, visibility=_VISIBILITY.PUBLIC)
            _route(db, next(leg for leg in legs if leg.activity_type == _TYPE.RIDE))
            db.commit()
        client = sign_in(people.stranger).client

        assert _heatmap(client, scope="visible", type=[_TYPE.RIDE.value])["max_count"] == 1
        assert _heatmap(client, scope="visible", type=[parent.activity_type])["max_count"] == 1
        assert _heatmap(client, scope="visible", type=[_TYPE.RUN.value])["cells"] == []


class TestFilters:
    def test_a_type_keeps_the_activities_of_that_type(self, sign_in, people, make_owned_activity):
        make_owned_activity(stage=_route, activity_type=_TYPE.RUN.stored)
        make_owned_activity(stage=_route, activity_type=_TYPE.RIDE.stored)
        client = sign_in(people.owner).client

        assert _heatmap(client, type=[_TYPE.RUN.value])["max_count"] == 1
        assert _heatmap(client, type=[_TYPE.RUN.value, _TYPE.RIDE.value])["max_count"] == 2

    def test_a_leg_counts_through_its_own_type_and_its_multisport_activitys(self, sign_in, people, committed_sessions):
        with committed_sessions() as db:
            parent, legs = make_multisport(db, people.owner.id)
            ride = next(leg for leg in legs if leg.activity_type == _TYPE.RIDE)
            _route(db, ride)
            db.commit()
        client = sign_in(people.owner).client

        assert _heatmap(client, type=[_TYPE.RIDE.value])["max_count"] == 1
        assert _heatmap(client, type=[parent.activity_type])["max_count"] == 1
        assert _heatmap(client, type=[_TYPE.RUN.value])["cells"] == []

    def test_the_date_range_keeps_the_activities_that_start_in_it(self, sign_in, people, make_owned_activity):
        day = datetime(2026, 7, 15, 9, tzinfo=UTC)
        make_owned_activity(stage=_route, start_time=day, end_time=day + timedelta(hours=1))
        later = day + timedelta(days=3)
        make_owned_activity(stage=_route, start_time=later, end_time=later + timedelta(hours=1))
        client = sign_in(people.owner).client

        assert _total(_heatmap(client, start_date="2026-07-15", end_date="2026-07-15")) == _total(
            _heatmap(client, start_date="2026-07-18")
        )
        assert _heatmap(client, start_date="2026-07-15", end_date="2026-07-15")["max_count"] == 1


class TestRefused:
    def test_an_unauthenticated_request_is_a_401(self, client):
        assert client.get(_URL, params=_LISBON).status_code == 401

    def test_a_key_without_the_activities_read_scope_is_a_403(self, app, people, committed_sessions):
        with committed_sessions() as db:
            key, raw_key = make_api_key(db, people.owner, scopes=[api_keys_constants.ApiKeyScope.HEALTH_READ])
            db.commit()

        response = key_client(app, people.owner, key, raw_key).client.get(_URL, params=_LISBON)

        assert response.status_code == 403

    @pytest.mark.parametrize(
        ("zoom", "width_px", "status"),
        [(16, 8192 - 16, 200), (16, 8192 + 16, 422), (6, 8192 - 16, 200), (6, 8192 + 16, 422)],
    )
    def test_the_viewport_may_be_up_to_8192_pixels_wide(self, sign_in, people, zoom, width_px, status):
        degrees = width_px * 360 / (256 * 2**zoom)
        west = max(-180.0, -9.1 - degrees / 2)
        params = {"zoom": zoom, "west": west, "east": west + degrees, "south": 38.69, "north": 38.71}

        assert sign_in(people.owner).client.get(_URL, params=params).status_code == status

    @pytest.mark.parametrize(
        "params",
        [
            {"zoom": -1},
            {"zoom": 20},
            {"north": 85.1},
            {"south": -85.1},
            {"west": -180.5},
            {"west": -9.0, "east": -9.2},
            {"south": 38.8, "north": 38.6},
            {"zoom": 19, "west": -10.0, "east": -8.0},
            {"zoom": 19, "south": 38.0, "north": 39.0},
            {"start_date": "2026-07-16", "end_date": "2026-07-15"},
            {"type": "not-a-type"},
            {"scope": "following"},
        ],
    )
    def test_an_invalid_viewport_or_filter_is_a_422(self, sign_in, people, params):
        response = sign_in(people.owner).client.get(_URL, params={**_LISBON, **params})

        assert response.status_code == 422

    def test_a_missing_viewport_edge_is_a_422(self, sign_in, people):
        params = {key: value for key, value in _LISBON.items() if key != "north"}

        assert sign_in(people.owner).client.get(_URL, params=params).status_code == 422
