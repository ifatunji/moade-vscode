"use strict";

// Context-key sync and toggle handlers for the right-click Automations
// submenu. Everything here drives either a `moade.*On` boolean context key
// (for two-state toggles with the [YES] / NO pattern) or the string-valued
// `moade.completionType` key (for the binary Sentence/Paragraph level
// picker that only appears when text completion is on).
//
// Writing-checks (moade.writingOn) is the one automation whose context key
// already lives in src/spelling.js — leaving it there since the toggle
// handler and state detection still live in that module. This module only
// owns the state it introduces.

const vscode = require("vscode");

// ── state readers ──────────────────────────────────────────────────────────

function isFoldingEnabled() {
  return !!vscode.workspace.getConfiguration("moade").get("enableFoldingProvider", true);
}
function isParagraphFoldingEnabled() {
  return !!vscode.workspace.getConfiguration("moade").get("enableParagraphFolding", true);
}
function isOutlineEnabled() {
  return !!vscode.workspace.getConfiguration("moade").get("enableOutlineProvider", true);
}
function isTerminologyEnabled() {
  return !!vscode.workspace.getConfiguration("moade").get("enableTerminologyDiagnostics", true);
}
function isResearchModeEnabled() {
  return !!vscode.workspace.getConfiguration("moade.completion").get("researchMode", false);
}
function isCompletionOn() {
  const level = vscode.workspace.getConfiguration("moade.completion").get("level", "off");
  return level === "sentence" || level === "paragraph";
}
// Best-guess "type" for the binary level picker. When completion is on, this
// mirrors the live level. When off, it falls back to `lastLevel` so the
// picker row that re-appears after toggling on shows the user's prior choice.
function getCompletionType() {
  const cfg = vscode.workspace.getConfiguration("moade.completion");
  const level = cfg.get("level", "off");
  if (level === "sentence" || level === "paragraph") return level;
  const last = cfg.get("lastLevel", "sentence");
  return last === "paragraph" ? "paragraph" : "sentence";
}

// ── context-key refresh ────────────────────────────────────────────────────

async function updateContextKeys() {
  await Promise.all([
    vscode.commands.executeCommand("setContext", "moade.foldingOn", isFoldingEnabled()),
    vscode.commands.executeCommand("setContext", "moade.paragraphFoldingOn", isParagraphFoldingEnabled()),
    vscode.commands.executeCommand("setContext", "moade.outlineOn", isOutlineEnabled()),
    vscode.commands.executeCommand("setContext", "moade.terminologyOn", isTerminologyEnabled()),
    vscode.commands.executeCommand("setContext", "moade.researchModeOn", isResearchModeEnabled()),
    vscode.commands.executeCommand("setContext", "moade.completionOn", isCompletionOn()),
    vscode.commands.executeCommand("setContext", "moade.completionType", getCompletionType()),
  ]);
}

function scheduleRefresh() {
  updateContextKeys().catch((err) => {
    console.error("[Moade] failed to refresh automation context keys:", err);
  });
}

function registerStateSync(context) {
  scheduleRefresh();
  context.subscriptions.push(
    vscode.workspace.onDidChangeConfiguration((event) => {
      if (
        event.affectsConfiguration("moade.enableFoldingProvider") ||
        event.affectsConfiguration("moade.enableParagraphFolding") ||
        event.affectsConfiguration("moade.enableOutlineProvider") ||
        event.affectsConfiguration("moade.enableTerminologyDiagnostics") ||
        event.affectsConfiguration("moade.completion.researchMode") ||
        event.affectsConfiguration("moade.completion.level") ||
        event.affectsConfiguration("moade.completion.lastLevel")
      ) {
        scheduleRefresh();
      }
    })
  );
}

// ── toggle handlers ────────────────────────────────────────────────────────

async function toggleBooleanSetting(section, key, defaultValue = true) {
  const cfg = vscode.workspace.getConfiguration(section);
  const current = !!cfg.get(key, defaultValue);
  await cfg.update(key, !current, vscode.ConfigurationTarget.Global);
  await updateContextKeys();
}

async function foldingToggleCommand() {
  await toggleBooleanSetting("moade", "enableFoldingProvider", true);
}

async function paragraphFoldingToggleCommand() {
  await toggleBooleanSetting("moade", "enableParagraphFolding", true);
}

async function outlineToggleCommand() {
  await toggleBooleanSetting("moade", "enableOutlineProvider", true);
}

async function terminologyToggleCommand() {
  await toggleBooleanSetting("moade", "enableTerminologyDiagnostics", true);
}

module.exports = {
  registerStateSync,
  updateContextKeys,
  foldingToggleCommand,
  paragraphFoldingToggleCommand,
  outlineToggleCommand,
  terminologyToggleCommand,
};
