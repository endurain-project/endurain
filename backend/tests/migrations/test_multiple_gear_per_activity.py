"""The multiple gear revision moves the gear of activities and of default gear settings to their own tables, keeping
every gear, and its downgrade puts one gear back on each."""

import uuid

import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = alembic_chain.V0_22_HEAD
_REVISION = "5e8b2c7d1f40"
_USER = uuid.UUID("00000000-0000-0000-0000-000000000001")
_RUN, _WALK, _INDOOR_WALK, _RIDE = 1, 11, 31, 4
#: The activity types each default gear column sets once the upgrade turns it into rows.
_COLUMN_ACTIVITY_TYPES: dict[str, tuple[int, ...]] = {
    "run_gear_id": (1,),
    "trail_run_gear_id": (2,),
    "virtual_run_gear_id": (3,),
    "ride_gear_id": (4,),
    "gravel_ride_gear_id": (5,),
    "mtb_ride_gear_id": (6,),
    "virtual_ride_gear_id": (7,),
    "ows_gear_id": (9,),
    "walk_gear_id": (11, 31),
    "hike_gear_id": (12,),
    "alpine_ski_gear_id": (15,),
    "nordic_ski_gear_id": (16,),
    "snowboard_gear_id": (17,),
    "tennis_gear_id": (21,),
    "windsurf_gear_id": (30,),
}


def _insert_user(engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, name, username, email, preferred_language, email_verified, "
                "pending_admin_approval, active, gender, access_type, first_day_of_week, units, currency) "
                "VALUES (:id, 'Ada', 'ada', 'ada@example.com', 'us', true, false, "
                "true, 'female', 'regular', 'monday', 'metric', 'euro')"
            ).bindparams(id=_USER)
        )


def _insert_gear(engine, nickname: str, gear_type: int) -> uuid.UUID:
    gear_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO gear (id, user_id, nickname, gear_type, acquired_on, initial_distance, active) "
                "VALUES (:id, :user_id, :nickname, :gear_type, current_date, 0, true)"
            ).bindparams(id=gear_id, user_id=_USER, nickname=nickname, gear_type=gear_type)
        )
    return gear_id


def _insert_activity(engine, activity_type: int, gear_id: uuid.UUID | None) -> uuid.UUID:
    activity_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO activities (id, user_id, distance, activity_type, start_time, end_time, created_at, "
                "visibility, total_elapsed_time, total_timer_time, hide_start_time, hide_location, hide_map, hide_hr, "
                "hide_power, hide_cadence, hide_elevation, hide_speed, hide_pace, hide_laps, hide_workout_sets_steps, "
                "hide_gear, hide_calories, is_hidden, gear_id) VALUES (:id, :user_id, 0, :type, now(), now(), now(), "
                "0, 0, 0, false, false, false, false, false, false, false, false, false, false, false, false, false, "
                "false, :gear_id)"
            ).bindparams(id=activity_id, user_id=_USER, type=activity_type, gear_id=gear_id)
        )
    return activity_id


def _insert_default_gear(
    engine, *, run: uuid.UUID | None = None, walk: uuid.UUID | None = None, ride: uuid.UUID | None = None
) -> uuid.UUID:
    default_gear_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users_default_gear (id, user_id, version, run_gear_id, walk_gear_id, ride_gear_id) "
                "VALUES (:id, :user_id, 3, :run, :walk, :ride)"
            ).bindparams(id=default_gear_id, user_id=_USER, run=run, walk=walk, ride=ride)
        )
    return default_gear_id


def _rows(engine, sql: str) -> set[tuple]:
    with engine.connect() as connection:
        return {tuple(row) for row in connection.execute(sa.text(sql))}


def test_the_upgrade_keeps_the_gear_of_every_activity_as_its_one_row(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db)
    shoes = _insert_gear(upgrade_db, "Shoes", 2)
    with_gear = _insert_activity(upgrade_db, _RUN, shoes)
    _insert_activity(upgrade_db, _RUN, None)

    alembic_chain.finish_v0_22_data_migrations(upgrade_db)
    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _rows(upgrade_db, "SELECT activity_id, gear_id FROM activity_gears") == {(with_gear, shoes)}
    assert "gear_id" not in {column["name"] for column in sa.inspect(upgrade_db).get_columns("activities")}


