"use strict";

const path = require("path");
const vscode = require("vscode");

const SUPPORTED_LANGUAGE_IDS = new Set([
  "latex",
  "markdown",
  "plaintext",
  "markdown_latex_combined",
  "moade"
]);

const TEXT_FILE_EXTENSIONS = new Set([".tex", ".md", ".moade", ".mtex", ".mmd", ".txt", ".d"]);
const DEFAULT_EXCLUDE_GLOB = "**/{.git,node_modules,.vscode,dist,build,out,coverage}/**";

const DEFAULT_MARKERS = [
  "claim",
  "premise",
  "warrant",
  "rationale",
  "data",
  "evidence",
  "methods",
  "results",
  "reply",
  "counterargument",
  "rebuttal",
  "concession",
  "objection",
  "argument",
  "support",
  "citation",
  "definition",
  "quote",
  "stereotype",
  "quantitative",
  "qualitative",
  "discipline",
  "liberal",
  "conservative",
  "todo",
  "revise",
  "question",
  "flag",
  "note"
];

const SUPPORT_MARKERS = new Set([
  "rationale",
  "data",
  "evidence",
  "methods",
  "results",
  "citation",
  "support",
  "warrant",
  "premise"
]);

const RESPONSE_MARKERS = new Set([
  "reply",
  "counterargument",
  "objection",
  "rebuttal",
  "concession"
]);

const ANNOTATION_MARKERS = new Set(["todo", "revise", "question", "flag", "note"]);

const HEADING_LEVELS = {
  part: 1,
  chapter: 2,
  section: 3,
  subsection: 4,
  subsubsection: 5,
  paragraph: 6,
  subparagraph: 7
};

const THEOREM_LIKE_ENVS = new Set([
  "theorem",
  "lemma",
  "proposition",
  "corollary",
  "proof",
  "definition",
  "remark",
  "example",
  "axiom",
  "claim",
  "argument",
  "objection",
  "reply"
]);

const QUOTE_ENVS = new Set(["quote", "quotation", "displayquote", "verse"]);

