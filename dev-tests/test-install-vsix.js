#!/usr/bin/env node
"use strict";

const assert = require("assert");
const childProcess = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const extensionRoot = path.resolve(__dirname, "..");
const installScript = path.join(extensionRoot, "install-vsix.sh");
const manifest = require(path.join(extensionRoot, "package.json"));
const extensionWithVersion = `${manifest.publisher}.${manifest.name}@${manifest.version}`;
const extensionId = `${manifest.publisher}.${manifest.name}`;

function writeMockEditor(binDir, name, listing, exitCode) {
  const scriptPath = path.join(binDir, name);
  const script = [
    "#!/usr/bin/env bash",
    "if [[ \"$1\" == \"--list-extensions\" ]]; then",
    `  printf '%s\\n' '${listing}'`,
    `  exit ${exitCode}`,
    "fi",
    "exit 0",
    ""
  ].join("\n");

  fs.writeFileSync(scriptPath, script, "utf8");
  fs.chmodSync(scriptPath, 0o755);
}

function runCheck(cursorListing, cursorExitCode) {
  const binDir = fs.mkdtempSync(path.join(os.tmpdir(), "moade-install-vsix-"));

  try {
    writeMockEditor(binDir, "cursor", cursorListing, cursorExitCode);
    writeMockEditor(binDir, "code", extensionWithVersion, 0);
    writeMockEditor(binDir, "antigravity-ide", extensionWithVersion, 0);

    return childProcess.spawnSync("bash", [installScript, "--check"], {
      cwd: extensionRoot,
      encoding: "utf8",
      env: {
        ...process.env,
        PATH: `${binDir}${path.delimiter}${process.env.PATH}`
      }
    });
  } finally {
    fs.rmSync(binDir, { recursive: true, force: true });
  }
}

function outputFor(result) {
  return `stdout:\n${result.stdout || ""}\nstderr:\n${result.stderr || ""}`;
}

const crashAfterListing = runCheck(extensionWithVersion, 134);
assert.strictEqual(
  crashAfterListing.status,
  0,
  `A complete Moade listing must verify even if an editor aborts afterward.\n${outputFor(crashAfterListing)}`
);
assert.match(crashAfterListing.stdout, new RegExp(`OK  Cursor: ${extensionId.replace(".", "\\.")}@`));
assert.match(crashAfterListing.stderr, /exited 134 after reporting/);
console.log("  OK: installer accepts a complete extension listing before an editor CLI abort");

const missingAfterCrash = runCheck("other.publisher@1.0.0", 134);
assert.notStrictEqual(
  missingAfterCrash.status,
  0,
  `An aborted editor without a Moade listing must fail closed.\n${outputFor(missingAfterCrash)}`
);
assert.match(missingAfterCrash.stderr, new RegExp(`FAIL  Cursor: ${extensionId.replace(".", "\\.")} was not reported`));
console.log("  OK: installer fails closed when an aborted editor does not list Moade");

console.log("[test] PASS: multi-editor installer regression suite completed successfully.");
