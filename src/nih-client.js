"use strict";

const path = require("path");
const vscode = require("vscode");
const { callPython } = require("./python-bridge");

function getNIHPackagePath() {
  const config = vscode.workspace.getConfiguration("moade");
  const configuredPath = config.get("nih.packagePath", "");
  if (configuredPath) return configuredPath;
  const extensionPath = path.resolve(__dirname, "..");
  return path.join(extensionPath, "scripts", "nih");
}

const HARNESS = `
import sys, json, os, traceback
raw = sys.stdin.read() or "{}"
script_dir = os.environ.get("MOADE_SCRIPT_DIR", "")
if script_dir:
    sys.path.insert(0, script_dir)

def _resolve(obj, dotted):
    for part in dotted.split("."):
        obj = getattr(obj, part)
    return obj

try:
    from nih import NIHClient
    payload = json.loads(raw)
    with NIHClient() as client:
        method = payload.get("method")
        if method == "__ping__":
            print(json.dumps({"status": "ok"})); sys.exit(0)
        args = payload.get("args", []) or []
        kwargs = payload.get("kwargs", {}) or {}
        result = _resolve(client, method)(*args, **kwargs)
        print(json.dumps(result, default=str))
except Exception as e:
    print(json.dumps({"error": str(e), "traceback": traceback.format_exc()}), file=sys.stderr)
    sys.exit(1)
`;

async function callNIH(method, { args = [], kwargs = {}, timeout = 30000 } = {}) {
  const packagePath = getNIHPackagePath();
  return callPython({
    harness: HARNESS,
    payload: { method, args, kwargs },
    env: { MOADE_SCRIPT_DIR: path.dirname(packagePath) },
    cwd: packagePath,
    timeout,
    label: "nih package",
  });
}

// ─── NIH RePORTER API ──────────────────────────────────────────────────────

async function searchProjects(criteria, includeFields = null, limit = 25) {
  return callNIH("reporter.search_projects", {
    kwargs: { criteria, include_fields: includeFields, limit },
  });
}

async function searchPublications(criteria, limit = 25) {
  return callNIH("reporter.search_publications", {
    kwargs: { criteria, limit },
  });
}

async function searchByPIName(lastName, firstName = null, fiscalYears = null, limit = 25) {
  return callNIH("reporter.search_by_pi_name", {
    kwargs: {
      last_name: lastName,
      first_name: firstName,
      fiscal_years: fiscalYears,
      limit,
    },
  });
}

async function searchByOrganization(orgName, exactMatch = false, fiscalYears = null, limit = 25) {
  return callNIH("reporter.search_by_organization", {
    kwargs: {
      org_name: orgName,
      exact_match: exactMatch,
      fiscal_years: fiscalYears,
      limit,
    },
  });
}

async function searchByText(query, searchField = "projecttitle", fiscalYears = null, limit = 25) {
  return callNIH("reporter.search_by_text", {
    kwargs: {
      query,
      search_field: searchField,
      fiscal_years: fiscalYears,
      limit,
    },
  });
}

async function searchByProjectNumbers(projectNumbers, includeFields = null) {
  return callNIH("reporter.search_by_project_numbers", {
    kwargs: { project_nums: projectNumbers, include_fields: includeFields },
  });
}

// ─── NIH ODS API ───────────────────────────────────────────────────────────

async function getFactSheet(resourceName, readingLevel = "Consumer", outputFormat = "XML") {
  const content = await callNIH("ods.get_fact_sheet", {
    kwargs: {
      resource_name: resourceName,
      reading_level: readingLevel,
      output_format: outputFormat,
    },
  });
  return typeof content === "string" ? content : (content && content.content) || "";
}

async function listFactSheets() {
  const sheets = await callNIH("ods.list_fact_sheets");
  return Array.isArray(sheets) ? sheets : (sheets && sheets.sheets) || [];
}

async function searchChunks(keyword) {
  const chunks = await callNIH("ods.search_chunks", { args: [keyword] });
  return Array.isArray(chunks) ? chunks : (chunks && chunks.chunks) || [];
}

async function getChunk(slug) {
  const content = await callNIH("ods.get_chunk", { args: [slug] });
  return typeof content === "string" ? content : (content && content.content) || "";
}

async function isAvailable() {
  try {
    await callNIH("__ping__", { timeout: 5000 });
    return true;
  } catch (err) {
    console.error("[moade] NIH package not available:", err.message);
    return false;
  }
}

module.exports = {
  getNIHPackagePath,
  // RePORTER
  searchProjects,
  searchPublications,
  searchByPIName,
  searchByOrganization,
  searchByText,
  searchByProjectNumbers,
  // ODS
  getFactSheet,
  listFactSheets,
  searchChunks,
  getChunk,
  // Utility
  isAvailable,
};
