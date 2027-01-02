"""Whether an activity was a race: true, false or not said, set by the owner, read by whoever can see the activity."""

import uuid

import pytest

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.events as activity_events
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity.models as activity_models
import modules.activities.activity.schema as activity_schema
import modules.activities.activity.service as activity_service
from tests._factories.activities import make_activity, make_multisport, make_parsed_activity
from tests._factories.followers import make_follow
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import make_user

_URL = f"{core_config.ROOT_PATH}/activities"
_USERS = f"{core_config.ROOT_PATH}/users"
_PUBLIC_URL = f"{core_config.ROOT_PATH}/public/activities"
_Visibility = activity_constants.ActivityVisibility
_ANSWERS = [True, False, None]


def _stored(committed_sessions, activity_id) -> tuple[bool | None, int]:
    """The marker and the version of the stored row."""
    with committed_sessions() as db:
        row = db.get(activity_models.Activity, activity_id)
        return row.is_race, row.version


def _patch(client, activity_id, body, *, if_match='"1"'):
    headers = {} if if_match is None else {"If-Match": if_match}
    return client.patch(f"{_URL}/{activity_id}", json=body, headers=headers)


def _seen(client, url, activity_id) -> list[bool | None]:
    """The marker as the single read and the detail read of an activity give it to a client."""
    read, detail = client.get(f"{url}/{activity_id}"), client.get(f"{url}/{activity_id}/detail")
    assert (read.status_code, detail.status_code) == (200, 200)
    return [read.json()["is_race"], detail.json()["activity"]["is_race"]]


