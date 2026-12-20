"""PUBLIC_URL (formerly NEXTAUTH_URL): resolution, the rename error, and the startup check."""

import pytest

import analytiq_data as ad
from analytiq_data.common.public_url import DEV_PUBLIC_URL, PublicUrlError

pytestmark = pytest.mark.ci  # uv run tests ci: representative fast sample


@pytest.fixture
def clean(monkeypatch):
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.delenv("NEXTAUTH_URL", raising=False)
    return monkeypatch


def test_public_url_set(clean):
    clean.setenv("PUBLIC_URL", "https://docs.example.com/")
    assert ad.common.public_url() == "https://docs.example.com"
    assert ad.common.configured_public_url() == "https://docs.example.com"


@pytest.mark.parametrize("env", ["prod", "dev", "pytest"])
def test_only_nextauth_url_is_an_error_everywhere(clean, env):
    clean.setenv("ENV", env)
    clean.setenv("NEXTAUTH_URL", "https://old.example.com")
    with pytest.raises(PublicUrlError) as e:
        ad.common.public_url()
    msg = str(e.value)
    assert "NEXTAUTH_URL is obsolete" in msg and "renamed PUBLIC_URL" in msg
    assert "PUBLIC_URL=https://old.example.com" in msg  # the value to copy


@pytest.mark.parametrize("env", ["dev", "test", "pytest", "pytest_ts"])
def test_neither_set_defaults_in_development(clean, env):
    clean.setenv("ENV", env)
    assert ad.common.public_url() == DEV_PUBLIC_URL
    assert ad.common.configured_public_url() is None


def test_neither_set_is_an_error_in_production(clean):
    clean.setenv("ENV", "prod")
    with pytest.raises(PublicUrlError, match="PUBLIC_URL is not set"):
        ad.common.public_url()


def test_startup_check(clean, caplog):
    clean.setenv("ENV", "prod")
    with pytest.raises(PublicUrlError):
        ad.common.check_public_url()
    assert "Startup failed" in caplog.text

    clean.setenv("PUBLIC_URL", "https://docs.example.com")
    clean.setenv("NEXTAUTH_URL", "https://old.example.com")
    assert ad.common.check_public_url() == "https://docs.example.com"
    assert "NEXTAUTH_URL is obsolete and ignored" in caplog.text
