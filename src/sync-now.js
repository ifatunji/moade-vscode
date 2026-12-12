"use strict";

/**
 * Sync Now & Path Hygiene for Moade
 *
 * Audits configured script/package/destination path overrides for portability
 * and existence, verifies bundled runtime scripts, checks installed VSIX
 * freshness across supported editors, refreshes workspace caches and open
 * diagnostics, and triggers host Settings Sync when available.
 */

const fs = require("fs");
const os = require("os");
const path = require("path");
const vscode = require("vscode");
const cache = require("./cache");
const bibliographyContext = require("./bibliography-context");
const pythonRuntime = require("./python-runtime");

const PATH_SETTING_KEYS = [
  "inciteful.scriptPath",
  "openalex.scriptPath",
  "box.scriptPath",
  "publica.scriptPath",
  "dw.scriptPath",
  "nih.packagePath",
  "arch.scriptPath",
  "books.scriptPath",
  "grants.scriptPath",
  "nsf.scriptPath",
  "canvas.packagePath",
  "canvas.pullDestination",
  "feedly.packagePath",
];

const REQUIRED_BUNDLED_SCRIPTS = [
  "zot.py",
  "zotero/research_tools.py",
  "shared_http.py",
  "inciteful/inciteful.py",
  "canvas_lms/canvas.py",
  "lib/fields.py",
];

let syncOutputChannel = null;

function getSyncOutputChannel() {
  if (!syncOutputChannel) {
    syncOutputChannel = vscode.window.createOutputChannel("Moade: Sync Now");
  }
  return syncOutputChannel;
}

function expandHome(rawPath, home = os.homedir()) {
  const trimmed = String(rawPath || "").trim();
  if (!trimmed) return "";
  if (trimmed === "~") return home;
  if (trimmed.startsWith("~/") || trimmed.startsWith("~\\")) {
    return path.join(home, trimmed.slice(2));
  }
  return trimmed;
}

/**
 * Classify a single path string for cross-device path hygiene.
 *
 * Returns `{ classification, ok, reason, expanded }`:
 *   - `bundled`: empty override -> uses self-contained extension bundle (ok)
 *   - `git_or_local_dep`: depends on `.git` or `.local` internal paths (NOT ok)
 *   - `ephemeral_tmp`: points into `/tmp` or OS temp folder (NOT ok)
 *   - `cloud_synced`: under a cloud-synced directory (ok)
 *   - `local_path`: valid explicit local path (ok)
 */
function classifyPathHygiene(rawPath, { home = os.homedir() } = {}) {
  const trimmed = String(rawPath || "").trim();
  if (!trimmed) {
    return {
      classification: "bundled",
      ok: true,
      reason: "Uses self-contained bundled runtime.",
      expanded: "",
    };
  }

  const expanded = expandHome(trimmed, home);
  const posix = expanded.replace(/\\/g, "/");

  if (/(?:^|\/)\.git(?:\/|$)/.test(posix) || /(?:^|\/)\.local(?:\/|$)/.test(posix)) {
    return {
      classification: "git_or_local_dep",
      ok: false,
      reason: "Depends on a machine-local .git or .local path.",
      expanded,
    };
  }

  if (/^\/(?:private\/)?tmp(?:\/|$)/i.test(posix)) {
    return {
      classification: "ephemeral_tmp",
      ok: false,
      reason: "Points into an ephemeral temporary directory.",
      expanded,
    };
  }

  if (
    /\/CloudStorage\//i.test(posix) ||
    /\/Mobile Documents\//i.test(posix) ||
    /\/Dropbox(?:\/|$)/i.test(posix) ||
    /\/Google Drive(?:\/|$)/i.test(posix)
  ) {
    return {
      classification: "cloud_synced",
      ok: true,
      reason: "Lives under a cloud-synced directory.",
      expanded,
    };
  }

  return {
    classification: "local_path",
    ok: true,
    reason: "Explicit local path override.",
    expanded,
  };
}

