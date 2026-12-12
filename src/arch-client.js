"use strict";

const path = require("path");
const vscode = require("vscode");
const { callPython } = require("./python-bridge");

/**
 * Client for interacting with arch.py — Internet Archive API wrapper.
 *
 * Runtime data (user queries, identifiers) travel as JSON over stdin.
 * Credentials travel via environment variables. No user input is ever
 * interpolated into the Python source.
 */

function getArchScriptPath() {
  const config = vscode.workspace.getConfiguration("moade");
  const configuredPath = config.get("arch.scriptPath", "");
  if (configuredPath) return configuredPath;
  const extensionPath = path.resolve(__dirname, "..");
  return path.join(extensionPath, "scripts", "arch.py");
}

const HARNESS = `
import sys, json, os, traceback

raw = sys.stdin.read() or "{}"
script_dir = os.environ.get("MOADE_SCRIPT_DIR", "")
if script_dir:
    sys.path.insert(0, script_dir)

try:
    from arch import InternetArchiveClient
    payload = json.loads(raw)
    client = InternetArchiveClient(verbose=False)
    method = payload.get("method")
    if method == "__ping__":
        print(json.dumps({"status": "ok"}))
        sys.exit(0)
    args = payload.get("args", []) or []
    kwargs = payload.get("kwargs", {}) or {}
    result = getattr(client, method)(*args, **kwargs)
    print(json.dumps(result, default=str))
except Exception as e:
    print(json.dumps({"error": str(e), "traceback": traceback.format_exc()}), file=sys.stderr)
    sys.exit(1)
`;

async function callArch(method, { args = [], kwargs = {}, timeout = 30000 } = {}) {
  const scriptPath = getArchScriptPath();
  const config = vscode.workspace.getConfiguration("moade");
  const env = { MOADE_SCRIPT_DIR: path.dirname(scriptPath) };
  const accessKey = config.get("arch.accessKey", "");
  const secretKey = config.get("arch.secretKey", "");
  if (accessKey) env.IA_ACCESS_KEY = accessKey;
  if (secretKey) env.IA_SECRET_KEY = secretKey;

  return callPython({
    harness: HARNESS,
    payload: { method, args, kwargs },
    env,
    cwd: path.dirname(scriptPath),
    timeout,
    label: "arch.py",
  });
}

// ─── Metadata ──────────────────────────────────────────────────────────────

async function getMetadata(identifier) {
  return callArch("get_metadata", { args: [identifier] });
}

async function getItemInfo(identifier) {
  return callArch("get_item_info", { args: [identifier] });
}

async function listFiles(identifier, globPattern = null) {
  return callArch("list_files", {
    args: [identifier],
    kwargs: { glob_pattern: globPattern },
  });
}

// ─── Search ────────────────────────────────────────────────────────────────

async function search(query, options = {}) {
  const { fields = null, sort = null, rows = 50, page = 1 } = options;
  return callArch("search", {
    args: [query],
    kwargs: { fields, sort, rows, page },
  });
}

async function searchByCollection(collection, mediatype = null, options = {}) {
  const { rows = 50, page = 1 } = options;
  return callArch("search_by_collection", {
    args: [collection],
    kwargs: { mediatype, rows, page },
  });
}

async function searchByCreator(creator, options = {}) {
  const { rows = 50, page = 1 } = options;
  return callArch("search_by_creator", {
    args: [creator],
    kwargs: { rows, page },
  });
}

async function searchBySubject(subject, options = {}) {
  const { rows = 50, page = 1 } = options;
  return callArch("search_by_subject", {
    args: [subject],
    kwargs: { rows, page },
  });
}

// ─── Wayback Machine ───────────────────────────────────────────────────────

async function waybackAvailability(url, timestamp = null) {
  return callArch("wayback_availability", {
    args: [url],
    kwargs: { timestamp },
  });
}

async function waybackSnapshotUrl(url, timestamp = null) {
  return callArch("wayback_snapshot_url", {
    args: [url],
    kwargs: { timestamp },
  });
}

async function cdxSearch(url, options = {}) {
  const {
    matchType = "exact",
    limit = null,
    fromDate = null,
    toDate = null,
    collapse = null,
  } = options;
  return callArch("cdx_search", {
    args: [url],
    kwargs: {
      match_type: matchType,
      limit,
      from_date: fromDate,
      to_date: toDate,
      collapse,
    },
  });
}

// ─── Utility ───────────────────────────────────────────────────────────────

function getItemUrl(identifier) {
  return `https://archive.org/details/${identifier}`;
}

function getDownloadUrl(identifier, filename) {
  return `https://archive.org/download/${identifier}/${encodeURIComponent(filename)}`;
}

async function isAvailable() {
  try {
    await callArch("__ping__", { timeout: 5000 });
    return true;
  } catch (err) {
    console.error("[moade] arch.py not available:", err.message);
    return false;
  }
}

module.exports = {
  getArchScriptPath,
  // Metadata
  getMetadata,
  getItemInfo,
  listFiles,
  // Search
  search,
  searchByCollection,
  searchByCreator,
  searchBySubject,
  // Wayback Machine
  waybackAvailability,
  waybackSnapshotUrl,
  cdxSearch,
  // Utility
  getItemUrl,
  getDownloadUrl,
  isAvailable,
};
