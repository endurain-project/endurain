"""Strava gear: the sync of the athlete's gear from the fake Strava, and the import of a Strava export's gear CSVs."""

import contextlib
import io
import os
from datetime import date, timedelta
from functools import partial

import jasil.audit.models as audit_models
import pytest
from fastapi import UploadFile
from sqlalchemy import select

import core.database as core_database
import core.exceptions as core_exceptions
import core.file_uploads as core_file_uploads
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.models as activity_models
import modules.gears.gear.integration_service as gears_integration
import modules.gears.gear.schema as gears_schema
import modules.gears.gear_components.constants as gear_components_constants
import modules.gears.gear_components.integration_service as gear_components_integration
import modules.integrations.strava.audit_actions as strava_audit_actions
import modules.integrations.strava.client_service as strava_client_service
import modules.integrations.strava.constants as strava_constants
import modules.integrations.strava.crud as strava_crud
import modules.integrations.strava.gear_service as strava_gear_service
import modules.integrations.strava.service as strava_service
import modules.users.users_default_gear.integration_service as users_default_gear_integration
from tests._factories import strava as strava_factories
from tests._factories.activities import DEFAULT_START, make_activity
from tests._factories.gears import gear_payload
from tests._factories.users import make_user
from tests._helpers.concurrency import run_while_held

BIKE = gears_schema.GearType.BIKE
SHOES = gears_schema.GearType.SHOES
_RIDE = activity_constants.ActivityType.RIDE.stored
_GEAR_IMPORT = strava_audit_actions.GEAR_IMPORT.id
_COMPONENTS_IMPORT = strava_audit_actions.COMPONENTS_IMPORT.id

#: Strava's component type names, as its components.csv writes them, and the Endurain type each becomes.
STRAVA_COMPONENT_TYPES = {
    "Chain": "chain",
    "Front Wheel": "front_wheel",
    "Rear Wheel": "back_wheel",
    "Fork": "fork",
    "Handlebar": "handlebar",
    "Pedals": "pedals",
    "Front Tire": "front_tire",
    "Rear Tire": "back_tire",
    "Bottom Bracket": "bottom_bracket",
    "Front Brake Pads": "front_break_pads",
    "Rear Brake Pads": "back_break_pads",
    "Cassette": "cassette",
    "Crankset": "crankset",
    "Front Derailleur": "front_derailleur",
    "Rear Derailleur": "rear_derailleur",
    "Headset": "headset",
    "Saddle": "saddle",
    "Seatpost": "seatpost",
    "Stem": "stem",
    "Front Brake Rotor": "front_break_rotor",
    "Rear Brake Rotor": "back_break_rotor",
    "Frame": "frame",
    "Front Brake": "front_break",
    "Rear Brake": "back_break",
    "Front Brake Lever": "front_break_lever",
    "Rear Brake Lever": "back_break_lever",
    "Chainrings": "chainrings",
    "Front Brake Cable": "front_break_cable",
    "Rear Brake Cable": "back_break_cable",
    "Front Shifter Cable": "front_shifter_cable",
    "Rear Shifter Cable": "rear_shifter_cable",
    "Shift Levers": "shift_levers",
    "Front Shock": "front_shock",
    "Rear Shock": "rear_shock",
}


def _linked(db, **link):
    user = make_user(db)
    strava_factories.link_strava(db, user.id, **link)
    db.flush()
    return user


def _gear_of(user_id):
    with core_database.SessionLocal() as db:
        return gears_integration.get_gear_user(user_id, db)


def _integrations(user_id):
    with core_database.SessionLocal() as db:
        return strava_crud.require_strava_integration(user_id, db)


def _csv_saver(content: bytes, seen: list[str] | None = None):
    """Build the saver the route binds: it streams an upload through the shared writer, noting where it landed."""
    upload = UploadFile(filename="whatever.csv", file=io.BytesIO(content))
    save = partial(core_file_uploads.save_text_upload_sync, upload, max_bytes=strava_constants.GEAR_CSV_MAX_BYTES)

    def saver(*, upload_dir: str, filename: str) -> str:
        path = save(upload_dir=upload_dir, filename=filename)
        if seen is not None:
            seen.append(path)
        return path

    return saver


def _bikes(*rows: str) -> bytes:
    return ("Bike Name,Bike Brand,Bike Model\n" + "".join(f"{row}\n" for row in rows)).encode()


def _shoes(*rows: str) -> bytes:
    return ("Shoe Name,Shoe Brand,Shoe Model\n" + "".join(f"{row}\n" for row in rows)).encode()


def _bikes_with_sports(*rows: str) -> bytes:
    return ("Bike Name,Bike Brand,Bike Model,Bike Default Sport Types\n" + "".join(f"{row}\n" for row in rows)).encode()


def _shoes_with_sports(*rows: str) -> bytes:
    return ("Shoe Name,Shoe Brand,Shoe Model,Shoe Default Sport Types\n" + "".join(f"{row}\n" for row in rows)).encode()


def _defaults_of(user_id):
    """Return the user's default gear as ``{activity type: {gear nickname}}`` and its version."""
    with core_database.SessionLocal() as db:
        settings = users_default_gear_integration.get_default_gear(user_id, db)
        assert settings is not None
        nicknames = {gear.id: gear.nickname for gear in gears_integration.get_gear_user(user_id, db)}
        return {
            assignment.activity_type: {nicknames[gear_id] for gear_id in assignment.gear_ids}
            for assignment in settings.assignments
        }, settings.version