/**
 * Audit the extension's install root, bundled runtime scripts, and all
 * configured `moade.*` script/package/destination path overrides.
 */
function auditExtensionPaths({
  extensionPath = path.resolve(__dirname, ".."),
  settings = null,
  home = os.homedir(),
  exists = fs.existsSync,
} = {}) {
  const cfg = settings || (vscode.workspace && vscode.workspace.getConfiguration("moade"));
  const readSetting = (key) => {
    if (!cfg) return "";
    if (typeof cfg.get === "function") return cfg.get(key, "");
    return cfg[key] || "";
  };

  const rootPosix = String(extensionPath).replace(/\\/g, "/");
  const isSourceTree = exists(path.join(extensionPath, "scripts", "build-vsix.js"));
  const isEditorInstallDir = /\/\.(?:vscode|cursor|antigravity)[^/]*\/extensions\//i.test(rootPosix);
  const rootHygiene = isEditorInstallDir
    ? { classification: "editor_extension_install", ok: true, reason: "Installed editor extension." }
    : isSourceTree
      ? { classification: "source_checkout", ok: true, reason: "Self-contained extension source checkout." }
      : classifyPathHygiene(extensionPath, { home });

  const missingBundled = REQUIRED_BUNDLED_SCRIPTS.filter(
    (rel) => !exists(path.join(extensionPath, "scripts", rel))
  );

  const settingFindings = [];
  for (const key of PATH_SETTING_KEYS) {
    const raw = readSetting(key);
    const verdict = classifyPathHygiene(raw, { home });
    const isDestinationOnly = key === "canvas.pullDestination";
    const missingOnDisk = Boolean(!isDestinationOnly && verdict.expanded && !exists(verdict.expanded));
    settingFindings.push({
      key: `moade.${key}`,
      shortKey: key,
      raw: String(raw || ""),
      ...verdict,
      missingOnDisk,
      ok: verdict.ok && !missingOnDisk,
    });
  }

  const offenders = settingFindings.filter((f) => !f.ok);
  const hasBundledPython = pythonRuntime.hasBundledPythonRuntime(extensionPath);
  const hasNodeModules = exists(path.join(extensionPath, "node_modules"));

  const healthy =
    rootHygiene.ok &&
    missingBundled.length === 0 &&
    offenders.length === 0;

  return {
    extensionPath,
    isSourceTree,
    isEditorInstallDir,
    rootHygiene,
    hasBundledPython,
    hasNodeModules,
    missingBundled,
    settingFindings,
    offenders,
    healthy,
  };
}

function findBuiltVsixPath(extensionPath, pkg, exists = fs.existsSync) {
  const candidates = [
    path.join(extensionPath, "dist", `${pkg.name}-${pkg.version}.vsix`),
    path.join(extensionPath, "dist", `${pkg.name}-${pkg.version}-selfcontained.vsix`),
    path.join(extensionPath, `${pkg.name}-${pkg.version}.vsix`),
    path.join(extensionPath, `${pkg.name}-${pkg.version}-selfcontained.vsix`),
  ];
  for (const candidate of candidates) {
    if (exists(candidate)) return candidate;
  }
  return candidates[0];
}

