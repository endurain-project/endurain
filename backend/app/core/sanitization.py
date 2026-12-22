"""Sanitization utilities for user-generated content.

Provides functions to sanitize markdown and HTML content
to prevent XSS attacks while preserving safe formatting, to
escape search text before it goes into a SQL ``LIKE`` pattern, and to
match search text case-insensitively in SQL.

Backed by ``nh3`` (Rust ``ammonia``) rather than ``bleach``, which is
unmaintained. Beyond maintenance, ``nh3`` validates attribute *values* and not
only their names: ``bleach`` let ``<a href="javascript:...">`` through, because
``href`` was on the allowed-attribute list regardless of the scheme it carried.
:data:`ALLOWED_URL_SCHEMES` is the explicit allowlist that replaces it.
"""

import html
import re

import nh3
from sqlalchemy import ColumnElement, SQLColumnExpression, String, func, literal, literal_column

# Allowed HTML tags for markdown content
ALLOWED_TAGS = {
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "p",
    "br",
    "hr",
    "ul",
    "ol",
    "li",
    "blockquote",
    "code",
    "pre",
    "strong",
    "em",
    "del",
    "a",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
}

# Allowed HTML attributes for markdown content. ``rel`` is deliberately absent:
# ``link_rel`` below sets it on every link, and nh3 refuses to let a document
# also supply its own so the guard cannot be overridden from the content.
ALLOWED_ATTRIBUTES = {
    "a": {"href", "title", "target"},
}

# URL schemes an ``href`` may carry. Anything else — ``javascript:``, ``data:``,
# ``vbscript:``, ``file:`` — has the attribute dropped.
ALLOWED_URL_SCHEMES = {"http", "https", "mailto"}

#: The PostgreSQL ICU collation (created by an Alembic revision) that compares text case-insensitively at the
#: secondary level: ``Σ`` equals ``ς``, composed equals decomposed, accents and ``ß`` stay different.
CASE_INSENSITIVE_COLLATION = "case_insensitive"

#: PostgreSQL's predefined root-locale ICU collation, which lower-cases every script (the database's own collation
#: may be ``C``, which lower-cases only ASCII).
_ICU_ROOT_COLLATION = "und-x-icu"

# Maximum length for markdown fields
MAX_MARKDOWN_LENGTH = 2500

#: A Markdown autolink, which an HTML parser reads as an unknown tag. Its bare address is a link in Markdown too.
_AUTOLINK = re.compile(r"<((?:https?://|mailto:)[^\s<>]+)>", re.IGNORECASE)

#: A tag of cleaned HTML: the only place it holds an unescaped ``<``. A quoted attribute value may hold any ``>``.
_CLEANED_TAG = re.compile(r"""(<(?:[^>"]|"[^"]*")*>)""")

#: The characters ``nh3`` escapes in text. A ``<`` is left out where an HTML parser would open a tag, a comment or a
#: declaration with it, and an ``&`` is matched with what follows it, for :func:`_unescaped` to judge.
_ESCAPED = re.compile(r"&(?:gt|nbsp);|&lt;(?![A-Za-z/!?])|&amp;(?=(#?\w*;?))", re.ASCII)


def sanitize_markdown(content: str | None) -> str | None:
    """Sanitize markdown content to prevent XSS attacks.

    Strips dangerous HTML tags and attributes while preserving
    safe markdown formatting elements.

    Args:
        content: The raw markdown/HTML content to sanitize.

    Returns:
        Sanitized content safe for storage and display, at most
        :data:`MAX_MARKDOWN_LENGTH` characters, or None if input is None.
    """
    if content is None:
        return None

    if not isinstance(content, str):
        return None

    # Cleaning drops markup but can lengthen what it keeps (``rel`` on a link), so the
    # cleaned length is not the input length. Double a prefix from the limit
    # until its cleaned form no longer fits, then binary search below it: only
    # prefixes up to about twice the kept length are cleaned, however long the
    # input. The cleaned length does not strictly grow with the prefix (a cut
    # inside a tag drops it, unclosed tags gain closing tags), so the result
    # always fits but can be a little shorter than the longest prefix that does.
    fits, too_long = 0, MAX_MARKDOWN_LENGTH
    while too_long < len(content) and len(clean_markdown(content[:too_long])) <= MAX_MARKDOWN_LENGTH:
        fits, too_long = too_long, too_long * 2
    if too_long >= len(content):
        cleaned = clean_markdown(content)
        if len(cleaned) <= MAX_MARKDOWN_LENGTH:
            return cleaned
        too_long = len(content)
    while too_long - fits > 1:
        middle = (fits + too_long) // 2
        if len(clean_markdown(content[:middle])) <= MAX_MARKDOWN_LENGTH:
            fits = middle
        else:
            too_long = middle
    return clean_markdown(content[:fits])


