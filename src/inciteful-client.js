"use strict";

const path = require("path");
const os = require("os");
const vscode = require("vscode");
const { callPython } = require("./python-bridge");

/**
 * Thin subprocess adapter for the canonical Inciteful package.
 *
 * Service requests, response normalization, retry policy, graph SQL, limits,
 * and exports all live in `scripts/inciteful/`. The extension only
 * sends typed method calls as JSON over stdin and receives JSON back.
 */

const DEFAULT_RESULT_LIMIT = 20;

const HARNESS = `
import dataclasses
import importlib.util
import json
import os
from pathlib import Path
import sys
import traceback

raw = sys.stdin.read() or "{}"
raw_module_path = os.environ.get("MOADE_INCITEFUL_PATH", "").strip()
client = None

def json_default(value):
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if dataclasses.is_dataclass(value):
        return dataclasses.asdict(value)
    if isinstance(value, Path):
        return str(value)
    return str(value)

try:
    if not raw_module_path:
        raise RuntimeError("MOADE_INCITEFUL_PATH is not configured")
    module_path = Path(raw_module_path).expanduser().resolve()
    if not module_path.exists():
        raise FileNotFoundError(f"Inciteful package not found: {module_path}")

    package_dir = None
    if module_path.is_dir():
        package_dir = module_path
    elif module_path.name == "__init__.py":
        package_dir = module_path.parent
    elif (
        module_path.is_file()
        and module_path.parent.name == "inciteful"
        and (module_path.parent / "__init__.py").is_file()
    ):
        # A configured inciteful.py (or any sibling module) inside the
        # canonical package must load through __init__.py so relative imports
        # retain package context.
        package_dir = module_path.parent

    if package_dir is not None:
        init_path = package_dir / "__init__.py"
        if not init_path.is_file() or package_dir.name != "inciteful":
            raise RuntimeError(
                "Inciteful package path must resolve to an inciteful/ "
                "directory containing __init__.py"
            )
        sys.path.insert(0, str(package_dir.parent))
        spec = importlib.util.spec_from_file_location(
            "inciteful",
            init_path,
            submodule_search_locations=[str(package_dir)],
        )
    elif module_path.is_file() and module_path.name == "inciteful.py":
        # Compatibility for a genuinely flat legacy distribution. Load the
        # exact configured file instead of allowing an adjacent package to
        # win normal import resolution.
        sys.path.insert(0, str(module_path.parent))
        spec = importlib.util.spec_from_file_location("inciteful", module_path)
    else:
        raise RuntimeError(
            "Inciteful path must name the inciteful package directory, "
            "a file inside that package, or a flat inciteful.py module"
        )

    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load Inciteful module from {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["inciteful"] = module
    spec.loader.exec_module(module)
    client_type = getattr(module, "IncitefulClient")

    payload = json.loads(raw)
    method = payload.get("method")
    allowed = {
        "__ping__",
        "connect_papers",
        "export_bibtex",
        "export_ris",
        "find_connector",
        "get_cocite_papers",
        "get_important_papers",
        "get_paper",
        "get_papers",
        "get_recent_papers",
        "get_similar_papers",
        "graph_stats",
        "harvest_graph",
        "query_graph",
        "query_multi_graph",
        "search_in_graph",
        "search_papers",
    }
    if method not in allowed:
        raise ValueError(f"Unsupported Inciteful bridge method: {method!r}")
    if method == "__ping__":
        print(json.dumps({"status": "ok", "module": module.__file__}))
        sys.exit(0)

    client = client_type()
    args = payload.get("args", []) or []
    kwargs = payload.get("kwargs", {}) or {}
    result = getattr(client, method)(*args, **kwargs)
    print(json.dumps(result, default=json_default))
except Exception as exc:
    print(
        json.dumps({"error": str(exc), "traceback": traceback.format_exc()}),
        file=sys.stderr,
    )
    sys.exit(1)
finally:
    if client is not None:
        try:
            close = getattr(client, "close", None)
            if callable(close):
                close()
        except Exception:
            # Cleanup must never replace the method result or primary error.
            pass
`;

function resultLimit(value, fallback = DEFAULT_RESULT_LIMIT) {
  const parsed = Number.parseInt(value, 10);
  if (!Number.isFinite(parsed)) return fallback;
  return Math.max(1, parsed);
}

function limitRows(result, limit) {
  return Array.isArray(result) ? result.slice(0, resultLimit(limit)) : [];
}

function compactObject(value) {
  return Object.fromEntries(
    Object.entries(value).filter(([, item]) => item !== undefined)
  );
}

function resolveUserPath(value) {
  const text = String(value || "").trim();
  if (text === "~") return os.homedir();
  if (text.startsWith(`~${path.sep}`)) {
    return path.join(os.homedir(), text.slice(2));
  }
  return path.resolve(text);
}