function checkInstalledVsixFreshness({
  extensionPath = path.resolve(__dirname, ".."),
  home = os.homedir(),
  exists = fs.existsSync,
  statSync = fs.statSync,
} = {}) {
  let pkg = { name: "moade", publisher: "ifatunji", version: "0.1.0" };
  try {
    const pkgPath = path.join(extensionPath, "package.json");
    if (exists(pkgPath)) {
      pkg = JSON.parse(fs.readFileSync(pkgPath, "utf8"));
    }
  } catch (_) {
    // fallback defaults above
  }

  const vsixPath = findBuiltVsixPath(extensionPath, pkg, exists);
  const hasBuiltVsix = exists(vsixPath);
  const sourceRefPath = hasBuiltVsix ? vsixPath : path.join(extensionPath, "extension.js");
  let sourceMtimeMs = 0;
  try {
    if (exists(sourceRefPath)) {
      sourceMtimeMs = statSync(sourceRefPath).mtimeMs;
    }
  } catch (_) {
    sourceMtimeMs = 0;
  }

  const extDirName = `${pkg.publisher}.${pkg.name}-${pkg.version}`;
  const editorHomes = [
    { name: "VS Code", root: path.join(home, ".vscode", "extensions") },
    { name: "Cursor", root: path.join(home, ".cursor", "extensions") },
    { name: "Antigravity IDE", root: path.join(home, ".antigravity", "extensions") },
  ];

  const editors = [];
  for (const ed of editorHomes) {
    if (!exists(ed.root)) continue;
    const installDir = path.join(ed.root, extDirName);
    const installedEntry = path.join(installDir, "extension.js");
    if (!exists(installedEntry)) {
      editors.push({ name: ed.name, status: "missing", installDir, detail: `${extDirName} not installed` });
      continue;
    }
    let installedMtimeMs = 0;
    try {
      installedMtimeMs = statSync(installedEntry).mtimeMs;
    } catch (_) {
      installedMtimeMs = 0;
    }
    if (sourceMtimeMs > 0 && installedMtimeMs + 2000 < sourceMtimeMs) {
      editors.push({
        name: ed.name,
        status: "stale",
        installDir,
        detail: `Installed copy is older than ${path.basename(sourceRefPath)}; run install-vsix.sh to update.`,
      });
    } else {
      editors.push({
        name: ed.name,
        status: "ok",
        installDir,
        detail: `${extDirName} up to date`,
      });
    }
  }

  return {
    sourceRefPath,
    hasBuiltVsix,
    editors,
    staleCount: editors.filter((e) => e.status === "stale").length,
  };
}

function formatAuditReport(audit, extras = {}) {
  const lines = [
    "Moade Sync Now & Path Hygiene Report",
    "============================================================",
    `Extension root: ${audit.extensionPath}`,
    `Root status: ${audit.rootHygiene.ok ? "OK" : "CHECK"} (${audit.rootHygiene.classification} — ${audit.rootHygiene.reason})`,
    `Mode: ${audit.isSourceTree ? "Extension source checkout" : "Installed extension package"}`,
    `Runtime: node_modules=${audit.hasNodeModules ? "present" : "missing"}, python-runtime=${audit.hasBundledPython ? "bundled" : "system/venv"}`,
    `Bundled scripts: ${audit.missingBundled.length === 0 ? "OK (all required scripts present)" : `MISSING: ${audit.missingBundled.join(", ")}`}`,
    "",
    "Configured Path Overrides:",
  ];

  const nonEmpty = audit.settingFindings.filter((f) => f.raw.trim().length > 0);
  if (nonEmpty.length === 0) {
    lines.push("  OK  All 13 path overrides are empty (using bundled defaults).");
  } else {
    for (const f of nonEmpty) {
      const state = f.ok ? "OK" : "CHECK";
      const missingNote = f.missingOnDisk ? " [path missing on disk]" : "";
      lines.push(`  ${state}  ${f.key} = ${f.raw} (${f.classification}: ${f.reason}${missingNote})`);
    }
  }

  if (extras.vsixFreshness && extras.vsixFreshness.editors.length > 0) {
    lines.push("", "Installed Editor VSIX Freshness:");
    for (const ed of extras.vsixFreshness.editors) {
      lines.push(`  ${ed.status.toUpperCase()}  ${ed.name}: ${ed.detail}`);
    }
  }
  if (extras.cacheRefreshed !== undefined) {
    lines.push(`Workspace Caches: ${extras.cacheRefreshed ? "OK — bibliography, labels, terminology, and open diagnostics refreshed" : "SKIP"}`);
  }
  if (extras.hostSettingsSync) {
    lines.push(`Editor Settings Sync: ${extras.hostSettingsSync.status.toUpperCase()} — ${extras.hostSettingsSync.detail}`);
  }
  return lines.join("\n");
}