class TestEdit:
    def test_a_new_activity_does_not_say(self, me, owner, make_committed_activity, committed_sessions):
        activity = make_committed_activity(owner)

        assert me.client.get(f"{_URL}/{activity.id}").json()["is_race"] is None
        assert _stored(committed_sessions, activity.id) == (None, 1)

    @pytest.mark.parametrize("answer", [True, False])
    def test_an_answer_is_stored_read_back_and_cleared_with_null(
        self, me, owner, make_committed_activity, committed_sessions, answer
    ):
        activity = make_committed_activity(owner)

        answered = _patch(me.client, activity.id, {"is_race": answer})

        assert (answered.status_code, answered.json().get("is_race")) == (200, answer)
        assert me.client.get(f"{_URL}/{activity.id}").json()["is_race"] is answer
        assert _stored(committed_sessions, activity.id) == (answer, 2)

        cleared = _patch(me.client, activity.id, {"is_race": None}, if_match='"2"')

        assert (cleared.status_code, cleared.json()["is_race"]) == (200, None)
        assert _stored(committed_sessions, activity.id) == (None, 3)

    def test_an_edit_that_does_not_name_it_keeps_it(self, me, owner, make_committed_activity, committed_sessions):
        activity = make_committed_activity(owner, is_race=False)

        assert _patch(me.client, activity.id, {"name": "Renamed"}).status_code == 200
        assert _stored(committed_sessions, activity.id) == (False, 2)

    @pytest.mark.parametrize("value", ["true", 1, "race"])
    def test_anything_but_a_boolean_or_null_is_422(self, me, owner, make_committed_activity, committed_sessions, value):
        activity = make_committed_activity(owner)

        response = _patch(me.client, activity.id, {"is_race": value})

        assert response.status_code == 422
        assert _stored(committed_sessions, activity.id) == (None, 1)

    def test_a_missing_if_match_is_428_and_a_stale_one_412_and_nothing_changes(
        self, me, owner, make_committed_activity, committed_sessions
    ):
        activity = make_committed_activity(owner)
        assert _patch(me.client, activity.id, {"is_race": True}).status_code == 200

        missing = _patch(me.client, activity.id, {"is_race": False}, if_match=None)
        stale = _patch(me.client, activity.id, {"is_race": False}, if_match='"1"')

        assert (missing.status_code, stale.status_code) == (428, 412)
        assert _stored(committed_sessions, activity.id) == (True, 2)

    def test_another_user_cannot_set_it_on_a_public_activity(
        self, me, other, make_committed_activity, committed_sessions
    ):
        activity = make_committed_activity(other, visibility=_Visibility.PUBLIC)

        assert _patch(me.client, activity.id, {"is_race": True}).status_code == 404
        assert _stored(committed_sessions, activity.id) == (None, 1)

    @pytest.mark.parametrize("answer", _ANSWERS)
    def test_a_leg_refuses_it_409(self, me, owner, arrange, committed_sessions, answer):
        _parent, legs = arrange(lambda db: make_multisport(db, owner.id))

        for leg in legs:
            assert _patch(me.client, leg.id, {"is_race": answer}).status_code == 409
            assert _stored(committed_sessions, leg.id) == (None, 1)

    @pytest.mark.parametrize("answer", [True, False])
    def test_a_multisport_activity_takes_an_answer_and_its_legs_keep_none(
        self, me, owner, arrange, committed_sessions, answer
    ):
        parent, legs = arrange(lambda db: make_multisport(db, owner.id))

        answered = _patch(me.client, parent.id, {"is_race": answer})

        assert (answered.status_code, answered.json().get("is_race")) == (200, answer)
        assert me.client.get(f"{_URL}/{parent.id}").json()["is_race"] is answer
        assert _stored(committed_sessions, parent.id) == (answer, 2)
        assert [_stored(committed_sessions, leg.id) for leg in legs] == [(None, 1)] * len(legs)

        cleared = _patch(me.client, parent.id, {"is_race": None}, if_match='"2"')

        assert (cleared.status_code, cleared.json()["is_race"]) == (200, None)
        assert _stored(committed_sessions, parent.id) == (None, 3)
        assert [_stored(committed_sessions, leg.id) for leg in legs] == [(None, 1)] * len(legs)

    @pytest.mark.parametrize("answer", [True, False])
    def test_an_edit_of_a_multisport_activity_with_its_visibility_gives_the_legs_the_visibility_alone(
        self, me, owner, arrange, committed_sessions, answer
    ):
        parent, legs = arrange(lambda db: make_multisport(db, owner.id, visibility=_Visibility.PUBLIC))

        response = _patch(me.client, parent.id, {"is_race": answer, "visibility": "private"})

        assert response.status_code == 200
        with committed_sessions() as db:
            rows = [db.get(activity_models.Activity, activity.id) for activity in (parent, *legs)]
            stored = [(row.visibility, row.is_race) for row in rows]
        private = _Visibility.PRIVATE.stored
        assert stored == [(private, answer), *[(private, None)] * len(legs)]


def _adopted_by_a_profile_import(db, user_id, leg_ids) -> uuid.UUID:
    """Make activities legs of a restored multisport activity that has legs already, and return its id."""
    parent, _legs = make_multisport(db, user_id)
    activity_integration.regroup_restored_legs(parent.id, leg_ids, db)
    return parent.id


def _adopted_by_a_file_restore(db, user_id, leg_ids) -> uuid.UUID:
    """Make activities legs of the multisport activity their restored file holds, and return its id."""
    parsed = make_parsed_activity(
        user_id,
        source=activity_contracts.ImportSource(channel="garmin_sync", content_hash="c" * 64),
        activity_type=activity_constants.ActivityType.MULTISPORT.stored,
    )
    parent = activity_integration.regroup_legs(parsed, leg_ids, db)
    assert parent is not None
    return parent.id


