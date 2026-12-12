"use strict";

/**
 * Drafting Mode for Moade
 *
 * Mutes live LaTeX coding errors, writing diagnostics, and (optionally)
 * third-party spelling/grammar extensions while drafting, then cleanly
 * restores prior external extension states when drafting mode is turned off.
 *
 * Also supports automatic LaTeX-error muting for draft file extensions (such
 * as `.d`) until converted to `.tex` via `moade.convertDraftToTex`.
 */

const fs = require("fs");
const path = require("path");
const vscode = require("vscode");
const { getConfig } = require("./config");

const CSPELL_EXT = "streetsidesoftware.code-spell-checker";
const LTEX_EXT = "valentjn.vscode-ltex";
const LTEX_PLUS_EXT = "neo-ltex.ltex";
const SAVED_STATE_KEY = "moade.drafting.savedExternalStates";

const DEFAULT_AUTO_MUTE_EXTENSIONS = [".d"];

function normalizeExtensions(raw) {
  if (!Array.isArray(raw)) return DEFAULT_AUTO_MUTE_EXTENSIONS;
  return raw
    .map((item) => String(item || "").trim().toLowerCase())
    .filter(Boolean)
    .map((ext) => (ext.startsWith(".") ? ext : `.${ext}`));
}

function getAutoMuteExtensions() {
  const cfg = getConfig();
  return normalizeExtensions(cfg.get("drafting.autoMuteExtensions", DEFAULT_AUTO_MUTE_EXTENSIONS));
}

function isAutoMutedDraftFile(fileName) {
  if (!fileName || typeof fileName !== "string") return false;
  const ext = path.extname(fileName).toLowerCase();
  if (!ext) return false;
  return getAutoMuteExtensions().includes(ext);
}

function isDraftingModeEnabled() {
  return !!getConfig().get("draftingMode", false);
}

/**
 * Compute which diagnostic categories should be suppressed for `document`.
 *
 * - Global Drafting Mode (`moade.draftingMode = true`) mutes whichever
 *   categories are enabled in `moade.drafting.muteLatexErrors` and
 *   `moade.drafting.muteWritingDiagnostics`.
 * - Auto-muted draft files (default `.d`) automatically mute LaTeX coding
 *   diagnostics (`muteLatexErrors`) until converted to `.tex`, even when
 *   global Drafting Mode is off.
 */
function getDiagnosticsSuppression(document) {
  const cfg = getConfig();
  const globalDrafting = !!cfg.get("draftingMode", false);
  const autoMutedFile = !!(document && isAutoMutedDraftFile(document.fileName));
  const muteLatexSetting = !!cfg.get("drafting.muteLatexErrors", true);
  const muteWritingSetting = !!cfg.get("drafting.muteWritingDiagnostics", true);

  if (globalDrafting) {
    return {
      active: true,
      globalDrafting: true,
      autoMutedFile,
      muteLatex: muteLatexSetting,
      muteWriting: muteWritingSetting,
    };
  }

  if (autoMutedFile) {
    return {
      active: muteLatexSetting,
      globalDrafting: false,
      autoMutedFile: true,
      muteLatex: muteLatexSetting,
      muteWriting: false,
    };
  }

  return {
    active: false,
    globalDrafting: false,
    autoMutedFile: false,
    muteLatex: false,
    muteWriting: false,
  };
}

function hasExtension(id) {
  return !!(vscode.extensions && typeof vscode.extensions.getExtension === "function" && vscode.extensions.getExtension(id));
}

let syncingExternalMute = false;

