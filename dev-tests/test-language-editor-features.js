#!/usr/bin/env node
"use strict";

/**
 * Comprehensive regression suite covering Moade Language Editor features 1-5:
 *   1. Drafting Mode (global + .d auto-mute + external state snapshot/restore)
 *      & multi-level on-demand grammar checking
 *   2. Quick Fix low-latency timeout guard, narrowest-range sorting,
 *      Command + CodeAction handling, and expanded Moade quick fixes
 *   4. Fractal outlining & writing engine (tree parsing, rollups, balance
 *      metrics, skeletons, expansion, scale zoom, promote/demote)
 *   5. Sync Now & path hygiene auditor + Dropbox canvas-pull guard +
 *      manifest/extension command registration parity
 *
 * Runs standalone without an Extension Development Host:
 *   node dev-tests/test-language-editor-features.js
 */

const assert = require("assert");
const fs = require("fs");
const Module = require("module");
const os = require("os");
const path = require("path");

class Uri {
  constructor(fsPath) {
    this.fsPath = fsPath;
    this.scheme = "file";
  }
  static file(fsPath) { return new Uri(fsPath); }
  toString() { return `file://${this.fsPath}`; }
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
  contains(pos) {
    if (pos.line < this.start.line || pos.line > this.end.line) return false;
    if (pos.line === this.start.line && pos.character < this.start.character) return false;
    if (pos.line === this.end.line && pos.character > this.end.character) return false;
    return true;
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
  constructor() { this._ops = []; }
  insert(uri, pos, value) { this._ops.push({ type: "insert", uri, pos, value }); }
  replace(uri, range, value) { this._ops.push({ type: "replace", uri, range, value }); }
}

class EventEmitter {
  constructor() {
    this._listeners = [];
    this.event = (listener) => {
      this._listeners.push(listener);
      return { dispose: () => { this._listeners = this._listeners.filter((l) => l !== listener); } };
    };
  }
  fire(val) {
    for (const l of [...this._listeners]) l(val);
  }
  dispose() {
    this._listeners = [];
  }
}

class TreeItem {
  constructor(label, collapsibleState) {
    this.label = label;
    this.collapsibleState = collapsibleState;
  }
}

const configStore = {
  moade: {
    enableDiagnostics: true,
    enableTerminologyDiagnostics: true,
    diagnosticsExclude: [],
    styleProfile: "apa",
    maxHedgesPerParagraph: 3,
    maxQuoteWords: 80,
    draftingMode: false,
    "drafting.muteLatexErrors": true,
    "drafting.muteWritingDiagnostics": true,
    "drafting.muteSpellingAndGrammar": true,
    "drafting.autoMuteExtensions": [".d"],
    "grammar.maxSentenceWords": 30,
    "quickFix.externalProviderTimeoutMs": 120,
    "canvas.pullDestination": "",
  },
  cSpell: { enabled: true },
  ltex: { enabled: ["latex", "markdown"] },
};

const installedExtensions = new Set([
  "streetsidesoftware.code-spell-checker",
  "neo-ltex.ltex",
]);

let executedCommands = [];
let mockCodeActionProvider = async () => [];
let mockWarningChoice = undefined;
let shownWarnings = [];
let shownErrors = [];
let appliedEdits = [];
let findFileGlobs = [];
let createdTreeViews = [];
let textChangeListeners = [];

function makeDocument(fileName, text, languageId = "moade") {
  return {
    fileName,
    uri: Uri.file(fileName),
    languageId,
    isUntitled: false,
    version: 1,
    text,
    get lineCount() { return this.text.split(/\n/).length; },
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
        lineNumber: line,
      };
    },
  };
}