class TestBecomingALeg:
    @pytest.fixture
    def user(self, db):
        return make_user(db, timezone="UTC")

    @pytest.mark.parametrize("answer", [True, False])
    @pytest.mark.parametrize(
        ("adopt", "updated"),
        [(_adopted_by_a_profile_import, [["is_race", "parent_activity_id"]]), (_adopted_by_a_file_restore, [])],
        ids=["profile_import", "file_restore"],
    )
    def test_a_marked_activity_that_becomes_a_leg_loses_its_answer(self, db, user, published, adopt, updated, answer):
        activity = make_activity(db, user.id, is_race=answer)
        db.commit()
        published[activity_events.ACTIVITY_CREATED].clear()

        parent_id = adopt(db, user.id, [activity.id])
        db.commit()

        db.expire_all()
        row = db.get(activity_models.Activity, activity.id)
        assert (row.parent_activity_id, row.is_race) == (parent_id, None)
        assert row.version > activity.version
        assert [event.payload["changed_fields"] for event in published[activity_events.ACTIVITY_UPDATED]] == updated
        assert published[activity_events.ACTIVITY_CREATED] == []

    @pytest.mark.parametrize(
        ("answers", "changed"),
        [([True], [0]), ([False], [0]), ([None], []), ([None, True, None], [1]), ([True, None, False], [0, 2])],
    )
    @pytest.mark.parametrize(
        ("adopt", "source"),
        [(_adopted_by_a_profile_import, "job:import_profile"), (_adopted_by_a_file_restore, "job:restore_file")],
        ids=["profile_import", "file_restore"],
    )
    def test_race_changed_is_published_for_each_leg_that_loses_its_answer_and_no_other(
        self, db, user, published, adopt, source, answers, changed
    ):
        legs = [make_activity(db, user.id, is_race=answer) for answer in answers]
        db.commit()

        adopt(db, user.id, [leg.id for leg in legs])
        db.commit()

        assert sorted(
            (event.payload["activity_id"], event.payload["user_id"], event.source)
            for event in published[activity_events.ACTIVITY_RACE_CHANGED]
        ) == sorted((str(legs[index].id), str(user.id), source) for index in changed)

    def test_a_file_restore_rolled_back_publishes_nothing_even_after_a_later_commit(self, db, user, published):
        activity = make_activity(db, user.id, is_race=True)
        db.commit()

        _adopted_by_a_file_restore(db, user.id, [activity.id])
        db.rollback()
        db.commit()

        assert published[activity_events.ACTIVITY_RACE_CHANGED] == []
        row = db.get(activity_models.Activity, activity.id)
        assert (row.parent_activity_id, row.is_race) == (None, True)


