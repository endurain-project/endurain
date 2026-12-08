"""Refusal of text PostgreSQL cannot store: NUL characters and lone surrogates.

PostgreSQL text cannot hold ``U+0000``, and a surrogate code point (``U+D800`` to ``U+DFFF``) on its own has no UTF-8
form, so either one that reaches a text column, or a response that echoes it, fails and the API answers 500. Neither
has a legitimate use in a path, query string, JSON string or form field, so this middleware answers the validation
problem document (422) before any route runs, whatever field would have received it.

It inspects the path, the query string, a JSON body (decoded as the application decodes it, so an escaped backslash
followed by ``u0000`` text is not mistaken for a NUL, and a surrogate pair written as two escapes is one character)
and a urlencoded form body. Only a JSON body can carry a lone surrogate: the path, the query string and a form field
are percent-decoded as UTF-8 with replacement, so an encoded surrogate arrives as ``U+FFFD``. A multipart body carries
uploads, whose bytes are checked by the upload validators, and is passed through untouched; its text fields decode as
strict UTF-8 or Latin-1, neither of which yields a surrogate. The body is read through the size cap that wraps this
middleware, then replayed to the application intact.
"""

import json
import re
from typing import Any

import anyio.to_thread
from fastapi import status
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

import core.exceptions as core_exceptions

_NUL = "\x00"
_ENCODED_NUL = b"%00"

#: A lone surrogate code point in decoded text.
_SURROGATE = re.compile(r"[\ud800-\udfff]")

#: What a JSON text needs to decode to unstorable text: the escape of a NUL, the escape of a surrogate (hex digits in
#: either case), or a surrogate that ``surrogatepass`` decoding let through from the raw bytes.
_JSON_MAY_HOLD_UNSTORABLE = re.compile(r"\\u(?:0000|[dD][89a-fA-F])|[\ud800-\udfff]")

#: The error entry of each refusal: (message, type).
_NUL_ERROR = ("NUL characters are not allowed", "nul_character")
_SURROGATE_ERROR = ("Unpaired surrogate characters are not allowed", "surrogate_character")


def _content_type(scope: Scope) -> str:
    """Read the media type a request declares, without parameters.

    Args:
        scope: The ASGI connection scope.

    Returns:
        The lower-cased media type, or an empty string when none is declared.
    """
    for name, value in scope["headers"]:
        if name == b"content-type":
            return value.decode("latin-1").split(";", 1)[0].strip().lower()
    return ""


def _unstorable_in(text: str) -> tuple[str, str] | None:
    """Name what in a decoded string PostgreSQL cannot store.

    Args:
        text: A decoded string or object key.

    Returns:
        The error entry of the first problem found, or None when the string can be stored.
    """
    if _NUL in text:
        return _NUL_ERROR
    if _SURROGATE.search(text):
        return _SURROGATE_ERROR
    return None


def _json_unstorable(document: Any) -> tuple[str, str] | None:
    """Name what in any string or object key of a decoded JSON document PostgreSQL cannot store.

    Walks with an explicit stack, so a deeply nested document cannot exhaust the interpreter's recursion limit.

    Args:
        document: The decoded JSON value.

    Returns:
        The error entry of the first problem found, or None when every string can be stored.
    """
    pending = [document]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            if problem := _unstorable_in(item):
                return problem
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, dict):
            for key, value in item.items():
                if problem := _unstorable_in(key):
                    return problem
                pending.append(value)
    return None


def _body_unstorable(content_type: str, body: bytes) -> tuple[str, str] | None:
    r"""Name what in a buffered body the application would read as text PostgreSQL cannot store.

    The body is decoded as ``json.loads`` decodes bytes, with ``surrogatepass``, so a surrogate encoded in the raw
    bytes is seen as the application would see it. A JSON body can otherwise only hold a NUL or a surrogate through
    an escape (``\u0000``, ``\ud800`` to ``\udfff``), since a raw control character is invalid JSON, so a body with
    none of these is not parsed at all; the parse and walk are not free for a large body.

    Args:
        content_type: The request's media type.
        body: The whole request body.

    Returns:
        The error entry of the first problem found, or None. A JSON body that does not parse is left for the
        application to refuse.
    """
    if content_type == "application/x-www-form-urlencoded":
        return _NUL_ERROR if _ENCODED_NUL in body or _NUL.encode() in body else None
    try:
        text = body.decode(json.detect_encoding(body), "surrogatepass")
    except UnicodeDecodeError:
        return None
    if not _JSON_MAY_HOLD_UNSTORABLE.search(text):
        return None
    try:
        return _json_unstorable(json.loads(text))
    except ValueError, RecursionError:
        return None


class UnstorableTextMiddleware:
    """Answer 422 when the path, query string or body of a request holds text PostgreSQL cannot store."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap an ASGI application.

        Args:
            app: The application to protect.
        """
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Check the request, then pass it on with its body replayed.

        Args:
            scope: The ASGI connection scope.
            receive: Receives the request body.
            send: Sends the response.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        if _NUL in scope["path"] or _ENCODED_NUL in scope.get("raw_path", b""):
            await self._refuse("path", _NUL_ERROR, scope, receive, send)
            return
        query = scope.get("query_string", b"")
        if _ENCODED_NUL in query or _NUL.encode() in query:
            await self._refuse("query", _NUL_ERROR, scope, receive, send)
            return

        content_type = _content_type(scope)
        if content_type != "application/x-www-form-urlencoded" and not (
            content_type == "application/json" or content_type.endswith("+json")
        ):
            await self.app(scope, receive, send)
            return

        chunks: list[bytes] = []
        while True:
            message = await receive()
            if message["type"] != "http.request":
                # The client went away before the body was complete; nothing is left to inspect or answer.
                await self.app(scope, _replay(message, receive), send)
                return
            chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                break
        body = b"".join(chunks)

        problem = await anyio.to_thread.run_sync(_body_unstorable, content_type, body)
        if problem is not None:
            await self._refuse("body", problem, scope, receive, send)
            return
        await self.app(scope, _replay({"type": "http.request", "body": body, "more_body": False}, receive), send)

    @staticmethod
    async def _refuse(field: str, problem: tuple[str, str], scope: Scope, receive: Receive, send: Send) -> None:
        """Answer 422 as the validation problem document.

        Args:
            field: The part of the request that held the unstorable text.
            problem: The error entry's message and type.
            scope: The ASGI connection scope.
            receive: Receives the request body.
            send: Sends the response.
        """
        response = core_exceptions.build_problem_response(
            request=Request(scope, receive),
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="validation-failed",
            title="Unprocessable Content",
            detail="The request could not be validated.",
            errors=[{"field": field, "message": problem[0], "type": problem[1]}],
        )
        await response(scope, receive, send)


def _replay(first: Message, receive: Receive) -> Receive:
    """Build a ``receive`` that yields an already-read message first, then defers to the original.

    Args:
        first: The message to deliver on the first call.
        receive: The original ``receive``, used for later messages such as a disconnect.

    Returns:
        The replacing ``receive`` callable.
    """
    pending: list[Message] = [first]

    async def replay() -> Message:
        if pending:
            return pending.pop()
        return await receive()

    return replay