const vscodeStub = {
  Uri,
  Position,
  Range,
  Location,
  Diagnostic,
  CodeAction,
  WorkspaceEdit,
  EventEmitter,
  TreeItem,
  TreeItemCollapsibleState: { None: 0, Collapsed: 1, Expanded: 2 },
  DiagnosticSeverity: { Error: 0, Warning: 1, Information: 2, Hint: 3 },
  CodeActionKind: { QuickFix: { value: "quickfix" } },
  ConfigurationTarget: { Global: 1 },
  StatusBarAlignment: { Left: 1, Right: 2 },
  ViewColumn: { Beside: 2 },
  extensions: {
    getExtension(id) { return installedExtensions.has(id) ? { id } : undefined; },
  },
  languages: {
    createDiagnosticCollection(name) {
      const map = new Map();
      return {
        name,
        set(uri, diags) { map.set(uri.toString(), diags); },
        delete(uri) { map.delete(uri.toString()); },
        clear() { map.clear(); },
        get(uri) { return map.get(uri.toString()) || []; },
        dispose() {},
      };
    },
    getDiagnostics() { return []; },
  },
  commands: {
    async executeCommand(cmd, ...args) {
      executedCommands.push({ cmd, args });
      if (cmd === "vscode.executeCodeActionProvider") {
        return mockCodeActionProvider(...args);
      }
      return undefined;
    },
    async getCommands() { return []; },
  },
  window: {
    activeTextEditor: null,
    showInformationMessage() {},
    async showWarningMessage(msg) {
      shownWarnings.push(msg);
      return mockWarningChoice;
    },
    showErrorMessage(msg) { shownErrors.push(msg); },
    createOutputChannel() {
      return { clear() {}, appendLine() {}, show() {}, dispose() {} };
    },
    createStatusBarItem() {
      return { text: "", tooltip: "", command: "", show() {}, hide() {}, dispose() {} };
    },
    onDidChangeActiveTextEditor() { return { dispose() {} }; },
    registerTreeDataProvider() { return { dispose() {} }; },
    createTreeView(id, opts) {
      const visEmitter = new EventEmitter();
      const view = {
        id,
        opts,
        visible: false,
        onDidChangeVisibility: visEmitter.event,
        _setVisible(v) {
          this.visible = !!v;
          visEmitter.fire({ visible: this.visible });
        },
        dispose() { visEmitter.dispose(); },
      };
      createdTreeViews.push(view);
      return view;
    },
  },
  workspace: {
    textDocuments: [],
    async findFiles(glob) { findFileGlobs.push(glob); return []; },
    async openTextDocument() { throw new Error("unexpected openTextDocument"); },
    async applyEdit(edit) { appliedEdits.push(edit); return true; },
    onDidChangeConfiguration() { return { dispose() {} }; },
    onDidCloseTextDocument() { return { dispose() {} }; },
    onDidSaveTextDocument() { return { dispose() {} }; },
    onDidChangeTextDocument(listener) {
      textChangeListeners.push(listener);
      return { dispose: () => { textChangeListeners = textChangeListeners.filter((l) => l !== listener); } };
    },
    getConfiguration(section = "moade") {
      const bucket = configStore[section] || (configStore[section] = {});
      return {
        get(key, fallback) {
          return Object.prototype.hasOwnProperty.call(bucket, key) ? bucket[key] : fallback;
        },
        async update(key, value) {
          if (value === undefined) delete bucket[key];
          else bucket[key] = value;
        },
      };
    },
  },
};

const originalLoad = Module._load;
Module._load = function patchedLoad(request, parent, isMain) {
  if (request === "vscode") return vscodeStub;
  return originalLoad.call(this, request, parent, isMain);
};

const extensionRoot = path.resolve(__dirname, "..");
const { buildMarkerRegexes, DEFAULT_MARKERS } = require(path.join(extensionRoot, "src", "config"));
const { workspaceCache } = require(path.join(extensionRoot, "src", "cache"));
const draftingMode = require(path.join(extensionRoot, "src", "drafting-mode"));
const diagnostics = require(path.join(extensionRoot, "src", "diagnostics"));
const grammarCheck = require(path.join(extensionRoot, "src", "grammar-check"));
const completions = require(path.join(extensionRoot, "src", "completions"));
const quickFix = require(path.join(extensionRoot, "src", "quick-fix"));
const fractalOutline = require(path.join(extensionRoot, "src", "fractal-outline"));
const syncNow = require(path.join(extensionRoot, "src", "sync-now"));
const canvasPull = require(path.join(extensionRoot, "src", "canvas-pull"));
const zotClient = require(path.join(extensionRoot, "src", "zot-client"));
const researchTools = require(path.join(extensionRoot, "src", "research-tools"));

const markerRegexes = buildMarkerRegexes(DEFAULT_MARKERS);

