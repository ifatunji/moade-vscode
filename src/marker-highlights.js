"use strict";

const vscode = require("vscode");

const HIGHLIGHT_LANGUAGE_IDS = new Set([
  "latex",
  "markdown",
  "markdown_latex_combined",
  "moade",
  "plaintext"
]);

// Match the visible viewport plus a small overscan so scrolling a long
// manuscript doesn't flash undecorated markers between scans. Mirrors the
// approach used in heading-highlights.js.
const VISIBLE_OVERSCAN_LINES = 150;

// Build a regex that mirrors the moade.tmLanguage marker rules: the @name
// token must be preceded by an HTML-comment opener or a TeX percent comment.
// Capture group 1 is the @name itself — the only span we color.
function buildMarkerPattern(names) {
  return new RegExp(
    `(?:<!--\\s*|%\\s*)(@(?:${names.join("|")})\\b(?::(?:start|end))?)(?:\\s*-->)?`,
    "g"
  );
}

// One rule per (TextMate scope, font style) combination from the original
// editor.tokenColorCustomizations block. Rules sharing a (colorId, style)
// tuple collapse into a single decoration type.
const RULES = [
  { colorId: "moade.argumentColor",   style: { fontWeight: "bold" },
    pattern: buildMarkerPattern(["claim", "premise", "warrant", "evidence", "data", "results"]),
    captureGroup: 1 },
  { colorId: "moade.argumentColor",   style: {},
    pattern: buildMarkerPattern(["rationale", "support", "argument"]),
    captureGroup: 1 },
  { colorId: "moade.methodsColor",    style: {},
    pattern: buildMarkerPattern(["methods"]),
    captureGroup: 1 },
  { colorId: "moade.objectionColor",  style: { fontStyle: "italic" },
    pattern: buildMarkerPattern(["objection", "counterargument", "rebuttal", "concession"]),
    captureGroup: 1 },
  { colorId: "moade.replyColor",      style: {},
    pattern: buildMarkerPattern(["reply"]),
    captureGroup: 1 },
  { colorId: "moade.definitionColor", style: {},
    pattern: buildMarkerPattern(["definition", "citation", "quote"]),
    captureGroup: 1 },
  { colorId: "moade.annotationColor", style: {},
    pattern: buildMarkerPattern(["todo", "revise", "question", "flag", "note"]),
    captureGroup: 1 },
  { colorId: "moade.domainColor",     style: {},
    pattern: buildMarkerPattern(["stereotype", "quantitative", "qualitative", "discipline", "liberal", "conservative"]),
    captureGroup: 1 },

  { colorId: "moade.argumentColor",   style: { textDecoration: "underline" },
    pattern: /\\(?:[A-Za-z]*cite[A-Za-z]*|nocite)\*?(?:\[[^\]]*\]){0,2}\{[^}]*\}/g,
    captureGroup: 0 },
  { colorId: "moade.referenceColor",  style: {},
    pattern: /\\(?:ref|eqref|autoref|cref|Cref|pageref|nameref|vref|label)\*?\{[^}]*\}/g,
    captureGroup: 0 },
  { colorId: "moade.definitionColor", style: {},
    pattern: /\\(?:newglossaryentry|newacronym|defterm|termdef|define)\*?(?:\[[^\]]*\])?\{[^}]*\}/g,
    captureGroup: 0 },
  { colorId: "moade.argumentColor",   style: { fontWeight: "bold" },
    pattern: /^\s*\\(?:part|chapter|section|subsection|subsubsection|paragraph|subparagraph)\*?\{[^}]*\}/g,
    captureGroup: 0 },
  { colorId: "moade.argumentColor",   style: { fontWeight: "bold" },
    pattern: /^\s*\\appendix\b/g,
    captureGroup: 0 },
  { colorId: "moade.referenceColor",  style: { fontStyle: "italic" },
    pattern: /\\(?:begin|end)\{(?:quote|quotation|displayquote|verse)\}/g,
    captureGroup: 0 },
  { colorId: "moade.theoremColor",    style: {},
    pattern: /\\(?:begin|end)\{(?:theorem|lemma|proposition|corollary|proof|definition|remark|example|axiom|claim|argument|objection|reply)\}/g,
    captureGroup: 0 }
];

