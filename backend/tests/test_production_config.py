"""The production start-up guard: unsafe security settings must stop the process."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from config.settings.security import production_problems

BACKEND = Path(__file__).resolve().parent.parent

GOOD = {
    "secret_key": "s" * 50,
    "credential_pepper": "p" * 50,
    "encryption_key": Fernet.generate_key().decode(),
    "redis_url": "redis://redis:6379/0",
}


def problems(**overrides):
    return production_problems(**{**GOOD, **overrides})


def mentions(found, needle):
    return any(needle in line for line in found)


def test_a_complete_configuration_has_no_problems():
    assert problems() == []


@pytest.mark.parametrize("pepper", ["", "short", "change-me-" + "x" * 40, "test-only-" + "x" * 40])
def test_missing_short_or_placeholder_pepper_is_refused(pepper):
    assert mentions(problems(credential_pepper=pepper), "CREDENTIAL_PEPPER")


def test_pepper_must_differ_from_the_django_secret_key():
    shared = "k" * 50
    assert mentions(
        problems(secret_key=shared, credential_pepper=shared), "must differ from DJANGO_SECRET_KEY"
    )


@pytest.mark.parametrize("secret", ["", "short", "change-me-to-a-long-random-string-0123456789"])
def test_weak_or_placeholder_secret_key_is_refused(secret):
    assert mentions(problems(secret_key=secret), "DJANGO_SECRET_KEY")


@pytest.mark.parametrize("key", ["", "not-a-fernet-key"])
def test_unusable_field_encryption_key_is_refused(key):
    assert mentions(problems(encryption_key=key), "FIELD_ENCRYPTION_KEY")


def test_missing_redis_is_refused_because_rate_limits_live_in_the_cache():
    assert mentions(problems(redis_url=""), "REDIS_URL")


def test_every_problem_is_reported_in_one_go():
    found = production_problems(
        secret_key="", credential_pepper="", encryption_key="", redis_url=""
    )
    assert len(found) == 4


def boot(**env):
    """Import the real base settings in a clean process; returns the finished process."""
    clean = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("DJANGO_", "CREDENTIAL_", "FIELD_", "REDIS_", "ENFORCE_", "DATABASE_"))
    }
    clean.update(
        DJANGO_SETTINGS_MODULE="config.settings.base",
        DATABASE_URL="postgres://u:p@localhost:5432/db",
        **env,
    )
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; from django.conf import settings; "
            "settings.CREDENTIAL_PEPPER; print(repr(settings.CREDENTIAL_PEPPER))",
        ],
        cwd=BACKEND,
        env=clean,
        capture_output=True,
        text=True,
        timeout=60,
    )


PRODUCTION = {
    "DJANGO_SECRET_KEY": "s" * 50,
    "CREDENTIAL_PEPPER": "p" * 50,
    "FIELD_ENCRYPTION_KEY": GOOD["encryption_key"],
    "REDIS_URL": "redis://redis:6379/0",
    "DJANGO_DEBUG": "false",
}


def test_a_safe_production_environment_starts():
    result = boot(**PRODUCTION)
    assert result.returncode == 0, result.stderr


def test_blank_pepper_as_in_the_env_example_stops_a_production_process():
    result = boot(**{**PRODUCTION, "CREDENTIAL_PEPPER": ""})
    assert result.returncode != 0
    assert "CREDENTIAL_PEPPER" in result.stderr


def test_missing_redis_stops_a_production_process():
    env = {k: v for k, v in PRODUCTION.items() if k != "REDIS_URL"}
    result = boot(**env)
    assert result.returncode != 0
    assert "REDIS_URL" in result.stderr


def test_debug_mode_still_starts_without_the_production_keys():
    result = boot(
        DJANGO_SECRET_KEY="dev-only-insecure-key",
        FIELD_ENCRYPTION_KEY=GOOD["encryption_key"],
        DJANGO_DEBUG="true",
    )
    assert result.returncode == 0, result.stderr


def test_a_blank_pepper_is_never_used_as_an_empty_hmac_key_outside_production():
    secret = "dev-only-insecure-key"
    result = boot(
        DJANGO_SECRET_KEY=secret,
        FIELD_ENCRYPTION_KEY=GOOD["encryption_key"],
        DJANGO_DEBUG="true",
        CREDENTIAL_PEPPER="",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == repr(secret)