function createIncitefulClient({ vscodeApi = vscode, callPythonImpl = callPython } = {}) {
  function getIncitefulModulePath() {
    const config = vscodeApi.workspace.getConfiguration("moade");
    const configuredPath = config.get("inciteful.scriptPath", "");
    if (configuredPath) return resolveUserPath(configuredPath);
    const extensionPath = path.resolve(__dirname, "..");
    return path.join(extensionPath, "scripts", "inciteful");
  }

  // Backward-compatible name retained for callers/configuration written when
  // the generated runtime was one inciteful.py file.
  function getIncitefulScriptPath() {
    return getIncitefulModulePath();
  }

  async function callInciteful(
    method,
    { args = [], kwargs = {}, timeout = 30000, cancellationToken = null } = {}
  ) {
    const modulePath = getIncitefulModulePath();
    return callPythonImpl({
      harness: HARNESS,
      payload: { method, args, kwargs },
      env: {
        MOADE_INCITEFUL_PATH: modulePath,
        PYTHONDONTWRITEBYTECODE: "1",
      },
      cwd: path.dirname(modulePath),
      timeout,
      cancellationToken,
      label: "Inciteful client",
    });
  }

  async function ping(options = {}) {
    return callInciteful("__ping__", options);
  }

  async function getPaper(paperId, options = {}) {
    return callInciteful("get_paper", { ...options, args: [paperId] });
  }

  async function getPapers(paperIds, condensed = false, options = {}) {
    return callInciteful("get_papers", {
      ...options,
      args: [paperIds],
      kwargs: { condensed: Boolean(condensed) },
    });
  }

  async function searchPapers(query, limit = DEFAULT_RESULT_LIMIT, options = {}) {
    const result = await callInciteful("search_papers", {
      ...options,
      args: [query],
    });
    return Array.isArray(result) ? result.slice(0, resultLimit(limit)) : [];
  }

  async function getSimilarPapers(paperId, limit, options = {}) {
    const result = await callInciteful("get_similar_papers", {
      ...options,
      args: [paperId],
      kwargs: compactObject({ limit }),
    });
    return limitRows(result, limit);
  }

  async function getImportantPapers(paperId, limit, options = {}) {
    const result = await callInciteful("get_important_papers", {
      ...options,
      args: [paperId],
      kwargs: compactObject({ limit }),
    });
    return limitRows(result, limit);
  }

  async function getRecentPapers(
    paperId,
    limit,
    { years, ...options } = {}
  ) {
    const result = await callInciteful("get_recent_papers", {
      ...options,
      args: [paperId],
      kwargs: compactObject({ limit, years }),
    });
    return limitRows(result, limit);
  }

  async function getCocitePapers(paperId, limit, options = {}) {
    const result = await callInciteful("get_cocite_papers", {
      ...options,
      args: [paperId],
      kwargs: compactObject({ limit }),
    });
    return limitRows(result, limit);
  }

  async function searchInGraph(paperId, titleQuery, limit, options = {}) {
    const result = await callInciteful("search_in_graph", {
      ...options,
      args: [paperId, titleQuery],
      kwargs: compactObject({ limit }),
    });
    return limitRows(result, limit);
  }

  async function findConnector(fromId, toId, extend = 0, options = {}) {
    return callInciteful("find_connector", {
      ...options,
      args: [fromId, toId],
      kwargs: { extend },
    });
  }

  async function connectPapers(fromId, toId, extended = false, options = {}) {
    return callInciteful("connect_papers", {
      ...options,
      args: [fromId, toId],
      kwargs: { extended: Boolean(extended) },
    });
  }

  async function exportBibtex(paperIds, options = {}) {
    const result = await callInciteful("export_bibtex", {
      ...options,
      args: [paperIds],
    });
    return typeof result === "string" ? result : "";
  }

  async function exportRis(paperIds, options = {}) {
    const result = await callInciteful("export_ris", {
      ...options,
      args: [paperIds],
    });
    return typeof result === "string" ? result : "";
  }

  async function queryGraph(paperId, sql, prune = null, options = {}) {
    return callInciteful("query_graph", {
      ...options,
      args: [paperId, sql],
      kwargs: compactObject({ prune }),
    });
  }

  async function queryMultiGraph(paperIds, sql, prune = null, options = {}) {
    return callInciteful("query_multi_graph", {
      ...options,
      args: [paperIds, sql],
      kwargs: compactObject({ prune }),
    });
  }

  async function graphStats(paperIds, prune = null, options = {}) {
    return callInciteful("graph_stats", {
      ...options,
      args: [paperIds],
      kwargs: compactObject({ prune }),
    });
  }

  async function harvestGraph(
    paperIds,
    {
      strategies,
      limit,
      recentYears,
      titleTerms,
      yearBins,
      prune,
      hydrate,
      condensed,
      expandDepth,
      expandCap,
      maxRecords,
      includeAuthors,
      timeout = 60000,
      cancellationToken = null,
    } = {}
  ) {
    const kwargs = compactObject({
      strategies,
      limit,
      recent_years: recentYears,
      title_terms: titleTerms,
      year_bins: yearBins,
      prune,
      hydrate,
      condensed,
      expand_depth: expandDepth,
      expand_cap: expandCap,
      max_records: maxRecords,
      include_authors: includeAuthors,
    });
    return callInciteful("harvest_graph", {
      args: [paperIds],
      kwargs,
      timeout,
      cancellationToken,
    });
  }

  async function isAvailable() {
    try {
      await ping({ timeout: 5000 });
      return true;
    } catch (err) {
      console.error("[moade] canonical Inciteful package not available:", err.message);
      return false;
    }
  }

  return {
    getIncitefulModulePath,
    getIncitefulScriptPath,
    ping,
    getPaper,
    getPapers,
    searchPapers,
    getSimilarPapers,
    getImportantPapers,
    getRecentPapers,
    getCocitePapers,
    searchInGraph,
    findConnector,
    connectPapers,
    exportBibtex,
    exportRis,
    queryGraph,
    queryMultiGraph,
    graphStats,
    harvestGraph,
    isAvailable,
  };
}

const defaultClient = createIncitefulClient();

module.exports = {
  ...defaultClient,
  createIncitefulClient,
  DEFAULT_RESULT_LIMIT,
};
