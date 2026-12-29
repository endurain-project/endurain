"""Strava token writes against a session that holds the link row, on PostgreSQL.

``unlink_strava_tokens_if_refresh_token`` and ``replace_strava_tokens_if_refresh_token`` lock the row they read, so a
second session waits for the first instead of acting on a stale copy. Each test holds the row in one session, starts
the other on a thread, waits until it blocks on the lock (``pg_stat_activity``), commits the first, and reads the
outcome back in a new session. The re-encryption batches take no lock; they rewrite a value only while it is still the
ciphertext that was read, so their test commits a write between the read and the rewrite.
"""

import threading
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select, update

import core.cryptography as core_cryptography
import modules.integrations.strava.contracts as strava_contracts
import modules.integrations.strava.crud as strava_crud
import modules.integrations.strava.models as strava_models
from tests._factories.strava import CLIENT_ID, link_strava, token_payload
from tests._factories.users import make_user
from tests._helpers.concurrency import Worker, wait_until_a_session_waits_for_a_lock

_NEW_KEY = Fernet.generate_key().decode()
_OLD_KEY = Fernet.generate_key().decode()
_STRANGER_KEY = Fernet.generate_key().decode()


def _under(key: str, plaintext: str) -> str:
    """Encrypt ``plaintext`` under ``key`` alone."""
    return Fernet(key.encode()).encrypt(plaintext.encode()).decode()


def _opens_under(key: str, token: str | None) -> bool:
    """Report whether ``key`` alone decrypts ``token``."""
    try:
        Fernet(key.encode()).decrypt((token or "").encode())
    except Exception:
        return False
    return True


def _stored(factory, user_id: uuid.UUID) -> Any:
    """The user's Strava application and link as stored, read in a session of its own."""
    with factory() as db:
        return strava_crud.require_strava_integration(user_id, db)


@pytest.fixture
def strava_user(committed_sessions) -> uuid.UUID:
    """A committed user with Strava linked under the refresh token ``refresh-old``."""
    with committed_sessions() as db:
        user_id = make_user(db).id
        link_strava(db, user_id, access_token="access-old", refresh_token="refresh-old")
        db.commit()
    return user_id


class TestUnlinkIfRefreshToken:
    def test_a_matching_token_is_cleared_and_the_revocation_is_stored(self, committed_sessions, strava_user):
        old = _stored(committed_sessions, strava_user).refresh_token
        revoked_at = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)

        with committed_sessions() as db:
            cleared = strava_crud.unlink_strava_tokens_if_refresh_token(strava_user, old, db, revoked_at=revoked_at)
            db.commit()

        stored = _stored(committed_sessions, strava_user)
        assert cleared is True
        assert (stored.access_token, stored.refresh_token, stored.token_expires_at) == (None, None, None)
        assert stored.revoked_at == revoked_at
        assert core_cryptography.decrypt_token_fernet(stored.client_id) == CLIENT_ID

    def test_a_matching_token_is_cleared_without_marking_it_revoked_when_no_time_is_given(
        self, committed_sessions, strava_user
    ):
        old = _stored(committed_sessions, strava_user).refresh_token

        with committed_sessions() as db:
            cleared = strava_crud.unlink_strava_tokens_if_refresh_token(strava_user, old, db)
            db.commit()

        stored = _stored(committed_sessions, strava_user)
        assert cleared is True
        assert stored.refresh_token is None
        assert stored.revoked_at is None

    def test_an_unlink_waits_for_a_refresh_and_then_leaves_the_new_tokens(self, committed_sessions, strava_user):
        old = _stored(committed_sessions, strava_user).refresh_token
        refreshed = {"access_token": "access-new", "refresh_token": "refresh-new", "expires_at": 2_000_000_000}

        with committed_sessions() as refresher:
            assert strava_crud.replace_strava_tokens_if_refresh_token(strava_user, old, refreshed, refresher)

            def unlink() -> bool:
                with committed_sessions() as db:
                    cleared = strava_crud.unlink_strava_tokens_if_refresh_token(
                        strava_user, old, db, revoked_at=datetime.now(UTC)
                    )
                    db.commit()
                return cleared

            worker = Worker(unlink)
            wait_until_a_session_waits_for_a_lock(committed_sessions)
            refresher.commit()
            worker.join()

        stored = _stored(committed_sessions, strava_user)
        assert worker.error is None
        assert worker.result is False
        assert core_cryptography.decrypt_token_fernet(stored.refresh_token) == "refresh-new"
        assert core_cryptography.decrypt_token_fernet(stored.access_token) == "access-new"
        assert stored.revoked_at is None


