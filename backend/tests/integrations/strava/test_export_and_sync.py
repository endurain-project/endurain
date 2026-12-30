"""A Strava export and the Strava API sync of the same activities, in either order, end to end.

The export runs as the real bulk import job and the sync as the real Strava activity service over a fake Strava, so
what the two do to each other's activities is read from the database: how many activities there are, which sources
they hold, and which Strava calls the sync made.
"""

import csv
import io
import uuid
import zipfile
from datetime import UTC, datetime, timedelta

import jasil.runtime as platform_runtime
import pytest
from sqlalchemy import delete, select

import core.config as core_config
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
import modules.activities.activity_ingestion.bulk_import_service as ingestion_bulk_import
import modules.activities.activity_ingestion.provider_registry as provider_registry
import modules.activities.activity_streams.models as activity_streams_models
import modules.integrations.garmin.integration_service as garmin_integration
import modules.integrations.strava.activity_service as strava_activity_service
import modules.integrations.strava.integration_service as strava_integration
import modules.integrations.strava.service as strava_service
from tests._factories import strava as strava_factories
from tests._factories.garmin import activity_gpx
from tests._factories.ingestion import fit_file
from tests._factories.users import make_user
from tests.integrations.garmin.test_bulk_import import _SUMMARY, _UPLOADED, _entry, _summary, _zip

_API = core_config.ROOT_PATH
_START = datetime(2026, 1, 15, 8, 0, tzinfo=UTC)
_WINDOW = (datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC))
_FILE_SECONDS = 570  # twenty records, thirty seconds apart
_COLUMNS = [
    "Activity ID",
    "Activity Date",
    "Activity Name",
    "Activity Type",
    "Activity Description",
    "Elapsed Time",
    "Filename",
    "Activity Gear",
    "Activity Private Note",
    "Media",
]


def _date(moment: datetime) -> str:
    return (
        moment.strftime("%b %d, %Y, ") + f"{moment.hour % 12 or 12}:{moment:%M:%S} {'AM' if moment.hour < 12 else 'PM'}"
    )


def _row(strava_id: int, start: datetime, filename: str, **fields: str) -> dict[str, str]:
    return {
        "Activity ID": str(strava_id),
        "Activity Date": _date(start),
        "Activity Name": "Run",
        "Activity Type": "Run",
        "Filename": filename,
        **fields,
    }


def _archive(rows: list[dict[str, str]], files: dict[str, bytes]) -> bytes:
    manifest = io.StringIO(newline="")
    writer = csv.writer(manifest)
    writer.writerow(_COLUMNS)
    for row in rows:
        writer.writerow([row.get(column, "") for column in _COLUMNS])
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("activities.csv", manifest.getvalue())
        for name, data in files.items():
            archive.writestr(name, data)
    return out.getvalue()


_WIDE_HEADER = [
    "Activity ID", "Activity Date", "Activity Name", "Activity Type", "Activity Description", "Elapsed Time",
    "Distance", "Max Heart Rate", "Activity Private Note", "Activity Gear", "Filename", "Elapsed Time",
    "Moving Time", "Distance", "Max Speed", "Average Speed", "Elevation Gain", "Elevation Loss",
    "Max Heart Rate", "Average Heart Rate", "Perceived Exertion", "Media",
]  # fmt: skip


def _fileless_archive(strava_id: int, start: datetime, other: tuple[int, datetime, bytes]) -> bytes:
    """An export whose row for ``strava_id`` lists no file, beside the row and file of another activity."""
    other_id, other_start, other_file = other
    manifest = io.StringIO(newline="")
    writer = csv.writer(manifest)
    writer.writerow(_WIDE_HEADER)
    gym = [strava_id, _date(start), "Gym", "Weight Training", "", "1:00:00", "1,800", "170", "", "", "", "3600.5"]
    gym_totals = ["3500", "1800.5", "4.5", "0.5", "120.4", "80", "172", "150", "7.0", ""]
    run = [other_id, _date(other_start), "Run", "Run", "", "9:30", "", "", "", "", "activities/other.fit", "570"]
    writer.writerow([*gym, *gym_totals])
    writer.writerow([*run, *[""] * 10])
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("activities.csv", manifest.getvalue())
        archive.writestr("activities/other.fit", other_file)
    return out.getvalue()