class TestReads:
    def test_no_list_carries_it(self, me, owner, make_committed_activity):
        activity = make_committed_activity(owner, is_race=True)

        items = [
            *me.client.get(_URL).json()["items"],
            *me.client.get(f"{_URL}/feed", params={"scope": "mine"}).json()["items"],
            *me.client.get(f"{_USERS}/{owner.id}/activities").json()["items"],
        ]

        assert [item["id"] for item in items] == [str(activity.id)] * 3
        assert not any("is_race" in item for item in items)

    @pytest.mark.parametrize("answer", _ANSWERS)
    def test_whoever_can_see_the_activity_reads_it_as_stored(
        self, sign_in, client, arrange, owner, other, make_committed_activity, answer
    ):
        activity = make_committed_activity(owner, visibility=_Visibility.PUBLIC, is_race=answer)
        arrange(lambda db: edit_server_settings(db, public_shareable_links=True))

        seen = {
            "owner": _seen(sign_in(owner).client, _URL, activity.id),
            "signed in": _seen(sign_in(other).client, _URL, activity.id),
            "shared link": _seen(client, _PUBLIC_URL, activity.id),
        }

        assert seen == {reader: [answer, answer] for reader in ("owner", "signed in", "shared link")}

    @pytest.mark.parametrize("answer", [True, False])
    def test_an_accepted_follower_reads_it_on_an_activity_for_followers(
        self, sign_in, arrange, owner, other, make_committed_activity, answer
    ):
        activity = make_committed_activity(owner, visibility=_Visibility.FOLLOWERS, is_race=answer)
        arrange(lambda db: make_follow(db, other.id, owner.id, accepted=True))

        assert _seen(sign_in(other).client, _URL, activity.id) == [answer, answer]

    def test_whoever_cannot_see_the_activity_is_refused_it_and_its_answer(
        self, sign_in, client, arrange, owner, other, make_committed_activity
    ):
        activity = make_committed_activity(owner, visibility=_Visibility.FOLLOWERS, is_race=True)
        # The reader follows someone else, so the refusal comes from whom they follow and not from following no one.
        followed = arrange(lambda db: make_user(db, timezone="UTC"))
        arrange(lambda db: make_follow(db, other.id, followed.id, accepted=True))
        arrange(lambda db: edit_server_settings(db, public_shareable_links=True))

        refused = [
            reader.get(f"{url}/{activity.id}{read}")
            for reader, url in ((sign_in(other).client, _URL), (client, _PUBLIC_URL))
            for read in ("", "/detail")
        ]

        assert [response.status_code for response in refused] == [404] * 4
        assert not any("is_race" in response.text for response in refused)

    def test_a_marked_multisport_activity_is_read_with_its_answer_and_its_legs_without_one(
        self, me, sign_in, arrange, owner, other
    ):
        parent, legs = arrange(lambda db: make_multisport(db, owner.id, visibility=_Visibility.PUBLIC))
        assert _patch(me.client, parent.id, {"is_race": True}).status_code == 200
        reader = sign_in(other).client

        items = reader.get(f"{_URL}/{parent.id}/legs").json()["items"]

        assert legs
        assert [item["id"] for item in items] == [str(leg.id) for leg in legs]
        assert not any("is_race" in item for item in items)
        assert _seen(reader, _URL, parent.id) == [True, True]


class TestEvent:
    @pytest.fixture
    def user(self, db):
        return make_user(db, timezone="UTC")

    def _edit(self, db, user, activity, **fields):
        version = db.get(activity_models.Activity, activity.id).version
        return activity_service.edit_activity(
            activity.id, user.id, activity_schema.ActivityEdit(**fields), db, if_match=f'"{version}"'
        )

    @pytest.mark.parametrize(
        ("before", "after"), [(before, after) for before in _ANSWERS for after in _ANSWERS if before is not after]
    )
    def test_a_change_publishes_race_changed_once(self, db, user, published, before, after):
        activity = make_activity(db, user.id, is_race=before)

        self._edit(db, user, activity, is_race=after)

        [event] = published[activity_events.ACTIVITY_RACE_CHANGED]
        assert (event.source, event.schema_version) == ("api:edit_activity", 1)
        assert event.payload["activity_id"] == str(activity.id)
        assert event.payload["user_id"] == str(user.id)

    def test_a_change_on_a_multisport_activity_publishes_race_changed_once_and_none_for_its_legs(
        self, db, user, published
    ):
        parent, _legs = make_multisport(db, user.id)

        self._edit(db, user, parent, is_race=None)
        assert published[activity_events.ACTIVITY_RACE_CHANGED] == []

        self._edit(db, user, parent, is_race=True)
        [event] = published[activity_events.ACTIVITY_RACE_CHANGED]
        assert (event.payload["activity_id"], event.source) == (str(parent.id), "api:edit_activity")

    @pytest.mark.parametrize("answer", _ANSWERS)
    def test_sending_the_stored_value_or_leaving_it_out_publishes_none(self, db, user, published, answer):
        activity = make_activity(db, user.id, is_race=answer)

        self._edit(db, user, activity, is_race=answer, name="Renamed")
        self._edit(db, user, activity, activity_type=activity_constants.ActivityType.TRAIL_RUN)

        assert published[activity_events.ACTIVITY_RACE_CHANGED] == []
        assert len(published[activity_events.ACTIVITY_UPDATED]) == 2
