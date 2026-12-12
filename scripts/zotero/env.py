"""Credential and .env resolution for the canonical Zotero client.

The Zotero API key has one deliberately narrow source: the private key file
at :data:`CANONICAL_ZOTERO_KEY_PATH`.  Other ``.env`` files may still provide
non-Zotero settings, but they cannot configure this client for Zotero access.
Call :func:`load_env_files` before constructing a client when not using
``zot.py``; the CLI does so itself."""

from __future__ import annotations

import ast
import os
import pathlib
import sys
from typing import List, Optional, Tuple

from . import runtime
from .runtime import SCRIPT_PATH


def _defaultMoade_env_folder() -> pathlib.Path:
    """Return the shared Moade key-file folder used by the VS Code extension."""
    override = os.environ.get("MOADE_ENV_FOLDER")
    if override:
        return pathlib.Path(override).expanduser()
    if sys.platform == "darwin":
        return pathlib.Path.home() / "Library" / "Application Support" / "Code" / "User" / ".env"
    if sys.platform.startswith("win"):
        app_data = os.environ.get("APPDATA")
        base = pathlib.Path(app_data) if app_data else pathlib.Path.home() / "AppData" / "Roaming"
        return base / "Code" / "User" / ".env"
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    base = pathlib.Path(xdg_config) if xdg_config else pathlib.Path.home() / ".config"
    return base / "Code" / "User" / ".env"


CANONICAL_ZOTERO_KEY_PATH = _defaultMoade_env_folder() / "zotero_api.key"

# `AUTH_DISABLED` is a process-wide switch flipped by the CLI's --no-auth flag
# after this module is imported, so it is read through the `runtime` module
# rather than copied into this namespace, where it would freeze at import time.

# ---------- Env helpers ----------
def _load_simple_env(env_path: pathlib.Path) -> None:
    """Minimal .env parser for KEY=VALUE lines when python-dotenv is unavailable.

    Handles common .env conventions:
      - plain KEY=value
      - export KEY=value (Bash-style export prefix; the prefix is stripped)
      - quoted values: KEY="value" or KEY='value' (parsed via ast.literal_eval
        so escapes like KEY="a\\nb" round-trip to "a\\nb"; on parse failure,
        falls back to stripping the matching outer quote pair)
      - inline comments after a value: KEY=value # comment
      - blank lines and lines starting with # are skipped

    Pre-existing process env values win (uses os.environ.setdefault), matching
    python-dotenv's load_dotenv(override=False) convention.
    """
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        if value[:1] in {"'", '"'}:
            try:
                value = ast.literal_eval(value)
            except (ValueError, SyntaxError):
                quote = value[0]
                end = value.rfind(quote)
                value = value[1:end] if end > 0 else value.strip(quote)
        else:
            for marker in (" #", "\t#"):
                pos = value.find(marker)
                if pos >= 0:
                    value = value[:pos].rstrip()
                    break
        os.environ.setdefault(key, value)


def _candidate_env_paths() -> List[pathlib.Path]:
    """Return likely env files from the cwd, the script repo, and user config."""
    cwd = pathlib.Path.cwd().resolve()
    script_dir = SCRIPT_PATH.parent
    script_api_dir = script_dir.parent
    candidates = [
        cwd / ".env",
        cwd / ".vscode" / ".env",
        script_dir / ".env",
        script_api_dir / ".env",
        script_api_dir.parent / ".env",
        script_api_dir.parent / ".vscode" / ".env",
        script_api_dir / "keys" / "zotero.env",
        script_api_dir / "keys" / ".env",
        pathlib.Path.home() / ".config" / "moade" / ".env",
        pathlib.Path.home() / ".config" / "ai" / ".env",
        _defaultMoade_env_folder() / ".env",
    ]
    moade_dotenv = os.environ.get("MOADE_DOTENV", "").strip()
    if moade_dotenv:
        candidates.append(pathlib.Path(moade_dotenv))
    unique: List[pathlib.Path] = []
    seen = set()
    for path in candidates:
        try:
            resolved = path.expanduser().resolve()
        except OSError:
            resolved = path.expanduser()
        marker = str(resolved)
        if marker in seen:
            continue
        seen.add(marker)
        unique.append(path.expanduser())
    return unique


def _load_key_file(env_name: str, path: pathlib.Path) -> None:
    """Load a single-line secret/value file without overriding the environment."""
    if os.environ.get(env_name) or not path.exists():
        return
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError:
        return
    if value:
        os.environ.setdefault(env_name, value)