def _listed(strava_id: int, start: datetime, **overrides: object) -> dict:
    """The activity Strava lists: a run of the file's length starting at ``start``."""
    values = {
        "start_date": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "start_date_local": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "elapsed_time": _FILE_SECONDS,
        "moving_time": _FILE_SECONDS,
        **overrides,
    }
    return strava_factories.summary_activity(strava_id, **values)


def _arrange_strava(strava, *listed: dict) -> None:
    """List the activities, and answer the detail, streams and laps calls the sync makes for each."""
    strava.on("GET", "/athlete/activities", strava_factories.ok(list(listed)))
    for item in listed:
        strava_id = item["id"]
        strava.on(
            "GET",
            f"/activities/{strava_id}",
            strava_factories.ok(strava_factories.detailed_activity(strava_id, **item)),
        )
        strava.on(
            "GET",
            f"/activities/{strava_id}/streams",
            strava_factories.ok(strava_factories.streams_payload(time=[0, 10, 20, 30], heartrate=[120, 130, 140, 150])),
        )
        strava.on("GET", f"/activities/{strava_id}/laps", strava_factories.ok([strava_factories.lap_payload()]))


def _fetched(strava) -> list[str]:
    """The paths of the Strava calls that fetch an activity's own data, as opposed to listing the window."""
    return [call.path for call in strava.calls if call.path != "/athlete/activities"]


