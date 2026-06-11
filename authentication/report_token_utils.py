import uuid
from django.core.cache import cache

REPORT_TOKEN_TTL = 3600  # 1 hour
CACHE_PREFIX = "report_token:"


def create_report_token(jwt_token: str) -> str:
    """Store a JWT under a UUID key and return the UUID."""
    token_id = str(uuid.uuid4())
    cache.set(f"{CACHE_PREFIX}{token_id}", jwt_token, timeout=REPORT_TOKEN_TTL)
    return token_id


def resolve_report_token(token_id: str) -> str | None:
    """Return the JWT for a given UUID, or None if expired/missing."""
    return cache.get(f"{CACHE_PREFIX}{token_id}")