async function testItem1DraftingAndGrammar() {
  // 1A: `.d` auto-muted draft file mutes LaTeX errors while keeping prose checks
  configStore.moade.draftingMode = false;
  findFileGlobs = [];
  const draftDoc = makeDocument(
    "/workspace/chapter.d",
    "% @claim\nAdditionally, the utilization of \\parencite{missing2024} and \\ref{sec:none} is noted.\n",
    "moade"
  );
  const draftDiags = await diagnostics.computeDiagnostics(draftDoc, markerRegexes);
  assert(
    !findFileGlobs.some((g) => g.includes(".bib")),
    ".d draft file must not scan workspace .bib files"
  );
  assert(
    !draftDiags.some((d) => d.code === "moade.unresolvedCitation" || d.code === "moade.unresolvedReference"),
    ".d draft file must mute LaTeX citation/reference errors"
  );
  assert(
    draftDiags.some((d) => d.code === "moade.nominalization"),
    ".d draft file preserves prose checks when global drafting mode is off"
  );

  // 1B: Global Drafting Mode mutes all live diagnostics and performs zero workspace scans
  configStore.moade.draftingMode = true;
  findFileGlobs = [];
  const texDoc = makeDocument(
    "/workspace/chapter.tex",
    "Additionally, the utilization of \\parencite{missing2024} was noted.",
    "latex"
  );
  const mutedDiags = await diagnostics.computeDiagnostics(texDoc, markerRegexes);
  assert.strictEqual(mutedDiags.length, 0, "global Drafting Mode must mute live diagnostics");
  assert.strictEqual(findFileGlobs.length, 0, "global Drafting Mode must not scan workspace indexes");

  // 1C: External cSpell / LTeX state snapshot, idempotent double-enable, and orphaned restore
  const stateMap = new Map();
  const fakeContext = {
    globalState: {
      get: (k) => stateMap.get(k),
      update: async (k, v) => { if (v === undefined) stateMap.delete(k); else stateMap.set(k, v); },
    },
  };
  configStore.cSpell.enabled = true;
  configStore.ltex.enabled = ["latex", "markdown"];
  await draftingMode.applyExternalDraftingMute(true, fakeContext);
  assert.strictEqual(configStore.cSpell.enabled, false, "Drafting Mode mutes cSpell");
  assert.deepStrictEqual(configStore.ltex.enabled, [], "Drafting Mode mutes array-schema ltex");
  // Second enable call must NOT clobber the original pre-mute snapshot
  await draftingMode.applyExternalDraftingMute(true, fakeContext);
  await draftingMode.applyExternalDraftingMute(false, fakeContext);
  assert.strictEqual(configStore.cSpell.enabled, true, "Exiting Drafting Mode restores original cSpell after double-mute");
  assert.deepStrictEqual(configStore.ltex.enabled, ["latex", "markdown"], "Exiting Drafting Mode restores original ltex array");

  // Orphaned snapshot recovery on startup when draftingMode === false
  configStore.moade.draftingMode = true;
  configStore.cSpell.enabled = true;
  configStore.ltex.enabled = ["latex", "markdown"];
  await draftingMode.applyExternalDraftingMute(true, fakeContext);
  assert.strictEqual(stateMap.size, 1, "mute stores external state snapshot");
  // Simulate abnormal exit / external toggle back to false leaving snapshot behind
  configStore.moade.draftingMode = false;
  shownWarnings = [];
  mockWarningChoice = "Restore Settings";
  const recovered = await draftingMode.checkOrphanedDraftingSnapshot(fakeContext);
  assert.strictEqual(recovered, true, "checkOrphanedDraftingSnapshot restores orphaned snapshot");
  assert.strictEqual(configStore.cSpell.enabled, true, "orphaned recovery restores cSpell");
  assert.deepStrictEqual(configStore.ltex.enabled, ["latex", "markdown"], "orphaned recovery restores ltex");
  assert.strictEqual(stateMap.size, 0, "orphaned snapshot cleared after restore");
  mockWarningChoice = undefined;
  configStore.moade.draftingMode = true;

  // 1D: Multi-level on-demand grammar works EVEN WHILE global Drafting Mode is ON
  const grammarDoc = makeDocument(
    "/workspace/draft.moade",
    [
      "# Introduction",
      "The the study uses a apple and an book in order to examine a university for an hour and an NIH grant , with  double spaces.Next sentence.",
      "This is a deliberately extended academic sentence containing many nested clauses and qualifying phrases designed specifically so that its overall length comfortably exceeds the thirty word sentence threshold configured for this regression test.",
      "Unclosed (parenthesis here.",
    ].join("\n"),
    "moade"
  );

  const surface = await grammarCheck.evaluateOnDemandGrammar(grammarDoc, { scope: "document", level: "surface" });
  const surfaceCodes = new Set(surface.diagnostics.map((d) => d.code));
  assert(surfaceCodes.has("moade.grammar.repeatedWord"), "detects repeated word");
  assert(surfaceCodes.has("moade.grammar.spaceBeforePunctuation"), "detects space before punctuation");
  assert(surfaceCodes.has("moade.grammar.doubleSpace"), "detects double space");
  assert(surfaceCodes.has("moade.grammar.missingSpaceAfterPeriod"), "detects missing space after period");
  assert(surfaceCodes.has("moade.grammar.articleAgreement"), "detects a/an agreement");
  assert(surfaceCodes.has("moade.grammar.unbalancedDelimiter"), "detects unbalanced parenthesis");
  // Ensure exceptions ("a university", "an hour", "an NIH") were NOT flagged
  const articleMessages = surface.diagnostics
    .filter((d) => d.code === "moade.grammar.articleAgreement")
    .map((d) => d.message);
  assert(articleMessages.some((m) => m.includes("an apple")), "flags 'a apple'");
  assert(articleMessages.some((m) => m.includes("a book")), "flags 'an book'");
  assert(!articleMessages.some((m) => m.includes("university")), "does not flag 'a university'");
  assert(!articleMessages.some((m) => m.includes("hour")), "does not flag 'an hour'");
  assert(!articleMessages.some((m) => m.includes("NIH")), "does not flag 'an NIH'");

  const prose = await grammarCheck.evaluateOnDemandGrammar(grammarDoc, { scope: "document", level: "prose" });
  const proseCodes = new Set(prose.diagnostics.map((d) => d.code));
  assert(proseCodes.has("moade.grammar.wordiness"), "prose level detects wordiness ('in order to')");
  assert(proseCodes.has("moade.grammar.longSentence"), "prose level detects long sentences");

  // Scope test: sentence scope isolates single line/sentence
  const sentenceRes = await grammarCheck.evaluateOnDemandGrammar(grammarDoc, {
    scope: "sentence",
    level: "surface",
    selection: { isEmpty: true, active: new Position(3, 4) },
  });
  assert(
    sentenceRes.diagnostics.every((d) => d.range.start.line === 3),
    "sentence scope stays confined to the active sentence"
  );

  configStore.moade.draftingMode = false;
  console.log("  OK: Item 1 (Drafting Mode + .d auto-mute + multi-level on-demand grammar)");
}

