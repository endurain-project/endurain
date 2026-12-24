"""
Tests for core.sanitization module.

Verifies:
1. Markdown sanitization removes dangerous tags
2. Plain text sanitization strips all HTML
3. Attribution sanitization allows only safe link tags
4. None and non-string input handling
5. Length limits enforcement
6. XSS attack prevention
"""

import nh3
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from core import sanitization

#: Fragments that markup, character references and attributes can be put together from.
_PIECES = [
    *(
        "<",
        ">",
        "&",
        '"',
        "'",
        "/",
        "!",
        "?",
        "=",
        " ",
        "\n",
        ";",
        "#",
        "-",
        "`",
        "\u00a0",
        "x",
        "6",
        "&#",
        "&#x",
    ),
    *("lt;", "gt;", "amp;", "&lt;", "&gt;", "&amp;", "&nbsp;", "&copy", "#60;", "x3c;", "&#60;", "&amp;lt;"),
    *("<b>", "</b>", "<p>", "<a href=", '<a href="', "javascript:", "<script>", "</script>", "<img src=x "),
    *("onerror=alert(1)", "<!--", "-->", "<svg", "<pre>", "<code>", "<table>", "<td>", "script", "https://"),
]


def _nh3_clean(content: str) -> str:
    """Clean HTML as ``clean_markdown`` does, with every special character of the text left escaped."""
    return nh3.clean(
        content,
        tags=sanitization.ALLOWED_TAGS,
        attributes=sanitization.ALLOWED_ATTRIBUTES,
        url_schemes=sanitization.ALLOWED_URL_SCHEMES,
        link_rel="noopener noreferrer",
    )


