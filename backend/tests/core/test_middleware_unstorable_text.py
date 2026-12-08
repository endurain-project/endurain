"""NUL characters and lone surrogates are refused before they reach a text column, which PostgreSQL cannot store."""

import ast
import json
import pathlib

import pytest
from fastapi import FastAPI, Form, Request, UploadFile
from fastapi.testclient import TestClient
from pydantic import BaseModel

import core.exceptions as core_exceptions
import core.middleware_body_limit as body_limit
import core.middleware_unstorable_text as unstorable_text


class Payload(BaseModel):
    name: str


@pytest.fixture
def client():
    app = FastAPI()
    core_exceptions.register_exception_handlers(app)
    # The inner middleware is added first, so the body cap wraps it and still sees the stream.
    app.add_middleware(unstorable_text.UnstorableTextMiddleware)
    app.add_middleware(body_limit.BodySizeLimitMiddleware)

    @app.post("/json")
    def json_route(payload: Payload):
        return {"name": payload.name}

    @app.post("/raw")
    async def raw(request: Request):
        return {"size": len(await request.body())}

    @app.post("/login")
    def login(username: str = Form(), password: str = Form()):
        return {"username": username}

    @app.post("/upload")
    def upload(file: UploadFile):
        return {"name": file.filename}

    @app.get("/search")
    def search(q: str = ""):
        return {"q": q}

    @app.get("/things/{name}")
    def thing(name: str):
        return {"name": name}

    return TestClient(app)


def _refused(response, field, error_type="nul_character"):
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["type"] == "urn:endurain:error:validation-failed"
    assert body["errors"][0]["field"] == field
    assert body["errors"][0]["type"] == error_type


def _json(client, body: bytes, path: str = "/raw"):
    return client.post(path, content=body, headers={"content-type": "application/json"})


class TestRefused:
    def test_a_json_string_with_an_escaped_nul(self, client):
        _refused(
            client.post("/json", content=b'{"name": "a\\u0000b"}', headers={"content-type": "application/json"}), "body"
        )

    def test_a_json_key_with_an_escaped_nul(self, client):
        _refused(client.post("/raw", content=b'{"a\\u0000": 1}', headers={"content-type": "application/json"}), "body")

    def test_a_nul_nested_in_a_json_structure(self, client):
        body = json.dumps({"a": [{"b": ["x\u0000"]}]})

        _refused(client.post("/raw", content=body, headers={"content-type": "application/json"}), "body")

    def test_a_nul_written_in_upper_case_hex_digits(self, client):
        _refused(client.post("/raw", content=b'["\\u0000"]', headers={"content-type": "application/json"}), "body")

    def test_a_login_form_field(self, client):
        _refused(client.post("/login", data={"username": "bob\x00", "password": "x"}), "body")

    def test_a_percent_encoded_nul_in_a_form(self, client):
        response = client.post(
            "/login",
            content=b"username=bob%00&password=x",
            headers={"content-type": "application/x-www-form-urlencoded"},
        )

        _refused(response, "body")

    def test_a_query_string(self, client):
        _refused(client.get("/search?q=a%00b"), "query")

    def test_a_path(self, client):
        _refused(client.get("/things/a%00b"), "path")


class TestLoneSurrogatesRefused:
    @pytest.mark.parametrize(
        "body",
        [
            b'{"name": "a\\ud800b"}',
            b'{"name": "a\\uDFFFb"}',
            b'{"name": "a\\uDbFfb"}',
            b'{"name": "\\ude00\\ud83d"}',
            b'{"name": "\\ud83d"}',
        ],
        ids=["high", "low-upper-case", "mixed-case", "pair-in-the-wrong-order", "high-at-the-end"],
    )
    def test_an_escaped_lone_surrogate_in_a_json_string(self, client, body):
        _refused(_json(client, body, "/json"), "body", "surrogate_character")

    def test_an_escaped_lone_surrogate_in_a_json_key(self, client):
        _refused(_json(client, b'{"a\\udc00": 1}'), "body", "surrogate_character")

    def test_a_lone_surrogate_nested_in_a_json_structure(self, client):
        _refused(_json(client, b'{"a": [{"b": ["x\\ud800"]}]}'), "body", "surrogate_character")

    def test_a_surrogate_encoded_in_the_raw_utf_8_bytes(self, client):
        """``json.loads`` decodes bytes with ``surrogatepass``, so the route would receive the surrogate."""
        _refused(_json(client, b'{"name": "a\xed\xa0\x80b"}'), "body", "surrogate_character")

    def test_a_lone_surrogate_in_the_raw_utf_16_code_units(self, client):
        body = '{"name": "a'.encode("utf-16-le") + b"\x00\xd8" + '"}'.encode("utf-16-le")

        _refused(_json(client, body), "body", "surrogate_character")


