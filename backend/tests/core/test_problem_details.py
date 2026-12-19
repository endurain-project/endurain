"""Tests for the RFC 9457 problem-details error contract.

The value of a single error shape is that a client writes one error path, so
these assert the shape holds across *every* way the API can fail — a domain
error, a bare HTTPException, and a request
validation failure — not just the happy one.
"""

import uuid

import pytest
from fastapi import FastAPI, HTTPException, Query
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import Request

import core.exceptions as core_exceptions
import core.middleware_request_id as core_middleware_request_id
import core.problem_details as core_problem_details


def _client(*, request_ids: bool = False) -> TestClient:
    app = FastAPI()
    core_exceptions.register_exception_handlers(app)
    if request_ids:
        app.add_middleware(core_middleware_request_id.RequestIdMiddleware)

    @app.get("/domain")
    def _domain():
        raise core_exceptions.NotFoundError("Activity 7 not found")

    @app.get("/unauthenticated-bearer")
    def _unauthenticated_bearer():
        raise core_exceptions.UnauthenticatedError("Bearer token expired")

    @app.get("/unauthenticated-api-key")
    def _unauthenticated_api_key():
        raise core_exceptions.UnauthenticatedError("API key expired", scheme="ApiKey")

    @app.get("/legacy")
    def _legacy():
        raise HTTPException(status_code=403, detail="Nope")

    @app.get("/legacy-dict")
    def _legacy_dict():
        raise HTTPException(status_code=413, detail={"message": "Too big", "code": "file-size-exceeded"})

    @app.get("/validated")
    def _validated(count: int = Query()):
        return {"count": count}

    @app.get("/boom")
    def _boom():
        raise core_exceptions.ProcessingError()

    @app.get("/commit-failed")
    def _commit_failed():
        raise SQLAlchemyError("INSERT INTO users (password) VALUES ('hunter2')")

    return TestClient(app, raise_server_exceptions=False)


class TestProblemDocumentShape:
    def test_domain_error_is_a_problem_document(self):
        resp = _client().get("/domain")

        assert resp.status_code == 404
        assert resp.headers["content-type"].startswith(core_problem_details.PROBLEM_CONTENT_TYPE)
        body = resp.json()
        assert body["type"] == "urn:endurain:error:not-found"
        assert body["title"] == "Not Found"
        assert body["status"] == 404
        assert body["detail"] == "Activity 7 not found"
        assert body["instance"] == "/domain"

    def test_detail_is_preserved_for_existing_clients(self):
        """RFC 9457 names its human-readable member ``detail`` too.

        That is what makes this change additive: a client that only reads
        ``detail`` keeps working untouched.
        """
        assert _client().get("/domain").json()["detail"] == "Activity 7 not found"

    @pytest.mark.parametrize(
        ("path", "authenticate"),
        [
            ("/unauthenticated-bearer", "Bearer"),
            ("/unauthenticated-api-key", "ApiKey"),
        ],
    )
    def test_unauthenticated_error_preserves_problem_and_authenticate_header(self, path, authenticate):
        response = _client().get(path)

        assert response.status_code == 401
        assert response.headers["www-authenticate"] == authenticate
        assert response.headers["content-type"].startswith(core_problem_details.PROBLEM_CONTENT_TYPE)
        assert response.json() == {
            "type": "urn:endurain:error:unauthorized",
            "title": "Unauthorized",
            "status": 401,
            "detail": "Bearer token expired" if authenticate == "Bearer" else "API key expired",
            "instance": path,
        }

    def test_bare_http_exception_gets_the_same_shape(self):
        """A bare HTTPException must not speak a second dialect."""
        resp = _client().get("/legacy")

        assert resp.status_code == 403
        assert resp.headers["content-type"].startswith(core_problem_details.PROBLEM_CONTENT_TYPE)
        body = resp.json()
        assert body["type"] == "urn:endurain:error:forbidden"
        assert body["detail"] == "Nope"

    def test_structured_http_exception_detail_is_flattened(self):
        """The upload helpers raise ``detail={"message":…, "code":…}``."""
        body = _client().get("/legacy-dict").json()

        assert body["status"] == 413
        assert body["detail"] == "Too big"
        # The helper's own code becomes the type, not a nested object.
        assert body["type"] == "urn:endurain:error:file-size-exceeded"

    def test_validation_error_keeps_detail_a_string(self):
        """FastAPI's default 422 makes ``detail`` a list for this one status."""
        resp = _client().get("/validated?count=abc")

        assert resp.status_code == 422
        body = resp.json()
        assert isinstance(body["detail"], str)
        assert body["type"] == "urn:endurain:error:validation-failed"
        assert body["errors"][0]["field"].endswith("count")
        assert body["errors"][0]["message"]

    def test_every_error_path_agrees_on_the_members(self):
        client = _client()
        required = {"type", "title", "status", "detail", "instance"}
        for path in ("/domain", "/legacy", "/legacy-dict", "/validated?count=abc", "/boom"):
            body = client.get(path).json()
            assert required <= set(body), f"{path} is missing {required - set(body)}"


class TestRequestCorrelation:
    def test_request_id_is_included_when_assigned(self):
        body = _client(request_ids=True).get("/domain", headers={"X-Request-ID": "req-123"}).json()

        assert body["request_id"] == "req-123"

    def test_request_id_is_omitted_when_absent(self):
        body = _client().get("/domain").json()

        assert "request_id" not in body


class TestInformationDisclosure:
    def test_internal_errors_stay_opaque(self):
        """A 500 must not leak the cause; it belongs in the log line."""
        body = _client().get("/boom").json()

        assert body["status"] == 500
        assert body["detail"] == "Internal Server Error"


