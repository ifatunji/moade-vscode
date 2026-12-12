"use strict";

const path = require("path");
const vscode = require("vscode");
const { callPython } = require("./python-bridge");

function getGoogleBooksScriptPath() {
  const config = vscode.workspace.getConfiguration("moade");
  const configuredPath = config.get("books.scriptPath", "");
  if (configuredPath) return configuredPath;
  const extensionPath = path.resolve(__dirname, "..");
  return path.join(extensionPath, "scripts", "google_books.py");
}

const HARNESS = `
import sys, json, os, traceback
from pathlib import Path

raw = sys.stdin.read() or "{}"
script_dir = os.environ.get("MOADE_SCRIPT_DIR", "")
if script_dir:
    sys.path.insert(0, str(Path(script_dir).expanduser().resolve()))

try:
    from google_books import GoogleBooksClient
    payload = json.loads(raw)
    ctor = payload.get("ctor_kwargs", {}) or {}
    client = GoogleBooksClient(**ctor, verbose=False)
    method = payload.get("method")
    if method == "__ping__":
        print(json.dumps({"status": "ok"})); sys.exit(0)
    args = payload.get("args", []) or []
    kwargs = payload.get("kwargs", {}) or {}
    result = getattr(client, method)(*args, **kwargs)
    print(json.dumps(result, default=str))
except Exception as e:
    print(json.dumps({"error": str(e), "traceback": traceback.format_exc()}), file=sys.stderr)
    sys.exit(1)
`;

async function callBooks(method, { args = [], kwargs = {}, timeout = 30000 } = {}) {
  const scriptPath = getGoogleBooksScriptPath();
  const config = vscode.workspace.getConfiguration("moade");
  const apiKey = config.get("books.apiKey", "");
  const ctorKwargs = {};
  if (apiKey) ctorKwargs.api_key = apiKey;

  return callPython({
    harness: HARNESS,
    payload: { method, args, kwargs, ctor_kwargs: ctorKwargs },
    env: { MOADE_SCRIPT_DIR: path.dirname(scriptPath) },
    cwd: path.dirname(scriptPath),
    timeout,
    label: "google_books.py",
  });
}

async function searchVolumes(query, maxResults = 10, startIndex = 0) {
  return callBooks("search_volumes", {
    args: [query],
    kwargs: { max_results: maxResults, start_index: startIndex },
  });
}

async function searchByTitle(title, maxResults = 10) {
  return callBooks("search_by_title", {
    args: [title],
    kwargs: { max_results: maxResults },
  });
}

async function searchByAuthor(author, maxResults = 10) {
  return callBooks("search_by_author", {
    args: [author],
    kwargs: { max_results: maxResults },
  });
}

async function searchByISBN(isbn) {
  return callBooks("search_by_isbn", { args: [isbn] });
}

async function searchBySubject(subject, maxResults = 10) {
  return callBooks("search_by_subject", {
    args: [subject],
    kwargs: { max_results: maxResults },
  });
}

async function searchByPublisher(publisher, maxResults = 10) {
  return callBooks("search_by_publisher", {
    args: [publisher],
    kwargs: { max_results: maxResults },
  });
}

async function getVolume(volumeId, projection = "full") {
  return callBooks("get_volume", { args: [volumeId], kwargs: { projection } });
}

async function advancedSearch(criteria, maxResults = 10) {
  return callBooks("advanced_search", {
    kwargs: { ...(criteria || {}), max_results: maxResults },
  });
}

async function parseVolumeInfo(volume) {
  return callBooks("parse_volume_info", { args: [volume] });
}

async function isAvailable() {
  try {
    await callBooks("__ping__", { timeout: 5000 });
    return true;
  } catch (err) {
    console.error("[moade] google_books.py not available:", err.message);
    return false;
  }
}

module.exports = {
  getGoogleBooksScriptPath,
  searchVolumes,
  searchByTitle,
  searchByAuthor,
  searchByISBN,
  searchBySubject,
  searchByPublisher,
  getVolume,
  advancedSearch,
  parseVolumeInfo,
  isAvailable,
};
