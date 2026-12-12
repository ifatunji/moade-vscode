#!/usr/bin/env node
"use strict";

/**
 * Smoke-test Moade diagnostics + completions against the tracked fixture
 *   dev-tests/fixtures/moade-syntax-smoke.moade
 *
 * Stubs the vscode module so this runs outside the extension host:
 *   node dev-tests/test-language-features-smoke.js
 */

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const Module = require("module");
const os = require("os");

const extensionRoot = path.resolve(__dirname, "..");
const fixturePath = path.join(__dirname, "fixtures", "moade-syntax-smoke.moade");
const text = fs.readFileSync(fixturePath, "utf8");

class Uri {
  constructor(fsPath) {
    this.fsPath = fsPath;
    this.scheme = "file";
  }
  static file(fsPath) {
    return new Uri(fsPath);
  }
  toString() {
    return `file://${this.fsPath}`;
  }
}

class Position {
  constructor(line, character) {
    this.line = line;
    this.character = character;
  }
}

class Range {
  constructor(start, end) {
    this.start = start;
    this.end = end;
  }
}

class Location {
  constructor(uri, range) {
    this.uri = uri;
    this.range = range;
  }
}

class Diagnostic {
  constructor(range, message, severity) {
    this.range = range;
    this.message = message;
    this.severity = severity;
  }
}

class CompletionItem {
  constructor(label, kind) {
    this.label = label;
    this.kind = kind;
  }
}

class CodeAction {
  constructor(title, kind) {
    this.title = title;
    this.kind = kind;
    this.diagnostics = [];
    this.edit = null;
    this.isPreferred = false;
  }
}

class WorkspaceEdit {
  constructor() {
    this._ops = [];
  }
  insert(uri, pos, value) {
    this._ops.push({ type: "insert", uri, pos, value });
  }
  replace(uri, range, value) {
    this._ops.push({ type: "replace", uri, range, value });
  }
}

const configuration = {
  enableDiagnostics: true,
  enableTerminologyDiagnostics: true,
  diagnosticsExclude: [],
  styleProfile: "apa",
  maxHedgesPerParagraph: 3,
  maxQuoteWords: 80,
  markers: undefined,
  departmentCitationCommand: "cite"
};

function makeDocument(fileName, body, languageId = "moade") {
  return {
    fileName,
    uri: Uri.file(fileName),
    languageId,
    isUntitled: false,
    version: 1,
    get lineCount() {
      return this.getText().split(/\n/).length;
    },
    getText(range) {
      if (!range) return this.text;
      return this.text.slice(this.offsetAt(range.start), this.offsetAt(range.end));
    },
    positionAt(offset) {
      const bounded = Math.max(0, Math.min(offset, this.text.length));
      const before = this.text.slice(0, bounded).split(/\n/);
      return new Position(before.length - 1, before[before.length - 1].length);
    },
    offsetAt(position) {
      const lines = this.text.split(/\n/);
      const line = Math.max(0, Math.min(position.line, lines.length - 1));
      const character = Math.max(0, Math.min(position.character, lines[line].length));
      let offset = character;
      for (let i = 0; i < line; i++) offset += lines[i].length + 1;
      return offset;
    },
    lineAt(lineNumber) {
      const lines = this.text.split(/\n/);
      const line = Math.max(0, Math.min(lineNumber, lines.length - 1));
      return {
        text: lines[line],
        range: new Range(new Position(line, 0), new Position(line, lines[line].length)),
        lineNumber: line
      };
    },
    text: body
  };
}

const documents = new Map();
const vscodeStub = {
  Uri,
  Position,
  Range,
  Location,
  Diagnostic,
  CompletionItem,
  CodeAction,
  WorkspaceEdit,
  DiagnosticSeverity: { Error: 0, Warning: 1, Information: 2, Hint: 3 },
  CompletionItemKind: { Keyword: 14, Reference: 18, Text: 1 },
  CodeActionKind: { QuickFix: { value: "quickfix" } },
  window: {
    showInformationMessage() {},
    showErrorMessage() {},
    showWarningMessage() {}
  },
  workspace: {
    async findFiles() {
      // Isolated fixture: no workspace bib/labels.
      return [];
    },
    async openTextDocument(uri) {
      const doc = documents.get(uri.fsPath);
      if (!doc) throw new Error(`no doc ${uri.fsPath}`);
      return doc;
    },
    getConfiguration() {
      return {
        get(key, fallback) {
          return Object.prototype.hasOwnProperty.call(configuration, key)
            ? configuration[key]
            : fallback;
        }
      };
    },
    textDocuments: []
  }
};