async function applyExternalDraftingMute(enableDrafting, context) {
  const cfg = getConfig();
  if (!cfg.get("drafting.muteSpellingAndGrammar", true)) return;
  if (syncingExternalMute) return;

  const hasCSpell = hasExtension(CSPELL_EXT);
  const hasLtex = hasExtension(LTEX_PLUS_EXT) || hasExtension(LTEX_EXT);
  if (!hasCSpell && !hasLtex) return;

  const stateStore = context && context.globalState;
  syncingExternalMute = true;
  try {
    if (enableDrafting) {
      const existingSnapshot = stateStore && typeof stateStore.get === "function"
        ? stateStore.get(SAVED_STATE_KEY)
        : null;
      // Preserve an existing pre-drafting snapshot so repeated Settings UI
      // changes cannot overwrite the original user preferences with `false`.
      const snapshot = (existingSnapshot && typeof existingSnapshot === "object")
        ? { ...existingSnapshot }
        : {};
      const capturingFresh = !(existingSnapshot && typeof existingSnapshot === "object");

      if (hasCSpell) {
        const cspellCfg = vscode.workspace.getConfiguration("cSpell");
        const currentCSpell = cspellCfg.get("enabled");
        if (capturingFresh) {
          snapshot.cSpellEnabled = currentCSpell === undefined ? true : currentCSpell;
        }
        if (currentCSpell !== false) {
          await cspellCfg.update("enabled", false, vscode.ConfigurationTarget.Global);
        }
      }
      if (hasLtex) {
        const ltexCfg = vscode.workspace.getConfiguration("ltex");
        const currentLtex = ltexCfg.get("enabled");
        if (capturingFresh) {
          snapshot.ltexEnabled = currentLtex === undefined ? true : currentLtex;
        }
        const isCurrentlyOn = Array.isArray(currentLtex)
          ? currentLtex.length > 0
          : (currentLtex === undefined ? true : !!currentLtex);
        if (isCurrentlyOn) {
          const offValue = Array.isArray(currentLtex) ? [] : false;
          await ltexCfg.update("enabled", offValue, vscode.ConfigurationTarget.Global);
        }
      }
      if (capturingFresh && stateStore && typeof stateStore.update === "function") {
        await stateStore.update(SAVED_STATE_KEY, snapshot);
      }
    } else {
      const saved = stateStore && typeof stateStore.get === "function"
        ? stateStore.get(SAVED_STATE_KEY)
        : null;
      if (!saved || typeof saved !== "object") return;

      if (hasCSpell && Object.prototype.hasOwnProperty.call(saved, "cSpellEnabled")) {
        const cspellCfg = vscode.workspace.getConfiguration("cSpell");
        await cspellCfg.update("enabled", saved.cSpellEnabled, vscode.ConfigurationTarget.Global);
      }
      if (hasLtex && Object.prototype.hasOwnProperty.call(saved, "ltexEnabled")) {
        const ltexCfg = vscode.workspace.getConfiguration("ltex");
        await ltexCfg.update("enabled", saved.ltexEnabled, vscode.ConfigurationTarget.Global);
      }
      if (stateStore && typeof stateStore.update === "function") {
        await stateStore.update(SAVED_STATE_KEY, undefined);
      }
    }
  } finally {
    syncingExternalMute = false;
  }
}

/**
 * Detect an orphaned Drafting Mode mute snapshot left behind if the editor
 * exited unexpectedly or settings were edited externally while Drafting Mode
 * was off, and offer to restore prior cSpell/LTeX settings.
 */
async function checkOrphanedDraftingSnapshot(context) {
  const stateStore = context && context.globalState;
  if (!stateStore || typeof stateStore.get !== "function") return false;
  if (isDraftingModeEnabled()) return false;
  const saved = stateStore.get(SAVED_STATE_KEY);
  if (!saved || typeof saved !== "object") return false;

  const choice = await vscode.window.showWarningMessage(
    "Moade detected an unrestored spell/grammar mute snapshot from a previous Drafting Mode session. Restore prior cSpell/LTeX settings?",
    "Restore Settings",
    "Dismiss Snapshot"
  );
  if (choice === "Restore Settings") {
    await applyExternalDraftingMute(false, context);
    return true;
  }
  if (choice === "Dismiss Snapshot" && typeof stateStore.update === "function") {
    await stateStore.update(SAVED_STATE_KEY, undefined);
    return true;
  }
  return false;
}

async function updateDraftingContextKey() {
  if (vscode.commands && typeof vscode.commands.executeCommand === "function") {
    await vscode.commands.executeCommand("setContext", "moade.draftingModeOn", isDraftingModeEnabled());
  }
}

let statusBarItem = null;

function refreshStatusBar(editor = vscode.window && vscode.window.activeTextEditor) {
  if (!statusBarItem) return;
  const globalOn = isDraftingModeEnabled();
  const autoDraft = !!(editor && editor.document && isAutoMutedDraftFile(editor.document.fileName));

  if (globalOn) {
    statusBarItem.text = "$(edit) Drafting";
    statusBarItem.tooltip = "Moade Drafting Mode is ON (diagnostics muted). Click to exit Drafting Mode.";
    statusBarItem.show();
  } else if (autoDraft) {
    statusBarItem.text = "$(edit) Draft (.d)";
    statusBarItem.tooltip = "Draft file: LaTeX coding diagnostics muted until converted to .tex. Click to toggle Drafting Mode.";
    statusBarItem.show();
  } else {
    statusBarItem.hide();
  }
}