def _components(*rows: str) -> bytes:
    return ("Bike Name,Component Type,Component Brand,Component Model\n" + "".join(f"{row}\n" for row in rows)).encode()


def _components_of(user_id):
    with core_database.SessionLocal() as db:
        return gear_components_integration.get_gear_components_user(user_id, db)


class TestGetUserGear:
    def test_new_gear_is_created_with_the_sync_preference_and_matched_to_existing_activities(
        self, db, strava, rate_limits
    ):
        user = _linked(db)
        activity = make_activity(db, user.id, strava_gear_id="b1", activity_type=_RIDE)
        other_activity = make_activity(
            db, user.id, strava_gear_id="elsewhere", start_time=activity.start_time.replace(hour=12)
        )
        ungeared = make_activity(db, user.id, start_time=activity.start_time.replace(hour=15))
        strava.on("GET", "/athlete", strava_factories.ok(strava_factories.athlete_payload(bikes=["b1"], shoes=["s1"])))
        strava.on("GET", "/gear/b1", strava_factories.ok(strava_factories.gear_payload("b1")))
        strava.on(
            "GET",
            "/gear/s1",
            strava_factories.ok(
                strava_factories.gear_payload("s1", name="Pegasus", brand_name="Nike", model_name="Peg 40")
            ),
        )

        assert strava_gear_service.get_user_gear(user.id, rate_limits) is True

        gear = {g.strava_gear_id: g for g in _gear_of(user.id)}
        assert (gear["b1"].nickname, gear["b1"].brand, gear["b1"].gear_type) == ("Road bike", "Canyon", BIKE)
        assert (gear["s1"].nickname, gear["s1"].model, gear["s1"].gear_type, gear["s1"].active) == (
            "Pegasus",
            "Peg 40",
            SHOES,
            True,
        )
        assert _integrations(user.id).sync_gear is True
        with core_database.SessionLocal() as session:
            assigned = {
                row.id: row.gear_ids
                for row in session.scalars(
                    select(activity_models.Activity).where(activity_models.Activity.user_id == user.id)
                )
            }
        assert assigned == {activity.id: [gear["b1"].id], other_activity.id: [], ungeared.id: []}

    def test_gear_the_activity_type_does_not_take_is_not_counted(self, db):
        user = _linked(db)
        gears_integration.create_multiple_gears(
            [gear_payload("Bike", user_id=user.id, strava_gear_id="b1")], user.id, db
        )
        make_activity(db, user.id, strava_gear_id="b1")

        assert strava_gear_service.set_activities_gear(user.id, db) == 0

    def test_gear_the_user_already_has_is_not_fetched_again(self, db, strava, rate_limits):
        user = _linked(db)
        gears_integration.create_multiple_gears(
            [gear_payload("Mine", user_id=user.id, strava_gear_id="b1")], user.id, db
        )
        strava.on("GET", "/athlete", strava_factories.ok(strava_factories.athlete_payload(bikes=["b1"])))

        assert strava_gear_service.get_user_gear(user.id, rate_limits) is True

        assert strava.made("GET", "/gear/b1") == []
        assert [g.nickname for g in _gear_of(user.id)] == ["Mine"]

    def test_an_athlete_without_gear_still_turns_the_preference_on(self, db, strava, rate_limits):
        user = _linked(db)
        strava.on("GET", "/athlete", strava_factories.ok(strava_factories.athlete_payload()))

        assert strava_gear_service.get_user_gear(user.id, rate_limits) is True

        assert (_gear_of(user.id), _integrations(user.id).sync_gear) == ([], True)

    def test_a_user_who_is_not_linked_is_reported_not_crashed(self, db, strava, rate_limits):
        user = make_user(db)

        assert strava_gear_service.get_user_gear(user.id, rate_limits) is False
        assert strava.calls == []

    def test_a_long_history_is_matched_page_by_page(self, db, strava, rate_limits):
        user = _linked(db)
        count = strava_gear_service._ACTIVITY_PAGE_SIZE + 1
        for minute in range(count):
            make_activity(
                db,
                user.id,
                strava_gear_id="b1",
                activity_type=_RIDE,
                start_time=DEFAULT_START + timedelta(minutes=minute),
                end_time=DEFAULT_START + timedelta(minutes=minute, hours=1),
            )
        strava.on("GET", "/athlete", strava_factories.ok(strava_factories.athlete_payload(bikes=["b1"])))
        strava.on("GET", "/gear/b1", strava_factories.ok(strava_factories.gear_payload("b1")))

        strava_gear_service.get_user_gear(user.id, rate_limits)

        with core_database.SessionLocal() as session:
            activities = session.scalars(
                select(activity_models.Activity).where(
                    activity_models.Activity.user_id == user.id, activity_models.Activity.strava_gear_id == "b1"
                )
            ).all()
            assert len(activities) == count
            assert all(len(activity.gear_ids) == 1 for activity in activities)

    def test_a_failed_gear_fetch_stores_nothing_and_leaves_the_preference_off(self, db, strava, rate_limits):
        user = _linked(db)
        strava.on("GET", "/athlete", strava_factories.ok(strava_factories.athlete_payload(bikes=["b1", "b2"])))
        strava.on("GET", "/gear/b1", strava_factories.ok(strava_factories.gear_payload("b1")))
        strava.on("GET", "/gear/b2", strava_factories.refused(500))

        with pytest.raises(core_exceptions.DependencyFailedError):
            strava_gear_service.get_user_gear(user.id, rate_limits)

        assert (_gear_of(user.id), _integrations(user.id).sync_gear) == ([], False)

    def test_a_failed_athlete_fetch_is_a_failed_dependency(self, db, strava, rate_limits):
        user = _linked(db)
        strava.on("GET", "/athlete", strava_factories.refused(500))

        with pytest.raises(core_exceptions.DependencyFailedError):
            strava_gear_service.get_user_gear(user.id, rate_limits)

    def test_a_gear_piece_strava_lists_without_an_id_fails_the_sync_and_stores_nothing(self, db, strava, rate_limits):
        user = _linked(db)
        athlete = strava_factories.athlete_payload()
        athlete["bikes"] = [{"name": "no id", "primary": False, "distance": 0}]
        strava.on("GET", "/athlete", strava_factories.ok(athlete))

        with pytest.raises(core_exceptions.DependencyFailedError):
            strava_gear_service.get_user_gear(user.id, rate_limits)

        assert _gear_of(user.id) == []

    def test_a_gear_piece_strava_returns_without_a_name_fails_the_sync_and_stores_nothing(
        self, db, strava, rate_limits
    ):
        user = _linked(db)
        strava.on("GET", "/athlete", strava_factories.ok(strava_factories.athlete_payload(bikes=["b1"])))
        strava.on("GET", "/gear/b1", strava_factories.ok(strava_factories.gear_payload("b1", name=None)))

        with pytest.raises(core_exceptions.DependencyFailedError):
            strava_gear_service.get_user_gear(user.id, rate_limits)

        assert (_gear_of(user.id), _integrations(user.id).sync_gear) == ([], False)

    def test_a_token_strava_rejects_unlinks_the_account_and_stores_nothing(self, db, strava, rate_limits):
        user = _linked(db)
        strava.on("GET", "/athlete", strava_factories.refused(401))
        strava.on("POST", "/oauth/token", strava_factories.refused(400, resource="RefreshToken"))

        with pytest.raises(strava_client_service.StravaTokenRejectedError):
            strava_gear_service.get_user_gear(user.id, rate_limits)

        stored = _integrations(user.id)
        assert (stored.access_token, stored.revoked_at is not None, _gear_of(user.id)) == (None, True, [])

    def test_an_active_rate_limit_stops_the_sync_before_strava_is_called(self, db, strava, rate_limits):
        user = _linked(db)
        until = rate_limits.mark_rate_limited(strava_factories.CLIENT_ID)

        with pytest.raises(core_exceptions.TooManyRequestsError) as raised:
            strava_gear_service.get_user_gear(user.id, rate_limits)

        assert raised.value.retry_at == until
        assert strava.calls == []

    def test_a_429_marks_the_limit_and_refuses_with_when_it_clears(self, db, strava, rate_limits):
        user = _linked(db)
        strava.on("GET", "/athlete", strava_factories.rate_limited())

        with pytest.raises(core_exceptions.TooManyRequestsError) as raised:
            strava_gear_service.get_user_gear(user.id, rate_limits)

        assert raised.value.retry_at == rate_limits.rate_limited_until(strava_factories.CLIENT_ID)

    def test_strava_is_called_with_no_database_session_open(self, committed_sessions, strava, rate_limits):
        with committed_sessions() as db:
            user = _linked(db)
            db.commit()
        open_connections = []

        def watching(reply):
            def answer(_call):
                open_connections.append(core_database.engine.pool.checkedout())
                return reply

            return answer

        strava.on("GET", "/athlete", watching(strava_factories.ok(strava_factories.athlete_payload(bikes=["b1"]))))
        strava.on("GET", "/gear/b1", watching(strava_factories.ok(strava_factories.gear_payload("b1"))))

        strava_gear_service.get_user_gear(user.id, rate_limits)

        assert open_connections == [0, 0]

    def test_an_unlink_while_the_gear_is_fetched_stores_nothing_and_leaves_the_preference_off(
        self, committed_sessions, strava, rate_limits
    ):
        with committed_sessions() as db:
            user = _linked(db)
            db.commit()

        def unlink_meanwhile(_call):
            with committed_sessions() as db:
                strava_crud.unlink_strava_account(user.id, db)
                db.commit()
            return strava_factories.ok(strava_factories.gear_payload("b1"))

        strava.on("GET", "/athlete", strava_factories.ok(strava_factories.athlete_payload(bikes=["b1"])))
        strava.on("GET", "/gear/b1", unlink_meanwhile)

        assert strava_gear_service.get_user_gear(user.id, rate_limits) is False

        assert (_gear_of(user.id), _integrations(user.id).sync_gear) == ([], False)

    def test_an_unlink_while_the_gear_is_stored_deletes_it_once_the_sync_commits(
        self, committed_sessions, strava, rate_limits, monkeypatch
    ):
        with committed_sessions() as db:
            user = _linked(db)
            db.commit()
        strava.on("GET", "/athlete", strava_factories.ok(strava_factories.athlete_payload(bikes=["b1"])))
        strava.on("GET", "/gear/b1", strava_factories.ok(strava_factories.gear_payload("b1")))
        strava.on("POST", "/oauth/deauthorize", strava_factories.ok({}))

        sync, unlink = run_while_held(
            committed_sessions,
            monkeypatch,
            gears_integration,
            "create_multiple_gears",
            lambda _db: strava_gear_service.get_user_gear(user.id, rate_limits),
            lambda _db: strava_service.unlink_account(user.id, rate_limits),
        )

        assert (sync.error, unlink.error) == (None, None)
        assert (sync.result, unlink.result) == (True, True)
        stored = _integrations(user.id)
        assert (_gear_of(user.id), stored.access_token, stored.sync_gear) == ([], None, False)


