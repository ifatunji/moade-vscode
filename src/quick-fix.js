"use strict";

/**
 * Custom Quick Fix UI for Moade
 *
 * Designed for low latency:
 *   1. Collects diagnostics at (or on the same line as) the cursor, ordered
 *      narrowest-range first so word-level errors are never eclipsed by
 *      paragraph-wide notices.
 *   2. Computes Moade's own quick fixes synchronously (<1 ms).
 *   3. Queries external code-action providers with a QuickFix kind filter AND
 *      a configurable timeout (default 600 ms) so slow third-party/LSP/AI
 *      providers cannot hang Cmd+.
 *   4. Safely handles both `vscode.CodeAction` and raw `vscode.Command` objects
 *      and reuses a single output channel for diagnostic inspection.
 */

const vscode = require("vscode");
const { createCodeActions } = require("./completions");
const { getConfig, normalizeCode } = require("./config");

const DEFAULT_EXTERNAL_TIMEOUT_MS = 600;
let problemOutputChannel = null;

function getProblemOutputChannel() {
  if (!problemOutputChannel) {
    problemOutputChannel = vscode.window.createOutputChannel("Moade: Problem Details");
  }
  return problemOutputChannel;
}

function rangeSpanScore(range) {
  const lineSpan = Math.max(0, range.end.line - range.start.line);
  const charSpan = lineSpan === 0
    ? Math.max(0, range.end.character - range.start.character)
    : lineSpan * 10000 + range.end.character;
  return charSpan;
}

function positionDistanceToRange(position, range) {
  if (range.contains(position)) return 0;
  if (position.line !== range.start.line && position.line !== range.end.line) {
    return Math.min(
      Math.abs(position.line - range.start.line),
      Math.abs(position.line - range.end.line)
    ) * 10000;
  }
  if (position.line === range.start.line && position.character < range.start.character) {
    return range.start.character - position.character;
  }
  if (position.line === range.end.line && position.character > range.end.character) {
    return position.character - range.end.character;
  }
  return 0;
}

/**
 * Return diagnostics overlapping `position`, sorted narrowest-span first.
 * If none contain `position` directly, falls back to diagnostics on the same
 * line ordered by cursor proximity so Cmd+. works next to a squiggle.
 */
function findDiagnosticsAtOrNearCursor(allDiagnostics, position) {
  if (!Array.isArray(allDiagnostics) || !allDiagnostics.length || !position) return [];

  const exact = allDiagnostics.filter((diag) => diag && diag.range && diag.range.contains(position));
  if (exact.length > 0) {
    return exact.sort((a, b) => rangeSpanScore(a.range) - rangeSpanScore(b.range));
  }

  const sameLine = allDiagnostics.filter(
    (diag) => diag && diag.range && position.line >= diag.range.start.line && position.line <= diag.range.end.line
  );
  return sameLine.sort((a, b) => {
    const distDiff = positionDistanceToRange(position, a.range) - positionDistanceToRange(position, b.range);
    if (distDiff !== 0) return distDiff;
    return rangeSpanScore(a.range) - rangeSpanScore(b.range);
  });
}

function isQuickFixAction(action) {
  if (!action || typeof action.title !== "string" || !action.title.trim()) return false;
  // Raw vscode.Command returned by providers (e.g. cSpell) has a string `.command` and no `.kind`.
  if (typeof action.command === "string") return true;
  if (!action.kind) return !!(action.edit || action.command);
  const kindValue = typeof action.kind === "string" ? action.kind : action.kind.value;
  return !kindValue || kindValue.startsWith("quickfix");
}

function dedupeActions(actions) {
  const seen = new Set();
  const out = [];
  for (const action of actions) {
    if (!isQuickFixAction(action)) continue;
    const key = action.title.trim().toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(action);
  }
  return out;
}

async function fetchExternalCodeActionsWithTimeout(uri, range, timeoutMs) {
  const quickFixKind =
    vscode.CodeActionKind && vscode.CodeActionKind.QuickFix && vscode.CodeActionKind.QuickFix.value
      ? vscode.CodeActionKind.QuickFix.value
      : "quickfix";

  let timerId = null;
  const timeoutPromise = new Promise((resolve) => {
    timerId = setTimeout(() => resolve({ timedOut: true, actions: [] }), timeoutMs);
  });

  const providerPromise = Promise.resolve(
    vscode.commands.executeCommand(
      "vscode.executeCodeActionProvider",
      uri,
      range,
      quickFixKind,
      20
    )
  )
    .then((actions) => ({ timedOut: false, actions: Array.isArray(actions) ? actions : [] }))
    .catch(() => ({ timedOut: false, actions: [] }));

  try {
    return await Promise.race([providerPromise, timeoutPromise]);
  } finally {
    if (timerId) clearTimeout(timerId);
  }
}

async function applySelectedAction(action) {
  if (!action) return;
  if (action.edit) {
    await vscode.workspace.applyEdit(action.edit);
  }
  if (typeof action.command === "string") {
    await vscode.commands.executeCommand(action.command, ...(action.arguments || []));
  } else if (action.command && typeof action.command.command === "string") {
    await vscode.commands.executeCommand(
      action.command.command,
      ...(action.command.arguments || [])
    );
  }
}

