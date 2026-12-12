"""Third-party runtime dependencies and process-wide switches.

Zotero work needs `requests` and `urllib3`, but this client is often run
as a bare script on a Python that does not have them yet. So the imports
are *lazy*: `_load_http_modules()` tries to import them and leaves the
module-level names as `None` when it cannot, and
`ensure_http_dependencies()` installs them on demand before the first
network call.

Because those names are rebound at runtime, every other module in this
package imports them by value at import time. `_propagate_http_globals()`
keeps those copies in sync after a late install -- see its docstring."""

from __future__ import annotations

import importlib
import importlib.util
import pathlib
import site
import subprocess
import sys
import warnings
from typing import Any, Dict, List, Optional, Tuple, Union, cast

requests = None  # type: ignore[assignment]
HTTPAdapter = None  # type: ignore[assignment]
Retry = None  # type: ignore[assignment]
urllib3 = None  # type: ignore[assignment]


class NotOpenSSLWarning(Warning):
    pass

# Optional rich progress support.
try:
    from rich.console import Console
    from rich.progress import (
        BarColumn,
        DownloadColumn,
        Progress,
        SpinnerColumn,
        TaskID,
        TaskProgressColumn,
        TextColumn,
        TimeRemainingColumn,
        TransferSpeedColumn,
    )

    RICH_AVAILABLE = True
except ImportError:
    Console = None  # type: ignore[assignment]
    Progress = None  # type: ignore[assignment]
    BarColumn = cast(Any, None)
    DownloadColumn = cast(Any, None)
    SpinnerColumn = cast(Any, None)
    TaskProgressColumn = cast(Any, None)
    TextColumn = cast(Any, None)
    TimeRemainingColumn = cast(Any, None)
    TransferSpeedColumn = cast(Any, None)
    TaskID = int  # type: ignore[assignment,misc]
    RICH_AVAILABLE = False

RequestTimeout = Union[float, Tuple[Optional[float], Optional[float]]]
SCRIPT_PATH = pathlib.Path(__file__).resolve()
HTTP_REQUIRED_PACKAGES: Dict[str, str] = {
    "requests": "requests>=2.32.0",
    "urllib3": "urllib3>=2.0.0",
}
AUTO_INSTALL_PYTHON_DEPS = True
AUTH_DISABLED = False


def _load_http_modules() -> None:
    """Populate HTTP globals, retrying vendored imports when available."""
    global requests, HTTPAdapter, Retry, urllib3, NotOpenSSLWarning

    requests = None  # type: ignore[assignment]
    HTTPAdapter = None  # type: ignore[assignment]
    Retry = None  # type: ignore[assignment]
    urllib3 = None  # type: ignore[assignment]

    class _LocalNotOpenSSLWarning(Warning):
        pass

    NotOpenSSLWarning = _LocalNotOpenSSLWarning

    try:
        import requests as requests_module
        from requests.adapters import HTTPAdapter as http_adapter

        requests = requests_module  # type: ignore[assignment]
        HTTPAdapter = http_adapter  # type: ignore[assignment]
    except Exception:
        requests = None  # type: ignore[assignment]
        HTTPAdapter = None  # type: ignore[assignment]

    try:
        import urllib3 as urllib3_module
        from urllib3.exceptions import NotOpenSSLWarning as urllib3_warning

        urllib3 = urllib3_module  # type: ignore[assignment]
        NotOpenSSLWarning = urllib3_warning  # type: ignore[assignment]
    except Exception:
        if requests is not None:
            try:
                from requests.packages import urllib3 as vendored_urllib3  # type: ignore[attr-defined]
                from requests.packages.urllib3.exceptions import NotOpenSSLWarning as vendored_warning  # type: ignore[attr-defined]

                urllib3 = vendored_urllib3  # type: ignore[assignment]
                NotOpenSSLWarning = vendored_warning  # type: ignore[assignment]
            except Exception:
                urllib3 = None  # type: ignore[assignment]

    if requests is not None:
        try:
            from urllib3.util.retry import Retry as urllib3_retry

            Retry = urllib3_retry  # type: ignore[assignment]
        except Exception:
            try:
                from requests.packages.urllib3.util.retry import Retry as vendored_retry  # type: ignore[attr-defined]

                Retry = vendored_retry  # type: ignore[assignment]
            except Exception:
                Retry = None  # type: ignore[assignment]

    warnings.filterwarnings(
        "ignore",
        message="urllib3 v2 only supports OpenSSL 1.1.1+",
    )
    if urllib3 is not None:
        urllib3.disable_warnings(NotOpenSSLWarning)

    _propagate_http_globals()


def _propagate_http_globals() -> None:
    """Push freshly loaded HTTP objects into modules that imported them.

    Sibling modules do `from .runtime import requests` at import time, which
    binds whatever value existed then -- possibly `None` on a machine where
    `requests` was not installed yet. When `ensure_http_dependencies()` installs
    the package mid-run and reloads it here, those stale copies would otherwise
    keep pointing at `None`.

    Rebinding by name in each already-imported module keeps the plain
    `requests.get(...)` call style everywhere else in the package, instead of
    forcing every call site through an accessor.
    """
    fresh = {
        "requests": requests,
        "HTTPAdapter": HTTPAdapter,
        "Retry": Retry,
        "urllib3": urllib3,
        "NotOpenSSLWarning": NotOpenSSLWarning,
    }
    package = __name__.rsplit(".", 1)[0] if "." in __name__ else ""
    for module_name, module in list(sys.modules.items()):
        if module is None or module is sys.modules.get(__name__):
            continue
        # The package's own modules, plus the `zot` compatibility shim.
        related = module_name == "zot" or (package and module_name.startswith(package))
        if not related and getattr(module, "__file__", None):
            related = str(SCRIPT_PATH.parent) in str(module.__file__)
        if not related:
            continue
        for name, value in fresh.items():
            if hasattr(module, name):
                setattr(module, name, value)


def install_python_requirement(requirement: str) -> None:
    """Install a Python package, retrying with a user-site fallback on managed Pythons."""
    commands = [
        [sys.executable, "-m", "pip", "install", "--upgrade", requirement],
        [sys.executable, "-m", "pip", "install", "--user", "--break-system-packages", "--upgrade", requirement],
    ]
    errors: List[str] = []
    for cmd in commands:
        try:
            subprocess.check_call(cmd)
            user_site = pathlib.Path(site.getusersitepackages()).expanduser()
            if user_site.exists():
                site.addsitedir(str(user_site))
            importlib.invalidate_caches()
            return
        except subprocess.CalledProcessError as exc:
            errors.append(f"{' '.join(cmd)} -> exit {exc.returncode}")
    raise RuntimeError(
        f"Unable to install dependency {requirement!r}. Attempts failed: {'; '.join(errors)}"
    )


def ensure_http_dependencies(feature: str = "This command", *, allow_install: Optional[bool] = None) -> None:
    """Ensure HTTP client dependencies are available before making network calls."""
    _load_http_modules()
    if requests is not None and HTTPAdapter is not None and Retry is not None:
        return
    if allow_install is None:
        allow_install = AUTO_INSTALL_PYTHON_DEPS
    if not allow_install:
        raise RuntimeError(
            f"{feature} requires 'requests' and 'urllib3'. "
            "Install them manually or rerun without --no-install."
        )
    for requirement in HTTP_REQUIRED_PACKAGES.values():
        install_python_requirement(requirement)
    _load_http_modules()
    if requests is None or HTTPAdapter is None or Retry is None:
        raise RuntimeError(
            f"{feature} requires 'requests' and 'urllib3', but automatic installation did not succeed."
        )


_load_http_modules()