async function testItem2QuickFix() {
  // 2A: Narrowest-range sorting beats paragraph-wide diagnostics
  const wideDiag = new Diagnostic(new Range(new Position(0, 0), new Position(4, 20)), "Paragraph hedge", 2);
  const narrowDiag = new Diagnostic(new Range(new Position(1, 5), new Position(1, 12)), "Repeated word", 1);
  const sorted = quickFix.findDiagnosticsAtOrNearCursor([wideDiag, narrowDiag], new Position(1, 7));
  assert.strictEqual(sorted[0], narrowDiag, "narrowest diagnostic must come first");

  // Same-line fallback when cursor sits adjacent to a diagnostic
  const nearSorted = quickFix.findDiagnosticsAtOrNearCursor([narrowDiag], new Position(1, 15));
  assert.strictEqual(nearSorted.length, 1, "same-line proximity finds adjacent diagnostic");

  // 2B: Hung external provider times out promptly instead of stalling Cmd+.
  mockCodeActionProvider = () => new Promise(() => {}); // hangs forever
  const t0 = Date.now();
  const res = await quickFix.fetchExternalCodeActionsWithTimeout(
    Uri.file("/workspace/test.tex"),
    narrowDiag.range,
    80
  );
  const elapsed = Date.now() - t0;
  assert.strictEqual(res.timedOut, true, "hung external provider must time out");
  assert(elapsed < 400, `timeout guard took too long (${elapsed}ms)`);

  // 2C: Handles both CodeAction and raw Command objects safely
  const rawCommand = { title: "Add word to dictionary", command: "cSpell.addWord", arguments: ["ethnoracial"] };
  const untypedAction = { title: "Quick rewrite", edit: new WorkspaceEdit() };
  const refactorAction = { title: "Extract method", kind: { value: "refactor.extract" } };
  assert.strictEqual(quickFix.isQuickFixAction(rawCommand), true, "accepts raw Command");
  assert.strictEqual(quickFix.isQuickFixAction(untypedAction), true, "accepts untyped CodeAction with edit");
  assert.strictEqual(quickFix.isQuickFixAction(refactorAction), false, "filters out non-quickfix refactor");

  executedCommands = [];
  appliedEdits = [];
  await quickFix.applySelectedAction(rawCommand);
  assert.strictEqual(executedCommands[0].cmd, "cSpell.addWord", "executes raw Command string safely");

  // 2D: Expanded Moade code actions across Markdown headings, duplicate cite keys, nominalizations, grammar
  const fixDoc = makeDocument(
    "/workspace/fix.moade",
    [
      "## the problem of racial stratification",
      "See \\parencite{smith2020, smith2020} for the utilization of the the term.",
      "Also, \"direct quote text here\" \\parencite{smith2020}.",
    ].join("\n"),
    "moade"
  );
  const mdHeadingDiag = new Diagnostic(new Range(new Position(0, 3), new Position(0, 39)), "Heading can be normalized", 2);
  mdHeadingDiag.code = "moade.headingNormalization";
  const dupKeyDiag = new Diagnostic(new Range(new Position(1, 26), new Position(1, 35)), "Duplicate citation key", 1);
  dupKeyDiag.code = "moade.duplicateCitationKey";
  const nomDiag = new Diagnostic(new Range(new Position(1, 41), new Position(1, 59)), "Nominalization", 2);
  nomDiag.code = "moade.nominalization";
  const repDiag = new Diagnostic(new Range(new Position(1, 60), new Position(1, 67)), "Repeated word 'the'.", 1);
  repDiag.code = "moade.grammar.repeatedWord";
  const pageDiag = new Diagnostic(new Range(new Position(2, 6), new Position(2, 30)), "Direct quote needs page", 2);
  pageDiag.code = "moade.quoteNeedsPageNumber";

  const actions = completions.createCodeActions(fixDoc, {
    diagnostics: [mdHeadingDiag, dupKeyDiag, nomDiag, repDiag, pageDiag],
  });
  const titles = actions.map((a) => a.title);
  assert(titles.some((t) => t.includes("The Problem of Racial Stratification")), "normalizes Markdown headings");
  assert(titles.some((t) => t.includes("Remove duplicate citation key")), "removes duplicate citation key");
  assert(titles.some((t) => t.includes("using")), "fixes nominalization ('the utilization of' -> 'using')");
  assert(titles.some((t) => t.includes("Remove repeated word")), "fixes repeated word");
  assert(titles.some((t) => t.includes("[p. ]")), "adds page locator placeholder");

  // 2E: W3 hardening — fuzzy .bib citekey Quick Fixes, prefilled Zotero search arg,
  // weak-transition sentence-start capitalization, and overlapping external range selection
  const prevBibData = workspaceCache.bib.data;
  workspaceCache.bib.data = {
    keys: new Set(["ifatunji2024", "omi2014", "bonillasilva2011"]),
  };
  try {
    assert.deepStrictEqual(
      completions.findNearestBibKeys("ifatunij2024", workspaceCache.bib.data.keys, 3),
      ["ifatunji2024"],
      "findNearestBibKeys finds transposed citekey synchronously"
    );

    const w3Doc = makeDocument(
      "/workspace/w3fix.tex",
      [
        "See \\parencite{ifatunij2024} for evidence.",
        "It should be noted that stratification persists.",
      ].join("\n"),
      "latex"
    );
    const unresDiag = new Diagnostic(new Range(new Position(0, 15), new Position(0, 27)), "Unresolved citation key", 0);
    unresDiag.code = "moade.unresolvedCitation";
    const fillerDiag = new Diagnostic(new Range(new Position(1, 0), new Position(1, 23)), "Weak transition filler", 2);
    fillerDiag.code = "moade.weakTransition";

    const w3Actions = completions.createCodeActions(w3Doc, { diagnostics: [unresDiag, fillerDiag] });
    const replaceKeyAct = w3Actions.find((a) => a.title.includes("Replace citation key with 'ifatunji2024'"));
    assert(replaceKeyAct && replaceKeyAct.isPreferred, "offers preferred fuzzy .bib citekey Quick Fix");
    const searchZotAct = w3Actions.find((a) => a.command && a.command.command === "moade.zoteroSearchZotPy");
    assert(searchZotAct && Array.isArray(searchZotAct.command.arguments) && searchZotAct.command.arguments[0] === "ifatunij2024",
      "passes unresolved key as prefill argument to moade.zoteroSearchZotPy");

    const fillerAct = w3Actions.find((a) => a.title.includes("Remove filler"));
    assert(fillerAct && fillerAct.edit && fillerAct.edit._ops.length === 1, "creates filler removal edit");
    const fillerOp = fillerAct.edit._ops[0];
    assert.strictEqual(fillerOp.value, "S", "filler deletion at sentence start capitalizes next letter");
    assert.strictEqual(fillerOp.range.end.character, 25, "filler deletion consumes trailing space + first letter");
  } finally {
    workspaceCache.bib.data = prevBibData;
  }

  // External range selection: point range when multiple diagnostics overlap cursor
  const posInside = new Position(1, 7);
  const multiExtRange = quickFix.selectExternalQueryRange([narrowDiag, wideDiag], { isEmpty: true, active: posInside });
  assert.strictEqual(multiExtRange.start.line, posInside.line);
  assert.strictEqual(multiExtRange.start.character, posInside.character);
  assert.strictEqual(multiExtRange.end.character, posInside.character,
    "multiple overlapping diagnostics query external providers at cursor point range");
  const singleExtRange = quickFix.selectExternalQueryRange([narrowDiag], { isEmpty: true, active: posInside });
  assert.strictEqual(singleExtRange, narrowDiag.range, "single diagnostic queries its exact range");

  console.log("  OK: Item 2 (Quick Fix timeout guard, sorting, Command support, expanded code actions, W3 fixes)");
}