async function offerResetOffendingOverrides(audit) {
  if (!audit.offenders.length) return;
  const choice = await vscode.window.showWarningMessage(
    `Moade Path Hygiene found ${audit.offenders.length} invalid or non-portable path override(s) (${audit.offenders.map((f) => f.key).join(", ")}). Reset them to bundled defaults?`,
    "Reset to Bundled Defaults",
    "Keep Current Settings"
  );
  if (choice !== "Reset to Bundled Defaults") return;

  const cfg = vscode.workspace.getConfiguration("moade");
  for (const offender of audit.offenders) {
    await cfg.update(offender.shortKey, "", vscode.ConfigurationTarget.Global);
  }
  vscode.window.showInformationMessage(`Reset ${audit.offenders.length} Moade path override(s) to bundled defaults.`);
}

async function auditPathHygieneCommand() {
  const audit = auditExtensionPaths();
  const out = getSyncOutputChannel();
  out.clear();
  out.appendLine(formatAuditReport(audit));
  out.show(true);

  if (audit.healthy) {
    vscode.window.showInformationMessage("Moade Path Hygiene: OK — all extension paths are portable and self-contained.");
  } else {
    await offerResetOffendingOverrides(audit);
  }
  return audit;
}

/**
 * Command: `Moade: Sync Now` — verifies path hygiene, refreshes workspace
 * caches and diagnostics, and invokes host Settings Sync when available.
 */
async function syncNowCommand() {
  const extensionPath = path.resolve(__dirname, "..");
  const audit = auditExtensionPaths({ extensionPath });

  cache.markAllDirty();
  bibliographyContext.clearCache();
  try {
    await vscode.commands.executeCommand("moade.refreshDiagnostics");
  } catch (_) {
    // Non-fatal in minimal hosts
  }

  const vsixFreshness = audit.isSourceTree ? checkInstalledVsixFreshness({ extensionPath }) : null;

  let hostSettingsSync = {
    status: "skip",
    detail: "Host editor does not expose workbench.userDataSync.actions.syncNow.",
  };
  try {
    const allCommands = await vscode.commands.getCommands(true);
    if (allCommands.includes("workbench.userDataSync.actions.syncNow")) {
      await vscode.commands.executeCommand("workbench.userDataSync.actions.syncNow");
      hostSettingsSync = {
        status: "ok",
        detail: "Triggered host Settings Sync (workbench.userDataSync.actions.syncNow).",
      };
    }
  } catch (err) {
    hostSettingsSync = {
      status: "warn",
      detail: `Host Settings Sync returned an error: ${err.message}`,
    };
  }

  const out = getSyncOutputChannel();
  out.clear();
  out.appendLine(
    formatAuditReport(audit, {
      vsixFreshness,
      cacheRefreshed: true,
      hostSettingsSync,
    })
  );
  out.show(true);

  if (!audit.healthy) {
    await offerResetOffendingOverrides(audit);
  } else {
    const staleNote = vsixFreshness && vsixFreshness.staleCount > 0
      ? `, ${vsixFreshness.staleCount} editor install(s) stale`
      : "";
    vscode.window.showInformationMessage(
      `Moade Sync Now complete (paths OK, caches & diagnostics refreshed, settings sync: ${hostSettingsSync.status}${staleNote}).`
    );
  }

  return { audit, vsixFreshness, hostSettingsSync };
}

module.exports = {
  PATH_SETTING_KEYS,
  REQUIRED_BUNDLED_SCRIPTS,
  expandHome,
  classifyPathHygiene,
  auditExtensionPaths,
  checkInstalledVsixFreshness,
  formatAuditReport,
  auditPathHygieneCommand,
  syncNowCommand,
};
