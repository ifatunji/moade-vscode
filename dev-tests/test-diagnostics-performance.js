#!/usr/bin/env node
"use strict";

/**
 * Regression coverage for lazy workspace indexes, incremental cache updates,
 * and per-document diagnostic scheduling. It stubs vscode so it runs without
 * an Extension Development Host:
 *   node dev-tests/test-diagnostics-performance.js
 */

const assert = require("assert");
const Module = require("module");
const path = require("path");

class Uri {
  constructor(fsPath) { this.fsPath = fsPath; }
  static file(fsPath) { return new Uri(fsPath); }
  toString() { return `file://${this.fsPath}`; }
}

class Position {
  constructor(line, character) { this.line = line; this.character = character; }
}

class Range {
  constructor(start, end) { this.start = start; this.end = end; }
}

class Location {
  constructor(uri, range) { this.uri = uri; this.range = range; }
}

class Diagnostic {
  constructor(range, message, severity) {
    this.range = range;
    this.message = message;
    this.severity = severity;
  }
}

const documents = new Map();
const openCounts = new Map();
let findFileCalls = 0;
const configuration = {
  enableDiagnostics: true,
  enableTerminologyDiagnostics: true,
  diagnosticsExclude: [],
  styleProfile: "apa",
  maxHedgesPerParagraph: 3,
  maxQuoteWords: 80,
  markers: undefined
};

function makeDocument(fixturePath, text, languageId = "markdown") {
  // Use one native path for fileName, uri.fsPath, document lookup and open counts.
  const fileName = path.normalize(fixturePath);
  const uri = Uri.file(fileName);
  const document = {
    fileName,
    uri,
    languageId,
    isUntitled: false,
    version: 1,
    get lineCount() { return this.getText().split(/\n/).length; },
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
      const start = this.offsetAt(new Position(line, 0));
      return {
        text: lines[line],
        range: new Range(new Position(line, 0), new Position(line, lines[line].length)),
        rangeIncludingLineBreak: new Range(new Position(line, 0), this.positionAt(start + lines[line].length + 1))
      };
    },
    text
  };
  documents.set(fileName, document);
  return document;
}

function updateDocument(document, text) {
  document.text = text;
  document.version++;
}

function extensionFromFindGlob(glob) {
  const marker = "**/*";
  return glob.startsWith(marker) ? glob.slice(marker.length) : "";
}

const vscodeStub = {
  Uri,
  Position,
  Range,
  Location,
  Diagnostic,
  DiagnosticSeverity: { Error: 0, Warning: 1, Information: 2, Hint: 3 },
  workspace: {
    async findFiles(glob) {
      findFileCalls++;
      const extension = extensionFromFindGlob(glob);
      return [...documents.values()]
        .filter((document) => document.fileName.endsWith(extension))
        .map((document) => document.uri);
    },
    async openTextDocument(uri) {
      const fileName = uri.fsPath;
      openCounts.set(fileName, (openCounts.get(fileName) || 0) + 1);
      const document = documents.get(fileName);
      if (!document) throw new Error(`No fixture for ${fileName}`);
      return document;
    },
    getConfiguration() {
      return {
        get(key, fallback) {
          return Object.prototype.hasOwnProperty.call(configuration, key)
            ? configuration[key]
            : fallback;
        }
      };
    }
  }
};

const originalLoad = Module._load;
Module._load = function patchedLoad(request, parent, isMain) {
  if (request === "vscode") return vscodeStub;
  return originalLoad.call(this, request, parent, isMain);
};

const extensionRoot = path.resolve(__dirname, "..");
const cache = require(path.join(extensionRoot, "src", "cache"));
const diagnostics = require(path.join(extensionRoot, "src", "diagnostics"));
const { buildMarkerRegexes, DEFAULT_MARKERS } = require(path.join(extensionRoot, "src", "config"));
const markerRegexes = buildMarkerRegexes(DEFAULT_MARKERS);

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitFor(predicate, description) {
  const deadline = Date.now() + 500;
  while (Date.now() < deadline) {
    if (predicate()) return;
    await sleep(2);
  }
  throw new Error(`Timed out waiting for ${description}`);
}