def canonical_zotero_key_path() -> pathlib.Path:
    """Return the sole persistent source of the Zotero API key."""
    override = os.environ.get("MOADE_ENV_FOLDER")
    if override:
        return pathlib.Path(override).expanduser() / "zotero_api.key"
    return CANONICAL_ZOTERO_KEY_PATH


def load_canonical_zotero_api_key() -> Optional[str]:
    """Read the canonical key without exposing alternative credential sources."""
    if runtime.AUTH_DISABLED:
        return None
    try:
        value = canonical_zotero_key_path().read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value or None


def loadMoade_key_files() -> None:
    """Load unrelated shared key-file settings without exporting Zotero secrets."""
    env_folder = _defaultMoade_env_folder()
    key_files = {
        "ZOTERO_LIBRARY_ID": "zotero_library.key",
        "OPENAI_API_KEY": "openai_api.key",
    }
    # Do not permit a process variable, an alternate `.env`, or a configurable
    # folder to replace the one approved Zotero key source.  The API client
    # reads that file directly, so copying it into a process environment would
    # only enlarge its exposure to child processes.
    os.environ.pop("ZOTERO_API_KEY", None)
    os.environ.pop("ZOTERO_DEFAULT_API_KEY", None)
    os.environ.pop("ZOTERO_BEARER_TOKEN", None)
    for env_name, filename in key_files.items():
        _load_key_file(env_name, env_folder / filename)


# Captured by load_env_files() before the file-based loaders run, so
# detect_zotero_key_source() can distinguish "user actually exported the
# var" from "we just lifted it out of a .env or key-file."
_TRACKED_INITIAL_ENV_VARS = (
    "ZOTERO_API_KEY",
    "ZOTERO_LIBRARY_ID",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
)
_INITIAL_ENV_KEYS: set = set()


def _read_env_var_from_file(env_name: str, env_path: pathlib.Path) -> Optional[str]:
    """Return the value declared as `<env_name>=...` in `env_path`, or None."""
    try:
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            stripped = raw.strip()
            if stripped.startswith("export "):
                stripped = stripped[len("export "):].lstrip()
            if not stripped.startswith(f"{env_name}="):
                continue
            value = stripped.split("=", 1)[1].strip()
            if value[:1] in {"'", '"'}:
                try:
                    value = ast.literal_eval(value)
                except (ValueError, SyntaxError):
                    quote = value[0]
                    end = value.rfind(quote)
                    value = value[1:end] if end > 0 else value.strip(quote)
            else:
                for marker in (" #", "\t#"):
                    pos = value.find(marker)
                    if pos >= 0:
                        value = value[:pos].rstrip()
                        break
            if value:
                return value
    except OSError:
        return None
    return None


def detect_zotero_key_source() -> Tuple[Optional[str], Optional[str]]:
    """Return the key and source only when the canonical private file is usable."""
    if runtime.AUTH_DISABLED:
        return None, None
    value = load_canonical_zotero_api_key()
    return (value, f"canonical_key_file:{canonical_zotero_key_path()}") if value else (None, None)


def _detect_simple_source(env_name: str, key_filename: str) -> Tuple[Optional[str], Optional[str]]:
    """Source detection for non-secret values like ZOTERO_LIBRARY_ID."""
    if runtime.AUTH_DISABLED:
        return None, None
    if env_name in _INITIAL_ENV_KEYS and os.environ.get(env_name):
        return os.environ[env_name], "env"
    for env_path in _candidate_env_paths():
        if not env_path.exists():
            continue
        value = _read_env_var_from_file(env_name, env_path)
        if value:
            return value, f"env_file:{env_path}"
    file_path = _defaultMoade_env_folder() / key_filename
    if file_path.exists():
        try:
            value = file_path.read_text(encoding="utf-8").strip()
        except OSError:
            value = ""
        if value:
            return value, f"moade_key_file:{file_path}"
    return None, None


def load_env_files() -> None:
    """Load non-secret settings and remove legacy Zotero credential variables."""
    global _INITIAL_ENV_KEYS
    _INITIAL_ENV_KEYS = {name for name in _TRACKED_INITIAL_ENV_VARS if os.environ.get(name)}
    env_paths = _candidate_env_paths()
    try:
        from dotenv import load_dotenv

        for env_path in env_paths:
            if env_path.exists():
                load_dotenv(env_path, override=False)
    except ImportError:
        for env_path in env_paths:
            if env_path.exists():
                _load_simple_env(env_path)
    loadMoade_key_files()