class TestSanitizeMarkdown:
    """Tests for sanitize_markdown function."""

    def test_sanitize_markdown_none(self):
        """Test that None input returns None."""
        result = sanitization.sanitize_markdown(None)
        assert result is None

    def test_sanitize_markdown_non_string(self):
        """Test that non-string input returns None."""
        assert sanitization.sanitize_markdown(123) is None
        assert sanitization.sanitize_markdown([]) is None
        assert sanitization.sanitize_markdown({}) is None

    def test_sanitize_markdown_plain_text(self):
        """Test sanitizing plain text preserves content."""
        content = "This is plain text content"
        result = sanitization.sanitize_markdown(content)
        assert result == content

    def test_sanitize_markdown_safe_tags(self):
        """Test that safe HTML tags are preserved."""
        content = "<p>Paragraph</p><strong>Bold</strong><em>Italic</em>"
        result = sanitization.sanitize_markdown(content)
        assert "<p>" in result
        assert "<strong>" in result
        assert "<em>" in result

    def test_sanitize_markdown_removes_script_tags(self):
        """Test that script tags are removed."""
        content = '<p>Safe content</p><script>alert("XSS")</script>'
        result = sanitization.sanitize_markdown(content)
        assert "<script>" not in result
        assert "</script>" not in result
        assert "Safe content" in result
        # Note: bleach removes tags but preserves text content

    def test_sanitize_markdown_removes_onclick(self):
        """Test that onclick attributes are removed."""
        content = "<p onclick=\"alert('XSS')\">Click me</p>"
        result = sanitization.sanitize_markdown(content)
        assert "onclick" not in result
        assert "Click me" in result

    def test_sanitize_markdown_preserves_safe_links(self):
        """Test that safe link attributes are preserved."""
        content = '<a href="https://example.com" title="Example">Link</a>'
        result = sanitization.sanitize_markdown(content)
        assert '<a href="https://example.com"' in result
        assert 'title="Example"' in result

    def test_sanitize_markdown_removes_unsafe_link_attributes(self):
        """Test that unsafe link attributes are removed."""
        content = '<a href="https://example.com" onclick="alert(\'XSS\')">Link</a>'
        result = sanitization.sanitize_markdown(content)
        assert "onclick" not in result
        assert "href" in result

    def test_sanitize_markdown_heading_tags(self):
        """Test that heading tags are preserved."""
        content = "<h1>Title</h1><h2>Subtitle</h2><h3>Section</h3>"
        result = sanitization.sanitize_markdown(content)
        assert "<h1>" in result
        assert "<h2>" in result
        assert "<h3>" in result

    def test_sanitize_markdown_list_tags(self):
        """Test that list tags are preserved."""
        content = "<ul><li>Item 1</li><li>Item 2</li></ul>"
        result = sanitization.sanitize_markdown(content)
        assert "<ul>" in result
        assert "<li>" in result

    def test_sanitize_markdown_code_tags(self):
        """Test that code tags are preserved."""
        content = "<pre><code>const x = 1;</code></pre>"
        result = sanitization.sanitize_markdown(content)
        assert "<pre>" in result
        assert "<code>" in result

    def test_sanitize_markdown_table_tags(self):
        """Test that table tags are preserved."""
        content = "<table><tr><th>Header</th></tr><tr><td>Data</td></tr></table>"
        result = sanitization.sanitize_markdown(content)
        assert "<table>" in result
        assert "<tr>" in result
        assert "<th>" in result
        assert "<td>" in result

    def test_sanitize_markdown_removes_iframe(self):
        """Test that iframe tags are removed."""
        content = '<p>Content</p><iframe src="https://malicious.com"></iframe>'
        result = sanitization.sanitize_markdown(content)
        assert "<iframe>" not in result
        assert "Content" in result

    def test_sanitize_markdown_removes_object_embed(self):
        """Test that object and embed tags are removed."""
        content = '<object data="file.swf"></object><embed src="file.swf">'
        result = sanitization.sanitize_markdown(content)
        assert "<object>" not in result
        assert "<embed>" not in result

    def test_sanitize_markdown_max_length(self):
        """Test that content is truncated at max length."""
        content = "a" * 3000  # Exceeds MAX_MARKDOWN_LENGTH (2500)
        result = sanitization.sanitize_markdown(content)
        assert len(result) == 2500

    def test_sanitize_markdown_lengthened_content_fits_max_length(self):
        """Test that content lengthened by cleaning (``rel`` on each link) is still cut to max length."""
        result = sanitization.sanitize_markdown('<a href="/x">a</a>' * 130)
        assert 2400 < len(result) <= sanitization.MAX_MARKDOWN_LENGTH

    @pytest.mark.parametrize(
        "content",
        [
            "> a quote\n> in two lines",
            "warm-up -> intervals",
            "R&D at AT&T, `a && b`",
            "HR < 150, 5<6, I <3 this",
            "5\u00a0km",
            "a << b >> c",
            "[link](https://example.com/?a=1&b=2)",
        ],
    )
    def test_plain_text_is_kept_as_typed(self, content):
        assert sanitization.sanitize_markdown(content) == content

    @pytest.mark.parametrize(
        ("content", "cleaned"),
        [
            # Text that reads as a tag or a character reference once unescaped stays escaped.
            ("&lt;script&gt;alert(1)&lt;/script&gt;", "&lt;script>alert(1)&lt;/script>"),
            ("&lt;!-- x", "&lt;!-- x"),
            ("&lt;?x", "&lt;?x"),
            ("&amp;lt;b&amp;gt;", "&amp;lt;b&amp;gt;"),
            ("&amp;#60;img", "&amp;#60;img"),
            ("&amp;copy 2026", "&amp;copy 2026"),
            # An attribute's value is left as the cleaner wrote it.
            (
                '<a href="/x?a=1&amp;b=2" title="a > b">x</a> > y',
                '<a href="/x?a=1&amp;b=2" title="a &gt; b" rel="noopener noreferrer">x</a> > y',
            ),
            # Unescaped, this address would read as ``javascript:``.
            (
                '<a href="java&amp;#115;cript:alert(1)">x</a>',
                '<a href="java&amp;#115;cript:alert(1)" rel="noopener noreferrer">x</a>',
            ),
        ],
    )
    def test_text_that_would_read_as_markup_stays_escaped(self, content, cleaned):
        assert sanitization.sanitize_markdown(content) == cleaned

    def test_an_autolink_keeps_its_address(self):
        assert sanitization.sanitize_markdown("see <https://example.com/a?b=1&c=2>.") == (
            "see https://example.com/a?b=1&c=2."
        )

    @given(content=st.lists(st.sampled_from(_PIECES), max_size=12).map("".join))
    @settings(max_examples=2000, deadline=None)
    def test_cleaned_text_is_the_same_safe_html_and_cleans_to_itself(self, content):
        """Whatever is put together, giving characters back never changes what an HTML parser reads."""
        cleaned = sanitization.clean_markdown(content)
        escaped = _nh3_clean(sanitization._AUTOLINK.sub(r"\1", content))
        escaped_again = _nh3_clean(escaped)
        assert _nh3_clean(cleaned) == escaped_again
        # nh3 rewrites some of its own output, such as a table inside a table.
        if escaped_again == escaped:
            assert sanitization.clean_markdown(cleaned) == cleaned

    def test_sanitize_markdown_keeps_content_that_fits_once_cleaned(self):
        """Test that content over max length is kept whole when cleaning brings it under."""
        row = '<tr><td align="left" valign="center">Distance</td></tr>'
        content = "<table>" + row * 60 + "</table>"
        assert len(content) > sanitization.MAX_MARKDOWN_LENGTH
        result = sanitization.sanitize_markdown(content)
        assert result.count("Distance") == 60
        assert result.endswith("</table>")

    def test_sanitize_markdown_cleans_only_a_bounded_prefix_of_long_content(self, monkeypatch):
        """Test that long content is not cleaned in full, only prefixes near the kept length."""
        cleaned_lengths = []
        clean = sanitization.nh3.clean

        def recording_clean(content, **kwargs):
            cleaned_lengths.append(len(content))
            return clean(content, **kwargs)

        monkeypatch.setattr(sanitization.nh3, "clean", recording_clean)
        result = sanitization.sanitize_markdown("a" * 1_000_000)
        assert result == "a" * sanitization.MAX_MARKDOWN_LENGTH
        assert max(cleaned_lengths) <= 2 * sanitization.MAX_MARKDOWN_LENGTH

    def test_sanitize_markdown_empty_string(self):
        """Test that empty string is handled correctly."""
        result = sanitization.sanitize_markdown("")
        assert result == ""

    def test_sanitize_markdown_unicode_content(self):
        """Test that unicode content is preserved."""
        content = "<p>Hello 世界 🌍</p>"
        result = sanitization.sanitize_markdown(content)
        assert "世界" in result
        assert "🌍" in result


