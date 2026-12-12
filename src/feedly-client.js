"use strict";

const path = require("path");
const vscode = require("vscode");
const apiKeys = require("./api-keys");
const { callPython } = require("./python-bridge");

function getFeedlyPackagePath() {
  const config = vscode.workspace.getConfiguration("moade");
  const configuredPath = config.get("feedly.packagePath", "");
  if (configuredPath) return configuredPath;
  const extensionPath = path.resolve(__dirname, "..");
  return path.join(extensionPath, "scripts", "feedly_client");
}

function getFeedlyTimeout() {
  const config = vscode.workspace.getConfiguration("moade");
  const configured = Number(config.get("feedly.timeout", 30000));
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

def _unwrap(result):
    if hasattr(result, "model_dump"):
        return result.model_dump()
    if isinstance(result, list):
        return [r.model_dump() if hasattr(r, "model_dump") else r for r in result]
    return result

try:
    from feedly_client.client import FeedlyClient
    payload = json.loads(raw)
    ctor = payload.get("ctor_kwargs", {}) or {}
    with FeedlyClient(**ctor) as client:
        method = payload.get("method")
        if method == "__ping__":
            print(json.dumps({"status": "ok"})); sys.exit(0)
        args = payload.get("args", []) or []
        kwargs = payload.get("kwargs", {}) or {}
        result = getattr(client, method)(*args, **kwargs)
        print(json.dumps(_unwrap(result), default=str))
except Exception as e:
    print(json.dumps({"error": str(e), "traceback": traceback.format_exc()}), file=sys.stderr)
    sys.exit(1)
`;

async function callFeedly(method, { args = [], kwargs = {}, timeout } = {}) {
  const packagePath = getFeedlyPackagePath();
  const effectiveTimeout = timeout || getFeedlyTimeout();

  const accessToken =
    apiKeys.getFeedlyAccessToken() ||
    vscode.workspace.getConfiguration("moade").get("feedly.accessToken", "");

  if (!accessToken) {
    throw new Error(
      "Feedly access token not configured. Set moade.feedly.accessToken in settings or FEEDLY_ACCESS_TOKEN env var."
    );
  }

  return callPython({
    harness: HARNESS,
    payload: {
      method,
      args,
      kwargs,
      ctor_kwargs: { access_token: accessToken },
    },
    env: { MOADE_SCRIPT_DIR: path.dirname(packagePath) },
    cwd: path.dirname(packagePath),
    timeout: effectiveTimeout,
    label: "feedly_client",
  });
}

async function searchFeeds(query, count = 20) {
  return callFeedly("search_feeds", {
    args: [query],
    kwargs: { count: Number(count) || 20 },
  });
}

async function searchContent(query, count = 20) {
  return callFeedly("search_contents", {
    args: [query],
    kwargs: { count: Number(count) || 20 },
  });
}

async function listSubscriptions() {
  return callFeedly("get_subscriptions");
}

async function getStreamContents(streamId, count = 20) {
  return callFeedly("get_stream_contents", {
    args: [streamId],
    kwargs: { count: Number(count) || 20 },
  });
}

async function getProfile() {
  return callFeedly("get_profile");
}

async function isAvailable() {
  try {
    await callFeedly("__ping__", { timeout: 8000 });
    return true;
  } catch (err) {
    console.error("[moade] Feedly client not available:", err.message);
    return false;
  }
}

module.exports = {
  getFeedlyPackagePath,
  getFeedlyTimeout,
  searchFeeds,
  searchContent,
  listSubscriptions,
  getStreamContents,
  getProfile,
  isAvailable,
};