class TestImportBikes:
    @pytest.fixture
    def user(self, db):
        return make_user(db)

    def test_the_listed_bikes_are_created_for_the_caller_and_audited_with_type_and_count(self, user, db):
        count = strava_gear_service.import_gear(
            _csv_saver(_bikes("Commuter,Trek,Domane", "Gravel,Canyon,Grail")), user.id, BIKE, db
        )

        assert (count.imported, count.skipped) == (2, 0)
        assert sorted((g.nickname, g.brand, g.model, g.gear_type) for g in _gear_of(user.id)) == [
            ("Commuter", "Trek", "Domane", BIKE),
            ("Gravel", "Canyon", "Grail", BIKE),
        ]
        (row,) = db.scalars(select(audit_models.AuditLog).where(audit_models.AuditLog.action_id == _GEAR_IMPORT)).all()
        assert (row.actor_id, row.target_owner_id, row.details) == (
            None,
            str(user.id),
            {"gear_type": "bikes", "count": 2, "skipped": 0},
        )

    def test_names_are_stripped_blank_brands_are_none_and_the_last_of_two_rows_with_one_name_wins(self, user, db):
        strava_gear_service.import_gear(
            _csv_saver(_bikes(" Road , Giant ,  Defy ", "Road,Trek,", "MTB,,", "  ,Giant,Anthem")), user.id, BIKE, db
        )

        assert sorted((g.nickname, g.brand, g.model) for g in _gear_of(user.id)) == [
            ("MTB", None, None),
            ("Road", "Trek", None),
        ]

    def test_a_file_listing_no_gear_creates_and_audits_nothing(self, user, db):
        count = strava_gear_service.import_gear(_csv_saver(_bikes()), user.id, BIKE, db)

        assert (count.imported, count.skipped) == (0, 0)
        assert _gear_of(user.id) == []
        assert (
            db.scalars(select(audit_models.AuditLog).where(audit_models.AuditLog.action_id == _GEAR_IMPORT)).all() == []
        )

    def test_a_re_upload_reports_the_bikes_it_did_not_create_as_skipped(self, user, db):
        content = _bikes("Commuter,Trek,Domane", "Gravel,Canyon,Grail")
        strava_gear_service.import_gear(_csv_saver(content), user.id, BIKE, db)

        again = strava_gear_service.import_gear(_csv_saver(content), user.id, BIKE, db)

        assert (again.imported, again.skipped) == (0, 2)
        assert len(_gear_of(user.id)) == 2
        rows = db.scalars(select(audit_models.AuditLog).where(audit_models.AuditLog.action_id == _GEAR_IMPORT)).all()
        # The upload that created nothing changed nothing, so only the first is audited.
        assert [(row.details["count"], row.details["skipped"]) for row in rows] == [(2, 0)]

    def test_a_partly_new_file_counts_what_was_created_and_what_was_not(self, user, db):
        gears_integration.create_multiple_gears([gear_payload("COMMUTER", user_id=user.id)], user.id, db)

        result = strava_gear_service.import_gear(
            _csv_saver(_bikes("Commuter,Trek,Domane", "Gravel,Canyon,Grail", "Gravel,Canyon,Other", ",Giant,Anthem")),
            user.id,
            BIKE,
            db,
        )

        # Commuter exists, the two Gravel rows are one bike, and the unnamed row has no name to store.
        assert (result.imported, result.skipped) == (1, 3)

    @pytest.mark.parametrize("content", [b"Name,Brand\nCommuter,Trek\n", _shoes("Pegasus,Nike,Peg")])
    def test_a_file_without_the_bike_columns_is_refused_and_not_audited(self, user, db, content):
        with pytest.raises(core_exceptions.InvalidInputError):
            strava_gear_service.import_gear(_csv_saver(content), user.id, BIKE, db)

        assert _gear_of(user.id) == []
        assert (
            db.scalars(select(audit_models.AuditLog).where(audit_models.AuditLog.action_id == _GEAR_IMPORT)).all() == []
        )

    def test_a_file_that_is_not_text_is_refused_as_bad_input(self, user, db):
        with pytest.raises(core_exceptions.InvalidInputError):
            strava_gear_service.import_gear(
                _csv_saver(b"Bike Name,Bike Brand,Bike Model\n\xff\xfe\x00\x81\n"), user.id, BIKE, db
            )

    @pytest.mark.parametrize(
        "content",
        [
            _bikes("Commuter,Trek"),
            _bikes("Commuter,Trek,Domane,extra"),
            ",".join(f"c{n}" for n in range(20_000)).encode() + b"\n" + b"x\n" * 100,
        ],
        ids=["short-row", "long-row", "wide-header"],
    )
    def test_a_file_whose_rows_do_not_match_its_header_is_refused_as_bad_input(self, user, db, content):
        with pytest.raises(core_exceptions.InvalidInputError):
            strava_gear_service.import_gear(_csv_saver(content), user.id, BIKE, db)

        assert _gear_of(user.id) == []

    def test_an_oversized_upload_is_refused(self, user, db):
        big = _bikes() + b"x," * strava_constants.GEAR_CSV_MAX_BYTES

        with pytest.raises(core_exceptions.PayloadTooLargeError):
            strava_gear_service.import_gear(_csv_saver(big), user.id, BIKE, db)

    @pytest.mark.parametrize("content", [_bikes("Commuter,Trek,Domane"), b"not a csv"])
    def test_the_temporary_file_is_removed_whether_or_not_the_file_is_accepted(self, user, db, content):
        seen: list[str] = []

        with contextlib.suppress(core_exceptions.InvalidInputError):
            strava_gear_service.import_gear(_csv_saver(content, seen), user.id, BIKE, db)

        assert len(seen) == 1
        assert not os.path.exists(seen[0])


