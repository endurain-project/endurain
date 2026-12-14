"""Authentication constants."""

from datetime import timedelta
from typing import Final

#: How often an API key's last-used time is stamped at most, so a key reading data does not write a row per request.
API_KEY_LAST_USED_INTERVAL: Final[timedelta] = timedelta(minutes=5)

#: Longest refresh token accepted, in a request body or a cookie. A refresh token is a signed JWT of a few claims, well
#: under 2 KB in practice; the bound matches the one on an identity provider's logout token.
REFRESH_TOKEN_MAX_LENGTH: Final[int] = 16_384