const CITE_REGEX = /\\([A-Za-z]*cite[A-Za-z]*|nocite)\*?(?:\[[^\]]*\]){0,2}\{([^}]*)\}/g;
const REF_REGEX = /\\(?:ref|eqref|autoref|cref|Cref|pageref|nameref|vref)\*?\{([^}]*)\}/g;
const LABEL_REGEX = /\\label\{([^}]+)\}/g;
const HEADING_REGEX = /^\s*\\(part|chapter|section|subsection|subsubsection|paragraph|subparagraph)\*?\{([^}]*)\}/gm;
const MARKDOWN_HEADING_REGEX = /^(?:[ ]{0,3}|[ \t]*\t[ \t]*)(#{1,})\s+(.+?)(?:\s+#+)?\s*$/gm;
const MARKDOWN_LIKE_HEADING_REGEX = /^[ \t]*(#{1,})\s+(.+?)(?:\s+#+)?\s*$/gm;
const MARKDOWN_HEADING_LEVELS = { 1: 3, 2: 4, 3: 5, 4: 6, 5: 7, 6: 8 };

function escapeRegex(text) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function normalizeCode(code) {
  if (typeof code === "string") return code;
  if (code && typeof code === "object" && typeof code.value === "string") return code.value;
  return "";
}

function isSupportedDocument(document) {
  if (!document || document.isUntitled) return false;
  if (SUPPORTED_LANGUAGE_IDS.has(document.languageId)) return true;
  const ext = path.extname(document.fileName).toLowerCase();
  return TEXT_FILE_EXTENSIONS.has(ext);
}

function getConfig() {
  return vscode.workspace.getConfiguration("moade");
}

function getConfiguredMarkers() {
  const configured = getConfig().get("markers");
  if (!Array.isArray(configured)) return DEFAULT_MARKERS;
  const normalized = configured.map((v) => String(v).trim().toLowerCase()).filter(Boolean);
  if (!normalized.length) return DEFAULT_MARKERS;
  return [...new Set(normalized)];
}

function buildMarkerRegexes(markers) {
  const alt = markers.map(escapeRegex).join("|");
  return {
    start: new RegExp(`^\\s*(?:%|<!--\\s*)\\s*@(${alt})\\s*:start\\b`, "i"),
    end:   new RegExp(`^\\s*(?:%|<!--\\s*)\\s*@(${alt})\\s*:end\\b`, "i"),
    event: new RegExp(`^\\s*(?:%|<!--\\s*)\\s*@(${alt})(?:\\s*:(start|end))?\\b`, "i")
  };
}

function preferredCitationCommandForProfile() {
  const config = getConfig();
  const profile = String(config.get("styleProfile", "apa")).toLowerCase();
  if (profile === "chicago") return "footcite";
  if (profile === "department") {
    return String(config.get("departmentPreferredCitationCommand", "parencite"))
      .replace(/^\\+/, "").toLowerCase();
  }
  return "parencite";
}

function countWords(text) {
  const words = text.match(/[A-Za-z0-9]+/g);
  return words ? words.length : 0;
}

/**
 * Extract the active editor's selected text, or the word under the cursor if
 * nothing is selected. Returns empty string if no editor or no word found.
 * Used by Wikipedia, OED, and other selection-aware search commands.
 */
function getQueryText(editor) {
  if (!editor) return "";
  const selection = editor.selection;
  if (selection && !selection.isEmpty) {
    return editor.document.getText(selection).trim();
  }
  const wordRange = editor.document.getWordRangeAtPosition(selection.active);
  if (!wordRange) return "";
  return editor.document.getText(wordRange).trim();
}

function matchesExcludePattern(filePath, patterns) {
  if (!patterns || !patterns.length) return false;
  const posixPath = filePath.replace(/\\/g, "/");
  return patterns.some((pattern) => {
    const regexStr = pattern
      .replace(/\\/g, "/")
      .replace(/[.+^${}()|[\]]/g, "\\$&")
      .replace(/\*\*/g, "__GLOBSTAR__")
      .replace(/\*/g, "[^/]*")
      .replace(/__GLOBSTAR__/g, ".*");
    const regex = new RegExp(`(^|/)${regexStr}$`);
    return regex.test(posixPath);
  });
}

function toTitleCase(text) {
  const small = new Set(["a","an","and","as","at","but","by","for","in","nor","of","on","or","per","the","to","up","vs"]);
  const words = text.split(/\s+/).filter(Boolean);
  if (!words.length) return text;
  return words.map((word, i) => {
    const lower = word.toLowerCase();
    if (i > 0 && i < words.length - 1 && small.has(lower)) return lower;
    return lower.charAt(0).toUpperCase() + lower.slice(1);
  }).join(" ");
}

module.exports = {
  SUPPORTED_LANGUAGE_IDS,
  TEXT_FILE_EXTENSIONS,
  DEFAULT_EXCLUDE_GLOB,
  DEFAULT_MARKERS,
  SUPPORT_MARKERS,
  RESPONSE_MARKERS,
  ANNOTATION_MARKERS,
  HEADING_LEVELS,
  THEOREM_LIKE_ENVS,
  QUOTE_ENVS,
  CITE_REGEX,
  REF_REGEX,
  LABEL_REGEX,
  HEADING_REGEX,
  MARKDOWN_HEADING_REGEX,
  MARKDOWN_LIKE_HEADING_REGEX,
  MARKDOWN_HEADING_LEVELS,
  escapeRegex,
  normalizeCode,
  isSupportedDocument,
  getConfig,
  getConfiguredMarkers,
  buildMarkerRegexes,
  preferredCitationCommandForProfile,
  countWords,
  getQueryText,
  matchesExcludePattern,
  toTitleCase
};
