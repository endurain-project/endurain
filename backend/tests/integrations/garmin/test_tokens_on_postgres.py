"""Garmin Connect token writes on PostgreSQL: how the token is stored, and the row locks that order its writes.

The token is a ``json`` column that stores ``None`` as SQL ``NULL``, so "not linked" is ``IS NULL`` whether the
account was never linked or was unlinked. The ``FOR UPDATE`` compare-and-swap writes decide what two processes that
hold the same previous token do to one row, and ``stage_reencrypt_batch_garmin`` locks the rows it reads, so a token
write waits for the batch instead of being overwritten by it.
"""

import threading
import uuid
from typing import Any

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select, text

import core.cryptography as core_cryptography
import modules.integrations.garmin.crud as garmin_crud
import modules.integrations.garmin.models as garmin_models
from tests._factories.users import make_user
from tests._helpers.concurrency import Worker, wait_until_a_session_waits_for_a_lock

_NEW_KEY = Fernet.generate_key().decode()
_OLD_KEY = Fernet.generate_key().decode()
_STRANGER_KEY = Fernet.generate_key().decode()


def _under(key: str, plaintext: str) -> str:
    """Encrypt ``plaintext`` under ``key`` alone."""
    return Fernet(key.encode()).encrypt(plaintext.encode()).decode()


def _opens_under(key: str, token: str) -> bool:
    """Report whether ``key`` alone decrypts ``token``."""
    try:
        Fernet(key.encode()).decrypt(token.encode())
    except Exception:
        return False
    return True


def _garmin_token(label: str) -> dict[str, Any]:
    return {
        "di_token": core_cryptography.encrypt_token_fernet(f"access-{label}"),
        "di_refresh_token": core_cryptography.encrypt_token_fernet(f"refresh-{label}"),
        "client_id": "Ärzte-ñandú-東京",
        "nested": {"scopes": ["a", "b"], "expires_in": 3600, "revoked": None, "ratio": 0.5},
    }


def _user(factory, token: dict[str, Any] | None = None) -> uuid.UUID:
    with factory() as db:
        user_id = make_user(db).id
        if token is not None:
            garmin_crud.link_garminconnect_account(user_id, token, db)
        db.commit()
    return user_id


def _stored_token(factory, user_id: uuid.UUID) -> Any:
    with factory() as db:
        return db.execute(text("SELECT token FROM garmin_links WHERE user_id = :u"), {"u": user_id}).scalar_one()