async function testItem3ZotClientAndWorkspaceEdit() {
  // 3A: resolvePythonExecutable honors MOADE_PYTHON override
  const prevPy = process.env.MOADE_PYTHON;
  try {
    process.env.MOADE_PYTHON = "/custom/bin/python3-test";
    assert.strictEqual(zotClient.resolvePythonExecutable(), "/custom/bin/python3-test");
  } finally {
    if (prevPy === undefined) delete process.env.MOADE_PYTHON;
    else process.env.MOADE_PYTHON = prevPy;
  }

  // 3B: fuzzySearchSection pipes leading-dash text over stdin safely (no argparse crash)
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "moade-zot-w3-"));
  const tmpBib = path.join(tmpDir, "refs.bib");
  try {
    fs.writeFileSync(
      tmpBib,
      [
        "@article{ifatunji2024,",
        "  author = {Ifatunji, Mosi Adesina},",
        "  title = {Credentialing Whiteness and Corporate Boards},",
        "  journal = {American Journal of Sociology},",
        "  year = {2024},",
        "  abstract = {Credentialing mechanisms and corporate governance.}",
        "}",
      ].join("\n"),
      "utf8"
    );
    const res = await zotClient.fuzzySearchSection(
      "- Bullet starting with dash about credentialing whiteness and corporate boards\n-- Secondary bullet",
      { bibPaths: [tmpBib], noLocalDb: true, noAuth: true, limit: 5 }
    );
    assert(res && res.match_count >= 1, "fuzzySearchSection via stdin returns matches");
    assert.strictEqual(res.results[0].citekey, "ifatunji2024", "top match is ifatunji2024");
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }

  // 3C: applySingleFileReplacementsViaWorkspaceEdit builds back-to-front WorkspaceEdit
  const citeDoc = makeDocument(
    "/workspace/paper.tex",
    "See (Ifatunji 2024) and (Omi 2014).",
    "latex"
  );
  appliedEdits = [];
  const ok = await researchTools.applySingleFileReplacementsViaWorkspaceEdit(citeDoc, [
    { start: 4, end: 19, latex: "\\parencite{ifatunji2024}" },
    { start: 24, end: 34, latex: "\\parencite{omi2014}" },
  ]);
  assert.strictEqual(ok, true, "applySingleFileReplacementsViaWorkspaceEdit returns true");
  assert.strictEqual(appliedEdits.length, 1, "applies single atomic WorkspaceEdit");
  assert.strictEqual(appliedEdits[0]._ops.length, 2, "contains both replacements");
  assert.strictEqual(appliedEdits[0]._ops[0].value, "\\parencite{omi2014}", "applies back-to-front order");
  assert.strictEqual(appliedEdits[0]._ops[1].value, "\\parencite{ifatunji2024}");

  console.log("  OK: Item 3 (zot-client MOADE_PYTHON + stdin leading-dash fuzzy search + undoable WorkspaceEdit)");
}