class TestSanitizeAttribution:
    """Tests for sanitize_attribution function."""

    def test_sanitize_attribution_none(self):
        """Test that None input returns None."""
        result = sanitization.sanitize_attribution(None)
        assert result is None

    def test_sanitize_attribution_non_string(self):
        """Test that non-string input returns None."""
        assert sanitization.sanitize_attribution(123) is None
        assert sanitization.sanitize_attribution([]) is None

    def test_sanitize_attribution_plain_text(self):
        """Test that plain text is preserved."""
        content = "Photo by John Doe"
        result = sanitization.sanitize_attribution(content)
        assert result == content

    def test_sanitize_attribution_preserves_links(self):
        """Test that link tags are preserved."""
        content = '<a href="https://example.com">John Doe</a>'
        result = sanitization.sanitize_attribution(content)
        assert "<a" in result
        assert 'href="https://example.com"' in result
        assert "John Doe" in result

    def test_sanitize_attribution_link_attributes(self):
        """Test that safe link attributes are preserved."""
        content = '<a href="https://example.com" title="Author" target="_blank" rel="noopener">John</a>'
        result = sanitization.sanitize_attribution(content)
        assert 'href="https://example.com"' in result
        assert 'title="Author"' in result
        assert 'target="_blank"' in result
        # ``rel`` is set by the sanitizer, not carried over from the document, so
        # the guard cannot be weakened by the content it is protecting against.
        assert 'rel="noopener noreferrer"' in result

    def test_sanitize_attribution_removes_other_tags(self):
        """Test that non-link tags are removed."""
        content = "<p>Photo by <strong>John Doe</strong></p>"
        result = sanitization.sanitize_attribution(content)
        assert "<p>" not in result
        assert "<strong>" not in result
        assert "Photo by" in result
        assert "John Doe" in result

    def test_sanitize_attribution_removes_script(self):
        """Test that script tags are removed."""
        content = 'Photo by <script>alert("XSS")</script>John'
        result = sanitization.sanitize_attribution(content)
        assert "<script>" not in result
        assert "</script>" not in result
        assert "Photo by" in result
        # Note: bleach removes tags but preserves text content

    def test_sanitize_attribution_removes_onclick(self):
        """Test that onclick attributes are removed from links."""
        content = '<a href="https://example.com" onclick="alert(\'XSS\')">John</a>'
        result = sanitization.sanitize_attribution(content)
        assert "onclick" not in result
        assert "href" in result

    def test_sanitize_attribution_empty_string(self):
        """Test that empty string is handled correctly."""
        result = sanitization.sanitize_attribution("")
        assert result == ""

    def test_sanitize_attribution_unicode(self):
        """Test that unicode content is preserved."""
        content = '<a href="https://example.com">作者 🎨</a>'
        result = sanitization.sanitize_attribution(content)
        assert "作者" in result
        assert "🎨" in result