function opensSince(snapshot, fileName) {
  return (openCounts.get(fileName) || 0) - (snapshot.get(fileName) || 0);
}

async function run() {
  const bib = makeDocument("/workspace/refs.bib", "@article{known, title={Known}}", "plaintext");
  const first = makeDocument("/workspace/first.tex", "\\label{first}", "latex");
  // A redundant segment exercises the same normalized save lookup on POSIX.
  const second = makeDocument("/workspace/./second.tex", "\\label{second}", "latex");
  assert.strictEqual(second.uri.fsPath, path.join(path.sep, "workspace", "second.tex"), "fixture URI uses the native path");
  const plain = makeDocument("/workspace/plain.md", "Hi.");
  const citation = makeDocument("/workspace/citation.tex", "\\cite{known}", "latex");

  // Plain prose should not eagerly enumerate three workspace-wide indexes.
  await diagnostics.computeDiagnostics(plain, markerRegexes);
  assert.strictEqual(findFileCalls, 0, "plain prose must not enumerate workspace indexes");

  // A citation needs the bibliography index, but not labels or terminology.
  await diagnostics.computeDiagnostics(citation, markerRegexes);
  assert.strictEqual(openCounts.get(bib.fileName), 1, "citation opens the bibliography once");
  assert.strictEqual(openCounts.get(first.fileName) || 0, 0, "citation does not build a label index");
  console.log("  OK: diagnostics build indexes only for active document features");

  const labels = await cache.getWorkspaceLabelIndex();
  assert(labels.byLabel.has("first") && labels.byLabel.has("second"), "initial label index includes both labels");
  const beforeIncremental = new Map(openCounts);
  updateDocument(second, "\\label{updated}");
  cache.invalidateCachesForPath(second.fileName);
  cache.clearCachePromises();
  const updated = await cache.getWorkspaceLabelIndex();
  assert(updated.byLabel.has("first"), "unchanged label remains indexed");
  assert(updated.byLabel.has("updated"), "saved label update is indexed");
  assert.strictEqual(updated.byLabel.get("updated")[0].uri.fsPath, second.fileName, "updated label belongs to the saved document");
  assert(!updated.byLabel.has("second"), "stale label is removed");
  assert.strictEqual(opensSince(beforeIncremental, second.fileName), 1, "incremental update reopens only the saved file");
  assert.strictEqual(opensSince(beforeIncremental, first.fileName), 0, "incremental update avoids unchanged files");
  assert.deepStrictEqual(
    [...openCounts.keys()].filter((name) => opensSince(beforeIncremental, name) > 0),
    [second.fileName],
    "no other workspace document was reopened"
  );
  console.log("  OK: saved-file invalidation updates an initialized index incrementally");

  const scheduled = makeDocument("/workspace/scheduled.md", "Diagnostic scheduling fixture.");
  let runs = 0;
  let releaseFirstRun;
  const runDiagnostics = () => {
    runs++;
    return runs === 1 ? new Promise((resolve) => { releaseFirstRun = resolve; }) : Promise.resolve();
  };
  diagnostics.scheduleDiagnostics(scheduled, runDiagnostics, 1);
  await waitFor(() => runs === 1, "first diagnostic run");
  diagnostics.scheduleDiagnostics(scheduled, runDiagnostics, 1);
  await sleep(10);
  assert.strictEqual(runs, 1, "a new request waits for the active run instead of overlapping it");
  releaseFirstRun();
  await waitFor(() => runs === 2, "coalesced follow-up diagnostic run");

  let cancelledRuns = 0;
  diagnostics.scheduleDiagnostics(scheduled, () => { cancelledRuns++; }, 25);
  diagnostics.clearScheduledDiagnostics(scheduled);
  await sleep(35);
  assert.strictEqual(cancelledRuns, 0, "clearing a scheduled document cancels its pending timer");
  console.log("  OK: per-document diagnostic scheduling coalesces and cancels correctly");

  console.log("[test] PASS: diagnostics performance regression suite completed successfully.");
}

run().catch((err) => {
  console.error("[test] FAIL: diagnostics performance regression suite failed:");
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
