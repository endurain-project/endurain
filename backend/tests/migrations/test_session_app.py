"""The session-app revision names the app of the sessions that tell it and leaves the others unknown."""

import uuid

import pytest
import sqlalchemy as sa

from tests._helpers import alembic_chain

_PREVIOUS_HEAD = "b27d5e90c6a3"
_REVISION = "d41c7a9e5f20"

_SESSIONS = {
    ("web", None): "com.endurain.web",
    ("mobile", None): None,
    ("mobile", "com.endurain.endurain:/auth/sso/callback"): "com.endurain.endurain",
    ("mobile", "Org.Example.App:/callback"): "org.example.app",
    ("mobile", "nodomain.freeyourgadget.gadgetbridge.nightly://endurain/oauth/callback"): (
        "nodomain.freeyourgadget.gadgetbridge.nightly"
    ),
    ("mobile", "myapp:/callback"): None,
    ("mobile", "https://app.example.org/callback"): None,
}


def _insert(connection: sa.Connection, table_name: str, **values: object) -> None:
    """Insert a row, filling every other required column that has no default with a value of its type."""
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    for column in table.columns:
        if column.name in values or column.nullable or column.server_default is not None:
            continue
        kind = column.type
        if isinstance(kind, sa.Boolean):
            values[column.name] = False
        elif isinstance(kind, (sa.Integer, sa.Numeric)):
            values[column.name] = 1
        elif isinstance(kind, sa.DateTime):
            values[column.name] = sa.func.now()
        elif isinstance(kind, sa.Uuid):
            values[column.name] = uuid.uuid4()
        elif isinstance(kind, sa.JSON):
            values[column.name] = []
        else:
            values[column.name] = "x"
    connection.execute(table.insert().values(**values))


@pytest.fixture
def user_id(upgrade_db) -> uuid.UUID:
    """A user on the schema before the revision."""
    alembic_chain.upgrade(upgrade_db, _PREVIOUS_HEAD)
    owner = uuid.uuid4()
    with upgrade_db.begin() as connection:
        _insert(connection, "users", id=owner, username="owner", email="owner@example.com", access_type="regular")
    return owner


def test_the_upgrade_names_the_app_of_web_and_custom_scheme_sessions(upgrade_db, user_id):
    with upgrade_db.begin() as connection:
        for client_type, address in _SESSIONS:
            _insert(connection, "users_sessions", user_id=user_id, client_type=client_type, app_redirect_uri=address)

    alembic_chain.upgrade(upgrade_db, _REVISION)

    with upgrade_db.connect() as connection:
        rows = connection.execute(
            sa.text("SELECT client_type, app_redirect_uri, app_id, app_name FROM users_sessions")
        ).all()
    assert {(row.client_type, row.app_redirect_uri): row.app_id for row in rows} == _SESSIONS
    assert {row.app_name for row in rows} == {None}


def test_the_downgrade_drops_the_columns(upgrade_db, user_id):
    alembic_chain.upgrade(upgrade_db, _REVISION)

    alembic_chain.downgrade(upgrade_db, _PREVIOUS_HEAD)

    columns = {column["name"] for column in sa.inspect(upgrade_db).get_columns("users_sessions")}
    assert not columns & {"app_id", "app_name"}