class TestXSSPrevention:
    """Tests for XSS attack prevention across all functions."""

    @pytest.mark.parametrize(
        "malicious_content",
        [
            "<img src=x onerror=\"alert('XSS')\">",
            "<svg onload=\"alert('XSS')\">",
            "<body onload=\"alert('XSS')\">",
            "<input onfocus=\"alert('XSS')\" autofocus>",
            "<select onfocus=\"alert('XSS')\" autofocus>",
            "<textarea onfocus=\"alert('XSS')\" autofocus>",
            "<iframe src=\"javascript:alert('XSS')\">",
            "<object data=\"javascript:alert('XSS')\">",
            '<embed src="data:text/html;base64,PHNjcmlwdD5hbGVydCgnWFNTJyk8L3NjcmlwdD4=">',
            '<link rel="stylesheet" href="javascript:alert(\'XSS\')">',
            "<style>body{background:url(\"javascript:alert('XSS')\")}</style>",
        ],
    )
    def test_markdown_prevents_xss(self, malicious_content):
        """Test that sanitize_markdown prevents various XSS attacks."""
        result = sanitization.sanitize_markdown(malicious_content)
        # Verify dangerous HTML attributes and scripts are removed
        assert "<script" not in result.lower()
        assert "onerror" not in result
        assert "onload" not in result
        # Note: Some content like text inside tags may remain, but tags are stripped

    @pytest.mark.parametrize(
        "malicious_content",
        [
            "<a href=\"javascript:alert('XSS')\">Click</a>",
            '<a onclick="alert(\'XSS\')" href="#">Click</a>',
            '<script>alert("XSS")</script><a href="#">Link</a>',
        ],
    )
    def test_attribution_prevents_xss(self, malicious_content):
        """Test that sanitize_attribution prevents XSS attacks."""
        result = sanitization.sanitize_attribution(malicious_content)
        assert "javascript:" not in result
        assert "onclick" not in result
        assert "<script>" not in result

    @pytest.mark.parametrize(
        ("scheme_url", "expected_kept"),
        [
            ("https://example.com", True),
            ("http://example.com", True),
            ("mailto:someone@example.com", True),
            ("javascript:alert(1)", False),
            ("data:text/html;base64,PHNjcmlwdD4=", False),
            ("vbscript:msgbox(1)", False),
            ("file:///etc/passwd", False),
        ],
    )
    def test_only_allowlisted_href_schemes_survive(self, scheme_url, expected_kept):
        """The sanitizer checks the attribute's *value*, not just its name.

        The previous ``bleach`` backend allowed any ``href`` because ``href`` was
        on the allowed-attribute list, so ``javascript:`` links passed through.
        """
        result = sanitization.sanitize_attribution(f'<a href="{scheme_url}">x</a>')

        assert ("href=" in result) is expected_kept
        # The text always survives; only the dangerous attribute is dropped.
        assert "x</a>" in result


class TestEscapeLike:
    def test_escape_percent(self):
        from core.sanitization import escape_like

        result = escape_like("100%")
        assert result == "100\\%"

    def test_escape_underscore(self):
        from core.sanitization import escape_like

        result = escape_like("test_name")
        assert result == "test\\_name"

    def test_escape_backslash(self):
        from core.sanitization import escape_like

        result = escape_like("foo\\bar")
        assert result == "foo\\\\bar"

    def test_no_escaping_needed(self):
        from core.sanitization import escape_like

        result = escape_like("hello")
        assert result == "hello"

    def test_escape_all(self):
        from core.sanitization import escape_like

        result = escape_like("a%b_c\\d")
        assert result == "a\\%b\\_c\\\\d"
