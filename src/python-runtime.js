"use strict";

const fs = require("fs");
const os = require("os");
const path = require("path");

const BUNDLED_PYTHON_RELATIVE_PATH = path.join("python-runtime", "site-packages");

function resolvePythonExecutable(fallback = "python3") {
  if (process.env.MOADE_PYTHON && process.env.MOADE_PYTHON.trim()) {
    return process.env.MOADE_PYTHON.trim();
  }
  const venvPython = process.platform === "win32"
    ? path.join(os.homedir(), ".venvs", "moade-extension", "Scripts", "python.exe")
    : path.join(os.homedir(), ".venvs", "moade-extension", "bin", "python3");
  if (fs.existsSync(venvPython)) {
    return venvPython;
  }
  return fallback;
}

function getExtensionRoot() {
  return path.resolve(__dirname, "..");
}

function getBundledPythonPath(extensionPath = getExtensionRoot()) {
  return path.join(extensionPath, BUNDLED_PYTHON_RELATIVE_PATH);
}

function hasBundledPythonRuntime(extensionPath = getExtensionRoot()) {
  return fs.existsSync(getBundledPythonPath(extensionPath));
}

function configureProcessPythonPath(extensionPath = getExtensionRoot()) {
  const bundledPath = getBundledPythonPath(extensionPath);
  const exists = fs.existsSync(bundledPath);
  return { configured: exists, pythonPath: bundledPath };
}

function injectPythonPath(env = process.env, extensionPath = getExtensionRoot()) {
  const bundledPath = getBundledPythonPath(extensionPath);
  if (!fs.existsSync(bundledPath)) {
    return env ? { ...env } : {};
  }

  const currentEnv = env || {};
  const normalizedBundled = path.resolve(bundledPath);

  const existing = (currentEnv.PYTHONPATH || "")
    .split(path.delimiter)
    .filter(Boolean)
    .map(p => path.resolve(p));

  const isWindows = process.platform === "win32";
  const isMac = process.platform === "darwin";
  const containsPath = existing.some(p => {
    if (isWindows || isMac) {
      return p.toLowerCase() === normalizedBundled.toLowerCase();
    }
    return p === normalizedBundled;
  });

  if (!containsPath) {
    existing.unshift(normalizedBundled);
  }

  return {
    ...currentEnv,
    PYTHONPATH: existing.join(path.delimiter)
  };
}

module.exports = {
  BUNDLED_PYTHON_RELATIVE_PATH,
  configureProcessPythonPath,
  getBundledPythonPath,
  hasBundledPythonRuntime,
  injectPythonPath,
  resolvePythonExecutable,
};
