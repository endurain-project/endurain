"""The default gear routes: the user's own settings with their version, and edits."""

import pytest

import core.config as core_config
import modules.users.users_default_gear.crud as crud
from tests._factories.gears import make_gear
from tests._factories.ingestion import default_gear_of
from tests._factories.users import make_user

_URL = f"{core_config.ROOT_PATH}/profile/default-gear"


@pytest.fixture
def me(sign_in, committed_sessions):
    with committed_sessions() as db:
        user = make_user(db)
        db.commit()
    return sign_in(user)


def _stored(committed_sessions, user_id):
    with committed_sessions() as db:
        return crud.get_user_default_gear_by_user_id(user_id, db)


class TestRead:
    def test_the_settings_come_with_their_version_as_an_etag(self, me):
        response = me.client.get(_URL)

        assert response.status_code == 200
        assert response.headers["ETag"] == '"1"'
        assert response.json()["user_id"] == str(me.user.id)
        assert response.json()["assignments"] == []


class TestEdit:
    def test_gear_is_assigned_and_the_new_version_is_returned(self, me, committed_sessions):
        with committed_sessions() as db:
            shoes = make_gear(db, me.user.id, nickname="Shoes", gear_type="shoes")
            treadmill = make_gear(db, me.user.id, nickname="Treadmill", gear_type="treadmill")
            db.commit()
        body = {"assignments": [{"activity_type": "treadmill_run", "gear_ids": [str(shoes.id), str(treadmill.id)]}]}

        response = me.client.patch(_URL, json=body, headers={"If-Match": '"1"'})

        assert response.status_code == 200
        assert response.headers["ETag"] == '"2"'
        expected = [{"activity_type": "treadmill_run", "gear_ids": sorted([str(shoes.id), str(treadmill.id)])}]
        assert response.json()["assignments"] == expected
        stored = _stored(committed_sessions, me.user.id)
        assert stored is not None
        assert default_gear_of(stored) == {"treadmill_run": sorted([shoes.id, treadmill.id])}

    def test_a_gear_of_another_user_is_not_found_and_nothing_changes(self, me, committed_sessions):
        with committed_sessions() as db:
            stranger = make_user(db)
            foreign = make_gear(db, stranger.id, gear_type="shoes")
            db.commit()
        body = {"assignments": [{"activity_type": "run", "gear_ids": [str(foreign.id)]}]}

        response = me.client.patch(_URL, json=body, headers={"If-Match": '"1"'})

        assert response.status_code == 404
        stored = _stored(committed_sessions, me.user.id)
        assert stored is not None
        assert (stored.assignments, stored.version) == ([], 1)

    def test_a_gear_the_activity_type_does_not_take_is_400_and_nothing_changes(self, me, committed_sessions):
        with committed_sessions() as db:
            treadmill = make_gear(db, me.user.id, gear_type="treadmill")
            db.commit()
        body = {"assignments": [{"activity_type": "run", "gear_ids": [str(treadmill.id)]}]}

        response = me.client.patch(_URL, json=body, headers={"If-Match": '"1"'})

        assert response.status_code == 400
        stored = _stored(committed_sessions, me.user.id)
        assert stored is not None
        assert (stored.assignments, stored.version) == ([], 1)

    def test_a_stale_version_is_refused(self, me, committed_sessions):
        response = me.client.patch(_URL, json={"assignments": []}, headers={"If-Match": '"5"'})

        assert response.status_code == 412
