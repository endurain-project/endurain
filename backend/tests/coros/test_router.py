"""Route-level checks for COROS linking and sync validation."""

from __future__ import annotations

import uuid
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.exceptions import RequestValidationError

import core.exceptions as core_exceptions
import modules.auth.dependencies as auth_dependencies
import modules.auth.schema as auth_schema
import modules.coros.router as coros_router
import modules.coros.schema as coros_schema

USER_ID = uuid.uuid4()


def _call_link():
    job = SimpleNamespace(id=uuid.uuid4())
    with patch.object(coros_router.coros_link_service, "start_link", return_value=job) as start:
        error = None
        try:
            result = coros_router.coros_link(
                request=MagicMock(),
                response=MagicMock(),
                payload=coros_schema.CorosLinkRequest(code="code", state="state"),
                token_user_id=USER_ID,
                storage=MagicMock(),
                link_states=MagicMock(),
                sync_states=MagicMock(),
            )
        except core_exceptions.DomainError as err:
            error = err
            result = None
        return start, result, error


def test_link_queues_the_exchange_and_returns_a_job():
    start, result, error = _call_link()

    assert error is None
    assert result is not None
    assert result.id is not None
    start.assert_called_once()


def test_an_invalid_state_is_reported_without_a_job():
    with (
        patch.object(
            coros_router.coros_link_service,
            "start_link",
            side_effect=core_exceptions.InvalidInputError("bad state"),
        ) as start,
        pytest.raises(core_exceptions.InvalidInputError),
    ):
        coros_router.coros_link(
            request=MagicMock(),
            response=MagicMock(),
            payload=coros_schema.CorosLinkRequest(code="code", state="state"),
            token_user_id=USER_ID,
            storage=MagicMock(),
            link_states=MagicMock(),
            sync_states=MagicMock(),
        )

    start.assert_called_once()


def test_sync_delegates_to_the_service():
    job = SimpleNamespace(id=uuid.uuid4(), kind="activity_refresh")
    with patch.object(coros_router.coros_service, "request_sync", return_value=job) as request_sync:
        response = coros_router.coros_sync(
            request=MagicMock(),
            response=MagicMock(),
            token_user_id=USER_ID,
            db=MagicMock(),
            storage=MagicMock(),
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 7),
        )

    assert response is job
    request_sync.assert_called_once()


def test_sync_rejects_a_reversed_range():
    with pytest.raises(RequestValidationError):
        coros_router.coros_sync(
            request=MagicMock(),
            response=MagicMock(),
            token_user_id=USER_ID,
            db=MagicMock(),
            storage=MagicMock(),
            start_date=date(2026, 2, 1),
            end_date=date(2026, 1, 1),
        )


def test_unlink_queues_the_revocation():
    db = MagicMock()
    body = auth_schema.StepUpRequest(step_up=auth_schema.StepUpVerification(current_password="secret"))
    verify_step_up = MagicMock()
    states = MagicMock()
    job = SimpleNamespace(id=uuid.uuid4())
    with patch.object(coros_router.coros_unlink_service, "request_unlink", return_value=job) as unlink:
        result = coros_router.coros_unlink(
            request=MagicMock(),
            response=MagicMock(),
            body=body,
            token_user_id=USER_ID,
            verify_step_up=verify_step_up,
            db=db,
            sync_states=states,
        )

    assert result is job
    unlink.assert_called_once_with(USER_ID, body.step_up, verify_step_up, states, db)


def test_every_route_declares_a_scope():
    for route in coros_router.router.routes:
        dependencies = {dependency.call for dependency in route.dependant.dependencies}
        assert auth_dependencies.check_scopes in dependencies