def test_the_upgrade_stamps_the_activities_with_gear_so_a_sync_sends_them_again(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db)
    shoes = _insert_gear(upgrade_db, "Shoes", 2)
    with_gear = _insert_activity(upgrade_db, _RUN, shoes)
    _insert_activity(upgrade_db, _RUN, None)
    with upgrade_db.begin() as connection:
        connection.execute(sa.text("UPDATE activities SET updated_at = '2026-01-01T00:00:00Z'"))

    alembic_chain.finish_v0_22_data_migrations(upgrade_db)
    alembic_chain.upgrade(upgrade_db, _REVISION)

    stamped = _rows(upgrade_db, "SELECT id, version FROM activities WHERE updated_at > '2026-01-01T00:00:00Z'")
    assert {activity_id for activity_id, _ in stamped} == {with_gear}
    assert _rows(upgrade_db, "SELECT version FROM activities") == {(1,)}


def test_the_upgrade_turns_each_default_gear_column_into_a_row_and_keeps_the_version(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db)
    shoes = _insert_gear(upgrade_db, "Shoes", 2)
    bike = _insert_gear(upgrade_db, "Bike", 1)
    default_gear_id = _insert_default_gear(upgrade_db, run=shoes, walk=shoes, ride=bike)

    alembic_chain.finish_v0_22_data_migrations(upgrade_db)
    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _rows(upgrade_db, "SELECT default_gear_id, activity_type, gear_id FROM users_default_gear_assignments") == {
        (default_gear_id, _RUN, shoes),
        (default_gear_id, _WALK, shoes),
        (default_gear_id, _INDOOR_WALK, shoes),
        (default_gear_id, _RIDE, bike),
    }
    assert _rows(upgrade_db, "SELECT version FROM users_default_gear") == {(3,)}


def _set_garmin_gear_id(engine, activity_id: uuid.UUID, garmin_gear_id: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            sa.text("UPDATE activities SET garminconnect_gear_id = :garmin WHERE id = :id").bindparams(
                garmin=garmin_gear_id, id=activity_id
            )
        )


def test_the_upgrade_turns_the_garmin_gear_id_into_a_list_and_stamps_the_activity(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db)
    with_garmin_gear = _insert_activity(upgrade_db, _RUN, None)
    without = _insert_activity(upgrade_db, _RUN, None)
    with upgrade_db.begin() as connection:
        connection.execute(sa.text("UPDATE activities SET updated_at = '2026-01-01T00:00:00Z'"))
    _set_garmin_gear_id(upgrade_db, with_garmin_gear, "g-1")

    alembic_chain.finish_v0_22_data_migrations(upgrade_db)
    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _rows(upgrade_db, "SELECT id, array_to_string(garminconnect_gear_ids, ',') FROM activities") == {
        (with_garmin_gear, "g-1"),
        (without, ""),
    }
    assert _rows(upgrade_db, "SELECT id FROM activities WHERE updated_at > '2026-01-01T00:00:00Z'") == {
        (with_garmin_gear,)
    }


def test_the_downgrade_puts_the_first_garmin_gear_id_back(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db)
    activity_id = _insert_activity(upgrade_db, _RUN, None)
    alembic_chain.finish_v0_22_data_migrations(upgrade_db)
    alembic_chain.upgrade(upgrade_db, _REVISION)
    with upgrade_db.begin() as connection:
        connection.execute(sa.text("UPDATE activities SET garminconnect_gear_ids = ARRAY['g-1', 'g-2']"))

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _rows(upgrade_db, "SELECT id, garminconnect_gear_id FROM activities") == {(activity_id, "g-1")}


def _assign(engine, activity_id: uuid.UUID, default_gear_id: uuid.UUID, gear_id: uuid.UUID) -> None:
    """Give an activity, and the run default of a user, one more gear."""
    with engine.begin() as connection:
        connection.execute(
            sa.text("INSERT INTO activity_gears (activity_id, gear_id) VALUES (:activity_id, :gear_id)").bindparams(
                activity_id=activity_id, gear_id=gear_id
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO users_default_gear_assignments (id, default_gear_id, activity_type, gear_id) "
                "VALUES (gen_random_uuid(), :default_gear_id, :activity_type, :gear_id)"
            ).bindparams(default_gear_id=default_gear_id, activity_type=_RUN, gear_id=gear_id)
        )