class TestImportShoes:
    @pytest.fixture
    def user(self, db):
        return make_user(db)

    def test_the_listed_shoes_are_created_and_audited_as_shoes(self, user, db):
        count = strava_gear_service.import_gear(_csv_saver(_shoes(" Pegasus ,Nike, Peg 40 ")), user.id, SHOES, db)

        assert (count.imported, count.skipped) == (1, 0)
        (shoe,) = _gear_of(user.id)
        assert (shoe.nickname, shoe.brand, shoe.model, shoe.gear_type) == ("Pegasus", "Nike", "Peg 40", SHOES)
        (row,) = db.scalars(select(audit_models.AuditLog).where(audit_models.AuditLog.action_id == _GEAR_IMPORT)).all()
        assert row.details == {"gear_type": "shoes", "count": 1, "skipped": 0}

    def test_a_trailing_plus_in_a_shoe_name_is_kept(self, user, db):
        strava_gear_service.import_gear(_csv_saver(_shoes("Pegasus+ ,Nike,Peg")), user.id, SHOES, db)

        assert [g.nickname for g in _gear_of(user.id)] == ["Pegasus+"]

    def test_a_shoe_named_only_with_plus_signs_keeps_that_name(self, user, db):
        strava_gear_service.import_gear(_csv_saver(_shoes('"+ +",Nike,Peg')), user.id, SHOES, db)

        assert [g.nickname for g in _gear_of(user.id)] == ["+ +"]

    @pytest.mark.parametrize("blank", ["", "  "])
    def test_a_nameless_shoe_is_named_after_its_brand_and_model(self, user, db, blank):
        strava_gear_service.import_gear(_csv_saver(_shoes(f'"{blank}", Nike ,  Pegasus   40 ')), user.id, SHOES, db)

        assert [(g.nickname, g.brand, g.model) for g in _gear_of(user.id)] == [
            ("Nike Pegasus 40", "Nike", "Pegasus   40")
        ]

    @pytest.mark.parametrize(("brand", "model", "expected"), [("Nike", "", "Nike"), ("", "Peg", "Peg")])
    def test_a_nameless_shoe_with_only_a_brand_or_a_model_is_named_after_it(self, user, db, brand, model, expected):
        strava_gear_service.import_gear(_csv_saver(_shoes(f",{brand},{model}")), user.id, SHOES, db)

        assert [g.nickname for g in _gear_of(user.id)] == [expected]

    def test_nameless_shoes_with_one_brand_and_model_are_numbered(self, user, db):
        strava_gear_service.import_gear(
            _csv_saver(_shoes(",Nike,Peg", ",NIKE,peg", ",Nike,Peg", "Speed,Nike,Peg")), user.id, SHOES, db
        )

        assert sorted(g.nickname for g in _gear_of(user.id)) == ["NIKE peg (2)", "Nike Peg", "Nike Peg (3)", "Speed"]

    def test_importing_the_same_file_again_adds_no_nameless_shoe(self, user, db):
        content = _shoes(",Nike,Peg", ",Nike,Peg", ",,", ",,", "Speed,,")
        strava_gear_service.import_gear(_csv_saver(content), user.id, SHOES, db)
        stored = sorted(g.nickname for g in _gear_of(user.id))

        count = strava_gear_service.import_gear(_csv_saver(content), user.id, SHOES, db)

        assert (count.imported, count.skipped) == (0, 5)
        assert sorted(g.nickname for g in _gear_of(user.id)) == stored

    def test_a_nameless_shoe_named_as_gear_the_user_has_is_skipped_whatever_its_case(self, user, db):
        gears_integration.create_multiple_gears([gear_payload("nike peg", user_id=user.id)], user.id, db)

        count = strava_gear_service.import_gear(_csv_saver(_shoes(",Nike,Peg")), user.id, SHOES, db)

        assert (count.imported, count.skipped) == (0, 1)
        assert [g.nickname for g in _gear_of(user.id)] == ["nike peg"]

    def test_a_named_shoe_that_takes_the_name_a_nameless_one_would_leaves_that_one_numbered(self, user, db):
        strava_gear_service.import_gear(_csv_saver(_shoes(",Nike,Peg", "Nike Peg,Nike,Peg")), user.id, SHOES, db)

        assert sorted(g.nickname for g in _gear_of(user.id)) == ["Nike Peg", "Nike Peg (2)"]

    @pytest.mark.parametrize("blank", ["", "  "])
    def test_a_nameless_shoe_without_brand_and_model_gets_the_default_name(self, user, db, blank):
        strava_gear_service.import_gear(_csv_saver(_shoes(f'"{blank}",,')), user.id, SHOES, db)

        assert [g.nickname for g in _gear_of(user.id)] == ["Unnamed Shoe 1"]

    def test_default_names_avoid_the_named_shoes_of_the_file_and_each_other(self, user, db):
        strava_gear_service.import_gear(_csv_saver(_shoes(",,", ",,", "Unnamed Shoe 1,,")), user.id, SHOES, db)

        assert sorted(g.nickname for g in _gear_of(user.id)) == [
            "Unnamed Shoe 1",
            "Unnamed Shoe 2",
            "Unnamed Shoe 3",
        ]