def _unescaped(match: re.Match[str]) -> str:
    """Return the character an escape found by :data:`_ESCAPED` stands for.

    Args:
        match: The escape.

    Returns:
        The character, or the escape itself for an ``&`` that would start a character reference with what follows it.
    """
    following = match[1]
    if following is not None and html.unescape(f"&{following}") != f"&{following}":
        return match[0]
    return html.unescape(match[0])


def clean_markdown(content: str) -> str:
    """Return markdown content with only the allowed tags, attributes and URL schemes.

    The text is kept as written: ``nh3`` returns HTML, in which ``>``, ``&``, ``<`` and a no-break space are escaped,
    and that would undo the Markdown they are part of (a quote's ``>``) and show in an editor. They are given back
    wherever an HTML parser still reads them as text, so the content is as safe to render as the escaped one.
    Cleaning it again gives no other character back.

    Args:
        content: The raw markdown/HTML content.

    Returns:
        The cleaned content.
    """
    cleaned = nh3.clean(
        _AUTOLINK.sub(r"\1", content),
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        url_schemes=ALLOWED_URL_SCHEMES,
        link_rel="noopener noreferrer",
    )
    # Split on a capturing group, so the tags are the odd parts.
    parts = _CLEANED_TAG.split(cleaned)
    parts[::2] = [_ESCAPED.sub(_unescaped, text) for text in parts[::2]]
    return "".join(parts)


def sanitize_attribution(content: str | None) -> str | None:
    """Sanitize attribution text to prevent XSS attacks.

    Allows only <a> tags with safe attributes for
    attribution links.

    Args:
        content: Raw attribution string.

    Returns:
        Sanitized string with only safe HTML,
        or None if input is None.
    """
    if content is None:
        return None

    if not isinstance(content, str):
        return None

    return nh3.clean(
        content,
        tags={"a"},
        attributes={"a": {"href", "title", "target"}},
        url_schemes=ALLOWED_URL_SCHEMES,
        link_rel="noopener noreferrer",
    )


def escape_like(term: str) -> str:
    r"""Escape SQL LIKE wildcards in a user-provided term.

    Escapes ``\``, ``%`` and ``_`` so they are matched literally. Use together
    with ``.like(..., escape="\\")`` to keep user input from injecting LIKE
    wildcards into search filters.

    Args:
        term: Raw search term.

    Returns:
        Escaped search term safe for use inside a ``LIKE`` pattern.
    """
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _folded(text: SQLColumnExpression[str | None]) -> ColumnElement[str]:
    """Return ``text`` lower-cased by ICU, with every final sigma made a plain one, in NFKC normal form.

    It is normalized before lower-casing, so that a compatibility form lower-cases like its plain one, and again
    after, because lower-casing can leave a letter decomposed (``J`` with a combining caron lower-cases to ``j``
    and the caron, where the stored ``ǰ`` is one code point).
    """
    nfkc: ColumnElement[str] = literal_column("NFKC")
    lowered = func.lower(func.normalize(text, nfkc).collate(_ICU_ROOT_COLLATION))
    return func.normalize(func.translate(lowered, "\u03c2", "\u03c3"), nfkc)


def contains_ignoring_case(column: SQLColumnExpression[str | None], term: str) -> ColumnElement[bool]:
    """Match the rows whose ``column`` contains ``term``, ignoring case and Unicode form.

    Both sides are folded the same way in SQL, so they compare much as :data:`CASE_INSENSITIVE_COLLATION` does:
    ``Σ`` matches ``ς``, composed matches decomposed and full-width matches ASCII, while accents and ``ß`` against
    ``ss`` stay different. PostgreSQL before 18 refuses ``LIKE`` on that nondeterministic collation, so the search
    folds instead. ``%`` and ``_`` in the term match literally, and a ``NULL`` column matches nothing.

    Unlike the collation, the match is on code points, so a term that ends on a base letter also matches that letter
    when it carries a combining mark with no composed form: ``İ`` lower-cases to ``i`` and a combining dot, so ``i``
    finds ``İstanbul``. Nickname equality and uniqueness use the collation and keep the two apart.

    Args:
        column: The text column to search.
        term: The search text, as the user typed it.

    Returns:
        The condition.
    """
    return func.strpos(_folded(column), _folded(literal(term, String))) > 0
