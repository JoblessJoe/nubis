from fastmcp.server.auth.oidc_proxy import OIDCProxy
from fastmcp.server.auth.providers.github import GitHubProvider
from src.config import log


def allowlist(provider, claim: str, allowed: set[str]):
    """
    Only users whose `claim` is in `allowed` get through. Anyone else can complete the
    upstream login, yet every token they get is rejected, so it never reaches a tool.
    """
    if not allowed:
        raise ValueError("ALLOWED_USERS is empty; refusing to start an open server")
    allowed = {u.lower() for u in allowed}
    verify_upstream = provider._token_validator.verify_token

    async def verify_allowed(token: str):
        access = await verify_upstream(token)
        if access is None:
            return None
        claims = access.claims or {}
        user = str(claims.get(claim) or "")
        # An address the provider hasn't verified could belong to anyone
        if user.lower() not in allowed or (claim == "email" and claims.get("email_verified") is False):
            log(f"Rejected user: {user!r}")
            return None
        return access

    provider._token_validator.verify_token = verify_allowed
    return provider


def github(*, allowed_users: set[str], **kwargs):
    return allowlist(GitHubProvider(**kwargs), "login", allowed_users)


def oidc(*, allowed_users: set[str], user_claim: str, **kwargs):
    # Any OpenID Connect provider: Authentik, Keycloak, Authelia, Pocket ID, Google ...
    return allowlist(OIDCProxy(**kwargs), user_claim, allowed_users)
