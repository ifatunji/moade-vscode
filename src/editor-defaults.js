"use strict";

const vscode = require("vscode");

// Map file extensions to Syncfusion customEditor viewTypes. Extensions
// outside this map have no Syncfusion counterpart and the toggle is a
// no-op (with a status message).
const SYNCFUSION_VIEW_BY_EXT = {
  ".md":       "syncfusion-rich-text-editor",
  ".markdown": "syncfusion-rich-text-editor",
  ".pdf":      "syncfusion-pdf-viewer",
  ".docx":     "syncfusion-word-viewer",
  ".doc":      "syncfusion-word-viewer",
  ".dot":      "syncfusion-word-viewer",
  ".dotx":     "syncfusion-word-viewer",
  ".rtf":      "syncfusion-word-viewer",
  ".xlsx":     "syncfusion-excel-viewer",
  ".xls":      "syncfusion-excel-viewer",
  ".xltx":     "syncfusion-excel-viewer",
  ".xlt":      "syncfusion-excel-viewer",
  ".csv":      "syncfusion-csv-viewer",
  ".tsv":      "syncfusion-csv-viewer",
};

function extOfPath(p) {
  const idx = p.lastIndexOf(".");
  return idx >= 0 ? p.substring(idx).toLowerCase() : "";
}

/**
 * Per-file toggle between the default text editor and Syncfusion's
 * matching customEditor for the currently active file.
 *
 * - If the file is currently in a text editor view, reopens it in
 *   Syncfusion's customEditor (chosen by file extension).
 * - If the file is currently in a Syncfusion customEditor, reopens it
 *   in the default text editor.
 * - No-op (status message) for file extensions Syncfusion does not
 *   handle, or when no file is active.
 *
 * Uses vscode.commands.executeCommand('vscode.openWith', uri, viewType),
 * VS Code's official per-file editor invocation API. This does not
 * modify workbench.editorAssociations or any user setting — the global
 * default (text editor everywhere) is preserved; the switch is scoped
 * to the active file's tab.
 */
async function toggleSyncfusionCommand() {
  const textEditor = vscode.window.activeTextEditor;

  let uri;
  let isTextEditorActive;

  if (textEditor) {
    uri = textEditor.document.uri;
    isTextEditorActive = true;
  } else {
    const activeGroup = vscode.window.tabGroups
      ? vscode.window.tabGroups.activeTabGroup
      : null;
    const activeTab = activeGroup ? activeGroup.activeTab : null;
    const input = activeTab ? activeTab.input : null;
    if (input && input.uri) {
      uri = input.uri;
      isTextEditorActive = false;
    }
  }

  if (!uri) {
    vscode.window.showWarningMessage("Moade: no active file to toggle.");
    return;
  }

  const ext = extOfPath(uri.fsPath || uri.path || "");
  const syncfusionViewType = SYNCFUSION_VIEW_BY_EXT[ext];

  if (!syncfusionViewType) {
    vscode.window.showWarningMessage(
      `Moade: no Syncfusion editor available for ${ext || "(no extension)"} files.`
    );
    return;
  }

  const target = isTextEditorActive ? syncfusionViewType : "default";
  await vscode.commands.executeCommand("vscode.openWith", uri, target);

  const label = isTextEditorActive
    ? `Syncfusion (${syncfusionViewType})`
    : "Text Editor";
  vscode.window.showInformationMessage(
    `Moade: ${uri.fsPath.split("/").pop()} → ${label}`
  );
}

module.exports = {
  toggleSyncfusionCommand,
};
