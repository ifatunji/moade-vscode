#!/usr/bin/env node
"use strict";

const { spawnSync } = require("child_process");
const path = require("path");
const { choosePython } = require("./python-for-tests");

console.log("[test-runner] Starting Moade Extension Test Suite...");

const ROOT = path.resolve(__dirname, "..");

function runStage(label, cmd, args, extraEnv = {}) {
  console.log(`\n[test-runner] ${label}`);
  const result = spawnSync(cmd, args, {
    stdio: "inherit",
    cwd: ROOT,
    env: { ...process.env, ...extraEnv, PYTHONDONTWRITEBYTECODE: "1" },
  });
  if (result.status !== 0) {
    console.error(`[test-runner] FAIL: ${label} failed with exit status ${result.status}`);
    process.exit(result.status || 1);
  }
}

runStage("Checking offline Python selection...", process.execPath, ["./dev-tests/test-python-selection.js"]);
const pythonBin = choosePython();
runStage("1. Running Python export tests...", pythonBin, ["-B", "scripts/canvas_lms/test_export.py"]);

if (process.env.MOADE_CANVAS_LIVE === "1") {
  runStage("2. Running live Canvas pull integration tests...", "node", ["./dev-tests/test-canvas-pull.js"]);
} else {
  console.log("\n[test-runner] 2. Skipping live Canvas pull (set MOADE_CANVAS_LIVE=1 to enable).");
}

runStage("3. Running python-runtime isolation tests...", "node", ["./dev-tests/test-python-runtime.js"]);
runStage("4. Running Inciteful package/adapter tests...", "node", ["./dev-tests/test-inciteful-adapter.js"], {
  MOADE_PYTHON: pythonBin,
});
runStage("5. Running multi-editor installer tests...", "node", ["./dev-tests/test-install-vsix.js"]);
runStage("6. Running diagnostics performance regression tests...", "node", ["./dev-tests/test-diagnostics-performance.js"]);
runStage("7. Running language features smoke tests...", "node", ["./dev-tests/test-language-features-smoke.js"]);
runStage("8. Running language editor features (1-5) tests...", "node", ["./dev-tests/test-language-editor-features.js"]);
runStage("9. Running distribution readiness & privacy gates...", "node", ["./dev-tests/test-distribution-readiness.js"]);

console.log("\n[test-runner] ALL TESTS PASSED SUCCESSFULLY (OK)");
process.exit(0);