function testItem4FractalOutline() {
  const draft = makeDocument(
    "/workspace/paper.moade",
    [
      "# Introduction",
      "<!-- @claim -->",
      "  Racial stratification operates through institutional credentials in labor markets.",
      "  ## Puzzle",
      "    <!-- @evidence -->",
      "    Prior studies establish persistent gaps \\parencite{smith2020,jones2021}.",
      "  ## Contribution",
      "    We bridge institutional theory and ethnoracial stratification.",
      "# Methods",
      "<!-- @claim -->",
      "  We estimate fixed-effects models across matched firm-worker panels.",
      "# Discussion",
      "  Short placeholder.",
    ].join("\n"),
    "moade"
  );

  const outline = fractalOutline.buildFractalOutline(draft, markerRegexes);
  assert.strictEqual(outline.roots.length, 3, "parses 3 top-level Scale 1 sections");
  assert.strictEqual(outline.roots[0].children.length, 2, "Introduction has 2 Scale 2 children");
  assert.strictEqual(outline.roots[0].children[0].scale, 2, "child has Scale 2");
  assert.strictEqual(outline.roots[0].citationCount, 2, "rolls up 2 citations into parent Introduction");
  assert.strictEqual(outline.roots[0].rhetorical.claims, 1, "rolls up @claim count");
  assert.strictEqual(outline.roots[0].rhetorical.evidence, 1, "rolls up @evidence count");
  assert(outline.metrics.maxScale === 2, "computes maxScale = 2");
  assert(
    outline.metrics.imbalances.some((i) => i.kind === "unsupported_claim_branch" && i.node === "Methods"),
    "flags unsupported claim branch in Methods"
  );

  // Skeleton generation
  const skelMd = fractalOutline.generateFractalSkeleton({ title: "Test Paper", thesis: "Core thesis.", format: "markdown", depth: 2 });
  assert(skelMd.includes("# Test Paper") && skelMd.includes("### Evidence and Support"), "generates Markdown fractal skeleton");
  const skelTex = fractalOutline.generateFractalSkeleton({ title: "Test Paper", thesis: "Core thesis.", format: "latex", depth: 2 });
  assert(skelTex.includes("\\section{") && skelTex.includes("\\subsection{Core Claim}"), "generates LaTeX fractal skeleton");

  // Node expansion
  const expandSnippet = fractalOutline.buildExpansionSnippetForNode(outline.roots[1], draft);
  assert(expandSnippet.includes("## Methods — Claim") && expandSnippet.includes("<!-- @evidence -->"), "expands Markdown node one scale deeper");

  // Promote / Demote heading shifting
  assert.strictEqual(fractalOutline.shiftHeadingLine("\\section{Intro}", 1), "\\subsection{Intro}");
  assert.strictEqual(fractalOutline.shiftHeadingLine("\\subsection{Intro}", -1), "\\section{Intro}");
  assert.strictEqual(fractalOutline.shiftHeadingLine("## Methods", 1), "### Methods");
  assert.strictEqual(fractalOutline.shiftHeadingLine("### Methods", -1), "## Methods");
  assert.strictEqual(fractalOutline.shiftHeadingLine("[THE PROBLEM]", 1), "  [THE PROBLEM]");
  assert.strictEqual(fractalOutline.shiftHeadingLine("  [THE PROBLEM]", -1), "[THE PROBLEM]");

  // Zoomed Scale View & Balance Report
  const zoomS1 = fractalOutline.renderZoomedScaleView(outline, 1, draft);
  assert(zoomS1.includes("[S1] Introduction") && !zoomS1.includes("[S2] Puzzle"), "Scale 1 zoom hides Scale 2 children");
  const balanceMd = fractalOutline.renderFractalBalanceReport(outline, draft);
  assert(balanceMd.includes("Scale Distribution") && balanceMd.includes("unsupported_claim_branch"), "renders fractal balance report");

  // W3 4B: 3-level nested bottom-up rollup exactness + large document O(N) performance
  const nestedDoc = makeDocument(
    "/workspace/nested.moade",
    [
      "# Root One",
      "alpha beta",
      "## Child A",
      "gamma delta epsilon",
      "### Grandchild A1",
      "zeta eta theta iota \\parencite{a2024}",
      "## Child B",
      "kappa \\parencite{b2024}",
    ].join("\n"),
    "moade"
  );
  const nested = fractalOutline.buildFractalOutline(nestedDoc, markerRegexes);
  assert.strictEqual(nested.roots.length, 1);
  const root1 = nested.roots[0];
  assert.strictEqual(root1.ownWords, 2, "Root direct ownWords counts only non-child text");
  assert.strictEqual(root1.children[0].ownWords, 3, "Child A direct ownWords = 3");
  assert.strictEqual(root1.children[0].children[0].ownWords, 4, "Grandchild A1 direct ownWords = 4");
  assert.strictEqual(root1.children[0].totalWords, 7, "Child A totalWords = 3 + 4");
  assert.strictEqual(root1.totalWords, 10, "Root totalWords = 2 + 7 + 1 without double counting");
  assert.strictEqual(root1.citationCount, 2, "Root rolls up citations across 3 levels");

  // 2,400-line synthetic document O(N) performance regression check
  const bigLines = [];
  for (let s = 0; s < 40; s++) {
    bigLines.push(`# Section ${s}`);
    bigLines.push("<!-- @claim -->");
    for (let j = 0; j < 19; j++) bigLines.push("Institutional credentialing reproduces racialized hierarchies in organizations.");
    bigLines.push(`## Subsection ${s}.1`);
    bigLines.push("<!-- @evidence -->");
    for (let j = 0; j < 19; j++) bigLines.push("Empirical findings confirm persistent gaps across matched labor market panels \\parencite{key2024}.");
    bigLines.push(`### Subsubsection ${s}.1.1`);
    for (let j = 0; j < 17; j++) bigLines.push("Additional robust subgroup estimates remain invariant to alternative specifications.");
  }
  const bigDoc = makeDocument("/workspace/big.moade", bigLines.join("\n"), "moade");
  const tBig0 = Date.now();
  const bigOutline = fractalOutline.buildFractalOutline(bigDoc, markerRegexes);
  const bigMs = Date.now() - tBig0;
  assert.strictEqual(bigOutline.roots.length, 40, "parses all 40 top-level sections");
  assert(bigMs < 1500, `O(N) outline build on ${bigDoc.lineCount} lines took too long (${bigMs}ms)`);

  // W3 4C: TreeView visibility deferral skips refreshes while collapsed/hidden
  createdTreeViews = [];
  textChangeListeners = [];
  const fakeCtx = { subscriptions: [] };
  const prevActive = vscodeStub.window.activeTextEditor;
  vscodeStub.window.activeTextEditor = { document: draft };
  try {
    const provider = fractalOutline.registerFractalOutlineView(fakeCtx);
    assert.strictEqual(createdTreeViews.length, 1, "registers via createTreeView");
    let fireCount = 0;
    const origFire = provider._onDidChangeTreeData.fire.bind(provider._onDidChangeTreeData);
    provider._onDidChangeTreeData.fire = (...a) => { fireCount++; return origFire(...a); };

    // View starts hidden (visible: false) — edits must defer refresh instead of firing
    for (const listener of textChangeListeners) {
      listener({ document: draft });
    }
    assert.strictEqual(fireCount, 0, "hidden TreeView does not refresh on edits");

    // Becoming visible flushes the deferred refresh immediately
    createdTreeViews[0]._setVisible(true);
    assert.strictEqual(fireCount, 1, "becoming visible triggers the deferred refresh");
  } finally {
    vscodeStub.window.activeTextEditor = prevActive;
    for (const d of fakeCtx.subscriptions) {
      if (d && typeof d.dispose === "function") d.dispose();
    }
  }

  console.log("  OK: Item 4 (Fractal outlining tree, O(N) rollup, visibility deferral, skeletons, expansion, zoom, promote/demote)");
}