const originalLoad = Module._load;
Module._load = function patchedLoad(request, parent, isMain) {
  if (request === "vscode") return vscodeStub;
  return originalLoad.call(this, request, parent, isMain);
};

const { buildMarkerRegexes, DEFAULT_MARKERS } = require(path.join(extensionRoot, "src", "config"));
const diagnostics = require(path.join(extensionRoot, "src", "diagnostics"));
const completions = require(path.join(extensionRoot, "src", "completions"));
const markerRegexes = buildMarkerRegexes(DEFAULT_MARKERS);

async function main() {
  const doc = makeDocument(fixturePath, text, "moade");
  documents.set(fixturePath, doc);
  vscodeStub.workspace.textDocuments = [doc];

  const diags = await diagnostics.computeDiagnostics(doc, markerRegexes);
  const byCode = {};
  for (const d of diags) {
    const code = d.code || "(none)";
    byCode[code] = (byCode[code] || 0) + 1;
  }

  const unresolvedCites = diags.filter((d) => d.code === "moade.unresolvedCitation");
  const unresolvedRefs = diags.filter((d) => d.code === "moade.unresolvedReference");
  assert(unresolvedCites.length >= 1, "expected unresolved citation diagnostics");
  assert(unresolvedRefs.length >= 1, "expected unresolved reference diagnostics");
  assert(diags.every((d) => d.source === "moade"), "diagnostics must source moade");

  const markerLine = "% @";
  const markerDoc = makeDocument(`${fixturePath}.marker`, `${text}\n${markerLine}`, "moade");
  const markerItems = await completions.provideCompletionItems(
    markerDoc,
    new Position(markerDoc.lineCount - 1, markerLine.length)
  );
  assert(Array.isArray(markerItems) && markerItems.length > 0, "marker completions required");
  assert(markerItems.some((i) => i.label === "claim"), "claim marker completion required");
  assert(markerItems.every((i) => i.detail === "Moade marker"), "marker completion detail");

  const citeLine = "See \\parencite{";
  const citeDoc = makeDocument(`${fixturePath}.cite`, `${text}\n${citeLine}`, "moade");
  const citeItems = await completions.provideCompletionItems(
    citeDoc,
    new Position(citeDoc.lineCount - 1, citeLine.length)
  );
  assert(Array.isArray(citeItems), "citation completion must return an array");

  const refLine = "See \\ref{";
  const refDoc = makeDocument(`${fixturePath}.ref`, `${text}\n${refLine}`, "moade");
  const refItems = await completions.provideCompletionItems(
    refDoc,
    new Position(refDoc.lineCount - 1, refLine.length)
  );
  assert(Array.isArray(refItems), "reference completion must return an array");

  const lines = text.split(/\n/);
  const citeKeyLine = lines.findIndex((line) => line.includes("\\parencite{author2024}"));
  assert(citeKeyLine >= 0, "expected author2024 citation line");
  const citeKey = completions.getCitationKeyAtPosition(
    doc,
    new Position(citeKeyLine, lines[citeKeyLine].indexOf("author2024") + 3)
  );
  assert.strictEqual(citeKey, "author2024");

  const refKeyLine = lines.findIndex((line) => line.includes("\\eqref{eq:fe}"));
  assert(refKeyLine >= 0, "expected eqref line");
  const refKey = completions.getReferenceKeyAtPosition(
    doc,
    new Position(refKeyLine, lines[refKeyLine].indexOf("eq:fe") + 2)
  );
  assert.strictEqual(refKey, "eq:fe");

  const snippets = JSON.parse(
    fs.readFileSync(path.join(extensionRoot, "snippets", "moade.code-snippets"), "utf8")
  );
  assert(snippets["Moade Marker Block"], "mblock snippet present");

  const installed = path.join(os.homedir(), ".cursor/extensions/ifatunji.moade-0.1.0");
  if (fs.existsSync(installed)) {
    for (const rel of [
      "src/diagnostics.js",
      "src/completions.js",
      "syntaxes/moade.tmLanguage.json",
      "snippets/moade.code-snippets"
    ]) {
      assert(fs.existsSync(path.join(installed, rel)), `installed missing ${rel}`);
    }
  }

  console.log("language features smoke: OK");
  console.log(
    `  diagnostics=${diags.length} unresolvedCites=${unresolvedCites.length} unresolvedRefs=${unresolvedRefs.length}`
  );
  console.log(`  markerCompletions=${markerItems.length}`);
  console.log(`  codes=${JSON.stringify(byCode)}`);
}

main().catch((err) => {
  console.error("language features smoke: FAIL");
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