function styleKey(rule) {
  return [rule.colorId, JSON.stringify(rule.style || {})].join("|");
}

function isHighlightDocument(document) {
  if (!document) return false;
  return HIGHLIGHT_LANGUAGE_IDS.has(document.languageId);
}

function createMarkerDecorationTypes() {
  const map = new Map();
  for (const rule of RULES) {
    const key = styleKey(rule);
    if (map.has(key)) continue;
    map.set(key, vscode.window.createTextEditorDecorationType({
      color: new vscode.ThemeColor(rule.colorId),
      ...rule.style
    }));
  }
  return map;
}

function disposeMarkerDecorationTypes(decorationTypes) {
  if (!decorationTypes) return;
  for (const dt of decorationTypes.values()) {
    if (dt && typeof dt.dispose === "function") dt.dispose();
  }
}

function clearMarkerHighlights(editor, decorationTypes) {
  if (!editor || !decorationTypes) return;
  for (const dt of decorationTypes.values()) editor.setDecorations(dt, []);
}

function getDocumentLineRange(document) {
  return [{ start: 0, end: Math.max(0, document.lineCount - 1) }];
}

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

function captureRange(lineNumber, match, captureGroup) {
  const captureText = match[captureGroup];
  if (captureText == null) return null;

  let offsetInMatch;
  if (captureGroup === 0) {
    offsetInMatch = 0;
  } else {
    // Marker rules: group 1 starts at the leading '@' inside match[0].
    const atIdx = match[0].indexOf("@");
    if (atIdx < 0) return null;
    offsetInMatch = atIdx;
  }
  const startCol = match.index + offsetInMatch;
  const endCol = startCol + captureText.length;
  return new vscode.Range(
    new vscode.Position(lineNumber, startCol),
    new vscode.Position(lineNumber, endCol)
  );
}

function collectMatchRanges(document, rule, lineRanges) {
  const ranges = [];
  for (const lineRange of lineRanges) {
    for (let lineNumber = lineRange.start; lineNumber <= lineRange.end; lineNumber++) {
      const lineText = document.lineAt(lineNumber).text;
      rule.pattern.lastIndex = 0;
      let match;
      while ((match = rule.pattern.exec(lineText)) !== null) {
        if (match[0].length === 0) {
          rule.pattern.lastIndex++;
          continue;
        }
        const range = captureRange(lineNumber, match, rule.captureGroup);
        if (range) ranges.push(range);
      }
    }
  }
  return ranges;
}

function updateMarkerHighlights(editor, decorationTypes) {
  if (!editor || !decorationTypes) return;
  if (!isHighlightDocument(editor.document)) {
    clearMarkerHighlights(editor, decorationTypes);
    return;
  }

  const lineRanges = getVisibleLineRanges(editor);
  const rangesByKey = new Map();
  for (const rule of RULES) {
    const key = styleKey(rule);
    if (!rangesByKey.has(key)) rangesByKey.set(key, []);
    const found = collectMatchRanges(editor.document, rule, lineRanges);
    if (found.length) rangesByKey.get(key).push(...found);
  }
  for (const [key, dt] of decorationTypes) {
    editor.setDecorations(dt, rangesByKey.get(key) || []);
  }
}

function refreshVisibleMarkerHighlights(decorationTypes) {
  for (const editor of vscode.window.visibleTextEditors) {
    updateMarkerHighlights(editor, decorationTypes);
  }
}

module.exports = {
  createMarkerDecorationTypes,
  disposeMarkerDecorationTypes,
  clearMarkerHighlights,
  updateMarkerHighlights,
  refreshVisibleMarkerHighlights,
  isHighlightDocument
};
