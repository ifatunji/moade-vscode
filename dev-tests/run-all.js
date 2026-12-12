#!/usr/bin/env node
"use strict";

const { spawnSync } = require("child_process");
const path = require("path");
const fs = require("fs");

console.log("[test-runner] Starting Moade Extension Test Suite...");

const ROOT = path.resolve(__dirname, "..");
const homedir = require("os").homedir();
const candidateVenv = process.platform === "win32"
  ? path.join(homedir, ".venvs", "moade-extension", "Scripts", "python.exe")
  : path.join(homedir, ".venvs", "moade-extension", "bin", "python3");
let pythonBin = process.platform === "win32" ? "python" : "python3";

if (fs.existsSync(candidateVenv)) {
  pythonBin = candidateVenv;
  console.log(`[test-runner] Using virtual environment python: ${pythonBin}`);
} else {
  console.log(`[test-runner] Virtual env not found. Falling back to system: ${pythonBin}`);
}

function runStage(label, cmd, args) {
  console.log(`\n[test-runner] ${label}`);
  const result = spawnSync(cmd, args, {
    stdio: "inherit",
    cwd: ROOT,
    env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" },
  });
  if (result.status !== 0) {
    console.error(`[test-runner] FAIL: ${label} failed with exit status ${result.status}`);
    process.exit(result.status || 1);
  }
}

runStage("1. Running Python export tests...", pythonBin, ["-B", "scripts/canvas_lms/test_export.py"]);

if (process.env.MOADE_CANVAS_LIVE === "1") {
  runStage("2. Running live Canvas pull integration tests...", "node", ["./dev-tests/test-canvas-pull.js"]);
} else {
  console.log("\n[test-runner] 2. Skipping live Canvas pull (set MOADE_CANVAS_LIVE=1 to enable).");
}

runStage("3. Running python-runtime isolation tests...", "node", ["./dev-tests/test-python-runtime.js"]);
runStage("4. Running Inciteful package/adapter tests...", "node", ["./dev-tests/test-inciteful-adapter.js"]);
runStage("5. Running multi-editor installer tests...", "node", ["./dev-tests/test-install-vsix.js"]);
runStage("6. Running diagnostics performance regression tests...", "node", ["./dev-tests/test-diagnostics-performance.js"]);
runStage("7. Running language features smoke tests...", "node", ["./dev-tests/test-language-features-smoke.js"]);
runStage("8. Running language editor features (1-5) tests...", "node", ["./dev-tests/test-language-editor-features.js"]);
runStage("9. Running distribution readiness & privacy gates...", "node", ["./dev-tests/test-distribution-readiness.js"]);

console.log("\n[test-runner] ALL TESTS PASSED SUCCESSFULLY (OK)");
process.exit(0);
