"use strict";

/**
 * Moade Installation & Health Module
 *
 * Handles installation, reinstallation, and self-contained runtime health
 * checks across VS Code, Cursor, and Antigravity IDE.
 */

const vscode = require("vscode");
const { spawn } = require("child_process");
const os = require("os");
const path = require("path");
const fs = require("fs");
const pythonRuntime = require("./python-runtime");

const REQUIRED_LANGUAGE_ACTIVATIONS = [
  "latex",
  "markdown",
  "plaintext",
  "markdown_latex_combined",
  "moade",
];

function getEditorHostName() {
  const appName = vscode.env && typeof vscode.env.appName === "string"
    ? vscode.env.appName.trim()
    : "";
  return appName || "VS Code";
}

function inspectInstallationHealth({
  appName = "",
  extensionPath = path.resolve(__dirname, ".."),
  home = os.homedir(),
  exists = fs.existsSync,
  readFile = fs.readFileSync,
} = {}) {
  const packagePath = path.join(extensionPath, "package.json");
  let manifest = null;
  let manifestError = null;
  try {
    manifest = JSON.parse(readFile(packagePath, "utf8"));
  } catch (err) {
    manifestError = err;
  }

  const activationEvents = Array.isArray(manifest && manifest.activationEvents)
    ? manifest.activationEvents
    : [];
  const missingLanguages = REQUIRED_LANGUAGE_ACTIVATIONS.filter(
    (lang) => !activationEvents.includes(`onLanguage:${lang}`)
  );

  const hasNodeModules = exists(path.join(extensionPath, "node_modules"));
  const anthropicPkg = path.join(extensionPath, "node_modules", "@anthropic-ai", "sdk", "package.json");
  let anthropicVersion = null;
  if (exists(anthropicPkg)) {
    try {
      anthropicVersion = JSON.parse(readFile(anthropicPkg, "utf8")).version || "installed";
    } catch (_) {
      anthropicVersion = "installed";
    }
  }

  const bundledPythonPath = path.join(extensionPath, "python-runtime", "site-packages");
  const hasBundledPython = exists(bundledPythonPath);
  const venvPython = process.platform === "win32"
    ? path.join(home, ".venvs", "moade-extension", "Scripts", "python.exe")
    : path.join(home, ".venvs", "moade-extension", "bin", "python3");
  const hasManagedVenv = exists(venvPython);

  const checks = [
    {
      id: "activation",
      status: manifestError ? "warn" : missingLanguages.length ? "warn" : "ok",
      label: "Language activation",
      detail: manifestError
        ? "Extension manifest could not be read."
        : missingLanguages.length
          ? `Missing activation events: ${missingLanguages.join(", ")}`
          : "All supported language modes activate Moade.",
    },
    {
      id: "node-runtime",
      status: hasNodeModules && anthropicVersion ? "ok" : "warn",
      label: "Node runtime",
      detail: hasNodeModules && anthropicVersion
        ? `@anthropic-ai/sdk ${anthropicVersion} installed.`
        : "Runtime Node dependencies missing (run npm install or install from VSIX).",
    },
    {
      id: "python-runtime",
      status: hasBundledPython || hasManagedVenv ? "ok" : "info",
      label: "Python runtime",
      detail: hasBundledPython
        ? `Self-contained site-packages bundled (${bundledPythonPath}).`
        : hasManagedVenv
          ? `Managed virtual environment available (${venvPython}).`
          : "Using system python3 (run `npm run setup:python` to provision an isolated venv).",
    },
  ];

  return {
    appName: appName || "VS Code",
    extensionPath,
    hasNodeModules,
    anthropicVersion,
    hasBundledPython,
    hasManagedVenv,
    healthy: checks.every((c) => c.status === "ok" || c.status === "info"),
    checks,
  };
}

/**
 * Run Moade VSIX installation script directly
 * @returns {Promise<void>}
 */
