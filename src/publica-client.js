"use strict";

const path = require("path");
const vscode = require("vscode");
const apiKeys = require("./api-keys");
const { callPython } = require("./python-bridge");

function getPublicaScriptPath() {
  const config = vscode.workspace.getConfiguration("moade");
  const configuredPath = config.get("publica.scriptPath", "");
  if (configuredPath && configuredPath.trim()) return configuredPath.trim();
  const extensionPath = path.resolve(__dirname, "..");
  return path.join(extensionPath, "scripts", "publica_forensics.py");
}

function getPublicaTimeout() {
  const config = vscode.workspace.getConfiguration("moade");
  const configured = Number(config.get("publica.timeout", 30000));
  if (Number.isFinite(configured) && configured > 0) return configured;
  return 30000;
}

const HARNESS = `
import sys, json, os, traceback
from pathlib import Path

raw = sys.stdin.read() or "{}"
script_dir = os.environ.get("MOADE_SCRIPT_DIR", "")
if script_dir:
    sys.path.insert(0, str(Path(script_dir).expanduser().resolve()))

ext_root = os.environ.get("MOADE_EXTENSION_ROOT", "")
if ext_root:
    try:
        from dotenv import load_dotenv
        env_path = Path(ext_root) / ".env"
        if env_path.exists():
            load_dotenv(env_path)
    except Exception:
        pass

try:
    from forensics import ProPublicaForensicsClient
    payload = json.loads(raw)
    ctor = payload.get("ctor_kwargs", {}) or {}
    with ProPublicaForensicsClient(**ctor) as client:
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

async function callPublica(method, { args = [], kwargs = {}, timeout, apiKey } = {}) {
  const scriptPath = getPublicaScriptPath();
  const effectiveTimeout = timeout || getPublicaTimeout();
  const requestTimeoutSec = Math.max(1, Number(effectiveTimeout) / 1000);
  const config = vscode.workspace.getConfiguration("moade");

  const resolvedApiKey =
    apiKey !== undefined
      ? apiKey
      : apiKeys.getProPublicaApiKey() || config.get("publica.apiKey", "") || "";

  const ctorKwargs = {
    timeout: requestTimeoutSec,
    max_retries: 3,
    rate_limit_per_sec: 1.0,
  };
  const trimmedKey = String(resolvedApiKey).trim();
  if (trimmedKey) ctorKwargs.api_key = trimmedKey;

  return callPython({
    harness: HARNESS,
    payload: { method, args, kwargs, ctor_kwargs: ctorKwargs },
    env: {
      MOADE_SCRIPT_DIR: path.dirname(scriptPath),
      MOADE_EXTENSION_ROOT: path.resolve(__dirname, ".."),
    },
    cwd: path.dirname(scriptPath),
    timeout: effectiveTimeout,
    label: "ProPublica Forensics",
  });
}

async function listGeos(format = "json") {
  return callPublica("list_geos", { kwargs: { format } });
}

async function getGeo(geoId, format = "json") {
  return callPublica("get_geo", { args: [geoId], kwargs: { format } });
}

async function listSystems(format = "json") {
  return callPublica("list_systems", { kwargs: { format } });
}

async function getSystem(systemId, format = "json") {
  return callPublica("get_system", { args: [systemId], kwargs: { format } });
}

async function parseGeo(rawGeo) {
  return callPublica("parse_geo", { args: [rawGeo ?? null] });
}

async function parseSystem(rawSystem) {
  return callPublica("parse_system", { args: [rawSystem ?? null] });
}

async function extractLatestStats(system, statKeys = null) {
  return callPublica("extract_latest_stats", {
    args: [system ?? null],
    kwargs: { stat_keys: statKeys },
  });
}

async function isAvailable() {
  try {
    await callPublica("__ping__", { timeout: 8000 });
    return true;
  } catch (err) {
    console.error("[moade] ProPublica client unavailable:", err.message);
    return false;
  }
}

module.exports = {
  getPublicaScriptPath,
  getPublicaTimeout,
  listGeos,
  getGeo,
  listSystems,
  getSystem,
  parseGeo,
  parseSystem,
  extractLatestStats,
  isAvailable,
};
