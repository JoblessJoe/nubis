import asyncio
from types import SimpleNamespace
import pytest
from src.auth import allowlist


def provider(claims):
    async def verify(token):
        return SimpleNamespace(claims=claims) if token == "ok" else None
    return SimpleNamespace(_token_validator=SimpleNamespace(verify_token=verify))


def check(claims, token="ok", claim="email"):
    p = allowlist(provider(claims), claim, {"Jo@Example.com"})
    return asyncio.run(p._token_validator.verify_token(token)) is not None


def test_allowlist():
    assert check({"email": "jo@example.com"})
    assert not check({"email": "eve@example.com"})
    assert not check({"email": "jo@example.com", "email_verified": False})
    assert not check({"email": "jo@example.com"}, token="bad")
    assert not check({}, claim="login")
    with pytest.raises(ValueError):
        allowlist(provider({}), "email", set())