_RUN = activity_constants.ActivityType.RUN
_VIRTUAL_RUN = activity_constants.ActivityType.VIRTUAL_RUN
_VIRTUAL_RIDE = activity_constants.ActivityType.VIRTUAL_RIDE
_MTB = activity_constants.ActivityType.MTB_RIDE
_GRAVEL = activity_constants.ActivityType.GRAVEL_RIDE


class TestImportDefaultGear:
    @pytest.fixture
    def user(self, db):
        return make_user(db)

    def test_a_bike_becomes_the_default_of_the_activity_types_its_row_lists(self, user, db):
        strava_gear_service.import_gear(
            _csv_saver(_bikes_with_sports("Commuter,Trek,Domane,Ride|Virtual Ride", "Dirt,Canyon,Grail,Gravel Ride")),
            user.id,
            BIKE,
            db,
        )

        defaults, _ = _defaults_of(user.id)
        assert defaults == {
            activity_constants.ActivityType.RIDE: {"Commuter"},
            _VIRTUAL_RIDE: {"Commuter"},
            _GRAVEL: {"Dirt"},
        }

    def test_shoes_become_the_default_of_the_run_types_their_row_lists(self, user, db):
        strava_gear_service.import_gear(
            _csv_saver(_shoes_with_sports("Pegasus,Nike,Peg,Run|Virtual Run|Trail Run")), user.id, SHOES, db
        )

        defaults, _ = _defaults_of(user.id)
        assert defaults == {
            _RUN: {"Pegasus"},
            _VIRTUAL_RUN: {"Pegasus"},
            activity_constants.ActivityType.TRAIL_RUN: {"Pegasus"},
        }

    def test_a_nameless_shoe_claims_under_the_name_it_was_given(self, user, db):
        strava_gear_service.import_gear(_csv_saver(_shoes_with_sports(",Nike,Peg,Run")), user.id, SHOES, db)

        assert _defaults_of(user.id)[0] == {_RUN: {"Nike Peg"}}

    def test_a_file_without_the_sport_column_sets_no_default(self, user, db):
        strava_gear_service.import_gear(_csv_saver(_bikes("Commuter,Trek,Domane")), user.id, BIKE, db)

        assert _defaults_of(user.id)[0] == {}

    def test_an_existing_default_of_the_gear_type_is_never_overwritten(self, user, db):
        old = gears_integration.create_multiple_gears([gear_payload("Old", user_id=user.id)], user.id, db)
        assert len(old) == 1
        (old_gear,) = gears_integration.get_gear_user(user.id, db)
        with core_database.SessionLocal() as other_db:
            users_default_gear_integration.fill_default_gear(
                [(activity_constants.ActivityType.RIDE, old_gear.id)], user.id, other_db
            )
            other_db.commit()

        strava_gear_service.import_gear(
            _csv_saver(_bikes_with_sports("New,Trek,Domane,Ride|Virtual Ride")), user.id, BIKE, db
        )

        defaults, _ = _defaults_of(user.id)
        assert defaults == {activity_constants.ActivityType.RIDE: {"Old"}, _VIRTUAL_RIDE: {"New"}}

    def test_a_bike_already_in_the_account_gets_the_defaults_its_row_lists(self, user, db):
        gears_integration.create_multiple_gears([gear_payload("COMMUTER", user_id=user.id)], user.id, db)

        result = strava_gear_service.import_gear(
            _csv_saver(_bikes_with_sports("Commuter,Trek,Domane,Ride")), user.id, BIKE, db
        )

        assert (result.imported, result.skipped) == (0, 1)
        assert _defaults_of(user.id)[0] == {activity_constants.ActivityType.RIDE: {"COMMUTER"}}

    def test_two_bikes_claiming_one_activity_type_leave_it_empty_and_the_rest_set(self, user, db):
        strava_gear_service.import_gear(
            _csv_saver(_bikes_with_sports("A,,,Ride|Virtual Ride", "B,,,Ride|Gravel Ride")), user.id, BIKE, db
        )

        defaults, _ = _defaults_of(user.id)
        assert defaults == {_VIRTUAL_RIDE: {"A"}, _GRAVEL: {"B"}}

    def test_two_rows_naming_one_bike_do_not_make_its_claim_ambiguous(self, user, db):
        strava_gear_service.import_gear(
            _csv_saver(_bikes_with_sports("A,,,Ride", "a,,,Ride|Gravel Ride")), user.id, BIKE, db
        )

        assert _defaults_of(user.id)[0] == {
            activity_constants.ActivityType.RIDE: {"A"},
            _GRAVEL: {"A"},
        }

    def test_an_unknown_sport_is_ignored_and_the_known_ones_still_set(self, user, db):
        strava_gear_service.import_gear(
            _csv_saver(_bikes_with_sports("A,,,Underwater Basket Weaving|Mountain Bike Ride||")), user.id, BIKE, db
        )

        assert _defaults_of(user.id)[0] == {_MTB: {"A"}}

    def test_an_activity_type_that_does_not_take_the_gear_type_is_ignored(self, user, db):
        strava_gear_service.import_gear(_csv_saver(_shoes_with_sports("Pegasus,Nike,Peg,Ride|Run")), user.id, SHOES, db)

        assert _defaults_of(user.id)[0] == {_RUN: {"Pegasus"}}

    def test_a_re_upload_adds_nothing_and_leaves_the_version(self, user, db):
        content = _bikes_with_sports("Commuter,Trek,Domane,Ride|Virtual Ride")
        strava_gear_service.import_gear(_csv_saver(content), user.id, BIKE, db)
        before = _defaults_of(user.id)

        strava_gear_service.import_gear(_csv_saver(content), user.id, BIKE, db)

        assert _defaults_of(user.id) == before

    def test_the_version_moves_once_when_defaults_are_added(self, user, db):
        _, before = _defaults_of(user.id)

        strava_gear_service.import_gear(_csv_saver(_bikes_with_sports("A,,,Ride|Gravel Ride")), user.id, BIKE, db)

        assert _defaults_of(user.id)[1] == before + 1

    def test_the_import_stages_no_audit_row_of_its_own_for_defaults(self, user, db):
        strava_gear_service.import_gear(_csv_saver(_bikes_with_sports("A,,,Ride")), user.id, BIKE, db)

        rows = db.scalars(select(audit_models.AuditLog)).all()
        assert [row.action_id for row in rows] == [_GEAR_IMPORT]


