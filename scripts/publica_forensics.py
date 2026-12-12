#!/usr/bin/env python3
"""ProPublica Forensics API client.

Public endpoint docs: https://projects.propublica.org/forensics/

Supported raw methods:
  - list_geos(format="json")
  - get_geo(geo_id, format="json")
  - list_systems(format="json")
  - get_system(system_id, format="json")
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from typing import Any, Dict, Optional, Sequence, Tuple

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

try:
    from .exceptions import (
        ProPublicaAPIError,
        ProPublicaHTTPError,
        ProPublicaPayloadError,
        ProPublicaRateLimitError,
        ProPublicaTimeoutError,
        ProPublicaValidationError,
    )
except ImportError:
    from exceptions import (  # type: ignore
        ProPublicaAPIError,
        ProPublicaHTTPError,
        ProPublicaPayloadError,
        ProPublicaRateLimitError,
        ProPublicaTimeoutError,
        ProPublicaValidationError,
    )


try:
    from shared_http import RateLimiter, build_retrying_session
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_http import RateLimiter, build_retrying_session


class ProPublicaForensicsClient:
    """Client for ProPublica's Forensics endpoint collection."""

    BASE_URL = "https://projects.propublica.org/forensics"
    WEB_BASE_URL = "https://projects.propublica.org/forensics"
    SUPPORTED_FORMATS = {"json", "xml", "jsonp"}
    RETRY_STATUSES: Tuple[int, ...] = (429, 500, 502, 503, 504)

    def __init__(
        self,
        api_key: Optional[str] = None,
        timeout: float = 30.0,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
        rate_limit_per_sec: float = 1.0,
        verbose: bool = False,
    ):
        if timeout <= 0:
            raise ProPublicaValidationError("timeout must be > 0")
        if max_retries < 0:
            raise ProPublicaValidationError("max_retries must be >= 0")
        if rate_limit_per_sec <= 0:
            raise ProPublicaValidationError("rate_limit_per_sec must be > 0")

        self.api_key = api_key
        self.timeout = timeout
        self.verbose = verbose
        self._rate_limiter = RateLimiter(1.0 / rate_limit_per_sec)

        self.session = build_retrying_session(
            max_retries=max_retries,
            backoff_factor=backoff_factor,
            status_forcelist=self.RETRY_STATUSES,
            allowed_methods=["GET"],
            raise_on_status=False,
        )

        self.session.headers.update(
            {
                "Accept": "application/json",
                "User-Agent": "moade-propublica-forensics/0.1.0",
            }
        )
        if self.api_key:
            # Forensics currently does not require a key, but we keep this
            # future-proof for other ProPublica endpoints.
            self.session.headers["X-API-Key"] = self.api_key

    @classmethod
    def from_env(cls, **kwargs: Any) -> "ProPublicaForensicsClient":
        """Build client from environment defaults.

        Environment key:
          - PROPUBLICA_API_KEY
        """

        env_api_key = (os.getenv("PROPUBLICA_API_KEY") or "").strip() or None
        if kwargs.get("api_key") is None:
            kwargs["api_key"] = env_api_key
        return cls(**kwargs)

    def _log(self, message: str) -> None:
        if self.verbose:
            print(f"[ProPublicaForensics] {message}")

    @classmethod
    def _normalize_format(cls, response_format: str) -> str:
        fmt = (response_format or "json").strip().lower()
        if fmt not in cls.SUPPORTED_FORMATS:
            allowed = ", ".join(sorted(cls.SUPPORTED_FORMATS))
            raise ProPublicaValidationError(f"Unsupported format '{response_format}'. Use one of: {allowed}")
        return fmt

    @staticmethod
    def _normalize_identifier(value: Any, field_name: str) -> str:
        normalized = str(value).strip()
        if not normalized:
            raise ProPublicaValidationError(f"{field_name} is required")
        return normalized

    def _build_request(self, endpoint: str, response_format: str) -> Tuple[str, Optional[Dict[str, str]]]:
        endpoint = endpoint.lstrip("/")
        fmt = self._normalize_format(response_format)

        if fmt == "jsonp":
            return f"{self.BASE_URL}/{endpoint}.json", {"callback": "moadeCallback"}
        return f"{self.BASE_URL}/{endpoint}.{fmt}", None

    def _request(self, endpoint: str, response_format: str = "json") -> Any:
        fmt = self._normalize_format(response_format)
        url, params = self._build_request(endpoint, fmt)

        self._log(f"GET {url}")
        self._rate_limiter.wait()

        try:
            response = self.session.get(url, params=params, timeout=self.timeout)
        except requests.Timeout as exc:
            raise ProPublicaTimeoutError(f"Request timed out for {url}") from exc
        except requests.RequestException as exc:
            raise ProPublicaAPIError(f"Request failed for {url}: {exc}") from exc

        if response.status_code == 429:
            raise ProPublicaRateLimitError("Rate limit exceeded while calling ProPublica Forensics API.")
        if response.status_code in (400, 422):
            raise ProPublicaValidationError(f"Request validation failed for {url}: {response.text}")
        if response.status_code >= 400:
            raise ProPublicaHTTPError(response.status_code, url, response.text)

        if fmt == "json":
            try:
                return response.json()
            except ValueError as exc:
                raise ProPublicaPayloadError(f"Expected JSON response from {url}") from exc

        return response.text

    def list_geos(self, format: str = "json") -> Any:
        """Return all available geographies.

        JSON shape is expected to be a list of wrapper objects:
          [{"geo": {...}}, ...]
        """

        fmt = self._normalize_format(format)
        payload = self._request("geos", fmt)
        if fmt == "json" and not isinstance(payload, list):
            raise ProPublicaPayloadError("Unexpected payload for list_geos: expected a list")
        return payload

    def get_geo(self, geo_id: Any, format: str = "json") -> Any:
        """Fetch a single geography by ID.

        County FIPS IDs (e.g., 48029) are reliable in current endpoint behavior.
        """

        fmt = self._normalize_format(format)
        geo_id = self._normalize_identifier(geo_id, "geo_id")
        payload = self._request(f"geos/{geo_id}", fmt)
        if fmt == "json":
            if not isinstance(payload, dict) or not isinstance(payload.get("geo"), dict):
                raise ProPublicaPayloadError("Unexpected payload for get_geo: expected {'geo': {...}}")
        return payload

    def list_systems(self, format: str = "json") -> Any:
        """Return all medical examiner systems."""

        fmt = self._normalize_format(format)
        payload = self._request("systems", fmt)
        if fmt == "json" and not isinstance(payload, list):
            raise ProPublicaPayloadError("Unexpected payload for list_systems: expected a list")
        return payload

    def get_system(self, system_id: Any, format: str = "json") -> Any:
        """Fetch a single system by ID (e.g., 39)."""

        fmt = self._normalize_format(format)
        system_id = self._normalize_identifier(system_id, "system_id")
        payload = self._request(f"systems/{system_id}", fmt)
        if fmt == "json":
            if not isinstance(payload, dict) or not isinstance(payload.get("medical_examiner"), dict):
                raise ProPublicaPayloadError(
                    "Unexpected payload for get_system: expected {'medical_examiner': {...}}"
                )
        return payload

    @staticmethod
    def _unwrap_geo(raw_geo: Any) -> Dict[str, Any]:
        if not isinstance(raw_geo, dict):
            raise ProPublicaPayloadError("Geo payload must be a dictionary")
        if "geo" in raw_geo:
            geo = raw_geo["geo"]
            if not isinstance(geo, dict):
                raise ProPublicaPayloadError("'geo' field must be a dictionary")
            return geo
        if "id" in raw_geo and "name" in raw_geo:
            return raw_geo
        raise ProPublicaPayloadError("Expected a geo object or {'geo': {...}} wrapper")

    @staticmethod
    def _unwrap_system(raw_system: Any) -> Dict[str, Any]:
        if not isinstance(raw_system, dict):
            raise ProPublicaPayloadError("System payload must be a dictionary")
        if "medical_examiner" in raw_system:
            system = raw_system["medical_examiner"]
            if not isinstance(system, dict):
                raise ProPublicaPayloadError("'medical_examiner' field must be a dictionary")
            return system
        if "id" in raw_system and "name" in raw_system:
            return raw_system
        raise ProPublicaPayloadError("Expected a system object or {'medical_examiner': {...}} wrapper")

    @staticmethod
    def _as_county_fips(geo: Dict[str, Any]) -> Optional[str]:
        if str(geo.get("kind") or "").lower() != "county":
            return None
        geo_id = geo.get("id")
        if geo_id is None:
            return None
        try:
            return str(int(geo_id)).zfill(5)
        except (TypeError, ValueError):
            return str(geo_id).strip() or None

    @staticmethod
    def _extract_ids(items: Any) -> list[int]:
        if items is None:
            return []
        if not isinstance(items, list):
            raise ProPublicaPayloadError("Expected list for nested resource collection")
        ids: list[int] = []
        for item in items:
            if isinstance(item, dict) and item.get("id") is not None:
                try:
                    ids.append(int(item["id"]))
                except (TypeError, ValueError):
                    continue
        return ids

    def parse_geo(self, raw_geo: Any) -> Dict[str, Any]:
        """Normalize a raw geo payload into a stable shape."""

        geo = self._unwrap_geo(raw_geo)
        if geo.get("id") is None:
            raise ProPublicaPayloadError("Geo payload is missing required 'id'")

        system_types = geo.get("system_types")
        if not isinstance(system_types, dict):
            system_types = {}

        medical_examiners = geo.get("medical_examiners", [])
        coroners = geo.get("coroners", [])

        normalized = {
            "id": int(geo["id"]),
            "county_fips": self._as_county_fips(geo),
            "name": geo.get("name"),
            "kind": geo.get("kind"),
            "state_abbreviation": geo.get("postal_abbreviation"),
            "district": geo.get("district"),
            "population": geo.get("population"),
            "note": geo.get("note"),
            "medical_examiner_system": geo.get("medical_examiner_system")
            or system_types.get("medical_examiner_system"),
            "coroner_system": geo.get("coroner_system") or system_types.get("coroner_system"),
            "system_types": system_types,
            "medical_examiner_ids": self._extract_ids(medical_examiners),
            "coroner_ids": self._extract_ids(coroners),
            "medical_examiner_count": len(medical_examiners) if isinstance(medical_examiners, list) else 0,
            "coroner_count": len(coroners) if isinstance(coroners, list) else 0,
            "updated_at": geo.get("updated_at"),
            "url": f"{self.WEB_BASE_URL}/geos/{geo['id']}",
        }
        return normalized

    @staticmethod
    def _year_key(value: Any) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return -1

    def extract_latest_stats(self, system: Any, stat_keys: Optional[Sequence[str]] = None) -> Dict[str, Dict[str, Any]]:
        """Return the latest stat entry per metric kind.

        Args:
            system: Raw system payload (or wrapper) that includes a `stats` list.
            stat_keys: Optional list of kinds to filter to.
        """

        unwrapped = self._unwrap_system(system)
        stats = unwrapped.get("stats", [])
        if stats is None:
            return {}
        if not isinstance(stats, list):
            raise ProPublicaPayloadError("'stats' must be a list when present")

        selected_kinds = {str(k).strip() for k in stat_keys} if stat_keys else None

        latest: Dict[str, Dict[str, Any]] = {}
        for entry in stats:
            if not isinstance(entry, dict):
                continue
            kind = entry.get("kind")
            if not kind:
                continue
            kind = str(kind)
            if selected_kinds is not None and kind not in selected_kinds:
                continue

            current = latest.get(kind)
            if current is None or self._year_key(entry.get("year")) >= self._year_key(current.get("year")):
                latest[kind] = {
                    "year": entry.get("year"),
                    "value": entry.get("value"),
                }
        return latest

    def parse_system(self, raw_system: Any) -> Dict[str, Any]:
        """Normalize a raw system payload into a stable shape."""

        system = self._unwrap_system(raw_system)
        if system.get("id") is None:
            raise ProPublicaPayloadError("System payload is missing required 'id'")

        geos = system.get("geos", [])
        geo_ids = self._extract_ids(geos)

        normalized = {
            "id": int(system["id"]),
            "name": system.get("name"),
            "accreditation": system.get("accreditation"),
            "website": system.get("website"),
            "note": system.get("note"),
            "forensic_pathologists": system.get("forensic_pathologists"),
            "bc_forensic_pathologists": system.get("bc_forensic_pathologists"),
            "uc_forensic_pathologists": system.get("uc_forensic_pathologists"),
            "pt_bc_forensic_pathologists": system.get("pt_bc_forensic_pathologists"),
            "pt_uc_forensic_pathologists": system.get("pt_uc_forensic_pathologists"),
            "fellows": system.get("fellows"),
            "autopsies": system.get("autopsies"),
            "pending": system.get("pending"),
            "geo_ids": geo_ids,
            "geo_count": len(geo_ids),
            "latest_stats": self.extract_latest_stats(system),
            "updated_at": system.get("updated_at"),
            "url": f"{self.WEB_BASE_URL}/systems/{system['id']}",
        }
        return normalized

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "ProPublicaForensicsClient":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="ProPublica Forensics API client")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_list_geos = subparsers.add_parser("list-geos", help="List all geographies")
    p_list_geos.add_argument("--format", default="json", help="Response format: json|xml|jsonp")

    p_get_geo = subparsers.add_parser("get-geo", help="Get a geography by ID (county FIPS works reliably)")
    p_get_geo.add_argument("geo_id")
    p_get_geo.add_argument("--format", default="json", help="Response format: json|xml|jsonp")

    p_list_systems = subparsers.add_parser("list-systems", help="List all medical examiner systems")
    p_list_systems.add_argument("--format", default="json", help="Response format: json|xml|jsonp")

    p_get_system = subparsers.add_parser("get-system", help="Get a system by ID")
    p_get_system.add_argument("system_id")
    p_get_system.add_argument("--format", default="json", help="Response format: json|xml|jsonp")

    return parser


def main() -> int:
    parser = _build_parser()
    args = parser.parse_args()

    try:
        with ProPublicaForensicsClient.from_env() as client:
            if args.command == "list-geos":
                result = client.list_geos(format=args.format)
            elif args.command == "get-geo":
                result = client.get_geo(args.geo_id, format=args.format)
            elif args.command == "list-systems":
                result = client.list_systems(format=args.format)
            elif args.command == "get-system":
                result = client.get_system(args.system_id, format=args.format)
            else:
                parser.error(f"Unknown command: {args.command}")

        if isinstance(result, (dict, list)):
            print(json.dumps(result, indent=2, default=str))
        else:
            print(str(result))
        return 0

    except ProPublicaAPIError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr, flush=True)
        return 1


try:
    from shared_pdf import attach_pdf_finder_api
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys as _sys

    _sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_pdf import attach_pdf_finder_api


attach_pdf_finder_api(ProPublicaForensicsClient, source_name="publica")


if __name__ == "__main__":
    raise SystemExit(main())
