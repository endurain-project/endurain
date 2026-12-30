"""The JSON a streams read puts on the wire and how OpenAPI describes it, through the production application."""

import json

import pytest

import core.config as core_config
import modules.activities.activity.constants as activity_constants
from tests._factories.activities import make_activity, make_samples
from tests._factories.training import make_threshold
from tests._factories.users import make_user

_ROOT = core_config.ROOT_PATH
_CHANNELS = (
    "latitude",
    "longitude",
    "elevation",
    "heart_rate",
    "power",
    "cadence",
    "speed",
    "pace",
    "temperature",
    "distance",
)


@pytest.fixture
def owner(committed_sessions):
    """A user with no max heart rate and no birthdate, so no zone breakdown is added."""
    with committed_sessions() as db:
        user = make_user(db, timezone="UTC")
        db.commit()
    return user


@pytest.fixture
def activity_of(committed_sessions, owner):
    """Return a function that commits a public activity with the given samples."""

    def make(offsets_ms, **channels):
        with committed_sessions() as db:
            activity = make_activity(db, owner.id, visibility=activity_constants.ActivityVisibility.PUBLIC)
            make_samples(db, activity, offsets_ms, **channels)
            db.commit()
        return activity

    return make


def _compact(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode()


def _expected(offsets_ms, **channels) -> dict:
    """The body in its served key order: the lock, the timeline, the channels, the zones, then the decoupling."""
    return {
        "detail_locked": False,
        "offsets_ms": offsets_ms,
        **{name: channels.get(name) for name in _CHANNELS},
        "heart_rate_zones": None,
        "power_zones": None,
        "pace_zones": None,
        "decoupling_percent": None,
    }


class TestWire:
    def test_the_body_is_served_with_its_nulls_and_in_its_documented_order(self, sign_in, owner, activity_of):
        activity = activity_of(
            [0, 500, 1000],
            heart_rate=[120.0, None, 125.0],
            speed=[4.0, 0.0, None],
            latitude=[38.5, None, 38.75],
            longitude=[-9.5, None, -9.25],
        )

        response = sign_in(owner).client.get(f"{_ROOT}/activities/{activity.id}/streams")

        assert response.status_code == 200
        assert response.content == _compact(
            _expected(
                [0, 500, 1000],
                heart_rate=[120.0, None, 125.0],
                speed=[4.0, 0.0, None],
                pace=[0.25, None, None],
                latitude=[38.5, None, 38.75],
                longitude=[-9.5, None, -9.25],
            )
        )

    def test_a_zone_breakdown_is_served_as_its_method_and_its_zones_in_their_documented_order(
        self, sign_in, committed_sessions
    ):
        with committed_sessions() as db:
            athlete = make_user(db, timezone="UTC")
            make_threshold(db, athlete.id, value=200)
            activity = make_activity(db, athlete.id)
            make_samples(db, activity, [0, 1000, 2000], heart_rate=[100.0, 190.0, 190.0])
            db.commit()

        response = sign_in(athlete).client.get(f"{_ROOT}/activities/{activity.id}/streams")

        zones = [
            {"zone": 1, "low": None, "high": 120.0, "time_seconds": 1, "percent": 50.0},
            {"zone": 2, "low": 120.0, "high": 140.0, "time_seconds": 0, "percent": 0.0},
            {"zone": 3, "low": 140.0, "high": 160.0, "time_seconds": 0, "percent": 0.0},
            {"zone": 4, "low": 160.0, "high": 180.0, "time_seconds": 0, "percent": 0.0},
            {"zone": 5, "low": 180.0, "high": None, "time_seconds": 1, "percent": 50.0},
        ]
        assert _compact({"method": "percent_max_hr", "zones": zones}) in response.content
        assert response.content.endswith(b',"power_zones":null,"pace_zones":null,"decoupling_percent":null}')

    @pytest.mark.usefixtures("public_links")
    def test_the_public_body_has_the_same_shape(self, client, activity_of):
        activity = activity_of([0, 1000], power=[200.0, 210.0])

        response = client.get(f"{_ROOT}/public/activities/{activity.id}/streams")

        assert response.content == _compact(_expected([0, 1000], power=[200.0, 210.0]))


class TestOpenApi:
    _PATHS = (f"{_ROOT}/activities/{{activity_id}}/streams", f"{_ROOT}/public/activities/{{activity_id}}/streams")

    def test_both_routes_answer_with_the_samples_object(self, app):
        document = app.openapi()

        for path in self._PATHS:
            ok = document["paths"][path]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
            assert ok == {"$ref": "#/components/schemas/ActivitySamplesRead"}

    def test_the_per_type_routes_and_models_are_gone(self, app):
        document = app.openapi()

        assert not [path for path in document["paths"] if "/streams/" in path]
        assert not {"ActivityStreamResponse", "HeartRateStreamRead", "HeartRateWaypoint", "ActivityStreamType"} & set(
            document["components"]["schemas"]
        )

    def test_every_channel_is_a_required_nullable_list_that_states_its_unit(self, app):
        schema = app.openapi()["components"]["schemas"]["ActivitySamplesRead"]

        assert set(schema["required"]) == {
            "detail_locked",
            "offsets_ms",
            "heart_rate_zones",
            "power_zones",
            "pace_zones",
            "decoupling_percent",
            *_CHANNELS,
        }
        for name in _CHANNELS:
            assert {"type": "null"} in schema["properties"][name]["anyOf"]
            assert "per sample" in schema["properties"][name]["description"]
        assert "milliseconds" in schema["properties"]["offsets_ms"]["description"]

    def test_the_zone_bounds_state_their_units_and_the_zone_number_is_a_position(self, app):
        schemas = app.openapi()["components"]["schemas"]

        for bound in ("low", "high"):
            description = schemas["ZoneTime"]["properties"][bound]["description"]
            assert all(unit in description for unit in ("bpm", "watts", "metres per second"))
        assert "position" in schemas["ZoneTime"]["properties"]["zone"]["description"]
        assert set(schemas["ZoneBreakdown"]["required"]) == {"method", "zones"}

    @staticmethod
    def _max_points(app, path):
        (parameter,) = [p for p in app.openapi()["paths"][path]["get"]["parameters"] if p["name"] == "max_points"]
        return parameter

    def test_max_points_is_an_optional_bounded_integer_that_defaults_to_10000(self, app):
        """An omitted ``max_points`` does not serve every sample of a long activity in one response."""
        parameter = self._max_points(app, self._PATHS[0])

        schema = parameter["schema"]
        assert (parameter["required"], schema["type"], schema["minimum"], schema["maximum"], schema["default"]) == (
            False,
            "integer",
            2,
            10000,
            10000,
        )

    def test_public_max_points_is_an_optional_bounded_integer_that_defaults_to_2000(self, app):
        parameter = self._max_points(app, self._PATHS[1])

        schema = parameter["schema"]
        assert (parameter["required"], schema["type"], schema["minimum"], schema["maximum"], schema["default"]) == (
            False,
            "integer",
            2,
            10000,
            2000,
        )