class TestAnExportAndTheStravaSync:
    @pytest.fixture(autouse=True)
    def _registered(self, durable_jobs, tmp_path):
        provider_registry.clear()
        strava_integration.register_activity_provider()
        yield
        provider_registry.clear()

    @pytest.fixture
    def owner(self, committed_sessions):
        with committed_sessions() as db:
            user = make_user(db, timezone="UTC")
            strava_factories.link_strava(db, user.id)
            db.commit()
        return user

    def _import(self, sign_in, user, archive: bytes, source: str = "strava") -> dict:
        client = sign_in(user).client
        response = client.post(
            f"{_API}/activities/bulk-import",
            params={"source": source},
            files={"file": ("export.zip", archive, "application/zip")},
        )
        assert response.status_code == 202, response.text
        while ingestion_bulk_import.run_bulk_import_job(
            uuid.UUID(response.json()["id"]),
            platform_runtime.get_active_platform().storage,
            platform_runtime.get_active_platform().isolation,
        ):
            pass
        return client.get(f"{_API}/jobs/{response.json()['id']}").json()

    def _sync(self, user, rate_limits):
        return strava_activity_service.get_user_strava_activities_by_dates(user.id, *_WINDOW, rate_limits, lambda: None)

    def _activities(self, committed_sessions, user) -> list[activity_models.Activity]:
        with committed_sessions() as db:
            rows = list(
                db.scalars(
                    select(activity_models.Activity)
                    .where(activity_models.Activity.user_id == user.id)
                    .order_by(
                        activity_models.Activity.start_time, activity_models.Activity.parent_activity_id.nulls_first()
                    )
                )
            )
            for row in rows:
                row.sources  # noqa: B018 - loaded before the session closes
            db.expunge_all()
        return rows

    def _strava_sources(self, activity: activity_models.Activity) -> list[tuple[str | None, str]]:
        return sorted((source.external_id, source.channel) for source in activity.sources if source.kind == "strava")

    def _sample_count(self, committed_sessions, activity_id) -> int:
        with committed_sessions() as db:
            samples = db.get(activity_streams_models.ActivitySamples, activity_id)
            return 0 if samples is None else len(samples.offsets_ms)

    def _single_export(self, strava_id: int = 1001, **fields: str) -> bytes:
        return _archive(
            [_row(strava_id, _START, "activities/run.fit", **fields)], {"activities/run.fit": fit_file(start=_START)}
        )

    def test_an_activity_the_sync_stored_is_recomputed_from_the_exports_file_and_keeps_its_strava_source(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        _arrange_strava(strava, _listed(1001, _START, distance=10000.0, name="From the API"))
        self._sync(owner, rate_limits)
        (synced,) = self._activities(committed_sessions, owner)
        assert (synced.distance, self._sample_count(committed_sessions, synced.id)) == (10000, 4)

        job = self._import(sign_in, owner, self._single_export(**{"Activity Name": "From the export"}))

        assert (job["status"], job["files_done"], job["files_failed"]) == ("succeeded", 1, 0)
        (activity,) = self._activities(committed_sessions, owner)
        assert activity.id == synced.id
        assert activity.distance != 10000, "the file's own distance replaced Strava's"
        assert self._sample_count(committed_sessions, activity.id) == 20, "the file's records replaced Strava's streams"
        assert sorted(source.kind for source in activity.sources) == ["file", "strava"]
        assert [external_id for external_id, _channel in self._strava_sources(activity)] == ["1001"]

    def test_unlinking_strava_after_that_keeps_the_activity_and_its_strava_id(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        _arrange_strava(strava, _listed(1001, _START))
        self._sync(owner, rate_limits)
        self._import(sign_in, owner, self._single_export())
        strava.on("POST", "/oauth/deauthorize", strava_factories.ok({}))

        assert strava_service.unlink_account(owner.id, rate_limits) is True

        (activity,) = self._activities(committed_sessions, owner)
        assert sorted(source.kind for source in activity.sources) == ["file", "strava"]
        assert self._strava_sources(activity) == [("1001", "bulk_import")]
        with committed_sessions() as db:
            assert activity_integration.is_live_strava_activity(activity.id, db) is False

    def test_an_export_row_without_a_file_leaves_the_syncs_strava_source_to_the_unlink(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        _arrange_strava(strava, _listed(1001, _START))
        self._sync(owner, rate_limits)
        elsewhere = _START + timedelta(days=3)
        archive = _fileless_archive(1001, _START, other=(2002, elsewhere, fit_file(start=elsewhere)))

        job = self._import(sign_in, owner, archive)

        assert (job["status"], job["files_failed"]) == ("succeeded", 0)
        synced = next(a for a in self._activities(committed_sessions, owner) if a.start_time == _START)
        assert self._strava_sources(synced) == [("1001", "strava_sync")]
        strava.on("POST", "/oauth/deauthorize", strava_factories.ok({}))
        strava_service.unlink_account(owner.id, rate_limits)
        assert [a.start_time for a in self._activities(committed_sessions, owner)] == [elsewhere]

    def test_an_export_of_a_group_whose_leg_the_sync_stored_alone_keeps_that_id_on_the_leg_through_an_unlink(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        self._list_legs(strava, 1)
        self._sync(owner, rate_limits)
        (synced,) = self._activities(committed_sessions, owner)
        assert self._strava_sources(synced) == [("101", "strava_sync")]

        self._import(sign_in, owner, self._triathlon_export(0, 1, 2))
        parent, legs = self._group(committed_sessions, owner)
        holder = next(leg for leg in legs if leg.id == synced.id)
        assert self._strava_sources(parent) == [("100", "bulk_import"), ("102", "bulk_import")]
        assert self._strava_sources(holder) == [("101", "bulk_import")]
        strava.on("POST", "/oauth/deauthorize", strava_factories.ok({}))
        strava_service.unlink_account(owner.id, rate_limits)

        _parent, after = self._group(committed_sessions, owner)
        assert self._strava_sources(next(leg for leg in after if leg.id == synced.id)) == [("101", "bulk_import")]

    def test_marking_the_id_a_leg_holds_moves_the_legs_updated_at_so_a_delta_sync_sees_it(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        self._list_legs(strava, 1)
        self._sync(owner, rate_limits)
        (synced,) = self._activities(committed_sessions, owner)
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr("triathlon.fit", fit_file(start=_START, activities=3, multisport=True))
        self._import(sign_in, owner, archive.getvalue(), "generic")
        _parent, legs = self._group(committed_sessions, owner)
        before = next(leg for leg in legs if leg.id == synced.id)
        assert self._strava_sources(before) == [("101", "strava_sync")]

        self._import(sign_in, owner, self._triathlon_export(0, 1, 2))

        _parent, legs = self._group(committed_sessions, owner)
        holder = next(leg for leg in legs if leg.id == synced.id)
        assert self._strava_sources(holder) == [("101", "bulk_import")]
        assert holder.updated_at > before.updated_at

    def test_an_export_of_a_group_whose_leg_the_sync_stored_on_the_parent_keeps_that_id_through_an_unlink(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr("triathlon.fit", fit_file(start=_START, activities=3, multisport=True))
        self._import(sign_in, owner, archive.getvalue(), "generic")
        self._list_legs(strava, 1)
        self._sync(owner, rate_limits)
        parent, _legs = self._group(committed_sessions, owner)
        assert self._strava_sources(parent) == [("101", "strava_sync")]

        self._import(sign_in, owner, self._triathlon_export(0, 1, 2))
        strava.on("POST", "/oauth/deauthorize", strava_factories.ok({}))
        strava_service.unlink_account(owner.id, rate_limits)

        after, _legs = self._group(committed_sessions, owner)
        assert self._strava_sources(after) == [("100", "bulk_import"), ("101", "bulk_import"), ("102", "bulk_import")]

    def test_a_file_stored_as_another_activity_leaves_the_source_of_the_activity_that_holds_the_id(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        _arrange_strava(strava, _listed(1001, _START))
        self._sync(owner, rate_limits)
        # The row names the synced activity's id, but its file is a different effort, stored as an activity of its own.
        elsewhere = _START + timedelta(days=3)
        archive = _archive(
            [_row(1001, elsewhere, "activities/run.fit")], {"activities/run.fit": fit_file(start=elsewhere)}
        )

        self._import(sign_in, owner, archive)

        by_start = {a.start_time: a for a in self._activities(committed_sessions, owner)}
        assert self._strava_sources(by_start[_START]) == [("1001", "strava_sync")]
        assert [source.kind for source in by_start[elsewhere].sources] == ["file"]

    def test_unlinking_strava_without_the_export_deletes_the_activity_the_sync_stored(
        self, committed_sessions, owner, strava, rate_limits
    ):
        _arrange_strava(strava, _listed(1001, _START))
        self._sync(owner, rate_limits)
        strava.on("POST", "/oauth/deauthorize", strava_factories.ok({}))

        strava_service.unlink_account(owner.id, rate_limits)

        assert self._activities(committed_sessions, owner) == []

    def test_an_exported_activity_is_not_stored_again_nor_fetched_when_the_sync_lists_it(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        self._import(sign_in, owner, self._single_export())
        (exported,) = self._activities(committed_sessions, owner)
        assert self._strava_sources(exported) == [("1001", "bulk_import")]
        _arrange_strava(strava, _listed(1001, _START))

        stored = self._sync(owner, rate_limits)

        assert not stored
        assert _fetched(strava) == []
        (after,) = self._activities(committed_sessions, owner)
        assert after.id == exported.id
        assert self._strava_sources(after) == [("1001", "bulk_import")]

    def test_a_listing_that_lacks_what_the_effort_match_needs_is_still_found_by_its_strava_id(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        self._import(sign_in, owner, self._single_export())
        _arrange_strava(strava, _listed(1001, _START, elapsed_time=None))

        stored = self._sync(owner, rate_limits)

        assert not stored
        assert _fetched(strava) == []
        assert len(self._activities(committed_sessions, owner)) == 1

    def test_the_same_export_twice_changes_nothing_and_counts_the_file_skipped(
        self, sign_in, committed_sessions, owner
    ):
        archive = self._single_export()
        self._import(sign_in, owner, archive)
        (first,) = self._activities(committed_sessions, owner)

        job = self._import(sign_in, owner, archive)

        assert (job["status"], job["files_done"], job["files_skipped"], job["files_failed"]) == ("succeeded", 1, 1, 0)
        (again,) = self._activities(committed_sessions, owner)
        assert (again.id, again.version, self._strava_sources(again)) == (
            first.id,
            first.version,
            [("1001", "bulk_import")],
        )

    def _triathlon_export(self, *legs: int) -> bytes:
        """An export of a three-leg multisport file: a copy of it and a row, with its own Strava id, per leg given."""
        rows = [
            _row(
                100 + leg, _START + timedelta(hours=leg), f"activities/copy{leg}.fit", **{"Activity Name": f"Leg {leg}"}
            )
            for leg in legs
        ]
        triathlon = fit_file(start=_START, activities=3, multisport=True)
        return _archive(rows, {row["Filename"]: triathlon for row in rows})

    def _group(self, committed_sessions, user) -> tuple[activity_models.Activity, list[activity_models.Activity]]:
        rows = self._activities(committed_sessions, user)
        [parent] = [row for row in rows if row.parent_activity_id is None]
        return parent, [row for row in rows if row.parent_activity_id is not None]

    def _list_legs(self, strava, *legs: int) -> None:
        _arrange_strava(strava, *[_listed(100 + leg, _START + timedelta(hours=leg)) for leg in legs])

    def test_a_multisport_export_gives_the_group_every_legs_strava_id_and_a_sync_of_a_leg_finds_it_by_id(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        self._import(sign_in, owner, self._triathlon_export(0, 1, 2))
        parent, legs = self._group(committed_sessions, owner)
        assert len(legs) == 3
        assert self._strava_sources(parent) == [("100", "bulk_import"), ("101", "bulk_import"), ("102", "bulk_import")]
        self._list_legs(strava, 0, 1, 2)

        stored = self._sync(owner, rate_limits)

        assert not stored
        assert _fetched(strava) == []
        after_parent, after_legs = self._group(committed_sessions, owner)
        assert (after_parent.id, [leg.id for leg in after_legs]) == (parent.id, [leg.id for leg in legs])
        assert self._strava_sources(after_parent) == self._strava_sources(parent)
        with committed_sessions() as db:
            assert all(
                activity_integration.is_provider_activity_stored(owner.id, "strava", str(100 + n), db) for n in range(3)
            )

    def test_a_sync_of_a_leg_is_found_by_its_id_even_when_the_listing_would_not_match_the_effort(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        self._import(sign_in, owner, self._triathlon_export(0, 1, 2))
        # Strava dates this leg a day later than the file: only its id says it is the group's.
        _arrange_strava(strava, _listed(101, _START + timedelta(days=1)))

        stored = self._sync(owner, rate_limits)

        assert not stored
        assert _fetched(strava) == []
        assert len(self._activities(committed_sessions, owner)) == 4

    def test_a_group_imported_without_its_rows_ids_takes_a_syncs_leg_by_effort_onto_the_parent(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        # A generic import of the same file: no manifest, so the group holds no Strava id at all.
        triathlon = fit_file(start=_START, activities=3, multisport=True)
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr("triathlon.fit", triathlon)
        self._import(sign_in, owner, archive.getvalue(), "generic")
        parent, legs = self._group(committed_sessions, owner)
        assert len(legs) == 3
        assert self._strava_sources(parent) == []
        self._list_legs(strava, 1)

        stored = self._sync(owner, rate_limits)

        assert not stored
        assert _fetched(strava) == [], "nothing is fetched: the listing says the user has the effort"
        after_parent, after_legs = self._group(committed_sessions, owner)
        assert (after_parent.id, [leg.id for leg in after_legs]) == (parent.id, [leg.id for leg in legs])
        assert self._strava_sources(after_parent) == [("101", "strava_sync")]
        assert not [source for leg in after_legs for source in leg.sources if source.kind == "strava"], (
            "the legs stand by their parent: the Strava id goes on the group"
        )

    def test_a_sync_of_a_leg_the_group_took_by_effort_is_found_by_its_id_the_next_time(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr("triathlon.fit", fit_file(start=_START, activities=3, multisport=True))
        self._import(sign_in, owner, archive.getvalue(), "generic")
        self._list_legs(strava, 1)
        self._sync(owner, rate_limits)
        before, _legs = self._group(committed_sessions, owner)

        self._sync(owner, rate_limits)

        after, _legs = self._group(committed_sessions, owner)
        assert _fetched(strava) == []
        assert self._strava_sources(after) == self._strava_sources(before) == [("101", "strava_sync")]

    def test_an_activity_recomputed_from_the_exports_file_takes_the_exports_text_and_a_new_version(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        _arrange_strava(strava, _listed(1001, _START, distance=10000.0, name="From the API"))
        self._sync(owner, rate_limits)
        (synced,) = self._activities(committed_sessions, owner)

        self._import(sign_in, owner, self._single_export(**{"Activity Name": "From the export"}))

        (activity,) = self._activities(committed_sessions, owner)
        assert activity.name == "From the export"
        assert activity.version > synced.version
        assert self._strava_sources(activity) == [("1001", "bulk_import")]
        strava.on("POST", "/oauth/deauthorize", strava_factories.ok({}))
        strava_service.unlink_account(owner.id, rate_limits)
        (kept,) = self._activities(committed_sessions, owner)
        assert self._strava_sources(kept) == [("1001", "bulk_import")]

    def test_an_activity_the_exports_file_makes_visible_to_others_writes_the_owner_only_end_audit_row(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        _arrange_strava(strava, _listed(1001, _START))
        self._sync(owner, rate_limits)

        self._import(sign_in, owner, self._single_export())

        with committed_sessions() as db:
            assert len(strava_factories.audit_rows(db, "activities.visibility.owner_only_end")) == 1

    def test_a_leg_whose_only_source_is_strava_is_not_marked_and_is_still_deleted_by_an_unlink(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        self._list_legs(strava, 1)
        self._sync(owner, rate_limits)
        (synced,) = self._activities(committed_sessions, owner)
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr("triathlon.fit", fit_file(start=_START, activities=3, multisport=True))
        self._import(sign_in, owner, archive.getvalue(), "generic")
        # A leg a profile restore adopted carries no source of its own but the sync's.
        with committed_sessions() as db:
            db.execute(
                delete(activity_models.ActivitySource).where(
                    activity_models.ActivitySource.activity_id == synced.id,
                    activity_models.ActivitySource.kind != "strava",
                )
            )
            db.commit()

        self._import(sign_in, owner, self._triathlon_export(0, 1, 2))

        with committed_sessions() as db:
            assert activity_integration.is_live_strava_activity(synced.id, db) is True
        _parent, legs = self._group(committed_sessions, owner)
        holder = next(leg for leg in legs if leg.id == synced.id)
        assert self._strava_sources(holder) == [("101", "strava_sync")]
        strava.on("POST", "/oauth/deauthorize", strava_factories.ok({}))
        strava_service.unlink_account(owner.id, rate_limits)
        assert synced.id not in [a.id for a in self._activities(committed_sessions, owner)]

    def test_an_export_row_without_a_file_matched_by_effort_to_a_sync_only_activity_adds_no_source_to_it(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        _arrange_strava(
            strava,
            _listed(
                1001,
                _START,
                sport_type="WeightTraining",
                type="WeightTraining",
                elapsed_time=3600,
                moving_time=3600,
            ),
        )
        self._sync(owner, rate_limits)
        (synced,) = self._activities(committed_sessions, owner)
        elsewhere = _START + timedelta(days=3)

        self._import(
            sign_in, owner, _fileless_archive(3003, _START, other=(2002, elsewhere, fit_file(start=elsewhere)))
        )

        after = next(a for a in self._activities(committed_sessions, owner) if a.id == synced.id)
        assert sorted((s.kind, s.external_id, s.channel) for s in after.sources) == [("strava", "1001", "strava_sync")]
        with committed_sessions() as db:
            assert activity_integration.is_live_strava_activity(synced.id, db) is True
        strava.on("POST", "/oauth/deauthorize", strava_factories.ok({}))
        strava_service.unlink_account(owner.id, rate_limits)
        assert synced.id not in [a.id for a in self._activities(committed_sessions, owner)]

    def test_a_better_file_listed_under_another_strava_id_is_recomputed_before_that_id_is_linked(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        _arrange_strava(strava, _listed(1001, _START, distance=10000.0, name="From the API"))
        self._sync(owner, rate_limits)
        (synced,) = self._activities(committed_sessions, owner)
        archive = _archive(
            [_row(2002, _START, "activities/run.fit", **{"Activity Name": "From the export"})],
            {"activities/run.fit": fit_file(start=_START)},
        )

        self._import(sign_in, owner, archive)

        (activity,) = self._activities(committed_sessions, owner)
        assert activity.name == "From the export"
        assert activity.version > synced.version
        assert sorted((s.kind, s.external_id, s.channel) for s in activity.sources) == [
            ("file", None, "bulk_import"),
            ("strava", "1001", "strava_sync"),
            ("strava", "2002", "bulk_import"),
        ]
        with committed_sessions() as db:
            assert len(strava_factories.audit_rows(db, "activities.visibility.owner_only_end")) == 1

    def test_a_garmin_export_whose_listed_file_is_better_recomputes_a_live_strava_activity(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        garmin_integration.register_activity_provider()
        _arrange_strava(strava, _listed(1001, _START, distance=10000.0, name="From the API"))
        self._sync(owner, rate_limits)
        (synced,) = self._activities(committed_sessions, owner)
        members = {
            _SUMMARY: _summary(_entry(555, name="From Garmin", start=_START, activityType="running")),
            f"{_UPLOADED}/run.fit": fit_file(start=_START),
        }

        self._import(sign_in, owner, _zip(members), "garmin")

        (activity,) = self._activities(committed_sessions, owner)
        assert activity.name == "From Garmin"
        assert activity.version > synced.version
        assert self._sample_count(committed_sessions, activity.id) == 20
        assert ("garmin", "555") in [(s.kind, s.external_id) for s in activity.sources]
        with committed_sessions() as db:
            assert len(strava_factories.audit_rows(db, "activities.visibility.owner_only_end")) == 1

    def test_a_garmin_export_whose_listed_file_is_better_than_a_gpx_recomputes_it(
        self, sign_in, committed_sessions, owner
    ):
        garmin_integration.register_activity_provider()
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr("run.gpx", activity_gpx(start=_START, name="GPX", sport="running"))
        self._import(sign_in, owner, archive.getvalue(), "generic")
        (before,) = self._activities(committed_sessions, owner)
        members = {
            _SUMMARY: _summary(_entry(555, name="From Garmin", start=_START, activityType="running")),
            f"{_UPLOADED}/run.fit": fit_file(start=_START),
        }

        self._import(sign_in, owner, _zip(members), "garmin")

        (after,) = self._activities(committed_sessions, owner)
        assert after.file_id != before.file_id
        assert ("garmin", "555") in [(s.kind, s.external_id) for s in after.sources]

    def _as_legs_stored_before_groups(self, committed_sessions, owner, keep: tuple[int, ...]) -> None:
        """Turn the stored triathlon group into the legs of ``keep`` stored on their own, as before groups existed."""
        parent, legs = self._group(committed_sessions, owner)
        with committed_sessions() as db:
            for index, leg in enumerate(legs):
                row = db.get(activity_models.Activity, leg.id)
                if index in keep:
                    row.parent_activity_id = None
                else:
                    db.delete(row)
            db.flush()
            db.delete(db.get(activity_models.Activity, parent.id))
            db.commit()

    def _generic_triathlon(self, sign_in, owner) -> None:
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr("triathlon.fit", fit_file(start=_START, activities=3, multisport=True))
        self._import(sign_in, owner, archive.getvalue(), "generic")

    def test_legs_stored_before_groups_each_get_their_own_rows_strava_id_and_keep_a_syncs_through_an_unlink(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        self._list_legs(strava, 1)
        self._sync(owner, rate_limits)
        self._generic_triathlon(sign_in, owner)
        self._as_legs_stored_before_groups(committed_sessions, owner, keep=(0, 1, 2))

        self._import(sign_in, owner, self._triathlon_export(0, 1, 2))

        legs = self._activities(committed_sessions, owner)
        assert [self._strava_sources(leg) for leg in legs] == [
            [("100", "bulk_import")],
            [("101", "bulk_import")],
            [("102", "bulk_import")],
        ]
        strava.on("POST", "/oauth/deauthorize", strava_factories.ok({}))
        strava_service.unlink_account(owner.id, rate_limits)
        assert [self._strava_sources(leg) for leg in self._activities(committed_sessions, owner)][1] == [
            ("101", "bulk_import")
        ]

    def test_a_single_leg_stored_before_groups_gets_only_its_own_id_so_a_sync_of_another_leg_is_not_matched_to_it(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        self._generic_triathlon(sign_in, owner)
        self._as_legs_stored_before_groups(committed_sessions, owner, keep=(0,))

        self._import(sign_in, owner, self._triathlon_export(0, 1, 2))

        (leg,) = self._activities(committed_sessions, owner)
        assert self._strava_sources(leg) == [("100", "bulk_import")]
        self._list_legs(strava, 2)
        stored = self._sync(owner, rate_limits)
        assert len(stored) == 1
        assert len(self._activities(committed_sessions, owner)) == 2

    def test_an_export_row_without_a_file_for_an_id_a_sync_holds_on_an_activity_with_a_file_keeps_that_id(
        self, sign_in, committed_sessions, owner, strava, rate_limits
    ):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr("run.fit", fit_file(start=_START))
        self._import(sign_in, owner, archive.getvalue(), "generic")
        _arrange_strava(strava, _listed(1001, _START))
        self._sync(owner, rate_limits)
        elsewhere = _START + timedelta(days=3)

        self._import(
            sign_in, owner, _fileless_archive(1001, _START, other=(2002, elsewhere, fit_file(start=elsewhere)))
        )

        strava.on("POST", "/oauth/deauthorize", strava_factories.ok({}))
        strava_service.unlink_account(owner.id, rate_limits)
        kept = next(a for a in self._activities(committed_sessions, owner) if a.start_time == _START)
        assert self._strava_sources(kept) == [("1001", "bulk_import")]