async function installMoadeCommand() {
  const extensionPath = path.resolve(__dirname, "..");
  const editorHost = getEditorHostName();
  const installScript = path.join(extensionPath, "install-vsix.sh");
  const hasNodeModules = fs.existsSync(path.join(extensionPath, "node_modules"));
  const hasBundledPython = pythonRuntime.hasBundledPythonRuntime(extensionPath);

  if (!fs.existsSync(installScript) && hasNodeModules) {
    const runtimeDetail = hasBundledPython ? "self-contained" : "installed";
    vscode.window.showInformationMessage(
      `This Moade installation is already ${runtimeDetail} in ${editorHost}. Reload the window if changes have not appeared.`,
      "Reload Window"
    ).then((selection) => {
      if (selection === "Reload Window") {
        vscode.commands.executeCommand("workbench.action.reloadWindow");
      }
    });
    return;
  }

  if (!fs.existsSync(installScript)) {
    vscode.window.showErrorMessage(
      `VSIX installation script not found at: ${installScript}`
    );
    return;
  }

  const outputChannel = vscode.window.createOutputChannel("Moade Installation");
  outputChannel.clear();
  outputChannel.show(true);

  outputChannel.appendLine("Moade Installation");
  outputChannel.appendLine("====================================");
  outputChannel.appendLine(`Active editor: ${editorHost}`);
  outputChannel.appendLine(`Extension: ${extensionPath}`);
  outputChannel.appendLine(`Script: ${installScript}`);
  outputChannel.appendLine("");
  outputChannel.appendLine("Starting installation...");
  outputChannel.appendLine("");

  return new Promise((resolve, reject) => {
    const installProcess = spawn("bash", [installScript], {
      cwd: extensionPath,
      env: process.env,
    });

    installProcess.stdout.on("data", (data) => {
      outputChannel.append(data.toString());
    });

    installProcess.stderr.on("data", (data) => {
      outputChannel.append(data.toString());
    });

    installProcess.on("error", (error) => {
      outputChannel.appendLine("");
      outputChannel.appendLine(`ERROR: ${error.message}`);
      vscode.window.showErrorMessage(`Installation failed: ${error.message}`);
      reject(error);
    });

    installProcess.on("close", (code) => {
      outputChannel.appendLine("");
      outputChannel.appendLine("------------------------------------");

      if (code === 0) {
        outputChannel.appendLine("[OK] Installation completed successfully.");
        outputChannel.appendLine("");
        outputChannel.appendLine(`Next step: Reload ${editorHost} window`);
        outputChannel.appendLine("  Cmd+Shift+P -> 'Developer: Reload Window'");

        vscode.window.showInformationMessage(
          `Moade installation completed. Reload ${editorHost} to use it.`,
          "Reload Window"
        ).then((selection) => {
          if (selection === "Reload Window") {
            vscode.commands.executeCommand("workbench.action.reloadWindow");
          }
        });
        resolve();
      } else {
        outputChannel.appendLine(`[FAIL] Installation failed with exit code ${code}`);
        vscode.window.showErrorMessage(
          `Installation failed with exit code ${code}. Check output for details.`,
          "Show Output"
        ).then((selection) => {
          if (selection === "Show Output") {
            outputChannel.show(true);
          }
        });
        reject(new Error(`Installation failed with exit code ${code}`));
      }
    });
  });
}

/**
 * Check Moade installation and health status
 */
async function checkInstallationCommand() {
  const extensionPath = path.resolve(__dirname, "..");
  const editorHost = getEditorHostName();
  const report = inspectInstallationHealth({ appName: editorHost, extensionPath });

  const outputChannel = vscode.window.createOutputChannel("Moade Status");
  outputChannel.clear();
  outputChannel.show(true);

  outputChannel.appendLine("Moade Installation & Health Status");
  outputChannel.appendLine("====================================");
  outputChannel.appendLine(`Active editor: ${report.appName}`);
  outputChannel.appendLine(`Extension root: ${report.extensionPath}`);
  outputChannel.appendLine("");
  outputChannel.appendLine("Health Checks:");
  for (const check of report.checks) {
    const tag = check.status === "ok" ? "OK" : check.status === "info" ? "INFO" : "CHECK";
    outputChannel.appendLine(`  [${tag}] ${check.label}: ${check.detail}`);
  }

  outputChannel.appendLine("");
  outputChannel.appendLine("API Keys (optional):");
  try {
    const apiKeys = require("./api-keys");
    const envPath = apiKeys.getEnvFolderPath();
    outputChannel.appendLine(`  Key directory: ${envPath}`);

    const keyFiles = apiKeys.listApiKeyFiles();
    const existingKeys = keyFiles.filter((k) => k.exists);
    outputChannel.appendLine(`  Configured key files: ${existingKeys.length}/${keyFiles.length}`);
    for (const k of existingKeys) {
      outputChannel.appendLine(`    [OK] ${k.file}`);
    }
  } catch (error) {
    outputChannel.appendLine(`  [WARN] Error checking keys: ${error.message}`);
  }

  outputChannel.appendLine("");
  outputChannel.appendLine("====================================");

  if (!report.healthy) {
    vscode.window.showWarningMessage(
      "Moade reported one or more installation warnings. Review the Moade Status output channel.",
      "Install / Repair"
    ).then((selection) => {
      if (selection === "Install / Repair") {
        installMoadeCommand();
      }
    });
  } else {
    vscode.window.showInformationMessage(`Moade is healthy and ready in ${editorHost}.`);
  }
  return report;
}

module.exports = {
  REQUIRED_LANGUAGE_ACTIVATIONS,
  inspectInstallationHealth,
  installMoadeCommand,
  checkInstallationCommand,
};
