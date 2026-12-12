"""CLI handlers for project-scoped refs export, lib audit, and lib status."""

from __future__ import annotations

import argparse
from typing import Optional

from ..api import ZoteroAPIClient
from ..lib_audit import audit_collection, audit_to_markdown, should_fail_audit
from ..lib_status import collect_status, status_to_markdown
from ..projects import get_project
from ..refs_export import export_refs
from .output import print_output, resolve_output_format


def handle_refs_export(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the ``refs-export`` subcommand."""
    spec = get_project(args.project)
    fmt = resolve_output_format(args, default="json")
    if client is None:
        raise RuntimeError("refs-export requires API credentials.")
    result = export_refs(
        client,
        spec,
        apply=bool(args.apply),
        check=bool(getattr(args, "check", False)),
        force=bool(args.force),
        arm=getattr(args, "arm", "both"),
    )
    print_output(result, fmt)
    if getattr(args, "check", False):
        comparison = result.get("comparison") or {}
        if comparison.get("state") != "match":
            raise SystemExit(1)


def handle_lib_audit(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the ``lib-audit`` subcommand."""
    spec = get_project(args.project)
    if client is None:
        raise RuntimeError("lib-audit requires API credentials.")
    report = audit_collection(client, spec, arm=getattr(args, "arm", "both"))
    if getattr(args, "json", False) or resolve_output_format(args, default="json") == "json":
        print_output(report, "json")
    else:
        print(audit_to_markdown(report))
    fail_on = list(getattr(args, "fail_on", None) or [])
    if should_fail_audit(report, fail_on):
        kinds = ", ".join(fail_on) if fail_on else "findings"
        raise SystemExit(
            f"lib-audit --fail-on {kinds}: "
            f"{report.get('with_findings', 0)} item(s) with findings "
            f"({report.get('counts_by_kind') or {}})"
        )


def handle_lib_status(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the ``lib-status`` subcommand (agent shortcut ``'status``)."""
    spec = get_project(args.project)
    if client is None:
        raise RuntimeError("lib-status requires API credentials.")
    report = collect_status(
        client,
        spec,
        include_audit=not bool(getattr(args, "no_audit", False)),
        arm=getattr(args, "arm", "both"),
    )
    if getattr(args, "json", False) or resolve_output_format(args, default="pretty") == "json":
        print_output(report, "json")
        return
    print(status_to_markdown(report))
