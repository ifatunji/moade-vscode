"""Shared Canvas auth resolution (env + Code User ``.env`` key files).

Single implementation for:

- ``CanvasClient`` constructor fallbacks
- ``authenticate.py`` / ``test_connection.py`` CLIs
- ``meta.capabilities.canvas`` (``canvas=``)
- test fixtures (``tests/canvas/conftest.py``)

Never log or return token values in messages beyond length / source path.
"""
from __future__ import annotations

import os
from pathlib import Path

_ENV_DIR = Path.home() / "Library/Application Support/Code/User/.env"
TOKEN_CANDIDATES: tuple[Path, ...] = (
    _ENV_DIR / "canvas_access_token.key",  # harvest-keys / extension
    _ENV_DIR / "canvas.key",  # short name
)
DOMAIN_CANDIDATES: tuple[Path, ...] = (_ENV_DIR / "canvas_domain.key",)
DEFAULT_DOMAIN = "canvas.wisc.edu"


def normalize_secret(raw: str) -> str:
    """Strip whitespace and common paste wrappers; never log the value."""
    text = (raw or "").strip().strip("\r")
    if not text or text.startswith("#"):
        return ""
    lower = text.lower()
    if lower.startswith("authorization:"):
        text = text.split(":", 1)[1].strip()
        lower = text.lower()
    if lower.startswith("bearer "):
        text = text[7:].strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        text = text[1:-1].strip()
    return text


def read_first_file(candidates: tuple[Path, ...]) -> tuple[str, Path | None]:
    """Return ``(normalized_secret, path)`` for the first non-empty candidate."""
    for path in candidates:
        try:
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines():
            secret = normalize_secret(line)
            if secret:
                return secret, path
        secret = normalize_secret(text)
        if secret:
            return secret, path
    return "", None


def token_looks_suspicious(token: str) -> list[str]:
    """Heuristic warnings only — never include the token value."""
    warnings: list[str] = []
    if not token:
        return warnings
    if (
        token.upper().startswith("TOK")
        and not token.startswith("1~")
        and "~" not in token[:8]
    ):
        warnings.append(
            "token starts with 'TOK' — often a placeholder paste, not a Canvas PAT"
        )
    if any(ch in token for ch in "()[]{}"):
        warnings.append(
            "token contains brackets/parens — likely a code snippet paste"
        )
    if token.endswith(('"', "'", ")", ";")):
        warnings.append("token ends with quote/punctuation — check clipboard paste")
    if len(token) < 20:
        warnings.append(
            f"token is only {len(token)} chars — Canvas PATs are usually longer"
        )
    return warnings


def resolve_auth(
    *,
    domain: str | None = None,
    access_token: str | None = None,
    default_domain: str | None = None,
    token_candidates: tuple[Path, ...] | None = None,
    domain_candidates: tuple[Path, ...] | None = None,
) -> tuple[str, str, list[str]]:
    """Resolve ``(domain, token, notes)``.

    Precedence:

    1. Explicit ``domain`` / ``access_token`` arguments (when non-empty)
    2. ``CANVAS_DOMAIN`` / ``CANVAS_ACCESS_TOKEN`` environment variables
    3. Code User ``.env`` key files
    4. ``default_domain`` for domain only (token stays empty if missing)
    """
    notes: list[str] = []
    if default_domain is None:
        default_domain = DEFAULT_DOMAIN
    token_paths = token_candidates if token_candidates is not None else TOKEN_CANDIDATES
    domain_paths = (
        domain_candidates if domain_candidates is not None else DOMAIN_CANDIDATES
    )

    resolved_domain = normalize_secret(domain or "")
    if resolved_domain:
        notes.append("domain: argument")
    else:
        resolved_domain = normalize_secret(os.environ.get("CANVAS_DOMAIN", ""))
        if resolved_domain:
            notes.append("domain: env CANVAS_DOMAIN")
        else:
            resolved_domain, domain_path = read_first_file(domain_paths)
            if domain_path:
                notes.append(f"domain: file {domain_path}")
            else:
                resolved_domain = default_domain
                notes.append(f"domain: default {default_domain}")

    # Domains are hostnames — strip accidental protocol left after normalize.
    if resolved_domain.lower().startswith("https://"):
        resolved_domain = resolved_domain[8:]
    elif resolved_domain.lower().startswith("http://"):
        resolved_domain = resolved_domain[7:]
    resolved_domain = resolved_domain.rstrip("/")

    resolved_token = normalize_secret(access_token or "")
    if resolved_token:
        notes.append("token: argument")
    else:
        resolved_token = normalize_secret(os.environ.get("CANVAS_ACCESS_TOKEN", ""))
        if resolved_token:
            notes.append("token: env CANVAS_ACCESS_TOKEN")
        else:
            resolved_token, token_path = read_first_file(token_paths)
            if token_path:
                notes.append(f"token: file {token_path}")
            else:
                notes.append(
                    "token: missing "
                    f"(set CANVAS_ACCESS_TOKEN or write {token_paths[0]})"
                )

    return resolved_domain, resolved_token, notes


__all__ = [
    "DEFAULT_DOMAIN",
    "DOMAIN_CANDIDATES",
    "TOKEN_CANDIDATES",
    "normalize_secret",
    "read_first_file",
    "resolve_auth",
    "token_looks_suspicious",
]