def _race(*tasks) -> list[Any]:
    """Run the tasks at the same moment, each with its own committed session, and return their results in order."""
    barrier = threading.Barrier(len(tasks))
    results: list[Any] = [None] * len(tasks)
    errors: list[Exception] = []

    def run(position: int, task) -> None:
        try:
            barrier.wait()
            results[position] = task()
        except Exception as err:
            errors.append(err)

    threads = [threading.Thread(target=run, args=(position, task)) for position, task in enumerate(tasks)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert errors == []
    return results


class TestTokenJson:
    def test_a_token_comes_back_as_it_was_stored(self, committed_sessions):
        token = _garmin_token("one")
        user_id = _user(committed_sessions, token)

        assert _stored_token(committed_sessions, user_id) == token

    def test_unlinking_stores_sql_null_as_never_linking_does(self, committed_sessions):
        unlinked = _user(committed_sessions, _garmin_token("gone"))
        never_linked = _user(committed_sessions)
        with committed_sessions() as db:
            garmin_crud.unlink_garminconnect_account(unlinked, db)
            db.commit()

        with committed_sessions() as db:
            rows = dict(
                db.execute(
                    text("SELECT user_id, token IS NULL AS sql_null FROM garmin_links WHERE user_id IN (:a, :b)"),
                    {"a": unlinked, "b": never_linked},
                ).all()
            )
        assert rows == {unlinked: True, never_linked: True}


class TestTokenCompareAndSwap:
    def test_two_refreshes_from_the_same_token_store_one_of_them(self, committed_sessions):
        old = _garmin_token("old")
        user_id = _user(committed_sessions, old)
        new_tokens = [_garmin_token("new-a"), _garmin_token("new-b")]

        def refresh(new: dict[str, Any]):
            def run() -> bool:
                with committed_sessions() as db:
                    replaced = garmin_crud.replace_garminconnect_token_if_token(user_id, old, new, db)
                    db.commit()
                return replaced

            return run

        results = _race(*(refresh(new) for new in new_tokens))

        assert sorted(results) == [False, True]
        assert _stored_token(committed_sessions, user_id) == new_tokens[results.index(True)]

    def test_a_refresh_and_an_unlink_from_the_same_token_cannot_both_win(self, committed_sessions):
        old = _garmin_token("old")
        new = _garmin_token("new")
        user_id = _user(committed_sessions, old)

        def refresh() -> bool:
            with committed_sessions() as db:
                replaced = garmin_crud.replace_garminconnect_token_if_token(user_id, old, new, db)
                db.commit()
            return replaced

        def unlink() -> bool:
            with committed_sessions() as db:
                unlinked = garmin_crud.unlink_garminconnect_account_if_token(user_id, old, db)
                db.commit()
            return unlinked

        refreshed, unlinked = _race(refresh, unlink)

        assert refreshed != unlinked
        assert _stored_token(committed_sessions, user_id) == (new if refreshed else None)


class TestReencryptionBatch:
    @pytest.fixture
    def rotating_keys(self, monkeypatch) -> None:
        """Configure the new key first and the old key second."""
        monkeypatch.setenv("FERNET_KEY", f"{_NEW_KEY},{_OLD_KEY}")

    @staticmethod
    def _garmin_token(**secrets: str | None) -> dict[str, Any]:
        return {"di_client_id": "client-1", "is_cn": False, **secrets}

    def test_the_secrets_move_to_the_first_key_and_other_fields_stay(self, committed_sessions, rotating_keys):
        token = self._garmin_token(di_token=_under(_OLD_KEY, "access"), di_refresh_token=_under(_OLD_KEY, "refresh"))
        user_id = _user(committed_sessions, token)

        with committed_sessions() as db:
            batch = garmin_crud.stage_reencrypt_batch_garmin(None, 10, db)
            db.commit()

        stored = _stored_token(committed_sessions, user_id)
        assert batch.counts.rotated == 2
        assert batch.counts.undecryptable == 0
        assert _opens_under(_NEW_KEY, stored["di_token"]) and _opens_under(_NEW_KEY, stored["di_refresh_token"])
        assert core_cryptography.decrypt_token_fernet(stored["di_token"]) == "access"
        assert core_cryptography.decrypt_token_fernet(stored["di_refresh_token"]) == "refresh"
        assert (stored["di_client_id"], stored["is_cn"]) == ("client-1", False)

    def test_a_personal_api_key_moves_to_the_first_key_and_its_token_still_matches(
        self, committed_sessions, rotating_keys
    ):
        read = {"method": "personal_api_key", "api_key": _under(_OLD_KEY, "personal-key"), "is_cn": False}
        user_id = _user(committed_sessions, read)

        with committed_sessions() as db:
            batch = garmin_crud.stage_reencrypt_batch_garmin(None, 10, db)
            db.commit()

        stored = _stored_token(committed_sessions, user_id)
        assert (batch.counts.rotated, batch.counts.undecryptable) == (1, 0)
        assert _opens_under(_NEW_KEY, stored["api_key"])
        assert core_cryptography.decrypt_token_fernet(stored["api_key"]) == "personal-key"
        assert (stored["method"], stored["is_cn"]) == ("personal_api_key", False)
        with committed_sessions() as db:
            assert garmin_crud.unlink_garminconnect_account_if_token(user_id, read, db) is True
            db.commit()
        assert _stored_token(committed_sessions, user_id) is None

    def test_a_secret_no_key_opens_is_left_as_it_is_and_counted(self, committed_sessions, rotating_keys):
        stranger = _under(_STRANGER_KEY, "foreign")
        token = self._garmin_token(di_token=_under(_OLD_KEY, "access"), di_refresh_token=stranger)
        user_id = _user(committed_sessions, token)

        with committed_sessions() as db:
            batch = garmin_crud.stage_reencrypt_batch_garmin(None, 10, db)
            db.commit()

        stored = _stored_token(committed_sessions, user_id)
        assert (batch.counts.rotated, batch.counts.undecryptable) == (1, 1)
        assert stored["di_refresh_token"] == stranger
        assert _opens_under(_NEW_KEY, stored["di_token"])

    def test_a_secret_already_under_the_first_key_is_not_rewritten(self, committed_sessions, rotating_keys):
        current = _under(_NEW_KEY, "access")
        user_id = _user(committed_sessions, self._garmin_token(di_token=current, di_refresh_token=None))

        with committed_sessions() as db:
            batch = garmin_crud.stage_reencrypt_batch_garmin(None, 10, db)
            db.commit()

        assert (batch.counts.rotated, batch.counts.undecryptable) == (0, 0)
        assert _stored_token(committed_sessions, user_id)["di_token"] == current

    def test_the_cursor_walks_the_rows_in_id_order_a_limit_at_a_time(self, committed_sessions, rotating_keys):
        model = garmin_models.GarminLinks
        for n in range(3):
            _user(committed_sessions, self._garmin_token(di_token=_under(_OLD_KEY, f"access-{n}")))
        with committed_sessions() as db:
            ids = list(db.scalars(select(model.id).order_by(model.id)))

        with committed_sessions() as db:
            first = garmin_crud.stage_reencrypt_batch_garmin(None, 2, db)
            second = garmin_crud.stage_reencrypt_batch_garmin(first.last_id, 2, db)
            third = garmin_crud.stage_reencrypt_batch_garmin(second.last_id, 2, db)
            db.commit()

        assert (first.last_id, second.last_id, third.last_id) == (ids[1], ids[2], None)
        assert (first.counts.rotated, second.counts.rotated, third.counts.rotated) == (2, 1, 0)

    def test_a_token_write_started_during_a_batch_waits_and_survives_it(self, committed_sessions, rotating_keys):
        old = self._garmin_token(di_token=_under(_OLD_KEY, "access-old"), di_refresh_token=_under(_OLD_KEY, "r-old"))
        user_id = _user(committed_sessions, old)
        written = self._garmin_token(
            di_token=_under(_NEW_KEY, "access-new"), di_refresh_token=_under(_NEW_KEY, "r-new")
        )

        with committed_sessions() as batch_session:
            garmin_crud.stage_reencrypt_batch_garmin(None, 10, batch_session)

            def write() -> None:
                with committed_sessions() as db:
                    garmin_crud.link_garminconnect_account(user_id, written, db)
                    db.commit()

            worker = Worker(write)
            wait_until_a_session_waits_for_a_lock(committed_sessions)
            batch_session.commit()
            worker.join()

        assert worker.error is None
        assert _stored_token(committed_sessions, user_id) == written

    def test_a_refresh_started_while_the_batch_reads_waits_and_lands_after_it(
        self, committed_sessions, rotating_keys, monkeypatch
    ):
        old = self._garmin_token(di_token=_under(_OLD_KEY, "access-old"), di_refresh_token=_under(_OLD_KEY, "r-old"))
        user_id = _user(committed_sessions, old)
        refreshed = self._garmin_token(di_token=_under(_NEW_KEY, "access-new"), di_refresh_token=_under(_NEW_KEY, "r"))
        workers: list[Worker] = []
        original = core_cryptography.reencrypt_to_primary_key

        def refresh() -> bool:
            with committed_sessions() as db:
                replaced = garmin_crud.replace_garminconnect_token_if_token(user_id, old, refreshed, db)
                db.commit()
            return replaced

        def reencrypt_while_a_refresh_starts(token: str) -> str | None:
            if not workers:
                workers.append(Worker(refresh))
                # The refresh either blocks on the batch's lock or, with no lock, finishes and commits at once.
                while not workers[0].done:
                    try:
                        wait_until_a_session_waits_for_a_lock(committed_sessions, timeout=0.2)
                    except AssertionError:
                        continue
                    break
            return original(token)

        monkeypatch.setattr(core_cryptography, "reencrypt_to_primary_key", reencrypt_while_a_refresh_starts)

        with committed_sessions() as batch_session:
            garmin_crud.stage_reencrypt_batch_garmin(None, 10, batch_session)
            batch_session.commit()
        workers[0].join()

        assert workers[0].error is None
        assert workers[0].result is True
        assert _stored_token(committed_sessions, user_id) == refreshed


class TestGearSyncTurnsOnOnlyWhileLinked:
    """Gear sync is turned on under the row lock, so an unlink committed after the caller's check wins."""

    def test_gear_sync_stays_off_when_the_account_was_unlinked_after_the_read(self, committed_sessions):
        user_id = _user(committed_sessions, _garmin_token("old"))
        with committed_sessions() as reader:
            assert garmin_crud.get_garmin_link(user_id, reader) is not None
            with committed_sessions() as other:
                garmin_crud.unlink_garminconnect_account(user_id, other)
                other.commit()

            assert garmin_crud.set_garminconnect_sync_gear_if_linked(user_id, True, reader) is False
            reader.commit()

        with committed_sessions() as db:
            link = garmin_crud.get_garmin_link(user_id, db)
        assert link is not None and (link.token, link.sync_gear) == (None, False)

    def test_gear_sync_turns_on_while_the_account_is_linked(self, committed_sessions):
        user_id = _user(committed_sessions, _garmin_token("old"))
        with committed_sessions() as db:
            assert garmin_crud.set_garminconnect_sync_gear_if_linked(user_id, True, db) is True
            db.commit()

        with committed_sessions() as db:
            link = garmin_crud.get_garmin_link(user_id, db)
        assert link is not None and link.sync_gear is True


class TestLocksReadTheCommittedRow:
    """A write locks the row as committed, even in a session that still holds the copy it read before."""

    def test_a_refresh_compares_the_token_another_session_committed(self, committed_sessions):
        old, new, late = _garmin_token("old"), _garmin_token("new"), _garmin_token("late")
        user_id = _user(committed_sessions, old)
        with committed_sessions() as reader:
            held = reader.scalars(select(garmin_models.GarminLinks).filter_by(user_id=user_id)).one()
            with committed_sessions() as other:
                assert garmin_crud.replace_garminconnect_token_if_token(user_id, old, new, other)
                other.commit()

            replaced = garmin_crud.replace_garminconnect_token_if_token(user_id, old, late, reader)
            seen = held.token
            reader.commit()

        assert (replaced, seen) == (False, new)
        assert _stored_token(committed_sessions, user_id) == new