def test_the_downgrade_deletes_the_gear_of_types_v0_22_cannot_read_and_keeps_the_rest(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db)
    shoes = _insert_gear(upgrade_db, "Shoes", 2)
    activity_id = _insert_activity(upgrade_db, _RUN, shoes)
    default_gear_id = _insert_default_gear(upgrade_db, run=shoes)
    alembic_chain.finish_v0_22_data_migrations(upgrade_db)
    alembic_chain.upgrade(upgrade_db, _REVISION)
    for nickname, gear_type in (("Treadmill", 9), ("Bike trainer", 10)):
        _assign(upgrade_db, activity_id, default_gear_id, _insert_gear(upgrade_db, nickname, gear_type))

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _rows(upgrade_db, "SELECT id, gear_type FROM gear") == {(shoes, 2)}
    assert _rows(upgrade_db, "SELECT gear_id FROM activities") == {(shoes,)}
    assert _rows(upgrade_db, "SELECT run_gear_id FROM users_default_gear") == {(shoes,)}


def test_the_downgrade_puts_the_gear_with_the_lowest_id_back(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db)
    shoes = _insert_gear(upgrade_db, "Shoes", 2)
    activity_id = _insert_activity(upgrade_db, _RUN, shoes)
    default_gear_id = _insert_default_gear(upgrade_db, run=shoes)
    alembic_chain.finish_v0_22_data_migrations(upgrade_db)
    alembic_chain.upgrade(upgrade_db, _REVISION)
    other = _insert_gear(upgrade_db, "Other shoes", 2)
    _assign(upgrade_db, activity_id, default_gear_id, other)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _rows(upgrade_db, "SELECT gear_id FROM activities") == {(min(shoes, other),)}
    assert _rows(upgrade_db, "SELECT run_gear_id, walk_gear_id FROM users_default_gear") == {(min(shoes, other), None)}
    assert not {"activity_gears", "users_default_gear_assignments"} & set(sa.inspect(upgrade_db).get_table_names())


def test_the_upgrade_maps_every_default_gear_column_to_its_activity_types(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db)
    gear_by_column = {column: _insert_gear(upgrade_db, column, 2) for column in _COLUMN_ACTIVITY_TYPES}
    default_gear_id = uuid.uuid4()
    with upgrade_db.begin() as connection:
        default_gear = sa.table(
            "users_default_gear",
            sa.column("id", sa.Uuid()),
            sa.column("user_id", sa.Uuid()),
            sa.column("version", sa.Integer()),
            *(sa.column(column, sa.Uuid()) for column in gear_by_column),
        )
        connection.execute(
            sa.insert(default_gear).values(id=default_gear_id, user_id=_USER, version=1, **gear_by_column)
        )

    alembic_chain.finish_v0_22_data_migrations(upgrade_db)
    alembic_chain.upgrade(upgrade_db, _REVISION)

    assert _rows(upgrade_db, "SELECT default_gear_id, activity_type, gear_id FROM users_default_gear_assignments") == {
        (default_gear_id, activity_type, gear_by_column[column])
        for column, activity_types in _COLUMN_ACTIVITY_TYPES.items()
        for activity_type in activity_types
    }


def test_the_downgrade_puts_an_indoor_walk_default_back_in_the_walk_column_when_walk_has_none(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db)
    default_gear_id = _insert_default_gear(upgrade_db)
    alembic_chain.finish_v0_22_data_migrations(upgrade_db)
    alembic_chain.upgrade(upgrade_db, _REVISION)
    shoes = _insert_gear(upgrade_db, "Shoes", 2)
    with upgrade_db.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users_default_gear_assignments (id, default_gear_id, activity_type, gear_id) "
                "VALUES (gen_random_uuid(), :default_gear_id, :activity_type, :gear_id)"
            ).bindparams(default_gear_id=default_gear_id, activity_type=_INDOOR_WALK, gear_id=shoes)
        )

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _rows(upgrade_db, "SELECT walk_gear_id FROM users_default_gear") == {(shoes,)}


def test_the_downgrade_prefers_the_walk_default_over_the_indoor_walk_one(upgrade_db):
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    _insert_user(upgrade_db)
    walking_shoes = _insert_gear(upgrade_db, "Walking shoes", 2)
    indoor_shoes = _insert_gear(upgrade_db, "Indoor shoes", 2)
    default_gear_id = _insert_default_gear(upgrade_db, walk=walking_shoes)
    alembic_chain.finish_v0_22_data_migrations(upgrade_db)
    alembic_chain.upgrade(upgrade_db, _REVISION)
    with upgrade_db.begin() as connection:
        connection.execute(
            sa.text(
                "UPDATE users_default_gear_assignments SET gear_id = :gear_id "
                "WHERE default_gear_id = :default_gear_id AND activity_type = :activity_type"
            ).bindparams(gear_id=indoor_shoes, default_gear_id=default_gear_id, activity_type=_INDOOR_WALK)
        )

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    assert _rows(upgrade_db, "SELECT walk_gear_id FROM users_default_gear") == {(walking_shoes,)}
