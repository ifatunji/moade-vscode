"use strict";

/**
 * Moade — Web Search, OED, and Word Count module
 *
 * Commands:
 *   moade.searchWikipedia  — open selected text in Wikipedia
 *   moade.searchOED        — open selected text in OED dictionary search
 *   moade.countText        — detailed word/sentence/character count for selection or document
 *
 * Also exports:
 *   registerWordCountStatusBar(context) — live word-count status bar item
 *   stripLatex(text)                    — LaTeX-aware text cleaner (used by diagnostics too)
 */

const vscode = require("vscode");
const { getQueryText } = require("./config");

// ── web search ────────────────────────────────────────────────────────────────

/**
 * Factory: returns a command function that opens the selected text (or word
 * at cursor) in a browser search at the given base URL.
 */
function makeSearchCommand(baseUrl, label) {
  return () => {
    const editor = vscode.window.activeTextEditor;
    const query = getQueryText(editor);
    if (!query) {
      vscode.window.showInformationMessage(
        `${label}: Select text or place the cursor on a word to search.`
      );
      return;
    }
    vscode.env.openExternal(vscode.Uri.parse(baseUrl + encodeURIComponent(query)));
  };
}

/**
 * Command: open selection in Wikipedia full-text search.
 */
const searchWikipediaCommand = makeSearchCommand(
  "https://en.wikipedia.org/wiki/Special:Search?search=",
  "Wikipedia"
);

/**
 * Command: open selection in OED dictionary search.
 * Note: OED requires a paid institutional or personal subscription.
 */
const searchOEDCommand = makeSearchCommand(
  "https://www.oed.com/search/dictionary/?scope=Entries&q=",
  "OED"
);

// ── LaTeX-aware text processing ───────────────────────────────────────────────

/**
 * Strip LaTeX markup from text before counting prose words.
 * Removes:
 *   - \begin{env} / \end{env} blocks
 *   - Display math $$...$$
 *   - Inline math $...$
 *   - Commands with optional/required args  \cmd[opt]{arg}
 *   - Bare commands \cmd
 *   - Comment lines %...
 *   - Stray braces and brackets
 */
function stripLatex(text) {
  return text
    .replace(/\\begin\{[^}]*\}[\s\S]*?\\end\{[^}]*\}/g, " ") // full environments
    .replace(/\$\$[\s\S]*?\$\$/g, " ")                        // display math
    .replace(/\$[^$\n]*?\$/g, " ")                            // inline math
    .replace(/\\[A-Za-z]+\*?(?:\[[^\]]*\])*\{[^}]*\}/g, " ") // \cmd[opt]{arg}
    .replace(/\\[A-Za-z]+\*?/g, " ")                          // bare \cmd
    .replace(/%[^\n]*/g, " ")                                  // % comments
    .replace(/[{}[\]]/g, " ");                                 // stray braces
}

/**
 * Count prose words in text, stripping LaTeX commands first.
 */
function countWords(text) {
  const stripped = stripLatex(text);
  const tokens = stripped.trim().split(/\s+/).filter((w) => /[A-Za-z0-9]/.test(w));
  return tokens.length;
}

/**
 * Count sentences in text (approximate — splits on . ! ? sequences).
 * Skips abbreviations shorter than 3 characters.
 */
function countSentences(text) {
  const stripped = stripLatex(text);
  const matches = stripped.match(/(?<!\b[A-Z][a-z])[.!?]+(?:\s|$)/g);
  return matches ? matches.length : 0;
}

// ── word count command ─────────────────────────────────────────────────────────

/**
 * Command: show a detailed word/sentence/character count notification.
 * Counts the selection if one exists, otherwise counts the whole document.
 */
function countTextCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showInformationMessage("Open a file to count.");
    return;
  }
  const hasSelection = !editor.selection.isEmpty;
  const text = hasSelection
    ? editor.document.getText(editor.selection)
    : editor.document.getText();
  const scope = hasSelection ? "Selection" : "Document";

  const words      = countWords(text);
  const sentences  = countSentences(text);
  const chars      = text.length;
  const nonWS      = text.replace(/\s/gu, "").length;

  vscode.window.showInformationMessage(
    `${scope} — Words: ${words} | Sentences: ${sentences} | Characters: ${chars} | Non-whitespace: ${nonWS}`
  );
}

// ── live word-count status bar ────────────────────────────────────────────────

/**
 * Create and register a status bar item that shows:
 *   - Selection word count when text is selected
 *   - Full document word count when nothing is selected
 *
 * The item is clickable and triggers moade.countText for the detailed report.
 * Call this once from extension activate(); it registers its own event listeners.
 */
function registerWordCountStatusBar(context) {
  const item = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 50);
  item.command  = "moade.countText";
  item.tooltip  = "Moade word count — click for details";

  function update(editor) {
    if (!editor) { item.hide(); return; }
    const hasSelection = !editor.selection.isEmpty;
    const text = hasSelection
      ? editor.document.getText(editor.selection)
      : editor.document.getText();
    const words = countWords(text);
    const label = hasSelection
      ? `$(pencil) ${words}w sel`
      : `$(pencil) ${words}w`;
    item.text = label;
    item.show();
  }

  context.subscriptions.push(
    vscode.window.onDidChangeActiveTextEditor((ed) => update(ed)),
    vscode.window.onDidChangeTextEditorSelection((e) => update(e.textEditor)),
    item
  );

  update(vscode.window.activeTextEditor);
}

module.exports = {
  searchWikipediaCommand,
  searchOEDCommand,
  countTextCommand,
  registerWordCountStatusBar,
  stripLatex,
  countWords
};
