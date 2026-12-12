"""Lightweight Box API client wrapper used by the Moade extension.

This module intentionally wraps a small, composable subset of the official
`boxsdk` so the extension can list content, upload/download files, manage
shared links, search, and register webhooks with resilient retry behavior.

Authentication modes:
- JWT app (recommended): use a Box config JSON file exported from the
  Developer Console (`BOX_CONFIG_PATH`).
- Developer token: short-lived token for quick tests (`BOX_DEVELOPER_TOKEN`).
"""

from __future__ import annotations

import os
import pathlib
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, TypeVar

try:
    from boxsdk import Client, JWTAuth, OAuth2
    from boxsdk.exception import BoxAPIException
except ModuleNotFoundError as exc:  # pragma: no cover
    raise ModuleNotFoundError(
        "Missing dependency 'boxsdk'. Install with: pip install -r api/box/requirements.txt"
    ) from exc
from tenacity import (
    retry,
    retry_any,
    retry_if_exception,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

try:
    from requests import RequestException
except Exception:  # pragma: no cover
    RequestException = Exception  # type: ignore[misc,assignment]

T = TypeVar("T")


def _clean_env(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = value.strip()
    return value or None


def _is_transient_box_error(exc: BaseException) -> bool:
    """Return True for Box errors we should retry.

    We intentionally only retry rate limit (429) and server (5xx) errors.
    """

    if not isinstance(exc, BoxAPIException):
        return False

    status = getattr(exc, "status", None)
    if status == 429:
        return True
    return isinstance(status, int) and status >= 500


def _exception_to_dict(exc: BaseException) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "type": exc.__class__.__name__,
        "message": str(exc),
    }

    if isinstance(exc, BoxAPIException):
        payload["box_status"] = getattr(exc, "status", None)
        payload["box_code"] = getattr(exc, "code", None)
        payload["box_request_id"] = getattr(exc, "request_id", None)

        headers = getattr(exc, "headers", None)
        if isinstance(headers, dict):
            payload["retry_after"] = headers.get("Retry-After") or headers.get("retry-after")

    return payload


@dataclass
class BoxAuthConfig:
    """Holds authentication parameters for building a Box client."""

    mode: str = "jwt"  # "jwt" or "developer_token"
    config_path: Optional[str] = None  # path to Box config JSON for JWT apps
    client_id: Optional[str] = None
    client_secret: Optional[str] = None
    enterprise_id: Optional[str] = None
    jwt_private_key_path: Optional[str] = None
    jwt_private_key_passphrase: Optional[str] = None
    jwt_key_id: Optional[str] = None
    developer_token: Optional[str] = None

    @classmethod
    def from_env(cls) -> "BoxAuthConfig":
        """Load auth configuration from environment variables."""

        mode = (_clean_env(os.getenv("BOX_AUTH_MODE")) or "jwt").lower()

        return cls(
            mode=mode,
            config_path=_clean_env(os.getenv("BOX_CONFIG_PATH")),
            client_id=_clean_env(os.getenv("BOX_CLIENT_ID")),
            client_secret=_clean_env(os.getenv("BOX_CLIENT_SECRET")),
            enterprise_id=_clean_env(os.getenv("BOX_ENTERPRISE_ID")),
            jwt_private_key_path=_clean_env(os.getenv("BOX_JWT_PRIVATE_KEY_PATH")),
            jwt_private_key_passphrase=_clean_env(os.getenv("BOX_JWT_PRIVATE_KEY_PASSPHRASE")),
            jwt_key_id=_clean_env(os.getenv("BOX_JWT_KEY_ID")),
            developer_token=_clean_env(os.getenv("BOX_DEVELOPER_TOKEN")),
        )


@dataclass
class BoxClientConfig:
    """Runtime options for the Box client wrapper."""

    max_retries: int = 3
    backoff_base: float = 0.5  # seconds
    backoff_multiplier: float = 2.0
    backoff_max: float = 8.0

    # If the file size is >= this threshold, automatically use chunked uploads.
    chunk_upload_threshold_mb: int = 50

    def __post_init__(self) -> None:
        if self.max_retries < 1:
            raise ValueError("max_retries must be >= 1")
        if self.backoff_base < 0:
            raise ValueError("backoff_base must be >= 0")
        if self.backoff_multiplier < 1:
            raise ValueError("backoff_multiplier must be >= 1")
        if self.backoff_max < self.backoff_base:
            raise ValueError("backoff_max must be >= backoff_base")
        if self.chunk_upload_threshold_mb < 1:
            raise ValueError("chunk_upload_threshold_mb must be >= 1")


class BoxClient:
    """High-level Box API helper."""

    def __init__(self, auth_config: BoxAuthConfig, client_config: Optional[BoxClientConfig] = None):
        self.auth_config = auth_config
        self.client_config = client_config or BoxClientConfig()

        self._retry_decorator = retry(
            retry=retry_any(
                retry_if_exception(_is_transient_box_error),
                retry_if_exception_type(RequestException),
            ),
            stop=stop_after_attempt(self.client_config.max_retries),
            wait=wait_exponential(
                multiplier=self.client_config.backoff_base,
                exp_base=self.client_config.backoff_multiplier,
                min=self.client_config.backoff_base,
                max=self.client_config.backoff_max,
            ),
            reraise=True,
        )

        self.client = Client(self._build_auth())

    def _build_auth(self):
        cfg = self.auth_config

        if cfg.mode not in {"jwt", "developer_token"}:
            raise ValueError(f"Unknown BOX_AUTH_MODE: {cfg.mode!r} (expected 'jwt' or 'developer_token')")

        if cfg.mode == "developer_token":
            if not cfg.developer_token:
                raise ValueError("Developer token mode requires BOX_DEVELOPER_TOKEN")
            if not (cfg.client_id and cfg.client_secret):
                raise ValueError("Developer token mode requires BOX_CLIENT_ID and BOX_CLIENT_SECRET")
            return OAuth2(
                client_id=cfg.client_id,
                client_secret=cfg.client_secret,
                access_token=cfg.developer_token,
            )

        # JWT app auth
        if cfg.config_path:
            config_file = pathlib.Path(cfg.config_path).expanduser()
            if not config_file.exists():
                raise FileNotFoundError(f"Box config file not found: {config_file}")
            auth = JWTAuth.from_settings_file(str(config_file))
        else:
            required = {
                "BOX_CLIENT_ID": cfg.client_id,
                "BOX_CLIENT_SECRET": cfg.client_secret,
                "BOX_ENTERPRISE_ID": cfg.enterprise_id,
                "BOX_JWT_PRIVATE_KEY_PATH": cfg.jwt_private_key_path,
                "BOX_JWT_KEY_ID": cfg.jwt_key_id,
            }
            missing = [name for name, value in required.items() if not value]
            if missing:
                raise ValueError(f"JWT mode missing required env vars: {', '.join(missing)}")

            passphrase = (
                cfg.jwt_private_key_passphrase.encode("utf-8") if cfg.jwt_private_key_passphrase else None
            )

            auth = JWTAuth(
                client_id=cfg.client_id,
                client_secret=cfg.client_secret,
                enterprise_id=cfg.enterprise_id,
                jwt_key_id=cfg.jwt_key_id,
                rsa_private_key_file_sys_path=cfg.jwt_private_key_path,
                rsa_private_key_passphrase=passphrase,
                store_tokens=None,
            )

        auth.authenticate_instance()
        return auth

    # Retry wrapper for transient errors (429/5xx)
    def _retryable(self, func: Callable[..., T]) -> Callable[..., T]:
        return self._retry_decorator(func)

    def get_current_user(self) -> Dict[str, Any]:
        """Return the current service account or user profile."""

        return self._retryable(self.client.user().get)().response_object

    def list_folder_items(self, folder_id: str = "0", limit: int = 100, offset: int = 0) -> List[Dict[str, Any]]:
        """List items in a folder (defaults to root folder "0")."""

        items = self._retryable(
            lambda: list(self.client.folder(folder_id).get_items(limit=limit, offset=offset))
        )()
        return [item.response_object for item in items]

    def create_folder(self, name: str, parent_id: str = "0") -> Dict[str, Any]:
        """Create a folder under the given parent."""

        folder = self._retryable(lambda: self.client.folder(parent_id).create_subfolder(name))()
        return folder.response_object

    def upload_file(self, file_path: str, parent_id: str = "0", file_name: Optional[str] = None) -> Dict[str, Any]:
        """Upload a file.

        If the file size is >= `chunk_upload_threshold_mb`, this automatically uses
        chunked upload to avoid Box's single-request upload limits.
        """

        path = pathlib.Path(file_path).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"File not found: {path}")

        target_name = file_name or path.name

        threshold_bytes = self.client_config.chunk_upload_threshold_mb * 1024 * 1024
        if path.stat().st_size >= threshold_bytes:
            return self.upload_large_file(str(path), parent_id=parent_id, file_name=target_name)

        uploaded = self._retryable(
            lambda: self.client.folder(parent_id).upload(str(path), file_name=target_name)
        )()
        return uploaded.response_object

    def upload_large_file(self, file_path: str, parent_id: str = "0", file_name: Optional[str] = None) -> Dict[str, Any]:
        """Chunked upload for large files."""

        path = pathlib.Path(file_path).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"File not found: {path}")

        target_name = file_name or path.name
        uploader = self.client.folder(parent_id).get_chunked_uploader(str(path), file_name=target_name)
        uploaded = self._retryable(uploader.start)()
        return uploaded.response_object

    def download_file(self, file_id: str, dest_path: str) -> pathlib.Path:
        """Download a file to dest_path."""

        dest = pathlib.Path(dest_path).expanduser()
        dest.parent.mkdir(parents=True, exist_ok=True)

        with dest.open("wb") as fp:
            self._retryable(lambda: self.client.file(file_id).download_to(fp))()

        return dest

    def search(
        self,
        query: str,
        limit: int = 20,
        offset: int = 0,
        file_extensions: Optional[Sequence[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Search files/folders by query."""

        params: Dict[str, Any] = {"query": query, "limit": limit, "offset": offset}
        if file_extensions:
            params["file_extensions"] = list(file_extensions)

        # `Search.query()` returns an iterator; materialize inside the retry wrapper
        # so transient failures during pagination are retried.
        results = self._retryable(lambda: list(self.client.search().query(**params)))()
        return [item.response_object for item in results]

    def create_shared_link(
        self,
        file_id: str,
        access: str = "open",
        can_download: bool = True,
        can_preview: bool = True,
        can_edit: bool = False,
        password: Optional[str] = None,
        unshared_at: Optional[str] = None,
    ) -> str:
        """Create or fetch a shared link URL for a file."""

        permissions = {"can_download": can_download, "can_preview": can_preview, "can_edit": can_edit}
        file_obj = self.client.file(file_id)
        shared = self._retryable(
            lambda: file_obj.get_shared_link(
                access=access, password=password, unshared_at=unshared_at, permissions=permissions
            )
        )()
        return shared

    def create_webhook(
        self, target_type: str, target_id: str, address: str, triggers: Iterable[str]
    ) -> Dict[str, Any]:
        """Register a webhook on a file or folder."""

        if target_type not in {"file", "folder"}:
            raise ValueError("target_type must be 'file' or 'folder'")
        target_obj = self.client.file(target_id) if target_type == "file" else self.client.folder(target_id)
        webhook = self._retryable(
            lambda: self.client.create_webhook(target=target_obj, triggers=list(triggers), address=address)
        )()
        return webhook.response_object

    def list_events(self, stream_position: str = "now", limit: int = 500) -> Dict[str, Any]:
        """Fetch enterprise events starting from stream_position."""

        events = self._retryable(
            lambda: self.client.events().get_events(stream_position=stream_position, limit=limit)
        )()
        return events.response_object

    def revoke_tokens(self) -> None:
        """Revoke the current access token."""

        auth = self.client.auth
        if isinstance(auth, OAuth2):
            self._retryable(auth.revoke)()
        elif isinstance(auth, JWTAuth):
            # JWTAuth has no refresh token to revoke; re-authenticate to rotate
            auth.authenticate_instance()

    def health_check(self, folder_id: str = "0") -> Dict[str, Any]:
        """Run a lightweight end-to-end check and return structured diagnostics.

        This method is designed for VS Code integration. It never raises; instead it
        returns a JSON-serializable dict with per-check status and error metadata.
        """

        out: Dict[str, Any] = {
            "ok": True,
            "auth_mode": self.auth_config.mode,
            "checks": {},
        }

        def run_check(name: str, fn: Callable[[], Any]) -> None:
            try:
                result = fn()
                out["checks"][name] = {"ok": True, "result": result}
            except Exception as exc:  # noqa: BLE001
                out["ok"] = False
                out["checks"][name] = {"ok": False, "error": _exception_to_dict(exc)}

        run_check("current_user", lambda: self.get_current_user())

        # Probe root folder list with a tiny limit to validate content API access.
        run_check(
            "root_list",
            lambda: {
                "folder_id": folder_id,
                "items": self.list_folder_items(folder_id, limit=1, offset=0),
            },
        )

        return out


try:
    from shared_pdf import attach_pdf_finder_api
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_pdf import attach_pdf_finder_api


attach_pdf_finder_api(BoxClient, source_name="box", timeout_getter=lambda _: 30.0)