function registerDraftingMode(context) {
  if (vscode.window && typeof vscode.window.createStatusBarItem === "function") {
    statusBarItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 49);
    statusBarItem.command = "moade.toggleDraftingMode";
    context.subscriptions.push(statusBarItem);
  }

  updateDraftingContextKey().catch((err) => {
    console.error("[Moade] failed to sync drafting mode context key:", err);
  });
  refreshStatusBar();
  checkOrphanedDraftingSnapshot(context).catch((err) => {
    console.error("[Moade] orphaned drafting snapshot check failed:", err);
  });

  context.subscriptions.push(
    vscode.window.onDidChangeActiveTextEditor((editor) => refreshStatusBar(editor)),
    vscode.workspace.onDidChangeConfiguration((event) => {
      if (event.affectsConfiguration("moade.draftingMode")) {
        applyExternalDraftingMute(isDraftingModeEnabled(), context).catch((err) => {
          console.error("[Moade] failed to sync external mute from Settings UI:", err);
        });
      }
      if (
        event.affectsConfiguration("moade.draftingMode") ||
        event.affectsConfiguration("moade.drafting.autoMuteExtensions") ||
        event.affectsConfiguration("moade.drafting.muteLatexErrors") ||
        event.affectsConfiguration("moade.drafting.muteWritingDiagnostics")
      ) {
        updateDraftingContextKey().catch(() => {});
        refreshStatusBar();
      }
    })
  );
}

async function setDraftingMode(enabled, context, onAfterToggle) {
  const cfg = getConfig();
  await cfg.update("draftingMode", !!enabled, vscode.ConfigurationTarget.Global);
  await applyExternalDraftingMute(!!enabled, context);
  await updateDraftingContextKey();
  refreshStatusBar();
  if (typeof onAfterToggle === "function") {
    await onAfterToggle(!!enabled);
  }
  const message = enabled
    ? "Moade Drafting Mode ON: live diagnostics muted. Use 'Moade: Grammar Check (On-Demand)' anytime."
    : "Moade Drafting Mode OFF: live diagnostics restored.";
  vscode.window.showInformationMessage(message);
}

async function toggleDraftingModeCommand(context, onAfterToggle) {
  const next = !isDraftingModeEnabled();
  await setDraftingMode(next, context, onAfterToggle);
}

/**
 * Convert an active `.d` (or draft) document into a sibling `.tex` file so
 * full LaTeX diagnostics activate on the converted file.
 */
async function convertDraftToTexCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor || !editor.document) {
    vscode.window.showInformationMessage("Moade: open a draft file to convert to .tex.");
    return;
  }

  const doc = editor.document;
  if (doc.isUntitled) {
    vscode.window.showWarningMessage("Moade: save the draft file first before converting to .tex.");
    return;
  }

  const srcPath = doc.fileName;
  const ext = path.extname(srcPath).toLowerCase();
  if (ext === ".tex") {
    vscode.window.showInformationMessage("Moade: this file is already a .tex document.");
    return;
  }

  const parsed = path.parse(srcPath);
  let targetPath = path.join(parsed.dir, `${parsed.name}.tex`);

  if (fs.existsSync(targetPath)) {
    const choice = await vscode.window.showWarningMessage(
      `${path.basename(targetPath)} already exists.`,
      "Overwrite",
      "Save with New Name",
      "Cancel"
    );
    if (!choice || choice === "Cancel") return;
    if (choice === "Save with New Name") {
      const customName = await vscode.window.showInputBox({
        prompt: "Enter target .tex filename",
        value: `${parsed.name}_converted.tex`,
        validateInput: (val) => (val && val.trim().endsWith(".tex") ? null : "Filename must end with .tex")
      });
      if (!customName) return;
      targetPath = path.join(parsed.dir, customName.trim());
    }
  }

  const content = doc.getText();
  fs.writeFileSync(targetPath, content, "utf8");

  const opened = await vscode.workspace.openTextDocument(vscode.Uri.file(targetPath));
  await vscode.window.showTextDocument(opened, { preview: false });

  if (isDraftingModeEnabled()) {
    const turnOff = await vscode.window.showInformationMessage(
      `Converted to ${path.basename(targetPath)}. Global Drafting Mode is still ON — disable it to view live LaTeX diagnostics?`,
      "Exit Drafting Mode",
      "Keep Drafting Mode"
    );
    if (turnOff === "Exit Drafting Mode") {
      await vscode.commands.executeCommand("moade.toggleDraftingMode");
    }
  } else {
    vscode.window.showInformationMessage(
      `Converted draft to ${path.basename(targetPath)}. Full LaTeX diagnostics are now active.`
    );
  }
}

module.exports = {
  DEFAULT_AUTO_MUTE_EXTENSIONS,
  normalizeExtensions,
  getAutoMuteExtensions,
  isAutoMutedDraftFile,
  isDraftingModeEnabled,
  getDiagnosticsSuppression,
  applyExternalDraftingMute,
  checkOrphanedDraftingSnapshot,
  updateDraftingContextKey,
  refreshStatusBar,
  registerDraftingMode,
  setDraftingMode,
  toggleDraftingModeCommand,
  convertDraftToTexCommand,
};
