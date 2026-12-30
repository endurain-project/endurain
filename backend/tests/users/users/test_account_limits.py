"""An account's limits: its own value, else the server default, and who may read or change them."""

import dataclasses
import uuid

import pytest
from jasil.audit.models import AuditLog
from sqlalchemy import select

import core.config as core_config
import modules.users.users.contracts as users_contracts
import modules.users.users.integration_service as users_integration
import modules.users.users.schema as users_schema
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import make_admin, make_user

_API = core_config.ROOT_PATH
_LIMIT_FIELDS = tuple(field.name for field in dataclasses.fields(users_contracts.AccountLimits))
_LIMITS = {
    "activity_detail_days": 30,
    "health_detail_days": 60,
    "media_quota_bytes": 5_000_000_000,
    "bulk_import_allowed": False,
}


@pytest.fixture
def user(committed_sessions):
    with committed_sessions() as db:
        created = make_user(db)
        db.commit()
    return created


@pytest.fixture
def admin(committed_sessions, sign_in):
    with committed_sessions() as db:
        created = make_admin(db)
        db.commit()
    return sign_in(created).client


def _patch(client, user_id, body, version=1):
    return client.patch(f"{_API}/users/{user_id}", json=body, headers={"If-Match": f'"{version}"'})


class TestEffectiveLimits:
    def test_an_account_without_values_on_a_default_server_has_no_limit(self, db):
        user = make_user(db)

        assert users_integration.get_account_limits(user.id, db) == users_contracts.AccountLimits(
            activity_detail_days=None, health_detail_days=None, media_quota_bytes=None, bulk_import_allowed=True
        )

    def test_an_account_without_values_takes_the_server_defaults(self, db):
        user = make_user(db)
        edit_server_settings(db, **_LIMITS)

        assert users_integration.get_account_limits(user.id, db) == users_contracts.AccountLimits(**_LIMITS)

    def test_the_accounts_own_values_win_over_the_server_defaults(self, db):
        user = make_user(
            db, activity_detail_days=7, health_detail_days=14, media_quota_bytes=10, bulk_import_allowed=True
        )
        edit_server_settings(db, **_LIMITS)

        assert users_integration.get_account_limits(user.id, db) == users_contracts.AccountLimits(
            activity_detail_days=7, health_detail_days=14, media_quota_bytes=10, bulk_import_allowed=True
        )

    def test_zero_on_an_account_lifts_a_server_default(self, db):
        user = make_user(db, activity_detail_days=0, health_detail_days=0, media_quota_bytes=0)
        edit_server_settings(db, **_LIMITS)

        assert users_integration.get_account_limits(user.id, db) == users_contracts.AccountLimits(
            activity_detail_days=None, health_detail_days=None, media_quota_bytes=None, bulk_import_allowed=False
        )

    def test_several_accounts_have_the_limits_each_has_alone(self, db):
        plain, own, lifted = make_user(db), make_user(db, activity_detail_days=7), make_user(db, activity_detail_days=0)
        edit_server_settings(db, **_LIMITS)
        ids = [plain.id, own.id, lifted.id]

        limits = users_integration.list_account_limits([*ids, uuid.uuid4()], db)

        assert limits == {user_id: users_integration.get_account_limits(user_id, db) for user_id in ids}
        assert [limits[user_id].activity_detail_days for user_id in ids] == [30, 7, None]


class TestAdministratorEdit:
    def test_the_limits_are_set_without_a_step_up_and_audited_by_name(self, admin, user, committed_sessions):
        response = _patch(admin, user.id, _LIMITS)

        assert response.status_code == 200
        assert {field: response.json()[field] for field in _LIMIT_FIELDS} == _LIMITS
        stored = admin.get(f"{_API}/users/{user.id}").json()
        assert {field: stored[field] for field in _LIMIT_FIELDS} == _LIMITS
        with committed_sessions() as db:
            [entry] = db.scalars(select(AuditLog).where(AuditLog.action_id == "users.user.update")).all()
        assert entry.details == {"changed_fields": list(_LIMIT_FIELDS)}

    def test_null_returns_an_account_to_the_server_defaults(self, admin, user):
        _patch(admin, user.id, _LIMITS)

        response = _patch(admin, user.id, dict.fromkeys(_LIMIT_FIELDS), version=2)

        assert response.status_code == 200
        assert [response.json()[field] for field in _LIMIT_FIELDS] == [None, None, None, None]

    def test_an_edit_of_another_field_keeps_the_limits(self, admin, user):
        _patch(admin, user.id, _LIMITS)

        response = _patch(admin, user.id, {"city": "Porto"}, version=2)

        assert {field: response.json()[field] for field in _LIMIT_FIELDS} == _LIMITS

    @pytest.mark.parametrize(
        "body",
        [
            {"activity_detail_days": -1},
            {"activity_detail_days": 36501},
            {"activity_detail_days": True},
            {"health_detail_days": -1},
            {"health_detail_days": 36501},
            {"media_quota_bytes": -1},
            {"media_quota_bytes": 2**53},
            {"bulk_import_allowed": "no"},
        ],
    )
    def test_a_refused_value_is_a_422_and_changes_nothing(self, admin, user, body):
        assert _patch(admin, user.id, body).status_code == 422
        assert admin.get(f"{_API}/users/{user.id}").json()["version"] == 1


class TestSelfService:
    @pytest.mark.parametrize("field", _LIMIT_FIELDS)
    def test_users_cannot_change_their_own_limits(self, sign_in, user, field):
        me = sign_in(user).client

        response = me.patch(f"{_API}/profile", json={field: None}, headers={"If-Match": '"1"'})

        assert response.status_code == 422

    def test_another_user_does_not_see_them(self, sign_in, user, committed_sessions):
        with committed_sessions() as db:
            other = make_user(db)
            db.commit()

        body = sign_in(other).client.get(f"{_API}/users/{user.id}").json()

        assert not set(_LIMIT_FIELDS) & set(body)

    def test_users_read_the_limits_that_apply_to_them(self, sign_in, committed_sessions):
        with committed_sessions() as db:
            created = make_user(db, media_quota_bytes=0)
            edit_server_settings(db, **_LIMITS)
            db.commit()

        response = sign_in(created).client.get(f"{_API}/profile/limits")

        assert response.status_code == 200
        body = response.json()
        assert {field: body[field] for field in _LIMIT_FIELDS} == {
            "activity_detail_days": 30,
            "health_detail_days": 60,
            "media_quota_bytes": None,
            "bulk_import_allowed": False,
        }
        assert body["media_used_bytes"] == 0

    def test_the_limits_need_a_signed_in_user(self, client):
        assert client.get(f"{_API}/profile/limits").status_code == 401


def test_a_whole_user_written_back_leaves_the_limits_out(db):
    """A sign-in through an identity provider re-applies the user it read, which must not undo an administrator."""
    user = make_user(db, **_LIMITS)

    edit = users_schema.UserEdit.from_read(user)

    assert not set(_LIMIT_FIELDS) & edit.model_fields_set
