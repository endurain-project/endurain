"""Tests for the training zones schemas."""

import uuid

import pytest
from pydantic import ValidationError

import modules.training.training_zones.schema as training_zones_schema


def _create(**overrides: object) -> training_zones_schema.TrainingZoneSetCreate:
    values: dict[str, object] = {
        "kind": "heart_rate",
        "sport": None,
        "method": "percent_max_hr",
        "edges_percent": [60, 70, 80, 90],
    }
    values.update(overrides)
    return training_zones_schema.TrainingZoneSetCreate.model_validate(values)


class TestMethodAndSportRules:
    """The method of a kind, and the sport it may be set for."""

    @pytest.mark.parametrize("sport", [None, "run", "bike"])
    def test_a_heart_rate_method_is_accepted_for_all_sports_and_for_one_sport(self, sport):
        assert _create(sport=sport).sport == sport

    @pytest.mark.parametrize("method", ["percent_max_hr", "percent_hrr", "percent_threshold_hr"])
    def test_every_heart_rate_method_is_accepted(self, method):
        assert _create(method=method).method == method

    @pytest.mark.parametrize(
        ("kind", "method"),
        [
            ("heart_rate", "percent_ftp"),
            ("heart_rate", "percent_css"),
            ("power", "percent_max_hr"),
            ("pace", "percent_ftp"),
            ("pace", "percent_threshold_hr"),
        ],
    )
    def test_a_method_of_another_kind_is_refused(self, kind, method):
        with pytest.raises(ValidationError, match="method"):
            _create(kind=kind, method=method, sport="run")

    @pytest.mark.parametrize("sport", [None, "bike", "run"])
    def test_power_is_accepted_for_all_sports_and_for_one_sport(self, sport):
        assert _create(kind="power", method="percent_ftp", sport=sport, edges_percent=[55, 75]).sport == sport

    def test_run_pace_is_accepted_for_running(self):
        assert _create(kind="pace", method="percent_threshold_pace", sport="run", edges_percent=[120, 100])

    @pytest.mark.parametrize("sport", ["swim", "walk", "hike", "rowing", "snow_ski"])
    def test_power_is_refused_for_the_other_sports(self, sport):
        with pytest.raises(ValidationError, match="cannot be set for"):
            _create(kind="power", method="percent_ftp", sport=sport, edges_percent=[55, 75])

    @pytest.mark.parametrize("sport", [None, "swim", "bike", "walk", "hike", "rowing", "snow_ski"])
    def test_threshold_pace_is_refused_for_all_sports_and_every_sport_but_running(self, sport):
        with pytest.raises(ValidationError, match="cannot be set for"):
            _create(kind="pace", method="percent_threshold_pace", sport=sport, edges_percent=[120, 100])

    def test_css_is_accepted_for_swimming(self):
        assert _create(kind="pace", method="percent_css", sport="swim", edges_percent=[120, 100]).sport == "swim"

    @pytest.mark.parametrize("sport", [None, "run"])
    def test_css_is_refused_for_other_sports(self, sport):
        with pytest.raises(ValidationError, match="cannot be set for"):
            _create(kind="pace", method="percent_css", sport=sport, edges_percent=[120, 100])

    def test_an_unknown_sport_is_refused(self):
        with pytest.raises(ValidationError):
            _create(sport="golf")


class TestEdgeRules:
    """The number, bounds and order of the edges."""

    def test_the_fewest_and_the_most_edges_are_accepted(self):
        assert len(_create(edges_percent=[50, 60]).edges_percent) == 2
        assert len(_create(edges_percent=[10, 20, 30, 40, 50, 60, 70, 80, 90]).edges_percent) == 9

    def test_too_few_edges_are_refused(self):
        with pytest.raises(ValidationError):
            _create(edges_percent=[60])

    def test_too_many_edges_are_refused(self):
        with pytest.raises(ValidationError):
            _create(edges_percent=[10, 20, 30, 40, 50, 60, 70, 80, 90, 100])

    @pytest.mark.parametrize("edges", [[0, 70], [60, 101], [-5, 70]])
    def test_a_heart_rate_edge_outside_one_to_one_hundred_is_refused(self, edges):
        with pytest.raises(ValidationError):
            _create(edges_percent=edges)

    def test_a_power_edge_up_to_three_hundred_is_accepted(self):
        assert _create(kind="power", method="percent_ftp", edges_percent=[100, 300]).edges_percent == [100, 300]

    def test_a_power_edge_above_three_hundred_is_refused(self):
        with pytest.raises(ValidationError):
            _create(kind="power", method="percent_ftp", edges_percent=[100, 301])

    def test_a_threshold_hr_edge_above_one_hundred_is_accepted(self):
        assert _create(method="percent_threshold_hr", edges_percent=[85, 100, 107]).edges_percent == [85, 100, 107]

    @pytest.mark.parametrize("edges", [[70, 60], [60, 60], [60, 80, 70]])
    def test_edges_that_do_not_strictly_increase_are_refused(self, edges):
        with pytest.raises(ValidationError, match="strictly increase"):
            _create(edges_percent=edges)

    @pytest.mark.parametrize("edges", [[100, 110], [110, 110], [120, 100, 105]])
    def test_pace_edges_that_do_not_strictly_decrease_are_refused(self, edges):
        with pytest.raises(ValidationError, match="strictly decrease"):
            _create(kind="pace", method="percent_threshold_pace", sport="run", edges_percent=edges)

    def test_css_edges_that_do_not_strictly_decrease_are_refused(self):
        with pytest.raises(ValidationError, match="strictly decrease"):
            _create(kind="pace", method="percent_css", sport="swim", edges_percent=[95, 105])

    def test_decreasing_pace_edges_are_accepted(self):
        zone_set = _create(
            kind="pace", method="percent_threshold_pace", sport="run", edges_percent=[129, 113, 105, 100, 96, 89]
        )
        assert zone_set.edges_percent == [129, 113, 105, 100, 96, 89]

    @pytest.mark.parametrize("edge", [60.5, "60", None, True])
    def test_an_edge_that_is_not_an_integer_is_refused(self, edge):
        with pytest.raises(ValidationError):
            _create(edges_percent=[edge, 70])

    def test_a_whole_float_is_refused(self):
        with pytest.raises(ValidationError):
            _create(edges_percent=[60.0, 70.0])


