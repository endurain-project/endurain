"""The external account links an operator adds to the settings menu (``ACCOUNT_PORTAL_LINKS``).

The one model validates the setting at startup and is the shape the public server settings serve. It reads no
settings, so a pure layer may import it.
"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

import core.i18n as core_i18n
import core.redirect_schemes as core_redirect_schemes

_Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class AccountPortalLink(BaseModel):
    """One external link every user sees in their settings.

    Attributes:
        url: An ``https://`` address, or a path on the same origin.
        label: The link text, used when there is no translation for the user's language.
        translations: The link text per language, keyed by language code.
    """

    # A misspelled key would otherwise drop its text without a word.
    model_config = ConfigDict(extra="forbid")

    url: _Text = Field(description="An `https://` address, or a path on the same origin")
    label: _Text = Field(description="Link text when there is no translation for the user's language")
    translations: dict[str, _Text] = Field(
        default_factory=dict, description="Link text per language code, such as `pt-PT`"
    )

    @field_validator("url")
    @classmethod
    def _require_a_safe_address(cls, url: str) -> str:
        """Accept a same-origin path or ``https://host...``; lower-case the scheme.

        Raises:
            ValueError: If the address is anything else.
        """
        # Browsers drop tabs and newlines and read a backslash as a slash, either of which can turn a path into
        # ``//host``.
        if url.isprintable() and " " not in url and "\\" not in url:
            if url.startswith("/") and not url.startswith("//"):
                return url
            address = core_redirect_schemes.normalise_redirect_uri(url)
            if core_redirect_schemes.is_https_address_with_host(address):
                return address
        raise ValueError("url must be an https://host/... address or a path starting with a single /")

    @field_validator("translations")
    @classmethod
    def _require_supported_languages(cls, translations: dict[str, str]) -> dict[str, str]:
        """Refuse a language code Endurain does not have, whose text no user would ever see.

        Raises:
            ValueError: If a key is not a supported language code.
        """
        if unknown := sorted(set(translations) - core_i18n.SUPPORTED_LOCALES):
            supported = ", ".join(sorted(core_i18n.SUPPORTED_LOCALES))
            raise ValueError(f"unknown language codes {unknown}; the codes are {supported}")
        return translations
