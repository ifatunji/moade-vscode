"use strict";

const path = require("path");
const vscode = require("vscode");
const { callPython } = require("./python-bridge");

function getDwScriptPath() {
  const config = vscode.workspace.getConfiguration("moade");
  const configuredPath = config.get("dw.scriptPath", "");
  if (configuredPath && configuredPath.trim()) return configuredPath.trim();
  const extensionPath = path.resolve(__dirname, "..");
  return path.join(extensionPath, "scripts", "dw_rss.py");
}

function getDwTimeout() {
  const config = vscode.workspace.getConfiguration("moade");
  const configured = Number(config.get("dw.timeout", 30000));
  if (Number.isFinite(configured) && configured > 0) return configured;
  return 30000;
}

const HARNESS = `
import sys, json, os, traceback
raw = sys.stdin.read() or "{}"
script_dir = os.environ.get("MOADE_SCRIPT_DIR", "")
if script_dir:
    sys.path.insert(0, script_dir)
try:
    from dw_rss import DWRSSClient
    payload = json.loads(raw)
    ctor = payload.get("ctor_kwargs", {}) or {}
    with DWRSSClient(**ctor) as client:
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

async function callDw(method, { args = [], kwargs = {}, timeout } = {}) {
  const scriptPath = getDwScriptPath();
  const effectiveTimeout = timeout || getDwTimeout();
  const requestTimeoutSec = Math.max(1, Number(effectiveTimeout) / 1000);

  return callPython({
    harness: HARNESS,
    payload: {
      method,
      args,
      kwargs,
      ctor_kwargs: { timeout: requestTimeoutSec, max_retries: 3, rate_limit_per_sec: 1.0 },
    },
    env: { MOADE_SCRIPT_DIR: path.dirname(scriptPath) },
    cwd: path.dirname(scriptPath),
    timeout: effectiveTimeout,
    label: "dw_rss.py",
  });
}

async function listFeeds(feedFormat = null) {
  return callDw("list_feeds", { kwargs: { feed_format: feedFormat } });
}

async function getFeedByKey(key, feedFormat = null, limit = 20) {
  return callDw("get_feed_by_key", {
    args: [key],
    kwargs: { feed_format: feedFormat, limit: Number(limit) || 20 },
  });
}

async function getFeedByUrl(url, limit = 20) {
  return callDw("get_feed_by_url", {
    args: [url],
    kwargs: { limit: Number(limit) || 20 },
  });
}

async function fetchFeed(url) {
  const xml = await callDw("fetch_feed", { args: [url] });
  return { url, xml };
}

async function isAvailable() {
  try {
    await callDw("__ping__", { timeout: 8000 });
    return true;
  } catch (err) {
    console.error("[moade] DW RSS client unavailable:", err.message);
    return false;
  }
}

module.exports = {
  getDwScriptPath,
  getDwTimeout,
  listFeeds,
  getFeedByKey,
  getFeedByUrl,
  fetchFeed,
  isAvailable,
};
