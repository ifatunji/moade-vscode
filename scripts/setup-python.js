#!/usr/bin/env node
"use strict";

/**
 * Cross-platform Python virtual-environment provisioner for Moade.
 *
 * Creates or updates `~/.venvs/moade-extension` and installs the runtime
 * requirements from `requirements.vscode.txt`. Used with the lean portable
 * VSIX (`npm run setup:python`), so binary Python wheels match the host OS
 * and Python version cleanly across macOS, Linux, and Windows.
 */

const { spawnSync } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const ROOT = path.resolve(__dirname, "..");
const REQUIREMENTS = path.join(ROOT, "requirements.vscode.txt");
const VENV_DIR = process.env.MOADE_VENV_DIR
  ? path.resolve(process.env.MOADE_VENV_DIR)
  : path.join(os.homedir(), ".venvs", "moade-extension");

const IS_WIN = process.platform === "win32";
const VENV_PYTHON = IS_WIN
  ? path.join(VENV_DIR, "Scripts", "python.exe")
  : path.join(VENV_DIR, "bin", "python3");

function findSystemPython() {
  const candidates = IS_WIN ? ["python", "py", "python3"] : ["python3", "python"];
  for (const cmd of candidates) {
    const res = spawnSync(cmd, ["--version"], { encoding: "utf8" });
    if (res.status === 0) return cmd;
  }
  return null;
}

function runOrThrow(cmd, args) {
  const res = spawnSync(cmd, args, { stdio: "inherit" });
  if (res.status !== 0) {
    throw new Error(`${cmd} ${args.join(" ")} exited with code ${res.status}`);
  }
}

function main() {
  if (!fs.existsSync(REQUIREMENTS)) {
    throw new Error(`Missing requirements file: ${REQUIREMENTS}`);
  }

  const sysPython = findSystemPython();
  if (!sysPython) {
    throw new Error("Python 3 was not found on PATH. Install Python 3.10+ and re-run `npm run setup:python`.");
  }

  fs.mkdirSync(path.dirname(VENV_DIR), { recursive: true });
  if (!fs.existsSync(VENV_PYTHON)) {
    process.stdout.write(`Creating Python virtual environment at ${VENV_DIR}...\n`);
    runOrThrow(sysPython, ["-m", "venv", VENV_DIR]);
  } else {
    process.stdout.write(`Updating existing Python virtual environment at ${VENV_DIR}...\n`);
  }

  runOrThrow(VENV_PYTHON, ["-m", "pip", "install", "--disable-pip-version-check", "--upgrade", "pip"]);
  runOrThrow(VENV_PYTHON, ["-m", "pip", "install", "--disable-pip-version-check", "-r", REQUIREMENTS]);
  process.stdout.write(`Moade Python runtime ready at ${VENV_PYTHON}\n`);
}

if (require.main === module) {
  try {
    main();
  } catch (err) {
    process.stderr.write(`setup-python error: ${err.message}\n`);
    process.exit(1);
  }
}

module.exports = { VENV_DIR, VENV_PYTHON, findSystemPython };
