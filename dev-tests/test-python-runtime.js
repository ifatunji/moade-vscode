#!/usr/bin/env node
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

// Let's import the python-runtime.js module
const {
  configureProcessPythonPath,
  injectPythonPath,
  getBundledPythonPath,
  BUNDLED_PYTHON_RELATIVE_PATH
} = require("../src/python-runtime");

function runTests() {
  console.log("[test] Starting python-runtime environment isolation tests...");

  // Capture original process.env.PYTHONPATH to verify no global leakage
  const originalPythonPath = process.env.PYTHONPATH;

  // 1. Verify configureProcessPythonPath returns correctly without mutating process.env.PYTHONPATH
  const res = configureProcessPythonPath();
  assert.strictEqual(typeof res.configured, "boolean");
  assert.strictEqual(typeof res.pythonPath, "string");
  assert.strictEqual(process.env.PYTHONPATH, originalPythonPath, "configureProcessPythonPath must not mutate process.env.PYTHONPATH");
  console.log("  OK: configureProcessPythonPath does not mutate process.env.PYTHONPATH");

  // 2. Setup mock extension directory for testing exists/does-not-exist behavior
  const mockExtensionRoot = path.join(__dirname, "mock-extension-root-" + Date.now());
  const mockBundledDir = path.join(mockExtensionRoot, BUNDLED_PYTHON_RELATIVE_PATH);
  // Keep the raw inputs. On Windows a leading slash resolves against the current drive.
  const existingPath = "/existing/path";
  const otherPath = "/other/path";

  // 2.1 Test when bundled python path does not exist
  const envInput1 = { PYTHONPATH: existingPath, OTHER_VAR: "value" };
  const envOutput1 = injectPythonPath(envInput1, mockExtensionRoot);
  assert.deepStrictEqual(envOutput1, envInput1, "injectPythonPath must return a clone/identical env if path does not exist");
  assert.notStrictEqual(envOutput1, envInput1, "injectPythonPath must not return the exact same object reference (avoid direct mutations)");
  console.log("  OK: injectPythonPath handles non-existent paths cleanly");

  // 2.2 Test when bundled python path exists
  fs.mkdirSync(mockBundledDir, { recursive: true });
  try {
    const envInput2 = { PYTHONPATH: existingPath, OTHER_VAR: "value" };
    const envOutput2 = injectPythonPath(envInput2, mockExtensionRoot);
    
    assert.strictEqual(envOutput2.OTHER_VAR, "value", "OTHER_VAR must be preserved");
    assert.strictEqual(
      envOutput2.PYTHONPATH,
      mockBundledDir + path.delimiter + path.resolve(existingPath),
      "PYTHONPATH must have bundled path prepended"
    );
    assert.strictEqual(
      envInput2.PYTHONPATH,
      existingPath,
      "Original envInput object must not be mutated"
    );
    console.log("  OK: injectPythonPath successfully prepends bundled path when it exists");

    // 2.3 Test when original env doesn't have a PYTHONPATH variable
    const envInput3 = { OTHER_VAR: "value" };
    const envOutput3 = injectPythonPath(envInput3, mockExtensionRoot);
    assert.strictEqual(envOutput3.PYTHONPATH, mockBundledDir, "PYTHONPATH must be created if missing");
    console.log("  OK: injectPythonPath handles missing PYTHONPATH correctly");

    // 2.4 Test when the bundled path is already in the PYTHONPATH
    const envInput4 = { PYTHONPATH: mockBundledDir + path.delimiter + otherPath };
    const envOutput4 = injectPythonPath(envInput4, mockExtensionRoot);
    assert.strictEqual(envOutput4.PYTHONPATH, mockBundledDir + path.delimiter + path.resolve(otherPath), "Bundled path should not be duplicated");
    console.log("  OK: injectPythonPath prevents duplicates in PYTHONPATH");

    // 2.5 Test with null/undefined env inputs (robustness checks)
    const envOutputNull = injectPythonPath(null, mockExtensionRoot);
    assert.strictEqual(envOutputNull.PYTHONPATH, mockBundledDir, "injectPythonPath must handle null environment input gracefully");
    console.log("  OK: injectPythonPath handles null environment parameters correctly");

    const envOutputUndefined = injectPythonPath(undefined, mockExtensionRoot);
    // Since env = undefined resolves to process.env, it will clone process.env and inject the path.
    // Let's verify it contains the mockBundledDir
    assert.strictEqual(
      envOutputUndefined.PYTHONPATH.split(path.delimiter).includes(mockBundledDir),
      true,
      "injectPythonPath must handle undefined environment input by resolving defaults"
    );
    console.log("  OK: injectPythonPath handles undefined environment parameters correctly");

    // 2.6 Test case-insensitive duplicate check on macOS/Windows
    const isDarwinOrWin32 = process.platform === "darwin" || process.platform === "win32";
    if (isDarwinOrWin32) {
      const mixedCaseDir = mockBundledDir.toUpperCase() === mockBundledDir ? mockBundledDir.toLowerCase() : mockBundledDir.toUpperCase();
      const envInput5 = { PYTHONPATH: mixedCaseDir + path.delimiter + otherPath };
      const envOutput5 = injectPythonPath(envInput5, mockExtensionRoot);
      assert.strictEqual(
        envOutput5.PYTHONPATH,
        mixedCaseDir + path.delimiter + path.resolve(otherPath),
        "Bundled path should not be duplicated when case differs on macOS/Windows"
      );
      console.log("  OK: injectPythonPath performs case-insensitive duplicate matching on this platform");
    } else {
      console.log("  OK: Skipped case-insensitive test (not on macOS/Windows)");
    }

  } finally {
    // Cleanup mock extension directory
    fs.rmSync(mockExtensionRoot, { recursive: true, force: true });
  }

  // 3. Final verification of process.env isolation
  assert.strictEqual(process.env.PYTHONPATH, originalPythonPath, "process.env.PYTHONPATH remained fully isolated and pristine");
  console.log("[test] PASS: python-runtime environment isolation test suite completed successfully.");
}

try {
  runTests();
  process.exit(0);
} catch (err) {
  console.error("[test] FAIL: python-runtime environment isolation test suite failed:");
  console.error(err);
  process.exit(1);
}
