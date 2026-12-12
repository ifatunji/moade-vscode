"use strict";

const path = require("path");
const vscode = require("vscode");
const { callPython } = require("./python-bridge");

function getNSFScriptPath() {
  const config = vscode.workspace.getConfiguration("moade");
  const customPath = config.get("nsf.scriptPath");
  if (customPath && customPath.trim()) return customPath.trim();
  const extensionPath = path.resolve(__dirname, "..");
  return path.join(extensionPath, "scripts", "nsf_api.py");
}

const HARNESS = `
import sys, json, os, traceback
raw = sys.stdin.read() or "{}"
script_dir = os.environ.get("MOADE_SCRIPT_DIR", "")
if script_dir:
    sys.path.insert(0, script_dir)
try:
    from nsf_api import NSFClient
    payload = json.loads(raw)
    ctor = payload.get("ctor_kwargs", {}) or {}
    client = NSFClient(**ctor)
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

async function callNSF(method, { args = [], kwargs = {}, timeout = 30000, verbose = false } = {}) {
  const scriptPath = getNSFScriptPath();
  return callPython({
    harness: HARNESS,
    payload: { method, args, kwargs, ctor_kwargs: { verbose } },
    env: { MOADE_SCRIPT_DIR: path.dirname(scriptPath) },
    cwd: path.dirname(scriptPath),
    timeout,
    label: "nsf_api.py",
  });
}

async function searchAwards(params) {
  return callNSF("search_awards", { kwargs: params || {} });
}

async function searchByPI(piName, pageSize = 25) {
  return callNSF("search_by_pi", { args: [piName], kwargs: { rpp: pageSize } });
}

async function searchByInstitution(instName, pageSize = 25) {
  return callNSF("search_by_institution", {
    args: [instName],
    kwargs: { rpp: pageSize },
  });
}

async function searchByKeywords(keywords, operator = "AND", pageSize = 25) {
  return callNSF("search_by_keywords", {
    args: [keywords, operator],
    kwargs: { rpp: pageSize },
  });
}

async function searchByDateRange(startDate, endDate, dateType = "start", pageSize = 25) {
  return callNSF("search_by_date_range", {
    args: [startDate, endDate, dateType],
    kwargs: { rpp: pageSize },
  });
}

async function getAward(awardId) {
  return callNSF("get_award", { args: [awardId] });
}

async function getProjectOutcomes(awardId) {
  return callNSF("get_project_outcomes", { args: [awardId] });
}

async function parseAward(award) {
  return callNSF("parse_award", { args: [award] });
}

async function isAvailable() {
  try {
    await callNSF("__ping__", { timeout: 5000 });
    return true;
  } catch (err) {
    console.error("NSF client not available:", err.message);
    return false;
  }
}

module.exports = {
  getNSFScriptPath,
  searchAwards,
  searchByPI,
  searchByInstitution,
  searchByKeywords,
  searchByDateRange,
  getAward,
  getProjectOutcomes,
  parseAward,
  isAvailable,
};
