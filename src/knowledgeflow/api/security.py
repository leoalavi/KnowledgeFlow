"""API key authentication.

Keys are long random strings, so a fast hash is appropriate. A slow password hash only helps
with guessable secrets.
"""

import hmac
from collections.abc import Mapping
from hashlib import sha256

from knowledgeflow.domain.errors import AuthenticationError


class ApiKeyAuthenticator:
    def __init__(self, key_hashes: Mapping[str, str]) -> None:
        self._key_hashes = dict(key_hashes)

    def authenticate(self, api_key: str | None) -> str:
        presented = sha256((api_key or "").encode()).hexdigest()
        matched: str | None = None
        for client_id, expected in self._key_hashes.items():  # No early exit: constant time.
            if hmac.compare_digest(presented, expected):
                matched = client_id
        if matched is None or not api_key:
            raise AuthenticationError("A valid API key is required in the X-API-Key header.")
        return matched