class TestCheckZoneSet:
    """The rules, called directly as the service calls them for a replace."""

    def test_a_valid_set_passes(self):
        training_zones_schema.check_zone_set("heart_rate", None, "percent_max_hr", [60, 70, 80, 90])

    def test_a_method_of_another_kind_raises(self):
        with pytest.raises(ValueError, match="not a power method"):
            training_zones_schema.check_zone_set("power", None, "percent_max_hr", [60, 70])

    def test_a_sport_the_method_does_not_allow_raises(self):
        with pytest.raises(ValueError, match="cannot be set for swim"):
            training_zones_schema.check_zone_set("pace", "swim", "percent_threshold_pace", [120, 100])

    def test_the_count_of_edges_raises(self):
        with pytest.raises(ValueError, match="between 2 and 9"):
            training_zones_schema.check_zone_set("heart_rate", None, "percent_max_hr", [60])

    def test_an_edge_out_of_bounds_raises(self):
        with pytest.raises(ValueError, match="between 1 and 100"):
            training_zones_schema.check_zone_set("heart_rate", None, "percent_max_hr", [60, 120])


class TestRequestBodies:
    """What a client may send."""

    @pytest.mark.parametrize("field", ["id", "user_id", "version", "source", "created_at", "unknown"])
    def test_create_refuses_a_field_the_server_owns(self, field):
        with pytest.raises(ValidationError, match="Extra inputs"):
            _create(**{field: str(uuid.uuid4()) if field.endswith("id") else 1})

    @pytest.mark.parametrize("field", ["id", "user_id", "version", "source", "kind", "sport", "unknown"])
    def test_replace_refuses_a_field_the_server_owns_or_that_cannot_change(self, field):
        with pytest.raises(ValidationError, match="Extra inputs"):
            training_zones_schema.TrainingZoneSetReplace.model_validate(
                {"method": "percent_max_hr", "edges_percent": [60, 70], field: str(uuid.uuid4())}
            )

    def test_replace_needs_both_fields(self):
        with pytest.raises(ValidationError):
            training_zones_schema.TrainingZoneSetReplace.model_validate({"method": "percent_max_hr"})
        with pytest.raises(ValidationError):
            training_zones_schema.TrainingZoneSetReplace.model_validate({"edges_percent": [60, 70]})

    def test_replace_keeps_the_length_bounds(self):
        with pytest.raises(ValidationError):
            training_zones_schema.TrainingZoneSetReplace.model_validate(
                {"method": "percent_max_hr", "edges_percent": [60]}
            )
        with pytest.raises(ValidationError):
            training_zones_schema.TrainingZoneSetReplace.model_validate(
                {"method": "percent_max_hr", "edges_percent": list(range(1, 11))}
            )

    def test_replace_does_not_check_the_order_because_the_service_knows_the_stored_kind(self):
        body = training_zones_schema.TrainingZoneSetReplace.model_validate(
            {"method": "percent_max_hr", "edges_percent": [80, 60]}
        )
        assert body.edges_percent == [80, 60]

    def test_replace_refuses_a_float_edge(self):
        with pytest.raises(ValidationError):
            training_zones_schema.TrainingZoneSetReplace.model_validate(
                {"method": "percent_max_hr", "edges_percent": [60.5, 70]}
            )


class TestReadShapes:
    """The responses."""

    def test_a_read_refuses_an_extra_field(self):
        with pytest.raises(ValidationError, match="Extra inputs"):
            training_zones_schema.TrainingZoneSetRead.model_validate(
                {
                    "id": uuid.uuid4(),
                    "user_id": uuid.uuid4(),
                    "kind": "power",
                    "method": "percent_ftp",
                    "edges_percent": [55, 75],
                    "version": 1,
                    "source": "entered",
                }
            )

    def test_an_effective_read_may_have_no_absolute_edges(self):
        read = training_zones_schema.EffectiveZonesRead(method="percent_ftp", edges_percent=[56, 76], is_default=True)
        assert read.edges is None
        assert read.zone_set_id is None
