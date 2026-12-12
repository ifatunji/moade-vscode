"""Personal-token resolution, auto-refresh, and persistence.

The meta umbrella's Feedly integration (the ``rss=`` and ``inbox=``
capabilities, and the daily LaunchAgent) needs a long-lived access
token. Feedly personal developer tokens (from
``https://feedly.com/v3/auth/dev``) last ~3 months and ship with a
refresh token + ``client_id`` / ``client_secret`` for renewal.

This module resolves a token from (in order):

1. ``FEEDLY_ACCESS_TOKEN`` environment variable — wins outright.
2. A JSON token store (default ``~/.config/feedly/token.json``,
   overridable via ``FEEDLY_TOKEN_JSON``).

When the stored token is near expiry and refresh credentials are
present, :func:`make_client` refreshes via Feedly's ``/v3/auth/token``
endpoint and rewrites the store in place (mode 0600). When refresh
creds are absent it degrades gracefully: it uses whatever
``access_token`` is present and lets the caller surface an expiry
warning.

The base :class:`~feedly.feedly_client.client.FeedlyClient` stays pure
(it just takes a token string); all repo-path / persistence concerns
live here so the client package remains reusable.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .client import FeedlyClient

# Refresh when the token has less than this many seconds of life left.
# 7 days gives the daily job a full week of retries before hard expiry.
REFRESH_SKEW_SECONDS = 7 * 24 * 3600

# Default personal-token lifetime if the refresh response omits
# expires_in (Feedly dev tokens are ~90 days).
DEFAULT_TOKEN_TTL_SECONDS = 90 * 24 * 3600


def default_token_path() -> Path:
    """Return the default path to the user-local Feedly token store.

    ``FEEDLY_TOKEN_JSON`` overrides; otherwise defaults to
    ``~/.config/feedly/token.json``.
    """
    override = os.environ.get("FEEDLY_TOKEN_JSON", "").strip()
    if override:
        return Path(override).expanduser()
    return Path("~/.config/feedly/token.json").expanduser()


@dataclass
class TokenStore:
    """In-memory view of the on-disk token JSON."""

    path: Path
    access_token: str = ""
    refresh_token: str = ""
    user_id: str = ""
    client_id: str = ""
    client_secret: str = ""
    expires_at: int = 0
    token_type: str = "Bearer"
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> TokenStore:
        path = path or default_token_path()
        if not path.exists():
            return cls(path=path)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls(path=path)
        known = {
            "access_token", "refresh_token", "user_id",
            "client_id", "client_secret", "expires_at", "token_type",
        }
        extra = {k: v for k, v in raw.items() if k not in known and k != "comment"}
        return cls(
            path=path,
            access_token=str(raw.get("access_token") or "").strip(),
            refresh_token=str(raw.get("refresh_token") or "").strip(),
            user_id=str(raw.get("user_id") or "").strip(),
            client_id=str(raw.get("client_id") or "").strip(),
            client_secret=str(raw.get("client_secret") or "").strip(),
            expires_at=int(raw.get("expires_at") or 0),
            token_type=str(raw.get("token_type") or "Bearer").strip() or "Bearer",
            extra=extra,
        )

    def can_refresh(self) -> bool:
        return bool(self.refresh_token and self.client_id and self.client_secret)

    def seconds_remaining(self, *, now: float | None = None) -> int | None:
        """Seconds until expiry, or None if expiry is unknown (0)."""
        if not self.expires_at:
            return None
        now = now if now is not None else time.time()
        return int(self.expires_at - now)

    def needs_refresh(self, *, now: float | None = None) -> bool:
        rem = self.seconds_remaining(now=now)
        if rem is None:
            return False  # unknown expiry — don't churn; rely on warning
        return rem < REFRESH_SKEW_SECONDS

    def save(self) -> None:
        """Write the store back to disk (mode 0600), preserving extras."""
        payload: dict[str, Any] = {
            "comment": (
                "Feedly personal developer tokens. Gitignored. "
                "Managed by feedly token_store auto-refresh; hand-edit "
                "access_token/refresh_token/user_id/client_id/client_secret only."
            ),
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "user_id": self.user_id,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "expires_at": self.expires_at,
            "token_type": self.token_type,
        }
        payload.update(self.extra)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:  # pragma: no cover
            pass


@dataclass
class ResolvedToken:
    """What make_client resolved, plus advisory diagnostics."""

    access_token: str
    user_id: str = ""
    source: str = ""          # "env" | "store" | "refreshed"
    refreshed: bool = False
    warnings: list[str] = field(default_factory=list)


def resolve_token(
    *,
    path: Path | None = None,
    now: float | None = None,
    refresher: Any = None,
) -> ResolvedToken:
    """Resolve an access token, refreshing the store if needed.

    ``refresher`` is an optional callable
    ``(client_id, client_secret, refresh_token) -> TokenResponse`` used
    for dependency injection in tests; defaults to a real
    ``OAuth2Auth.refresh_token`` call.
    """
    env = os.environ.get("FEEDLY_ACCESS_TOKEN", "").strip()
    store = TokenStore.load(path)
    if env:
        # Env wins, but still surface user_id from the store if present.
        return ResolvedToken(access_token=env, user_id=store.user_id, source="env")

    if not store.access_token and not store.can_refresh():
        return ResolvedToken(
            access_token="",
            user_id=store.user_id,
            source="store",
            warnings=[
                f"no Feedly token: set FEEDLY_ACCESS_TOKEN or fill "
                f"{store.path}. Get one at https://feedly.com/v3/auth/dev."
            ],
        )

    warnings: list[str] = []
    refreshed = False

    # Refresh when the token is near expiry OR when we have no access token
    # at all but DO hold refresh credentials. The latter is a real state
    # (e.g. a freshly-filled token.json with only refresh creds, or
    # expires_at unknown/0): without this, needs_refresh() returns False on
    # an unknown expiry and we'd silently hand back an empty token with no
    # diagnostic.
    if store.needs_refresh(now=now) or not store.access_token:
        if store.can_refresh():
            try:
                tok = _do_refresh(store, refresher)
                store.access_token = tok.access_token or store.access_token
                if tok.refresh_token:
                    store.refresh_token = tok.refresh_token
                ttl = tok.expires_in or DEFAULT_TOKEN_TTL_SECONDS
                base = now if now is not None else time.time()
                store.expires_at = int(base + ttl)
                store.save()
                refreshed = True
            except Exception as e:  # noqa: BLE001 - never crash resolution
                warnings.append(
                    f"Feedly token refresh failed ({e}); using existing "
                    "access_token. Re-paste a fresh token if calls 401."
                )
        else:
            warnings.append(
                "Feedly token near/at expiry and no refresh credentials "
                "(refresh_token/client_id/client_secret) present. Re-paste "
                "a fresh access_token from https://feedly.com/v3/auth/dev."
            )

    return ResolvedToken(
        access_token=store.access_token,
        user_id=store.user_id,
        source="refreshed" if refreshed else "store",
        refreshed=refreshed,
        warnings=warnings,
    )


def _do_refresh(store: TokenStore, refresher: Any):
    if refresher is not None:
        return refresher(store.client_id, store.client_secret, store.refresh_token)
    from .auth import OAuth2Auth
    auth = OAuth2Auth(client_id=store.client_id, client_secret=store.client_secret)
    return auth.refresh_token(store.refresh_token)


def make_client(
    *,
    path: Path | None = None,
    timeout: float = 30.0,
    now: float | None = None,
    refresher: Any = None,
) -> tuple[FeedlyClient | None, ResolvedToken]:
    """Resolve a token and construct a FeedlyClient.

    Returns ``(client_or_None, ResolvedToken)``. The client is ``None``
    only when no usable access token could be resolved (caller should
    surface ``resolved.warnings``).
    """
    resolved = resolve_token(path=path, now=now, refresher=refresher)
    if not resolved.access_token:
        return None, resolved
    client = FeedlyClient(access_token=resolved.access_token, timeout=timeout)
    return client, resolved
