"""Explicit operator and outbound-origin policy for a trusted testnet.

An allowlist trusts the operator's DNS/resolution infrastructure. It is not
an IP-address sandbox and does not authenticate incoming peer messages.
"""
import hmac
import re
from dataclasses import dataclass
from urllib.parse import urlsplit


ADMIN_ENDPOINTS = frozenset({"mine", "add_peer_endpoint", "discover_peers", "sync", "cancel_mining"})


def validate_admin_token(token):
    if token is not None and (not isinstance(token, str)
                              or not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", token)):
        raise ValueError("Admin token must contain 32–256 URL-safe ASCII characters.")
    return token


@dataclass(frozen=True)
class NetworkPolicy:
    admin_token: str | None = None
    allowed_origins: frozenset[str] | None = None

    def __post_init__(self):
        validate_admin_token(self.admin_token)

    def permits_admin(self, endpoint, authorization):
        if self.admin_token is None or endpoint not in ADMIN_ENDPOINTS:
            return True
        if not isinstance(authorization, str) or not authorization.startswith("Bearer "):
            return False
        candidate = authorization[7:]
        if not candidate.isascii() or len(candidate) > 256:
            return False
        return hmac.compare_digest(self.admin_token, candidate)

    def permits_origin(self, origin):
        return self.allowed_origins is None or origin in self.allowed_origins

    def require_outbound(self, url, normalize_origin):
        parsed = urlsplit(url)
        origin = normalize_origin(f"{parsed.scheme}://{parsed.netloc}")
        if origin is None or not self.permits_origin(origin):
            raise ValueError("Outbound peer origin is not allowed.")