class TestAccepted:
    def test_an_escaped_backslash_followed_by_u0000_text_is_not_a_nul(self, client):
        response = client.post(
            "/json", content=b'{"name": "a\\\\u0000b"}', headers={"content-type": "application/json"}
        )

        assert response.json() == {"name": "a\\u0000b"}

    def test_a_surrogate_pair_written_as_two_escapes_is_one_character(self, client):
        assert _json(client, b'{"name": "\\ud83d\\ude00"}', "/json").json() == {"name": "\U0001f600"}

    def test_an_escaped_backslash_followed_by_surrogate_text_is_not_a_surrogate(self, client):
        assert _json(client, b'{"name": "a\\\\ud800"}', "/json").json() == {"name": "a\\ud800"}

    def test_an_encoded_surrogate_in_a_query_or_form_arrives_as_the_replacement_character(self, client):
        """Percent-decoding replaces what is not UTF-8, so neither can carry a surrogate or is checked for one."""
        form = client.post(
            "/login",
            content=b"username=a%ED%A0%80&password=x",
            headers={"content-type": "application/x-www-form-urlencoded"},
        )

        assert client.get("/search?q=a%ED%A0%80").json() == {"q": "a\ufffd\ufffd\ufffd"}
        assert form.json() == {"username": "a\ufffd\ufffd\ufffd"}

    def test_a_normal_json_body_reaches_the_route_intact(self, client):
        assert client.post("/json", json={"name": "Ana"}).json() == {"name": "Ana"}

    def test_a_large_body_is_replayed_whole(self, client):
        body = json.dumps({"name": "x" * 500_000})

        assert client.post("/raw", content=body, headers={"content-type": "application/json"}).json() == {
            "size": len(body)
        }

    def test_a_normal_form_reaches_the_route(self, client):
        assert client.post("/login", data={"username": "bob", "password": "x"}).json() == {"username": "bob"}

    def test_an_invalid_json_body_is_left_to_the_route_to_refuse(self, client):
        response = client.post("/json", content=b"{not json", headers={"content-type": "application/json"})

        assert response.status_code == 422
        assert response.json()["errors"][0]["field"] != "body"

    def test_a_multipart_upload_is_not_inspected(self, client):
        response = client.post("/upload", files={"file": ("a.bin", b"\x00\x00%00\\u0000")})

        assert response.json() == {"name": "a.bin"}

    def test_a_request_without_a_body_or_query_passes(self, client):
        assert client.get("/search?q=ok").json() == {"q": "ok"}

    def test_a_percent_encoded_percent_followed_by_digits_is_not_a_nul(self, client):
        assert client.get("/search?q=%2500").json() == {"q": "%00"}

    def test_an_oversized_body_is_still_refused_by_the_cap(self, client, monkeypatch):
        monkeypatch.setattr(body_limit, "MAX_BODY_BYTES", 100)

        response = client.post("/raw", content=b"[" + b"1," * 200 + b"1]", headers={"content-type": "application/json"})

        assert response.status_code == 413


class TestJsonIsParsedOnlyWhenItCanHoldUnstorableText:
    def test_a_large_body_without_the_escape_passes(self, client):
        body = json.dumps({"name": "x" * 100_000})

        response = client.post("/raw", content=body, headers={"content-type": "application/json"})

        assert response.json() == {"size": len(body)}

    @pytest.mark.parametrize("encoding", ["utf-16", "utf-32", "utf-16-le"])
    def test_a_utf_16_or_32_body_with_an_escaped_nul_is_refused(self, client, encoding):
        body = '{"name": "a\\u0000b"}'.encode(encoding)

        _refused(client.post("/raw", content=body, headers={"content-type": "application/json"}), "body")

    def test_a_utf_16_body_without_one_passes(self, client):
        body = '{"name": "ab"}'.encode("utf-16")

        assert client.post("/raw", content=body, headers={"content-type": "application/json"}).json() == {
            "size": len(body)
        }

    def test_a_body_that_is_not_text_is_left_to_the_route(self, client):
        body = b"\xff\xfe\xfd\x00\x00"

        assert client.post("/raw", content=body, headers={"content-type": "application/json"}).status_code == 200


def _middleware_registration_order() -> list[str]:
    """Name the classes ``create_app`` passes to ``add_middleware``, in call order."""
    tree = ast.parse((pathlib.Path(__file__).resolve().parents[2] / "app" / "main.py").read_text())
    create_app = next(
        node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "create_app"
    )
    calls = sorted(
        (
            node
            for node in ast.walk(create_app)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "add_middleware"
        ),
        key=lambda node: (node.lineno, node.col_offset),
    )
    return [ast.unparse(call.args[0]).rsplit(".", 1)[-1] for call in calls]


def test_the_application_installs_it_inside_the_body_cap():
    """A middleware added earlier sits inside one added later (the last added is the outermost).

    main.py builds the app on import and needs a full deployment environment, so the registration order is read
    from the ``add_middleware`` calls rather than from ``app.user_middleware``.
    """
    order = _middleware_registration_order()

    assert order.count("UnstorableTextMiddleware") == 1
    assert order.index("UnstorableTextMiddleware") < order.index("BodySizeLimitMiddleware")