/**
 * Choose the query range passed to external code-action providers.
 * When multiple cursor-overlapping diagnostics exist on the same line with
 * distinct spans (e.g., a Moade diagnostic plus a cSpell/LTeX diagnostic),
 * querying at the exact cursor range lets VS Code surface fixes from all
 * overlapping providers instead of locking onto only one diagnostic's span.
 */
function selectExternalQueryRange(diagnosticsAtCursor, selection) {
  if (selection && !selection.isEmpty) {
    return selection;
  }
  if (!diagnosticsAtCursor.length) {
    return selection || new vscode.Range(new vscode.Position(0, 0), new vscode.Position(0, 0));
  }
  const pos = selection && selection.active ? selection.active : diagnosticsAtCursor[0].range.start;
  const containing = diagnosticsAtCursor.filter((d) => d.range && d.range.contains(pos));
  if (containing.length > 1) {
    return new vscode.Range(pos, pos);
  }
  return diagnosticsAtCursor[0].range;
}

/**
 * Show fast custom quick fix menu at cursor position.
 */
async function showQuickFix() {
  try {
    const editor = vscode.window.activeTextEditor;
    if (!editor) return;

    const document = editor.document;
    const position = editor.selection.active;
    const allDiagnostics = vscode.languages.getDiagnostics(document.uri);
    const diagnosticsAtCursor = findDiagnosticsAtOrNearCursor(allDiagnostics, position);

    if (diagnosticsAtCursor.length === 0) {
      vscode.window.showInformationMessage("No problems found at cursor position.");
      return;
    }

    // 1. Instant local Moade fixes across every diagnostic overlapping cursor
    const localActions = createCodeActions(document, { diagnostics: diagnosticsAtCursor });

    // 2. Bounded-latency query to external providers
    const timeoutMs = Math.max(
      100,
      Number(getConfig().get("quickFix.externalProviderTimeoutMs", DEFAULT_EXTERNAL_TIMEOUT_MS))
    );
    const externalRange = selectExternalQueryRange(diagnosticsAtCursor, editor.selection);
    const external = await fetchExternalCodeActionsWithTimeout(
      document.uri,
      externalRange,
      timeoutMs
    );

    const combinedActions = dedupeActions([...localActions, ...external.actions]);
    const items = [];

    for (const action of combinedActions) {
      items.push({
        label: `$(lightbulb) Fix: ${action.title}`,
        description: action.isPreferred ? "Preferred" : "",
        action,
        type: "fix",
      });
    }

    if (external.timedOut) {
      items.push({
        label: "$(watch) Open Native Quick Fix",
        description: `External providers exceeded ${timeoutMs}ms — open VS Code built-in menu`,
        type: "native",
      });
    }

    for (const diagnostic of diagnosticsAtCursor) {
      const code = normalizeCode(diagnostic.code);
      items.push({
        label: `$(info) Problem${code ? ` (${code})` : ""}`,
        description: diagnostic.message,
        diagnostic,
        type: "problem",
      });
    }

    const placeHolder = external.timedOut
      ? `${diagnosticsAtCursor[0].message} (external providers timed out after ${timeoutMs}ms)`
      : diagnosticsAtCursor[0].message;

    const selected = await vscode.window.showQuickPick(items, {
      placeHolder,
      matchOnDescription: true,
    });

    if (!selected) return;

    if (selected.type === "fix" && selected.action) {
      await applySelectedAction(selected.action);
    } else if (selected.type === "native") {
      await vscode.commands.executeCommand("editor.action.quickFix");
    } else if (selected.type === "problem" && selected.diagnostic) {
      const panel = getProblemOutputChannel();
      panel.clear();
      panel.appendLine(`Problem: ${selected.diagnostic.message}`);
      panel.appendLine(`Severity: ${getSeverityLabel(selected.diagnostic.severity)}`);
      panel.appendLine(`Source: ${selected.diagnostic.source || "Moade"}`);
      const code = normalizeCode(selected.diagnostic.code);
      if (code) {
        panel.appendLine(`Code: ${code}`);
      }
      panel.appendLine(
        `\nLocation: Line ${selected.diagnostic.range.start.line + 1}, Column ${selected.diagnostic.range.start.character + 1}`
      );
      panel.show(true);
    }
  } catch (error) {
    console.error("Moade Quick Fix error:", error);
    vscode.window.showErrorMessage(`Failed to show quick fix: ${error.message}`);
  }
}

function getSeverityLabel(severity) {
  switch (severity) {
    case vscode.DiagnosticSeverity.Error:
      return "Error";
    case vscode.DiagnosticSeverity.Warning:
      return "Warning";
    case vscode.DiagnosticSeverity.Information:
      return "Information";
    case vscode.DiagnosticSeverity.Hint:
      return "Hint";
    default:
      return "Unknown";
  }
}

module.exports = {
  DEFAULT_EXTERNAL_TIMEOUT_MS,
  findDiagnosticsAtOrNearCursor,
  selectExternalQueryRange,
  isQuickFixAction,
  dedupeActions,
  fetchExternalCodeActionsWithTimeout,
  applySelectedAction,
  showQuickFix,
};
