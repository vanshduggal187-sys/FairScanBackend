import os

import pytest

TEST_SECRETS = {
    "PASSWORD_SECRET_KEY": "test-only-password-secret-key-0123456789",
    "JWT_SECRET_KEY": "test-only-jwt-signing-secret-key-0123456789",
    "VERIFY_BASE_URL": "https://verify.fairscans.com",
}


@pytest.fixture(autouse=True)
def test_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never use the real secrets from .env (environment variables win over the file)."""
    for name, value in TEST_SECRETS.items():
        monkeypatch.setitem(os.environ, name, value)
