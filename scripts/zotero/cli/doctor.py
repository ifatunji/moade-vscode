"""The `doctor` subcommand: diagnose auth, connectivity, and local setup.

Run this first when something is not working."""

from __future__ import annotations

import argparse
import sys
from typing import Any, Optional

from ..env import _defaultMoade_env_folder, _detect_simple_source, detect_zotero_key_source
from ..local_access import probe_local_access
from ..runtime import ensure_http_dependencies, requests
from .output import print_output, resolve_output_format


def _redact(value: Optional[str]) -> Optional[str]:
    """Redact a secret to a small preview (last 4 chars), suitable for logs."""
    if not value:
        return None
    if len(value) <= 4:
        return "****"
    return f"{'*' * (len(value) - 4)}{value[-4:]}"


def handle_doctor_command(args: argparse.Namespace) -> int:
    """Report Zotero credential resolution and (optionally) a live API ping.

    Reports:
      - Whether the canonical private key file supplied the Zotero API key
      - Same for ZOTERO_LIBRARY_ID (non-secret; value shown directly)
      - HTTP status from /keys/current (unless --no-network)

    Exit code: 0 if a key was found and (when network was attempted) the API
    accepted it; 1 otherwise.
    """
    fmt = resolve_output_format(args, default="pretty")

    api_key, key_source = detect_zotero_key_source()
    library_id_value, library_id_source = _detect_simple_source(
        "ZOTERO_LIBRARY_ID", "zotero_library.key"
    )

    local = probe_local_access()
    report: dict[str, Any] = {
        "platform": sys.platform,
        "moade_env_folder": str(_defaultMoade_env_folder()),
        "api_key": {
            "present": bool(api_key),
            "source": key_source,
        },
        "library_id": {
            "value": library_id_value,
            "source": library_id_source,
        },
        "local_db": local,
        "network": {"performed": False},
    }

    if api_key and not args.no_network:
        try:
            ensure_http_dependencies("zot.py doctor network ping")
            resp = requests.get(
                "https://api.zotero.org/keys/current",
                headers={
                    "Zotero-API-Version": "3",
                    "Zotero-API-Key": api_key,
                },
                timeout=15.0,
            )
            payload: dict[str, Any] = {}
            try:
                payload = resp.json() if resp.content else {}
            except ValueError:
                payload = {"raw": resp.text}
            report["network"] = {
                "performed": True,
                "endpoint": "/keys/current",
                "status": resp.status_code,
                "ok": resp.status_code == 200,
                "username": payload.get("username") if isinstance(payload, dict) else None,
                "user_id": payload.get("userID") if isinstance(payload, dict) else None,
                "access": payload.get("access") if isinstance(payload, dict) else None,
            }
        except Exception as exc:  # noqa: BLE001
            report["network"] = {
                "performed": True,
                "error": str(exc),
                "ok": False,
            }

    if fmt == "json":
        print_output(report, fmt)
    else:
        lines = [
            "Zotero credentials report",
            f"  platform   : {report['platform']}",
            f"  env-folder : {report['moade_env_folder']}",
            "  ZOTERO_API_KEY",
            f"    present  : {report['api_key']['present']}",
            f"    source   : {report['api_key']['source']}",
            "  ZOTERO_LIBRARY_ID",
            f"    value    : {report['library_id']['value']}",
            f"    source   : {report['library_id']['source']}",
        ]
        local_rep = report.get("local_db") if isinstance(report.get("local_db"), dict) else {}
        lines.append("  local_db")
        lines.append(f"    readable : {local_rep.get('readable')}")
        lines.append(f"    writable : {local_rep.get('writable')}")
        lines.append(f"    path     : {local_rep.get('db_path')}")
        if local_rep.get("error"):
            lines.append(f"    note     : {local_rep.get('error')}")
        if local_rep.get("readable") and not local_rep.get("writable"):
            lines.append(
                "    note     : DB readable but locked/not writable — "
                "web→local attach fallback needs a brief Zotero quit, or group write on the API key"
            )
        elif local_rep.get("readable") and local_rep.get("writable"):
            lines.append(
                "    note     : web failures auto-fall back to this DB "
                "(search/get/non-PDF upload-attachment; PDFs require web verification)"
            )
        net = report["network"]
        if not net["performed"]:
            lines.append("  network: skipped")
        elif net.get("ok"):
            lines.append(
                f"  network: {net['endpoint']} HTTP {net['status']} OK  "
                f"(user={net.get('username')} id={net.get('user_id')})"
            )
            access = net.get("access") if isinstance(net.get("access"), dict) else {}
            user_acc = access.get("user") if isinstance(access.get("user"), dict) else {}
            groups_acc = access.get("groups") if isinstance(access.get("groups"), dict) else {}
            groups_all = (
                groups_acc.get("all") if isinstance(groups_acc.get("all"), dict) else {}
            )
            lines.append(
                "  access  : "
                f"user.write={bool(user_acc.get('write'))}  "
                f"groups.all.write={bool(groups_all.get('write'))}"
            )
            if not groups_all.get("write"):
                lines.append(
                    "  warning : group libraries are read-only with this API key — "
                    "Non-PDF upload-attachment may use the local DB fallback; PDF uploads require web verification. "
                    "Or enable group write at https://www.zotero.org/settings/keys"
                )
        else:
            lines.append(f"  network: FAILED  ({net.get('error') or net.get('status')})")
        print("\n".join(lines))

    # Succeed if either the Web API key works or the local DB is readable.
    web_ok = bool(api_key) and (args.no_network or report["network"].get("ok"))
    local_ok = bool(report.get("local_db", {}).get("readable"))
    return 0 if (web_ok or local_ok) else 1