class TestIsUnnamedShoe:
    def _shoe(self, nickname: str, gear_type=SHOES):
        return gears_schema.GearRead.model_construct(nickname=nickname, gear_type=gear_type)

    @pytest.mark.parametrize("nickname", ["Unnamed Shoe 1", "Unnamed Shoe 42"])
    def test_a_shoe_already_named_with_the_default_name_is_still_recognised(self, nickname):
        assert strava_gear_service.is_unnamed_shoe(self._shoe(nickname))

    @pytest.mark.parametrize("nickname", ["Nike Peg", "Nike Peg (2)", "Unnamed Shoe", "Unnamed Shoe x"])
    def test_a_shoe_named_after_its_brand_and_model_is_not_one(self, nickname):
        assert not strava_gear_service.is_unnamed_shoe(self._shoe(nickname))

    def test_a_bike_with_the_default_name_is_not_one(self):
        assert not strava_gear_service.is_unnamed_shoe(self._shoe("Unnamed Shoe 1", BIKE))


class TestImportComponents:
    @pytest.fixture
    def user(self, db):
        return make_user(db)

    @pytest.fixture
    def bike(self, db, user):
        gears_integration.create_multiple_gears([gear_payload("Road Bike", user_id=user.id)], user.id, db)
        db.commit()
        return _gear_of(user.id)[0]

    def test_every_strava_type_maps_to_a_type_the_catalogue_has(self):
        mapped = set(STRAVA_COMPONENT_TYPES.values())

        assert mapped <= set(gear_components_constants.BIKE_COMPONENT_TYPES)
        assert len(mapped) == len(STRAVA_COMPONENT_TYPES)

    @pytest.mark.parametrize(("strava_name", "endurain_type"), STRAVA_COMPONENT_TYPES.items())
    def test_each_strava_component_type_becomes_its_endurain_type(self, user, bike, db, strava_name, endurain_type):
        result = strava_gear_service.import_components(
            _csv_saver(_components(f"Road Bike,{strava_name},Shimano,XT")), user.id, db
        )

        assert (result.imported, result.skipped) == (1, 0)
        (component,) = _components_of(user.id)
        assert (component.gear_id, component.type, component.brand, component.model, component.active) == (
            bike.id,
            endurain_type,
            "Shimano",
            "XT",
            True,
        )

    def test_types_are_matched_whatever_their_case_and_spacing_and_cells_are_stripped(self, user, bike, db):
        result = strava_gear_service.import_components(
            _csv_saver(_components("  road   BIKE ,  front  brake PADS , Shimano ,  Ultegra ")), user.id, db
        )

        assert result.imported == 1
        (component,) = _components_of(user.id)
        assert (component.type, component.brand, component.model) == ("front_break_pads", "Shimano", "Ultegra")

    def test_a_component_without_brand_and_model_is_imported(self, user, bike, db):
        result = strava_gear_service.import_components(_csv_saver(_components("Road Bike,Frame,,")), user.id, db)

        assert result.imported == 1
        assert [(c.type, c.brand, c.model) for c in _components_of(user.id)] == [("frame", "", "")]

    def test_a_component_is_dated_today_as_the_file_has_no_purchase_date(self, user, bike, db):
        strava_gear_service.import_components(_csv_saver(_components("Road Bike,Chain,KMC,X11")), user.id, db)

        (component,) = _components_of(user.id)
        assert (component.purchase_date, component.retired_date) == (date.today(), None)

    def test_a_type_strava_has_and_endurain_does_not_is_skipped_and_counted(self, user, bike, db):
        result = strava_gear_service.import_components(
            _csv_saver(_components("Road Bike,Flux Capacitor,X,Y", "Road Bike,,X,Y", "Road Bike,Chain,KMC,X11")),
            user.id,
            db,
        )

        assert (result.imported, result.skipped) == (1, 2)
        assert [c.type for c in _components_of(user.id)] == ["chain"]

    def test_a_bike_the_user_does_not_have_is_skipped_and_counted(self, user, bike, db):
        result = strava_gear_service.import_components(
            _csv_saver(_components("Gravel,Chain,KMC,X11", ",Chain,KMC,X11", "Road Bike,Chain,KMC,X11")), user.id, db
        )

        assert (result.imported, result.skipped) == (1, 2)
        assert [c.gear_id for c in _components_of(user.id)] == [bike.id]

    def test_shoes_are_not_a_bike_for_a_component(self, user, db):
        gears_integration.create_multiple_gears(
            [gear_payload("Pegasus", user_id=user.id, gear_type=SHOES)], user.id, db
        )

        result = strava_gear_service.import_components(_csv_saver(_components("Pegasus,Chain,KMC,X11")), user.id, db)

        assert (result.imported, result.skipped) == (0, 1)

    def test_a_bike_name_two_bikes_answer_to_is_skipped_and_counted(self, user, db):
        gears_integration.create_multiple_gears(
            [gear_payload("Road Bike", user_id=user.id), gear_payload("Road  Bike", user_id=user.id)], user.id, db
        )

        result = strava_gear_service.import_components(_csv_saver(_components("road bike,Chain,KMC,X11")), user.id, db)

        assert (result.imported, result.skipped) == (0, 1)
        assert _components_of(user.id) == []

    def test_components_go_to_the_bike_their_row_names(self, user, bike, db):
        gears_integration.create_multiple_gears([gear_payload("Gravel", user_id=user.id)], user.id, db)

        strava_gear_service.import_components(
            _csv_saver(_components("Road Bike,Chain,KMC,X11", "Gravel,Chain,KMC,X11")), user.id, db
        )

        gravel = next(g for g in _gear_of(user.id) if g.nickname == "Gravel")
        assert sorted(c.gear_id for c in _components_of(user.id)) == sorted([bike.id, gravel.id])

    def test_a_second_upload_creates_nothing_and_skips_every_row(self, user, bike, db):
        content = _components("Road Bike,Chain,KMC,X11", "Road Bike,Saddle,Fizik,Aliante")
        strava_gear_service.import_components(_csv_saver(content), user.id, db)

        again = strava_gear_service.import_components(_csv_saver(content), user.id, db)

        assert (again.imported, again.skipped) == (0, 2)
        assert len(_components_of(user.id)) == 2

    def test_a_row_equal_to_an_existing_component_or_an_earlier_row_is_skipped_ignoring_case(self, user, bike, db):
        strava_gear_service.import_components(_csv_saver(_components("Road Bike,Chain,KMC,X11")), user.id, db)

        result = strava_gear_service.import_components(
            _csv_saver(
                _components(
                    "Road Bike,Chain,kmc,x11",
                    "Road Bike,Chain,KMC,X12",
                    "Road Bike,Chain,KMC,x12",
                    "Road Bike,Chain,A,B",
                )
            ),
            user.id,
            db,
        )

        assert (result.imported, result.skipped) == (2, 2)
        assert len(_components_of(user.id)) == 3

    def test_a_cell_too_long_to_store_skips_its_row(self, user, bike, db):
        result = strava_gear_service.import_components(
            _csv_saver(_components(f"Road Bike,Chain,{'x' * 251},X11", "Road Bike,Chain,KMC,X11")), user.id, db
        )

        assert (result.imported, result.skipped) == (1, 1)

    def test_the_import_is_audited_with_the_counts_and_no_name(self, user, bike, db):
        strava_gear_service.import_components(
            _csv_saver(_components("Road Bike,Chain,KMC,X11", "Gravel,Chain,KMC,X11")), user.id, db
        )

        (row,) = db.scalars(
            select(audit_models.AuditLog).where(audit_models.AuditLog.action_id == _COMPONENTS_IMPORT)
        ).all()
        assert (row.actor_id, row.target_owner_id, row.details) == (
            None,
            str(user.id),
            {"count": 1, "skipped": 1},
        )

    def test_a_file_listing_nothing_creates_and_audits_nothing(self, user, db):
        result = strava_gear_service.import_components(_csv_saver(_components()), user.id, db)

        assert (result.imported, result.skipped) == (0, 0)
        assert (
            db.scalars(select(audit_models.AuditLog).where(audit_models.AuditLog.action_id == _COMPONENTS_IMPORT)).all()
            == []
        )

    @pytest.mark.parametrize(
        "content",
        [
            b"Bike Name,Component Type\nRoad Bike,Chain\n",
            _bikes("Road Bike,Trek,Domane"),
            b"Bike Name,Component Type,Component Brand,Component Model\nRoad Bike,Chain\n",
            b"Bike Name,Component Type,Component Brand,Component Model\n\xff\xfe\x00\x81\n",
        ],
        ids=["missing-columns", "bikes-file", "short-row", "not-text"],
    )
    def test_a_file_that_is_not_a_components_file_is_refused_and_not_audited(self, user, bike, db, content):
        with pytest.raises(core_exceptions.InvalidInputError):
            strava_gear_service.import_components(_csv_saver(content), user.id, db)

        assert _components_of(user.id) == []
        assert (
            db.scalars(select(audit_models.AuditLog).where(audit_models.AuditLog.action_id == _COMPONENTS_IMPORT)).all()
            == []
        )

    def test_an_oversized_upload_is_refused(self, user, db):
        big = _components() + b"x," * strava_constants.GEAR_CSV_MAX_BYTES

        with pytest.raises(core_exceptions.PayloadTooLargeError):
            strava_gear_service.import_components(_csv_saver(big), user.id, db)

    @pytest.mark.parametrize("content", [_components("Road Bike,Chain,KMC,X11"), b"not a csv"])
    def test_the_temporary_file_is_removed_whether_or_not_the_file_is_accepted(self, user, bike, db, content):
        seen: list[str] = []

        with contextlib.suppress(core_exceptions.InvalidInputError):
            strava_gear_service.import_components(_csv_saver(content, seen), user.id, db)

        assert len(seen) == 1
        assert not os.path.exists(seen[0])
