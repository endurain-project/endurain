"""A Strava export in another language than English: Strava translates the headers, the dates and the sports."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

import core.exceptions as core_exceptions
import modules.activities.activity_ingestion.constants as activity_ingestion_constants
import modules.activities.activity_ingestion.service as activity_ingestion_service
import modules.gears.gear.schema as gears_schema
import modules.integrations.strava.bulk_import_service as strava_bulk
import modules.integrations.strava.gear_service as strava_gear_service
from tests._factories.strava import FRENCH_HEADER, french_manifest

#: The cells of an activity by the position of their column, the same in every language.
_CELLS = {
    0: "42", 1: "18 mai 2026, 05:35:05", 2: "Sortie", 3: "Vélo", 4: "Une description", 5: "893", 6: "4,97", 7: "150",
    10: "Une note", 11: "Mon vélo", 12: "activities/42.fit.gz", 15: "893.0", 16: "858.0", 17: "4978.7", 18: "8.36",
    19: "5.803", 20: "19.0", 21: "31.0", 30: "151.0", 31: "124.0", 43: "6.0", -1: "media/a.jpg|media/b.jpg",
}  # fmt: skip


def _write(tmp_path: Path, header: list[str], cells: dict[int, str]) -> str:
    path = tmp_path / "export.csv"
    path.write_bytes(french_manifest({**_CELLS, **cells}, header=header))
    return str(path)


class TestManifest:
    def test_a_translated_manifest_is_read_by_the_position_of_its_columns(self, tmp_path):
        manifest = strava_bulk.parse_activities_manifest(_write(tmp_path, FRENCH_HEADER, {}))

        row = manifest.row_for("42.fit.gz")
        assert (row.strava_activity_id, row.name, row.activity_type) == (42, "Sortie", "Vélo")
        assert (row.description, row.private_note, row.gear) == ("Une description", "Une note", "Mon vélo")
        assert (row.elapsed_time, row.moving_time, row.distance) == (893.0, 858.0, 4978.7)
        assert (row.max_speed, row.average_speed, row.elevation_gain, row.elevation_loss) == (8.36, 5.803, 19.0, 31.0)
        assert (row.max_hr, row.average_hr, row.perceived_exertion) == (151.0, 124.0, 6.0)
        assert row.media == ("a.jpg", "b.jpg")
        assert row.start == datetime(2026, 5, 18, 5, 35, 5, tzinfo=UTC)

    def test_an_older_export_with_fewer_columns_before_the_photos_is_read(self, tmp_path):
        header = [name for position, name in enumerate(FRENCH_HEADER) if position not in (99, 100, 101)]

        manifest = strava_bulk.parse_activities_manifest(_write(tmp_path, header, {}))

        assert manifest.row_for("42.fit.gz").media == ("a.jpg", "b.jpg")

    def test_an_activity_without_a_file_is_read(self, tmp_path):
        manifest = strava_bulk.parse_activities_manifest(_write(tmp_path, FRENCH_HEADER, {12: ""}))

        assert [row.strava_activity_id for row in manifest.without_file] == [42]

    @pytest.mark.parametrize("position", [0, 5, 10, 16, 25, 43, 50])
    def test_a_column_added_among_those_read_is_refused(self, tmp_path, position):
        header = [*FRENCH_HEADER[:position], "Nouvelle colonne", *FRENCH_HEADER[position:]]

        with pytest.raises(core_exceptions.UnknownExportLayoutError):
            strava_bulk.parse_activities_manifest(_write(tmp_path, header, {}))

    @pytest.mark.parametrize(
        "cells", [{0: "x1"}, {12: "42.fit.gz"}, {-1: "7"}], ids=["activity-id", "file", "photos-not-last"]
    )
    def test_a_row_that_does_not_hold_what_its_columns_should_is_refused(self, tmp_path, cells):
        with pytest.raises(core_exceptions.UnknownExportLayoutError):
            strava_bulk.parse_activities_manifest(_write(tmp_path, FRENCH_HEADER, cells))

    def test_the_refusal_has_a_job_error_code_of_its_own(self):
        code = activity_ingestion_service.error_code_for(core_exceptions.UnknownExportLayoutError())

        assert code is activity_ingestion_constants.IngestionJobErrorCode.UNKNOWN_EXPORT_LAYOUT

    def test_the_dates_of_an_export_in_any_language_are_read(self, tmp_path):
        rows = [
            {0: "1", 1: "18 may 2026, 5:35:05", 12: "activities/1.fit"},
            {0: "2", 1: "3 ene 2026, 17:35:05", 12: "activities/2.fit"},
            {0: "3", 1: "sin fecha", 12: "activities/3.fit"},
        ]
        path = tmp_path / "export.csv"
        path.write_bytes(french_manifest(*rows))

        manifest = strava_bulk.parse_activities_manifest(str(path))

        may, january = datetime(2026, 5, 18, 5, 35, 5, tzinfo=UTC), datetime(2026, 1, 3, 17, 35, 5, tzinfo=UTC)
        assert set(manifest.by_date) == {may, january}
        assert manifest.row_for("3.fit").start is None


class TestGear:
    def _file(self, tmp_path: Path, text: str) -> str:
        path = tmp_path / "gear.csv"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def test_translated_bikes_are_read_by_position(self, tmp_path):
        path = self._file(tmp_path, "Nom,Marque,Modèle,Sports par défaut\nMon vélo,Marque A,Modèle B,Vélo\n")

        assert strava_gear_service.parse_gear_csv(path, gears_schema.GearType.BIKE) == [
            {
                "Bike Name": "Mon vélo",
                "Bike Brand": "Marque A",
                "Bike Model": "Modèle B",
                "Bike Default Sport Types": "Vélo",
            }
        ]

    def test_translated_shoes_without_the_sports_column_are_read_by_position(self, tmp_path):
        path = self._file(tmp_path, "Nom,Marque,Modèle\nMes chaussures,Marque A,Modèle B\n")

        assert strava_gear_service.parse_gear_csv(path, gears_schema.GearType.SHOES) == [
            {"Shoe Name": "Mes chaussures", "Shoe Brand": "Marque A", "Shoe Model": "Modèle B"}
        ]

    def test_translated_components_are_read_by_position(self, tmp_path):
        path = self._file(tmp_path, "Vélo,Type,Marque,Modèle\nMon vélo,Chain,Marque A,Modèle B\n")

        assert strava_gear_service.parse_components_csv(path) == [
            {
                "Bike Name": "Mon vélo",
                "Component Type": "Chain",
                "Component Brand": "Marque A",
                "Component Model": "Modèle B",
            }
        ]

    @pytest.mark.parametrize(
        "header",
        [
            "Shoe Name,Shoe Brand,Shoe Model",
            "Bike Name,Component Type,Component Brand,Component Model",
            "Nom,Marque",
            "Nom,Marque,Modèle,Sports,Autre",
            "Nom,Nom,Modèle",
        ],
        ids=["shoes", "components", "too-narrow", "too-wide", "repeated-column"],
    )
    def test_a_file_that_is_not_a_list_of_bikes_is_refused(self, tmp_path, header):
        row = ",".join("x" for _ in header.split(","))

        with pytest.raises(core_exceptions.InvalidInputError, match="Required columns not found"):
            strava_gear_service.parse_gear_csv(self._file(tmp_path, f"{header}\n{row}\n"), gears_schema.GearType.BIKE)