class TestErrorCodesAreStable:
    @pytest.mark.parametrize(
        ("error", "expected_type", "expected_status"),
        [
            (core_exceptions.NotFoundError, "urn:endurain:error:not-found", 404),
            (core_exceptions.OriginalFileMissingError, "urn:endurain:error:original-file-missing", 404),
            (core_exceptions.PermissionDeniedError, "urn:endurain:error:permission-denied", 403),
            (core_exceptions.InvalidInputError, "urn:endurain:error:invalid-input", 400),
            (core_exceptions.InvalidMfaCodeError, "urn:endurain:error:invalid-mfa-code", 400),
            (core_exceptions.EmailVerificationDisabledError, "urn:endurain:error:email-verification-disabled", 403),
            (core_exceptions.MfaEnrolmentRequiredError, "urn:endurain:error:mfa-enrolment-required", 403),
            (core_exceptions.LastSignInMethodError, "urn:endurain:error:last-sign-in-method", 409),
            (core_exceptions.LastAdministratorError, "urn:endurain:error:last-administrator", 409),
            (core_exceptions.ConflictError, "urn:endurain:error:conflict", 409),
            (core_exceptions.UnsupportedFormatError, "urn:endurain:error:unsupported-format", 415),
            (core_exceptions.UnsupportedMediaTypeError, "urn:endurain:error:unsupported-media-type", 415),
            (core_exceptions.ProcessingError, "urn:endurain:error:internal-error", 500),
        ],
    )
    def test_type_urn_and_status(self, error, expected_type, expected_status):
        """These strings are a published contract — clients match on them."""
        instance = error()
        assert core_problem_details.problem_type(instance.code) == expected_type
        assert instance.status_code == expected_status


class TestSameEffortExistsError:
    """A refused manual entry names the activity that already records the effort."""

    def test_renders_a_409_problem_with_the_activity_id_member(self):
        activity_id = uuid.uuid4()
        app = FastAPI()
        core_exceptions.register_exception_handlers(app)

        @app.get("/raises")
        def _raises():
            raise core_exceptions.SameEffortExistsError(activity_id=activity_id)

        response = TestClient(app).get("/raises")

        assert response.status_code == 409
        assert response.headers["content-type"].startswith(core_problem_details.PROBLEM_CONTENT_TYPE)
        body = response.json()
        assert body["type"] == "urn:endurain:error:same-effort-exists"
        assert body["activity_id"] == str(activity_id)

    def test_is_a_conflict_with_a_stable_code(self):
        error = core_exceptions.SameEffortExistsError(activity_id=uuid.uuid4())

        assert isinstance(error, core_exceptions.ConflictError)
        assert (error.status_code, error.code) == (409, "same-effort-exists")


def _request(path: str) -> Request:
    return Request({"type": "http", "method": "GET", "path": path, "headers": [], "query_string": b""})


class TestBuildProblemResponse:
    def test_extension_members_are_included(self):
        request = _request("/x")

        response = core_exceptions.build_problem_response(
            request=request,
            status_code=429,
            code="too-many-requests",
            title="Too Many Requests",
            detail="Slow down",
            retry_after=30,
        )

        assert response.status_code == 429
        assert response.media_type == core_problem_details.PROBLEM_CONTENT_TYPE
        assert b'"retry_after":30' in response.body

    def test_none_extensions_are_dropped(self):
        request = _request("/x")

        response = core_exceptions.build_problem_response(
            request=request,
            status_code=400,
            code="invalid-input",
            title="Bad Request",
            detail="nope",
            errors=None,
        )

        assert b"errors" not in response.body


class TestDatabaseErrorBoundary:
    """A commit failure reaches the database error handler unchanged."""

    def test_an_unwrapped_database_error_is_the_same_opaque_500(self):
        resp = _client().get("/commit-failed")

        assert resp.status_code == 500
        assert resp.headers["content-type"].startswith(core_problem_details.PROBLEM_CONTENT_TYPE)
        body = resp.json()
        assert body["type"] == "urn:endurain:error:internal-error"
        assert body["status"] == 500

    def test_the_statement_and_parameters_are_not_disclosed(self):
        assert "hunter2" not in _client().get("/commit-failed").text


class TestInvalidTokenError:
    """``InvalidTokenError`` is the only 401 a client answers by refreshing its tokens."""

    @staticmethod
    def _raising_client(error: core_exceptions.UnauthenticatedError) -> TestClient:
        app = FastAPI()
        core_exceptions.register_exception_handlers(app)

        @app.get("/token")
        def _token():
            raise error

        return TestClient(app)

    def test_default_challenge_names_invalid_token(self):
        response = self._raising_client(core_exceptions.InvalidTokenError("Token is expired.")).get("/token")

        assert response.status_code == 401
        assert response.headers["www-authenticate"] == 'Bearer error="invalid_token"'
        assert response.json()["type"] == "urn:endurain:error:invalid-token"
        assert response.json()["detail"] == "Token is expired."

    def test_request_without_token_gets_a_bare_challenge(self):
        response = self._raising_client(core_exceptions.InvalidTokenError("Missing", scheme="Bearer")).get("/token")

        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.json()["type"] == "urn:endurain:error:invalid-token"

    def test_other_unauthorized_errors_keep_their_own_type(self):
        response = self._raising_client(core_exceptions.UnauthenticatedError("Wrong password")).get("/token")

        assert response.json()["type"] == "urn:endurain:error:unauthorized"
