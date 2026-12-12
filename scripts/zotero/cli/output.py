"""Rendering results to the terminal.

Honors `--format json|pretty|plain` and the `--dry-run` preview format."""

from __future__ import annotations

import argparse
import dataclasses
import json
import pathlib
from typing import Any, Dict, Optional

from ..runtime import Console

def print_output(obj: Any, output_format: str) -> None:
    """Print a result in the requested format.

    Args:
        obj: Value to print.
        output_format: `json`, `pretty`, or `plain`.
    """
    def _json_default(value: Any) -> Any:
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            return dataclasses.asdict(value)
        if isinstance(value, pathlib.Path):
            return str(value)
        return str(value)

    if output_format == "json":
        print(json.dumps(obj, indent=2, ensure_ascii=False, default=_json_default))
    else:
        if output_format == "plain":
            print(obj)
            return
        try:
            from rich.console import Console
            from rich.pretty import pprint as rich_pprint
        except ImportError:
            import pprint as std_pprint

            std_pprint.pprint(obj)
            return

        console = Console()
        rich_pprint(obj, console=console)


def resolve_output_format(args: argparse.Namespace, default: str, *, api_format: Optional[str] = None) -> str:
    """Decide the output format from the flags supplied.

    Precedence is `--format`, then `--json`, then the command's default.

    Args:
        args: Parsed arguments.
        default: Format to use when no flag was given.
        api_format: A Zotero `format` value, which forces text output when it
            is not JSON-like.

    Returns:
        The format name to print with.
    """
    fmt = getattr(args, "format", None)
    if fmt:
        return fmt
    if getattr(args, "json", False):
        return "json"
    if api_format:
        lower = api_format.lower()
        if not lower.endswith("json") and lower != "json":
            return "plain"
    return default


def print_dry_run(action: str, details: Dict[str, Any]) -> None:
    # Avoid huge payload dumps; trim very large stringified payloads.
    """Print what a command would have done, without doing it.

    Args:
        action: Name of the action being previewed.
        details: Parameters the action would have used.
    """
    trimmed = {}
    for k, v in details.items():
        if isinstance(v, (str, bytes)) and len(str(v)) > 2000:
            trimmed[k] = f"<{len(str(v))} chars>"
        else:
            trimmed[k] = v
    print(json.dumps({"dry_run": True, "action": action, "details": trimmed}, indent=2, default=str))