async function testItem5SyncNowAndPathHygiene() {
  // 5A: Path hygiene classifications
  assert.strictEqual(syncNow.classifyPathHygiene("").classification, "bundled");
  assert.strictEqual(syncNow.classifyPathHygiene("").ok, true);
  assert.strictEqual(
    syncNow.classifyPathHygiene("/workspace/CloudStorage/Dropbox/Research/arch.py").classification,
    "cloud_synced"
  );
  assert.strictEqual(
    syncNow.classifyPathHygiene("/workspace/CloudStorage/Dropbox/Courses").ok,
    true
  );
  assert.strictEqual(
    syncNow.classifyPathHygiene("/tmp/ephemeral-script.py").classification,
    "ephemeral_tmp"
  );
  assert.strictEqual(syncNow.classifyPathHygiene("/tmp/ephemeral-script.py").ok, false);
  assert.strictEqual(syncNow.classifyPathHygiene("/opt/user/.local/bin/script.py").classification, "git_or_local_dep");
  assert.strictEqual(syncNow.classifyPathHygiene("/repo/.git/hooks/script.py").classification, "git_or_local_dep");

  // 5B: Real extension tree passes path hygiene when overrides are empty
  const cleanAudit = syncNow.auditExtensionPaths({
    extensionPath: extensionRoot,
    settings: {},
  });
  assert.strictEqual(cleanAudit.healthy, true, `Expected healthy audit, got missing=${cleanAudit.missingBundled}, offenders=${JSON.stringify(cleanAudit.offenders)}`);

  // Flags ephemeral or .git/.local override
  const dirtyAudit = syncNow.auditExtensionPaths({
    extensionPath: extensionRoot,
    settings: { "arch.scriptPath": "/tmp/arch.py" },
  });
  assert.strictEqual(dirtyAudit.healthy, false);
  assert.strictEqual(dirtyAudit.offenders.length, 1);
  assert.strictEqual(dirtyAudit.offenders[0].classification, "ephemeral_tmp");

  // 5C: Canvas pull refuses configurable disallowedDestinationPattern
  shownErrors = [];
  configStore.moade["canvas.disallowedDestinationPattern"] = "ReadOnlyArchive";
  configStore.moade["canvas.pullDestination"] = "/workspace/ReadOnlyArchive/Courses";
  await canvasPull.canvasPullCourseCommand();
  assert(
    shownErrors.some((msg) => msg.includes("ReadOnlyArchive")),
    "canvasPullCourseCommand must refuse destinations matching moade.canvas.disallowedDestinationPattern"
  );
  configStore.moade["canvas.disallowedDestinationPattern"] = "";
  configStore.moade["canvas.pullDestination"] = "";

  // 5D: Verify package.json is valid JSON and every contributed command is registered in extension.js
  const pkg = JSON.parse(fs.readFileSync(path.join(extensionRoot, "package.json"), "utf8"));
  const extSource = fs.readFileSync(path.join(extensionRoot, "extension.js"), "utf8");
  const missingRegistrations = [];
  for (const cmdObj of pkg.contributes.commands) {
    if (!extSource.includes(`"${cmdObj.command}"`)) {
      missingRegistrations.push(cmdObj.command);
    }
  }
  assert.deepStrictEqual(
    missingRegistrations,
    [],
    `Commands in package.json missing from extension.js: ${missingRegistrations.join(", ")}`
  );

  // 5E: W3 VSIX freshness check reports stale vs ok vs missing accurately
  const fakeHome = "/fake-home";
  const sourceVsix = path.join(extensionRoot, "dist", "moade-0.1.0.vsix");
  const cursorRoot = path.join(fakeHome, ".cursor", "extensions");
  const cursorEntry = path.join(cursorRoot, "ifatunji.moade-0.1.0", "extension.js");
  const vscodeRoot = path.join(fakeHome, ".vscode", "extensions");
  const vscodeEntry = path.join(vscodeRoot, "ifatunji.moade-0.1.0", "extension.js");
  const agyRoot = path.join(fakeHome, ".antigravity", "extensions");

  const fakeExisting = new Set([
    path.join(extensionRoot, "package.json"),
    sourceVsix,
    cursorRoot,
    cursorEntry,
    vscodeRoot,
    vscodeEntry,
    agyRoot,
  ]);
  const fakeMtimes = new Map([
    [sourceVsix, 1_700_000_010_000],
    [cursorEntry, 1_700_000_000_000], // 10s older -> stale
    [vscodeEntry, 1_700_000_012_000], // newer -> ok
  ]);
  const freshness = syncNow.checkInstalledVsixFreshness({
    extensionPath: extensionRoot,
    home: fakeHome,
    exists: (p) => fakeExisting.has(p),
    statSync: (p) => ({ mtimeMs: fakeMtimes.get(p) || 0 }),
  });
  assert.strictEqual(freshness.staleCount, 1, "detects 1 stale editor install");
  const byEd = Object.fromEntries(freshness.editors.map((e) => [e.name, e.status]));
  assert.strictEqual(byEd["Cursor"], "stale");
  assert.strictEqual(byEd["VS Code"], "ok");
  assert.strictEqual(byEd["Antigravity IDE"], "missing");

  console.log("  OK: Item 5 (Sync Now, path hygiene auditor, VSIX freshness check, Canvas destination guard, command parity)");
}

async function main() {
  await testItem1DraftingAndGrammar();
  await testItem2QuickFix();
  await testItem3ZotClientAndWorkspaceEdit();
  testItem4FractalOutline();
  await testItem5SyncNowAndPathHygiene();
  console.log("[test] PASS: Moade language editor features (1-5 + W3) test suite passed.");
}

main().catch((err) => {
  console.error("[test] FAIL: Moade language editor features test suite failed:");
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
