"use strict";

const path = require("path");
const vscode = require("vscode");
const { callPython } = require("./python-bridge");

/**
 * Client for openalex.py — OpenAlex API wrapper.
 * Runtime data travels as JSON over stdin; no interpolation into Python source.
 */

function getOpenAlexScriptPath() {
  const config = vscode.workspace.getConfiguration("moade");
  const configuredPath = config.get("openalex.scriptPath", "");
  if (configuredPath) return configuredPath;
  const extensionPath = path.resolve(__dirname, "..");
  return path.join(extensionPath, "scripts", "openalex.py");
}

const HARNESS = `
import sys, json, os, traceback
raw = sys.stdin.read() or "{}"
script_dir = os.environ.get("MOADE_SCRIPT_DIR", "")
if script_dir:
    sys.path.insert(0, script_dir)
try:
    from openalex import OpenAlexClient
    payload = json.loads(raw)
    ctor = payload.get("ctor_kwargs", {}) or {}
    client = OpenAlexClient(**ctor, verbose=False)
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

async function callOpenAlex(method, { args = [], kwargs = {}, timeout = 30000 } = {}) {
  const scriptPath = getOpenAlexScriptPath();
  const config = vscode.workspace.getConfiguration("moade");
  const mailto = config.get("openalex.mailto", "research@example.com");

  return callPython({
    harness: HARNESS,
    payload: { method, args, kwargs, ctor_kwargs: { mailto } },
    env: { MOADE_SCRIPT_DIR: path.dirname(scriptPath) },
    cwd: path.dirname(scriptPath),
    timeout,
    label: "openalex.py",
  });
}

async function titleSearch(query, perPage = 25, page = 1) {
  return callOpenAlex("title_search", {
    args: [query],
    kwargs: { per_page: perPage, page },
  });
}

async function search(query, perPage = 25, page = 1) {
  return callOpenAlex("search", {
    args: [query],
    kwargs: { per_page: perPage, page },
  });
}

async function autocomplete(query) {
  return callOpenAlex("autocomplete", { args: [query] });
}

async function getWork(workId) {
  return callOpenAlex("get_work", { args: [workId] });
}

async function getWorks(workIds, perPage = 50) {
  return callOpenAlex("get_works", { args: [workIds], kwargs: { per_page: perPage } });
}

async function filterWorks(filters, perPage = 25, page = 1, sort = null) {
  return callOpenAlex("filter_works", {
    args: [filters],
    kwargs: { per_page: perPage, page, sort },
  });
}

async function getAuthor(authorId) {
  return callOpenAlex("get_author", { args: [authorId] });
}

async function searchAuthors(query, perPage = 25, page = 1) {
  return callOpenAlex("search_authors", {
    args: [query],
    kwargs: { per_page: perPage, page },
  });
}

async function getWorksByAuthor(authorId, perPage = 25, page = 1) {
  return callOpenAlex("get_works_by_author", {
    args: [authorId],
    kwargs: { per_page: perPage, page },
  });
}

async function getCitedBy(workId, perPage = 25, page = 1) {
  return callOpenAlex("get_cited_by", {
    args: [workId],
    kwargs: { per_page: perPage, page },
  });
}

async function getReferences(workId, perPage = 25, page = 1) {
  return callOpenAlex("get_references", {
    args: [workId],
    kwargs: { per_page: perPage, page },
  });
}

async function getInstitution(institutionId) {
  return callOpenAlex("get_institution", { args: [institutionId] });
}

async function getConcept(conceptId) {
  return callOpenAlex("get_concept", { args: [conceptId] });
}

async function isAvailable() {
  try {
    await callOpenAlex("__ping__", { timeout: 5000 });
    return true;
  } catch (err) {
    console.error("[moade] openalex.py not available:", err.message);
    return false;
  }
}

module.exports = {
  getOpenAlexScriptPath,
  titleSearch,
  search,
  autocomplete,
  getWork,
  getWorks,
  filterWorks,
  getAuthor,
  searchAuthors,
  getWorksByAuthor,
  getCitedBy,
  getReferences,
  getInstitution,
  getConcept,
  isAvailable,
};
