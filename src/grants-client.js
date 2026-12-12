"use strict";

const path = require("path");
const vscode = require("vscode");
const { callPython } = require("./python-bridge");

function getGrantsGovScriptPath() {
  const config = vscode.workspace.getConfiguration("moade");
  const customPath = config.get("grants.scriptPath");
  if (customPath && customPath.trim()) return customPath.trim();
  const extensionPath = path.resolve(__dirname, "..");
  return path.join(extensionPath, "scripts", "grants_gov.py");
}

const HARNESS = `
import sys, json, os, traceback
from pathlib import Path

raw = sys.stdin.read() or "{}"
script_dir = os.environ.get("MOADE_SCRIPT_DIR", "")
if script_dir:
    sys.path.insert(0, str(Path(script_dir).expanduser().resolve()))

try:
    from grants_gov import GrantsGovClient
    payload = json.loads(raw)
    ctor = payload.get("ctor_kwargs", {}) or {}
    client = GrantsGovClient(**ctor)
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

async function callGrants(method, { args = [], kwargs = {}, timeout = 30000, apiKey, verbose = false } = {}) {
  const scriptPath = getGrantsGovScriptPath();
  const resolvedApiKey =
    apiKey !== undefined
      ? apiKey
      : vscode.workspace.getConfiguration("moade").get("grants.apiKey") || "";

  const ctorKwargs = { verbose };
  if (resolvedApiKey) ctorKwargs.api_key = resolvedApiKey;

  return callPython({
    harness: HARNESS,
    payload: { method, args, kwargs, ctor_kwargs: ctorKwargs },
    env: { MOADE_SCRIPT_DIR: path.dirname(scriptPath) },
    cwd: path.dirname(scriptPath),
    timeout,
    label: "grants_gov.py",
  });
}

async function searchOpportunities(query = null, filters = null, pageSize = 25) {
  return callGrants("search_opportunities", {
    kwargs: { query, filters, page_size: pageSize },
  });
}

async function searchByAgency(agencyCode, pageSize = 25) {
  return callGrants("search_by_agency", {
    args: [agencyCode],
    kwargs: { page_size: pageSize },
  });
}

async function searchByApplicantType(applicantType, pageSize = 25) {
  return callGrants("search_by_applicant_type", {
    args: [applicantType],
    kwargs: { page_size: pageSize },
  });
}

async function searchActiveOpportunities(pageSize = 25) {
  return callGrants("search_active_opportunities", {
    kwargs: { page_size: pageSize },
  });
}

async function searchByKeywords(keywords, pageSize = 25) {
  return callGrants("search_by_keywords", {
    args: [keywords],
    kwargs: { page_size: pageSize },
  });
}

async function searchByFundingCategory(category, pageSize = 25) {
  return callGrants("search_by_funding_category", {
    args: [category],
    kwargs: { page_size: pageSize },
  });
}

async function parseOpportunity(opportunity) {
  return callGrants("parse_opportunity", { args: [opportunity] });
}

async function isAvailable() {
  try {
    await callGrants("__ping__", { timeout: 5000 });
    return true;
  } catch (err) {
    console.error("Grants.gov client not available:", err.message);
    return false;
  }
}

module.exports = {
  getGrantsGovScriptPath,
  searchOpportunities,
  searchByAgency,
  searchByApplicantType,
  searchActiveOpportunities,
  searchByKeywords,
  searchByFundingCategory,
  parseOpportunity,
  isAvailable,
};
