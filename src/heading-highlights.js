"use strict";

const vscode = require("vscode");

const MARKDOWN_LIKE_LANGUAGE_IDS = new Set(["markdown_latex_combined", "moade"]);
const MARKDOWN_HEADING_LINE_PATTERN = /^[ \t]*(#{1,})\s+(.+?)(?:\s+#+)?\s*$/;
const BRACKET_HEADING_LINE_PATTERN = /^[ \t]*\[([^\]]+)\]\s*(.*?)\s*$/;
const BRACKET_PATTERN = /[\[\]]/g;
const PARENTHESIS_PATTERN = /[()]/g;

function isHighlightDocument(document) {
  if (!document) return false;
  return MARKDOWN_LIKE_LANGUAGE_IDS.has(document.languageId);
}

function createDecorationType(colorId, options = {}) {
  return vscode.window.createTextEditorDecorationType({
    ...options,
    color: new vscode.ThemeColor(colorId)
  });
}

function createHighlightDecorationTypes() {
  // In light mode, bold the heading line, brackets, and parens so the user
  // can pick them out more easily against a white background. Dark mode
  // keeps the existing weight (heading explicitly normal; brackets/parens
  // inherit from surrounding token styles).
  const lightBold = { light: { fontWeight: "bold" } };
  return {
    heading: createDecorationType("moade.argumentColor", { fontWeight: "normal", fontStyle: "normal", ...lightBold }),
    bracketHeadingText: createDecorationType("editor.foreground"),
    bracket: createDecorationType("moade.bracketColor", lightBold),
    parenthesis: createDecorationType("moade.parenthesisColor", lightBold)
  };
}

function disposeHighlightDecorationTypes(decorationTypes) {
  if (!decorationTypes) return;
  for (const decorationType of Object.values(decorationTypes)) {
    if (decorationType && typeof decorationType.dispose === "function") {
      decorationType.dispose();
    }
  }
}

function clearSyntaxHighlights(editor, decorationTypes) {
  if (!editor || !decorationTypes) return;
  editor.setDecorations(decorationTypes.heading, []);
  editor.setDecorations(decorationTypes.bracketHeadingText, []);
  editor.setDecorations(decorationTypes.bracket, []);
  editor.setDecorations(decorationTypes.parenthesis, []);
}

function getDocumentLineRange(document) {
  return [{ start: 0, end: Math.max(0, document.lineCount - 1) }];
}

// Scope decoration work to what the user can actually see, plus a small
// overscan so scroll jitter doesn't flash unhighlighted content. For a
// 2800-line manuscript this replaces a full-document scan that created tens
// of thousands of Range objects on every keystroke.
const VISIBLE_OVERSCAN_LINES = 150;

function getVisibleLineRanges(editor) {
  if (!editor || !editor.visibleRanges || editor.visibleRanges.length === 0) {
    return editor ? getDocumentLineRange(editor.document) : [];
  }
  const lastLine = Math.max(0, editor.document.lineCount - 1);
  const merged = [];
  const sorted = [...editor.visibleRanges].sort((a, b) => a.start.line - b.start.line);
  for (const range of sorted) {
    const start = Math.max(0, range.start.line - VISIBLE_OVERSCAN_LINES);
    const end = Math.min(lastLine, range.end.line + VISIBLE_OVERSCAN_LINES);
    if (merged.length && start <= merged[merged.length - 1].end + 1) {
      merged[merged.length - 1].end = Math.max(merged[merged.length - 1].end, end);
    } else {
      merged.push({ start, end });
    }
  }
  return merged;
}

function collectHeadingRanges(document, lineRanges) {
  const ranges = [];

  for (const lineRange of lineRanges) {
    for (let lineNumber = lineRange.start; lineNumber <= lineRange.end; lineNumber++) {
      const line = document.lineAt(lineNumber);
      const match = line.text.match(MARKDOWN_HEADING_LINE_PATTERN);
      if (!match) continue;
      const hashOffset = line.text.indexOf("#");
      if (hashOffset < 0) continue;

      ranges.push(
        new vscode.Range(
          new vscode.Position(lineNumber, hashOffset),
          line.range.end
        )
      );
    }
  }

  return ranges;
}

function isBracketHeadingLabel(label, trailingTitle = "") {
  const normalizedLabel = (label || "").trim();
  const normalizedTrailingTitle = (trailingTitle || "").trim();
  if (!normalizedLabel) return false;
  if (/^\d+(?:\.\d+)*$/.test(normalizedLabel)) return true;
  if (normalizedTrailingTitle) return false;
  if (/^[A-Z0-9][A-Z0-9\s/&:.'"-]*$/.test(normalizedLabel)) return true;

  const words = normalizedLabel.split(/\s+/).filter(Boolean);
  return words.length > 0 && words.length <= 4;
}

function collectBracketHeadingTextRanges(document, lineRanges) {
  const ranges = [];

  for (const lineRange of lineRanges) {
    for (let lineNumber = lineRange.start; lineNumber <= lineRange.end; lineNumber++) {
      const line = document.lineAt(lineNumber);
      const match = line.text.match(BRACKET_HEADING_LINE_PATTERN);
      if (!match || !isBracketHeadingLabel(match[1], match[2])) continue;

      const labelStart = line.text.indexOf("[") + 1;
      const labelEnd = labelStart + match[1].length;
      ranges.push(new vscode.Range(
        new vscode.Position(lineNumber, labelStart),
        new vscode.Position(lineNumber, labelEnd)
      ));
    }
  }

  return ranges;
}

function collectCharacterRanges(document, pattern, lineRanges) {
  const ranges = [];

  for (const lineRange of lineRanges) {
    for (let lineNumber = lineRange.start; lineNumber <= lineRange.end; lineNumber++) {
      const lineText = document.lineAt(lineNumber).text;
      pattern.lastIndex = 0;

      let match;
      while ((match = pattern.exec(lineText)) !== null) {
        const start = match.index;
        ranges.push(
          new vscode.Range(
            new vscode.Position(lineNumber, start),
            new vscode.Position(lineNumber, start + 1)
          )
        );
      }
    }
  }

  return ranges;
}

function updateSyntaxHighlights(editor, decorationTypes) {
  if (!editor || !decorationTypes) return;
  if (!isHighlightDocument(editor.document)) {
    clearSyntaxHighlights(editor, decorationTypes);
    return;
  }

  const lineRanges = getVisibleLineRanges(editor);
  editor.setDecorations(decorationTypes.heading, collectHeadingRanges(editor.document, lineRanges));
  editor.setDecorations(decorationTypes.bracketHeadingText, collectBracketHeadingTextRanges(editor.document, lineRanges));
  editor.setDecorations(decorationTypes.bracket, collectCharacterRanges(editor.document, BRACKET_PATTERN, lineRanges));
  editor.setDecorations(decorationTypes.parenthesis, collectCharacterRanges(editor.document, PARENTHESIS_PATTERN, lineRanges));
}

function refreshVisibleSyntaxHighlights(decorationTypes) {
  for (const editor of vscode.window.visibleTextEditors) {
    updateSyntaxHighlights(editor, decorationTypes);
  }
}

module.exports = {
  createHighlightDecorationTypes,
  disposeHighlightDecorationTypes,
  clearSyntaxHighlights,
  updateSyntaxHighlights,
  refreshVisibleSyntaxHighlights,
  getVisibleLineRanges,
  isHighlightDocument
};