class TestRefreshCompareAndSwap:
    def test_two_refreshes_from_the_same_refresh_token_store_one_of_them(self, committed_sessions, strava_user):
        old_refresh_token = _stored(committed_sessions, strava_user).refresh_token
        expires_at = int(datetime.now(UTC).timestamp()) + 3600
        barrier = threading.Barrier(2)
        results: list[Any] = [None, None]
        errors: list[Exception] = []

        def refresh(position: int, label: str) -> None:
            tokens: Any = {
                "access_token": f"access-{label}",
                "refresh_token": f"refresh-{label}",
                "expires_at": expires_at,
            }
            try:
                barrier.wait()
                with committed_sessions() as db:
                    results[position] = strava_crud.replace_strava_tokens_if_refresh_token(
                        strava_user, old_refresh_token, tokens, db
                    )
                    db.commit()
            except Exception as err:
                errors.append(err)

        threads = [threading.Thread(target=refresh, args=(position, label)) for position, label in enumerate("ab")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        assert errors == []
        assert sorted(results) == [False, True]
        winner = "a" if results[0] else "b"
        assert core_cryptography.decrypt_token_fernet(_stored(committed_sessions, strava_user).refresh_token) == (
            f"refresh-{winner}"
        )


class TestReencryptionBatches:
    def test_every_column_moves_to_the_first_key_and_a_secret_no_key_opens_is_counted(
        self, committed_sessions, monkeypatch
    ):
        monkeypatch.setenv("FERNET_KEY", f"{_NEW_KEY},{_OLD_KEY}")
        with committed_sessions() as db:
            user_id = make_user(db).id
            db.execute(
                update(strava_models.StravaClients)
                .where(strava_models.StravaClients.user_id == user_id)
                .values(client_id=_under(_OLD_KEY, "client"), client_secret=_under(_OLD_KEY, "secret"))
            )
            db.execute(
                update(strava_models.StravaLinks)
                .where(strava_models.StravaLinks.user_id == user_id)
                .values(access_token=_under(_OLD_KEY, "access"), refresh_token=_under(_STRANGER_KEY, "foreign"))
            )
            db.commit()
        stranger = _stored(committed_sessions, user_id).refresh_token

        with committed_sessions() as db:
            clients = strava_crud.stage_reencrypt_batch_strava_clients(None, 10, db)
            links = strava_crud.stage_reencrypt_batch_strava_links(None, 10, db)
            db.commit()

        stored = _stored(committed_sessions, user_id)
        columns = (stored.client_id, stored.client_secret, stored.access_token)
        assert (clients.counts.rotated, clients.counts.undecryptable) == (2, 0)
        assert (links.counts.rotated, links.counts.undecryptable) == (1, 1)
        assert all(_opens_under(_NEW_KEY, value) for value in columns)
        assert [core_cryptography.decrypt_token_fernet(value) for value in columns] == ["client", "secret", "access"]
        assert stored.refresh_token == stranger

    def test_a_token_written_between_the_read_and_the_rewrite_is_not_overwritten(self, committed_sessions, monkeypatch):
        monkeypatch.setenv("FERNET_KEY", f"{_NEW_KEY},{_OLD_KEY}")
        model = strava_models.StravaLinks
        with committed_sessions() as db:
            user_id = make_user(db).id
            db.execute(update(model).where(model.user_id == user_id).values(access_token=_under(_OLD_KEY, "stale")))
            db.commit()
        written = _under(_NEW_KEY, "written-meanwhile")
        original = core_cryptography.reencrypt_to_primary_key

        def reencrypt_after_a_committed_write(token: str) -> str | None:
            rewritten = original(token)
            with committed_sessions() as writer:
                writer.execute(update(model).where(model.user_id == user_id).values(access_token=written))
                writer.commit()
            return rewritten

        monkeypatch.setattr(core_cryptography, "reencrypt_to_primary_key", reencrypt_after_a_committed_write)

        with committed_sessions() as db:
            batch = strava_crud.stage_reencrypt_batch_strava_links(None, 10, db)
            db.commit()

        assert batch.counts.rotated == 0
        assert _stored(committed_sessions, user_id).access_token == written


class TestLocksReadTheCommittedRow:
    """A write locks the row as committed, even in a session that still holds the copy it read before."""

    def test_a_refresh_compares_the_refresh_token_another_session_committed(self, committed_sessions, strava_user):
        old_refresh_token = _stored(committed_sessions, strava_user).refresh_token
        tokens: Any = {"access_token": "access-late", "refresh_token": "refresh-late", "expires_at": 2_000_000_000}
        with committed_sessions() as reader:
            held = reader.scalars(select(strava_models.StravaLinks).filter_by(user_id=strava_user)).one()
            with committed_sessions() as other:
                refreshed = {**tokens, "access_token": "access-new", "refresh_token": "refresh-new"}
                assert strava_crud.replace_strava_tokens_if_refresh_token(
                    strava_user, old_refresh_token, refreshed, other
                )
                other.commit()

            replaced = strava_crud.replace_strava_tokens_if_refresh_token(
                strava_user, old_refresh_token, tokens, reader
            )
            seen = held.refresh_token
            reader.commit()

        assert (replaced, seen) == (False, _stored(committed_sessions, strava_user).refresh_token)
        stored = core_cryptography.decrypt_token_fernet(_stored(committed_sessions, strava_user).refresh_token)
        assert stored == "refresh-new"

    def test_a_link_writes_its_application_and_tokens_over_the_ones_another_session_committed(
        self, committed_sessions, strava_user
    ):
        theirs = strava_contracts.StravaClient(client_id="111", client_secret="secret-a")
        mine = strava_contracts.StravaClient(client_id="222", client_secret="secret-b")
        with committed_sessions() as reader:
            held = reader.scalars(select(strava_models.StravaClients).filter_by(user_id=strava_user)).one()
            with committed_sessions() as other:
                strava_crud.link_strava_account(strava_user, theirs, token_payload("a", "ra"), other)
                other.commit()

            strava_crud.link_strava_account(strava_user, mine, token_payload("b", "rb"), reader)
            reader.commit()
            assert core_cryptography.decrypt_token_fernet(held.client_id) == "222"

        stored = _stored(committed_sessions, strava_user)
        assert [core_cryptography.decrypt_token_fernet(value) for value in (stored.client_id, stored.access_token)] == [
            "222",
            "b",
        ]
