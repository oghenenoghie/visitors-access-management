"""Safety requirements for a production process, checked once at start-up.

Kept free of Django imports so it can be unit-tested without loading settings. The
caller (``base.py``) raises ``ImproperlyConfigured`` with every problem found, so one
failed boot lists everything to fix.
"""

from cryptography.fernet import Fernet

MIN_SECRET_LENGTH = 32
_PLACEHOLDER_PREFIXES = ("change-me", "dev-only", "django-insecure", "ci-only", "test-only")


def _looks_like_placeholder(value: str) -> bool:
    return value.lower().startswith(_PLACEHOLDER_PREFIXES)


def production_problems(
    *,
    secret_key: str,
    credential_pepper: str,
    encryption_key: str,
    redis_url: str,
) -> list[str]:
    """Return a human-readable list of unsafe settings; empty means safe to start.

    ``credential_pepper`` must be the value the operator supplied, not the fallback.
    """
    problems: list[str] = []

    if len(secret_key) < MIN_SECRET_LENGTH or _looks_like_placeholder(secret_key):
        problems.append(
            "DJANGO_SECRET_KEY is missing, too short or still a placeholder; "
            f"use at least {MIN_SECRET_LENGTH} random characters."
        )

    if not credential_pepper:
        problems.append(
            "CREDENTIAL_PEPPER is not set. It keys the stored hashes of visitor QR tokens, "
            "manual-entry codes, reset codes and recovery codes; without a secret key those "
            "8-digit codes can be recovered from a database copy in seconds."
        )
    elif len(credential_pepper) < MIN_SECRET_LENGTH or _looks_like_placeholder(credential_pepper):
        problems.append(
            "CREDENTIAL_PEPPER is too short or still a placeholder; "
            f"use at least {MIN_SECRET_LENGTH} random characters."
        )
    elif credential_pepper == secret_key:
        problems.append(
            "CREDENTIAL_PEPPER must differ from DJANGO_SECRET_KEY. Sharing one secret widens "
            "what a leak exposes, and rotating the Django key would invalidate every "
            "outstanding visitor pass."
        )

    try:
        Fernet(encryption_key.encode())
    except (ValueError, TypeError):
        problems.append(
            "FIELD_ENCRYPTION_KEY is not a valid Fernet key; generate one with "
            "Fernet.generate_key(). Without it TOTP secrets and identity documents cannot "
            "be stored or read."
        )

    if not redis_url:
        problems.append(
            "REDIS_URL is not set. Login lockouts and gate rate limits live in the cache; "
            "without Redis each worker process keeps its own counters, so every limit is "
            "multiplied by the worker count and resets on restart."
        )

    return problems
