from fastmcp.server.auth.providers.github import GitHubProvider
from src.config import log


class AllowlistGitHubProvider(GitHubProvider):
    """
    GitHub OAuth, but only for the GitHub logins in `allowed_users`.
    Any other GitHub account can complete the GitHub login, yet every token it
    gets is rejected, so it never reaches a tool.
    """

    def __init__(self, *, allowed_users: set[str], **kwargs):
        if not allowed_users:
            raise ValueError("ALLOWED_GITHUB_USERS is empty; refusing to start an open server")
        super().__init__(**kwargs)
        self._allowed_users = {u.lower() for u in allowed_users}
        verify_upstream = self._token_validator.verify_token

        async def verify_allowed(token: str):
            access = await verify_upstream(token)
            if access is None:
                return None
            login = (access.claims or {}).get("login") or ""
            if login.lower() not in self._allowed_users:
                log(f"Rejected GitHub user: {login!r}")
                return None
            return access

        self._token_validator.verify_token = verify_allowed
