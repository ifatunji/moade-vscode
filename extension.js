"use strict";

const vscode = require("vscode");
const pythonRuntime = require("./src/python-runtime");

const config      = require("./src/config");
const cache       = require("./src/cache");
const markers     = require("./src/markers");
const diagnostics = require("./src/diagnostics");
const completions = require("./src/completions");
const templates   = require("./src/templates");
const build       = require("./src/build");
const zotero      = require("./src/zotero");
const inciteful   = require("./src/inciteful");
const archive     = require("./src/archive");
const books         = require("./src/books");
const grants        = require("./src/grants");
const nsf           = require("./src/nsf");
const unifiedGrants = require("./src/unified-grants");
const search        = require("./src/search");
const completionEngine = require("./src/completion-engine");
const installer     = require("./src/installer");
const quickFix      = require("./src/quick-fix");
const canvas        = require("./src/canvas");
const canvasPull    = require("./src/canvas-pull");
const box           = require("./src/box");
const publica       = require("./src/publica");
const dw            = require("./src/dw");
const feedly        = require("./src/feedly");
const headingHighlights = require("./src/heading-highlights");
const markerHighlights  = require("./src/marker-highlights");
const spelling     = require("./src/spelling");
const automations  = require("./src/automations");
const editorDefaults = require("./src/editor-defaults");
const draftingMode = require("./src/drafting-mode");
const grammarCheck = require("./src/grammar-check");
const researchTools = require("./src/research-tools");
const fractalOutline = require("./src/fractal-outline");
const syncNow = require("./src/sync-now");

function activate(context) {
  const bundledPython = pythonRuntime.configureProcessPythonPath();
  if (bundledPython.configured) {
    console.log(`[moade] using bundled python runtime at ${bundledPython.pythonPath}`);
  }

  const selector = [
    { language: "latex" },
    { language: "markdown" },
    { language: "plaintext" },
    { language: "markdown_latex_combined" },
    { language: "moade" }
  ];

  // Folding provider covers Moade-owned and bridge modes plus plain Markdown,
  // so tab-indented ATX headings (common in academic drafts) fold correctly.
  // VS Code's built-in Markdown folder treats 4+ space / any-tab indented
  // headings as code blocks; Moade's permissive heading regex handles them.
  // LaTeX folding continues to be provided by native extensions.
  const foldingSelector = [
    { language: "markdown" },
    { language: "markdown_latex_combined" },
    { language: "moade" }
  ];
  const foldingLanguageIds = new Set(foldingSelector.map((item) => item.language));

  // ── diagnostics collection ────────────────────────────────────────────────
  const diagnosticsCollection = vscode.languages.createDiagnosticCollection("moade");
  context.subscriptions.push(diagnosticsCollection);

  let markerRegexes = config.buildMarkerRegexes(config.getConfiguredMarkers());
  const syntaxDecorationTypes = headingHighlights.createHighlightDecorationTypes();
  const markerDecorationTypes = markerHighlights.createMarkerDecorationTypes();
  const highlightTimers = new Map();
  let diagnosticsConfigRevision = 0;
  const foldingChangeEmitter = new vscode.EventEmitter();
  let foldingRefreshTimer = null;

  // Adaptive debounce: long manuscripts (≥1500 lines) saturate the extension
  // host when folding, highlight, and diagnostic recomputation all fire at
  // their small default delays. Back off proportionally so typing stays
  // responsive without blocking the UI thread.
  const LARGE_DOC_LINES = 1500;
  const isLargeDoc = (doc) => !!doc && doc.lineCount >= LARGE_DOC_LINES;
  const highlightDelay = (doc) => (isLargeDoc(doc) ? 250 : 80);
  const foldingDelay = (doc) => (isLargeDoc(doc) ? 300 : 120);
  const diagnosticsDelay = (doc, base) => (isLargeDoc(doc) ? Math.max(base, 900) : base);

  const updateSyntaxHighlights = (editor) => {
    headingHighlights.updateSyntaxHighlights(editor, syntaxDecorationTypes);
    markerHighlights.updateMarkerHighlights(editor, markerDecorationTypes);
  };
  const refreshVisibleSyntaxHighlights = () => {
    headingHighlights.refreshVisibleSyntaxHighlights(syntaxDecorationTypes);
    markerHighlights.refreshVisibleMarkerHighlights(markerDecorationTypes);
  };
  const scheduleSyntaxHighlights = (editor, delay) => {
    if (!editor) return;
    const actualDelay = delay != null ? delay : highlightDelay(editor.document);
    const key = editor.document.uri.toString();
    const existingTimer = highlightTimers.get(key);
    if (existingTimer) clearTimeout(existingTimer);
    const timer = setTimeout(() => {
      highlightTimers.delete(key);
      updateSyntaxHighlights(editor);
    }, actualDelay);
    highlightTimers.set(key, timer);
  };
  const scheduleFoldingRefresh = (document, delay) => {
    if (document && !foldingLanguageIds.has(document.languageId)) return;
    const actualDelay = delay != null ? delay : foldingDelay(document);
    if (foldingRefreshTimer) clearTimeout(foldingRefreshTimer);
    foldingRefreshTimer = setTimeout(() => {
      foldingRefreshTimer = null;
      foldingChangeEmitter.fire();
    }, actualDelay);
  };
  context.subscriptions.push({
    dispose() {
      for (const timer of highlightTimers.values()) clearTimeout(timer);
      highlightTimers.clear();
      if (foldingRefreshTimer) clearTimeout(foldingRefreshTimer);
      foldingRefreshTimer = null;
      foldingChangeEmitter.dispose();
      headingHighlights.disposeHighlightDecorationTypes(syntaxDecorationTypes);
      markerHighlights.disposeMarkerDecorationTypes(markerDecorationTypes);
    }
  });

  const runDiagnostics = async (document) => {
    const documentVersion = document.version;
    const configRevision = diagnosticsConfigRevision;
    if (!config.isSupportedDocument(document)) {
      diagnosticsCollection.delete(document.uri);
      return;
    }
    try {
      const diags = await diagnostics.computeDiagnostics(document, markerRegexes);
      // Do not let a long-running scan overwrite diagnostics for newer text
      // or a newer settings revision.
      if (document.version !== documentVersion || diagnosticsConfigRevision !== configRevision) return;
      diagnosticsCollection.set(document.uri, diags);
    } catch (err) {
      console.error("[moade] diagnostics failed", err);
    }
  };

  // ── folding provider ──────────────────────────────────────────────────────
  context.subscriptions.push(
    vscode.languages.registerFoldingRangeProvider(foldingSelector, {
      onDidChangeFoldingRanges: foldingChangeEmitter.event,
      provideFoldingRanges(document) {
        if (!config.getConfig().get("enableFoldingProvider", true)) return [];
        const includeParagraphFolding = config.getConfig().get("enableParagraphFolding", true);
        return markers.dedupeFoldingRanges([
          ...markers.provideMarkerFolding(document, markerRegexes),
          ...markers.provideSectionFolding(document),
          ...markers.provideQuotedTopicFolding(document),
          ...markers.provideBibliographicEntryFolding(document),
          ...markers.provideEnvironmentFolding(document),
          ...markers.provideAppendixFolding(document),
          ...(includeParagraphFolding ? markers.provideParagraphFolding(document) : [])
        ]);
      }
    })
  );

  // ── completion provider ───────────────────────────────────────────────────
  context.subscriptions.push(
    vscode.languages.registerCompletionItemProvider(selector, { provideCompletionItems: completions.provideCompletionItems }, "@", "{", ",")
  );

  // ── definition provider ───────────────────────────────────────────────────
  context.subscriptions.push(
    vscode.languages.registerDefinitionProvider(selector, {
      async provideDefinition(document, position) {
        const key = completions.getReferenceKeyAtPosition(document, position);
        if (!key) return undefined;
        const labelIndex = await cache.getWorkspaceLabelIndex();
        return labelIndex.byLabel.get(key) || undefined;
      }
    })
  );

  // ── hover provider (Zotero citation previews) ─────────────────────────────
  context.subscriptions.push(
    vscode.languages.registerHoverProvider(selector, {
      async provideHover(document, position) {
        const key = completions.getCitationKeyAtPosition(document, position);
        if (!key) return undefined;
        const md = await zotero.getZoteroCitationHover(key);
        if (!md) return undefined;
        return new vscode.Hover(md);
      }
    })
  );

  // ── document symbol provider (outline) ────────────────────────────────────
  context.subscriptions.push(
    vscode.languages.registerDocumentSymbolProvider(selector, {
      provideDocumentSymbols(document) {
        if (!config.getConfig().get("enableOutlineProvider", true)) return [];
        return markers.buildDocumentSymbols(document, markerRegexes);
      }
    })
  );

  // ── code action provider ──────────────────────────────────────────────────
  context.subscriptions.push(
    vscode.languages.registerCodeActionsProvider(selector, {
      provideCodeActions(document, _range, contextInfo) {
        return completions.createCodeActions(document, contextInfo);
      }
    }, { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix] })
  );

  const refreshOpenDiagnostics = () => {
    diagnosticsConfigRevision += 1;
    vscode.workspace.textDocuments
      .filter(config.isSupportedDocument)
      .forEach((d) => diagnostics.scheduleDiagnostics(d, runDiagnostics, 0));
  };

  // ── fractal outline sidebar view ──────────────────────────────────────────
  const fractalOutlineProvider = fractalOutline.registerFractalOutlineView(context);

  // ── commands ──────────────────────────────────────────────────────────────
  const cmds = [
    ["moade.insertTemplate",         templates.insertTemplateCommand],
    ["moade.buildDocument",          build.buildDocumentCommand],
    ["moade.buildWithBiber",         build.buildWithBiberCommand],
    ["moade.buildWithPandoc",        build.buildWithPandocCommand],
    ["moade.viewPdf",                build.viewPdfCommand],
    ["moade.buildAndView",           build.buildAndViewCommand],
    ["moade.zoteroPullNotes",        zotero.pullZoteroNotesCommand],
    ["moade.zoteroSearchZotPy",      zotero.zoteroSearchZotPyCommand],
    ["moade.incitefulSearch",        inciteful.incitefulSearchCommand],
    ["moade.archSearch",             archive.archSearchCommand],
    ["moade.booksSearch",            books.booksSearchCommand],
    ["moade.lookupISBN",             books.lookupISBNCommand],
    ["moade.insertBookCitation",     books.insertBookCitationCommand],
    ["moade.grantsSearch",           grants.grantsSearchCommand],
    ["moade.searchNSFGrants",        grants.searchNSFGrantsCommand],
    ["moade.searchUniversityGrants", grants.searchUniversityGrantsCommand],
    ["moade.searchActiveGrants",     grants.searchActiveGrantsCommand],
    ["moade.nsfSearch",              nsf.nsfSearchAwardsCommand],
    ["moade.nsfSearchByPI",          nsf.searchByPICommand],
    ["moade.nsfSearchByInstitution", nsf.searchByInstitutionCommand],
    ["moade.unifiedGrantsSearch",    unifiedGrants.unifiedGrantsSearchCommand],
    ["moade.unifiedSearchByPI",      unifiedGrants.searchByPICommand],
    ["moade.unifiedSearchByInstitution", unifiedGrants.searchByInstitutionCommand],
    ["moade.configureUnifiedSearch", unifiedGrants.configureSearchCommand],
    ["moade.buildLitReviewSeed",     inciteful.buildLitReviewSeedCommand],
    ["moade.searchWikipedia",        search.searchWikipediaCommand],
    ["moade.searchOED",              search.searchOEDCommand],
    ["moade.countText",              search.countTextCommand],
    ["moade.completeSentence",       completionEngine.completeSentenceCommand],
    ["moade.completeParagraph",      completionEngine.completeParagraphCommand],
    ["moade.toggleCompletion",       completionEngine.toggleCompletionLevel],
    ["moade.selectCompletionLevel",  completionEngine.selectCompletionLevel],
    ["moade.toggleResearchMode",     completionEngine.toggleResearchMode],
    ["moade.refreshBibliography",    completionEngine.refreshBibliographyCommand],
    ["moade.showQuickFix",           quickFix.showQuickFix],
    ["moade.installExtension",       installer.installMoadeCommand],
    ["moade.checkInstallation",      installer.checkInstallationCommand],
    ["moade.projectReport",          generateProjectReportCommand],
    ["moade.canvasSearch",             canvas.canvasSearchCommand],
    ["moade.canvasGrades",             canvas.canvasGradesCommand],
    ["moade.canvasPullCourse",         canvasPull.canvasPullCourseCommand],
    ["moade.boxListFolder",            box.boxListFolderCommand],
    ["moade.publicaListGeos",          publica.publicaListGeosCommand],
    ["moade.publicaGeoByFips",         publica.publicaGeoByFipsCommand],
    ["moade.publicaSystemById",        publica.publicaSystemByIdCommand],
    ["moade.dwListFeeds",              dw.dwListFeedsCommand],
    ["moade.dwFetchFeedByUrl",         dw.dwFetchFeedByUrlCommand],
    ["moade.dwTopNews",                dw.dwTopNewsCommand],
    ["moade.feedlySearch",              feedly.feedlySearchCommand],
    ["moade.feedlySubscriptions",       feedly.feedlySubscriptionsCommand],
    ["moade.feedlyContentSearch",       feedly.feedlyContentSearchCommand],
    ["moade.spellSuggest",              spelling.spellSuggestCommand],
    ["moade.spellAddWord",              spelling.spellAddWordCommand],
    ["moade.spellIgnoreWord",           spelling.spellIgnoreWordCommand],
    ["moade.spellToggle",               spelling.spellToggleCommand],
    ["moade.spellStatusOn",             spelling.spellToggleCommand],
    ["moade.spellStatusOff",            spelling.spellToggleCommand],
    ["moade.grammarCheckDocument",      spelling.grammarCheckDocumentCommand],
    ["moade.grammarClearDiagnostics",   spelling.grammarClearDiagnosticsCommand],
    ["moade.grammarToggle",             spelling.grammarToggleCommand],
    ["moade.grammarStatusOn",           spelling.grammarToggleCommand],
    ["moade.grammarStatusOff",          spelling.grammarToggleCommand],
    ["moade.writingToggle",             spelling.writingToggleCommand],
    ["moade.writingStatusOn",           spelling.writingToggleCommand],
    ["moade.writingStatusOff",          spelling.writingToggleCommand],
    ["moade.foldingToggle",             automations.foldingToggleCommand],
    ["moade.foldingStatusOn",           automations.foldingToggleCommand],
    ["moade.foldingStatusOff",          automations.foldingToggleCommand],
    ["moade.paragraphFoldingToggle",    automations.paragraphFoldingToggleCommand],
    ["moade.paragraphFoldingStatusOn",  automations.paragraphFoldingToggleCommand],
    ["moade.paragraphFoldingStatusOff", automations.paragraphFoldingToggleCommand],
    ["moade.outlineToggle",             automations.outlineToggleCommand],
    ["moade.outlineStatusOn",           automations.outlineToggleCommand],
    ["moade.outlineStatusOff",          automations.outlineToggleCommand],
    ["moade.terminologyToggle",         automations.terminologyToggleCommand],
    ["moade.terminologyStatusOn",       automations.terminologyToggleCommand],
    ["moade.terminologyStatusOff",      automations.terminologyToggleCommand],
    ["moade.researchModeStatusOn",      completionEngine.toggleResearchMode],
    ["moade.researchModeStatusOff",     completionEngine.toggleResearchMode],
    ["moade.toggleTextCompletion",           completionEngine.toggleTextCompletion],
    ["moade.completionStatusOn",             completionEngine.toggleTextCompletion],
    ["moade.completionStatusOff",            completionEngine.toggleTextCompletion],
    ["moade.completionLevelStatusSentence",  completionEngine.toggleCompletionType],
    ["moade.completionLevelStatusParagraph", completionEngine.toggleCompletionType],
    ["moade.toggleSyncfusion",               editorDefaults.toggleSyncfusionCommand],
    ["moade.toggleDraftingMode",             () => draftingMode.toggleDraftingModeCommand(context, refreshOpenDiagnostics)],
    ["moade.draftingStatusOn",               () => draftingMode.toggleDraftingModeCommand(context, refreshOpenDiagnostics)],
    ["moade.draftingStatusOff",              () => draftingMode.toggleDraftingModeCommand(context, refreshOpenDiagnostics)],
    ["moade.convertDraftToTex",              draftingMode.convertDraftToTexCommand],
    ["moade.grammarCheckOnDemand",           grammarCheck.grammarCheckOnDemandCommand],
    ["moade.grammarCheckSentence",           grammarCheck.grammarCheckSentenceCommand],
    ["moade.grammarCheckParagraph",          grammarCheck.grammarCheckParagraphCommand],
    ["moade.grammarCheckSection",            grammarCheck.grammarCheckSectionCommand],
    ["moade.grammarClearOnDemand",           grammarCheck.grammarClearOnDemandCommand],
    ["moade.translateCitations",             researchTools.translateCitationsCommand],
    ["moade.fuzzySearchSection",             researchTools.fuzzySearchSectionCommand],
    ["moade.quotesNotesReport",              researchTools.quotesNotesReportCommand],
    ["moade.fractalSearchZotero",            researchTools.fractalSearchZoteroCommand],
    ["moade.fractalRevealLine",              fractalOutline.fractalRevealLineCommand],
    ["moade.fractalNewSkeleton",             fractalOutline.fractalNewSkeletonCommand],
    ["moade.fractalExpandNode",              fractalOutline.fractalExpandNodeCommand],
    ["moade.fractalZoomScale",               fractalOutline.fractalZoomScaleCommand],
    ["moade.fractalBalanceReport",           fractalOutline.fractalBalanceReportCommand],
    ["moade.fractalPromoteNode",             fractalOutline.fractalPromoteNodeCommand],
    ["moade.fractalDemoteNode",              fractalOutline.fractalDemoteNodeCommand],
    ["moade.fractalRefreshOutline",          () => fractalOutlineProvider.refresh()],
    ["moade.syncNow",                        syncNow.syncNowCommand],
    ["moade.auditPathHygiene",               syncNow.auditPathHygieneCommand],
    ["moade.refreshDiagnostics",     () => diagnostics.refreshAllDiagnostics(runDiagnostics, cache.markAllDirty)]
  ];
  for (const [id, fn] of cmds) {
    context.subscriptions.push(vscode.commands.registerCommand(id, fn));
  }

  // ── word count status bar ─────────────────────────────────────────────────
  search.registerWordCountStatusBar(context);

  // ── spelling/grammar context keys (drive toggle-label visibility) ─────────
  spelling.registerStateSync(context);

  // ── automations context keys (drive Automations submenu visibility) ───────
  automations.registerStateSync(context);

  // ── drafting mode & on-demand grammar ─────────────────────────────────────
  draftingMode.registerDraftingMode(context);
  grammarCheck.registerGrammarCheck(context);

  // ── workspace events ──────────────────────────────────────────────────────
  context.subscriptions.push(
    vscode.workspace.onDidOpenTextDocument((doc) => {
      diagnostics.scheduleDiagnostics(doc, runDiagnostics, diagnosticsDelay(doc, 120));
      scheduleFoldingRefresh(doc, 0);
      const editor = vscode.window.visibleTextEditors.find((item) => item.document === doc);
      if (editor) updateSyntaxHighlights(editor);
    })
  );
  context.subscriptions.push(
    vscode.workspace.onDidChangeTextDocument((e) => {
      diagnostics.scheduleDiagnostics(e.document, runDiagnostics, diagnosticsDelay(e.document, 500));
      scheduleFoldingRefresh(e.document);
      for (const editor of vscode.window.visibleTextEditors) {
        if (editor.document === e.document) {
          scheduleSyntaxHighlights(editor);
        }
      }
    })
  );
  context.subscriptions.push(
    vscode.workspace.onDidSaveTextDocument((doc) => {
      cache.invalidateCachesForPath(doc.fileName);
      cache.clearCachePromises();
      // Only re-run diagnostics on the saved document. Other open documents
      // will refresh lazily when they next emit a change; iterating every
      // workspace document here stacked a full-document scan per file on
      // every save, which stalled the extension host for long manuscripts.
      if (config.isSupportedDocument(doc)) {
        diagnostics.scheduleDiagnostics(doc, runDiagnostics, diagnosticsDelay(doc, 120));
      }
      scheduleFoldingRefresh(doc, 0);
      for (const editor of vscode.window.visibleTextEditors) {
        if (editor.document === doc) {
          updateSyntaxHighlights(editor);
        }
      }
    })
  );
  context.subscriptions.push(
    vscode.workspace.onDidCloseTextDocument((doc) => {
      const key = doc.uri.toString();
      const existingTimer = highlightTimers.get(key);
      if (existingTimer) {
        clearTimeout(existingTimer);
        highlightTimers.delete(key);
      }
      diagnostics.clearScheduledDiagnostics(doc);
      diagnosticsCollection.delete(doc.uri);
    })
  );
  context.subscriptions.push(
    vscode.window.onDidChangeActiveTextEditor((editor) => {
      if (editor) {
        scheduleFoldingRefresh(editor.document, 0);
        updateSyntaxHighlights(editor);
      }
    })
  );
  context.subscriptions.push(
    vscode.window.onDidChangeVisibleTextEditors(() => {
      if (vscode.window.visibleTextEditors.some((editor) => foldingLanguageIds.has(editor.document.languageId))) {
        scheduleFoldingRefresh(null, 0);
      }
      refreshVisibleSyntaxHighlights();
    })
  );
  // Heading-highlights only scan the currently visible viewport (+overscan),
  // so scrolling a long manuscript needs to retrigger the scan on the
  // newly-revealed lines. Without this handler you'd see undecorated
  // brackets/parens until the next keystroke.
  context.subscriptions.push(
    vscode.window.onDidChangeTextEditorVisibleRanges((event) => {
      if (!event || !event.textEditor) return;
      const doc = event.textEditor.document;
      if (!headingHighlights.isHighlightDocument(doc) && !markerHighlights.isHighlightDocument(doc)) return;
      scheduleSyntaxHighlights(event.textEditor, highlightDelay(doc));
    })
  );
  context.subscriptions.push(
    vscode.workspace.onDidChangeConfiguration((event) => {
      const moadeKeys = ["moade.markers", "moade.enableDiagnostics", "moade.enableFoldingProvider",
        "moade.enableOutlineProvider", "moade.enableParagraphFolding", "moade.maxQuoteWords", "moade.maxHedgesPerParagraph",
        "moade.styleProfile", "moade.departmentPreferredCitationCommand",
        "moade.draftingMode", "moade.drafting.muteLatexErrors", "moade.drafting.muteWritingDiagnostics",
        "moade.drafting.autoMuteExtensions"];
      if (moadeKeys.some((k) => event.affectsConfiguration(k))) {
        diagnosticsConfigRevision += 1;
        markerRegexes = config.buildMarkerRegexes(config.getConfiguredMarkers());
        cache.workspaceCache.terminology.dirty = true;
        vscode.workspace.textDocuments.filter(config.isSupportedDocument)
          .forEach((d) => diagnostics.scheduleDiagnostics(d, runDiagnostics, diagnosticsDelay(d, 80)));
        if (event.affectsConfiguration("moade.markers") ||
            event.affectsConfiguration("moade.enableFoldingProvider") ||
            event.affectsConfiguration("moade.enableParagraphFolding")) {
          scheduleFoldingRefresh(null, 0);
        }
        refreshVisibleSyntaxHighlights();
      }
    })
  );

  // ── initial scan ──────────────────────────────────────────────────────────
  vscode.workspace.textDocuments.filter(config.isSupportedDocument)
    .forEach((d) => diagnostics.scheduleDiagnostics(d, runDiagnostics, diagnosticsDelay(d, 80)));
  scheduleFoldingRefresh(null, 0);
  refreshVisibleSyntaxHighlights();
}

// ── project report ────────────────────────────────────────────────────────────

async function generateProjectReportCommand() {
  const { extractCitationMatches, extractReferenceMatches } = require("./src/diagnostics");
  const { listWorkspaceFilesByExtensions, getWorkspaceBibIndex, getWorkspaceLabelIndex, getWorkspaceTerminologyIndex } = require("./src/cache");

  const [bibIndex, labelIndex, terminologyIndex] = await Promise.all([
    getWorkspaceBibIndex(), getWorkspaceLabelIndex(), getWorkspaceTerminologyIndex()
  ]);

  const textUris = await listWorkspaceFilesByExtensions([".tex", ".md", ".moade", ".mtex", ".mmd", ".txt"]);
  const openResults = await Promise.allSettled(
    textUris.map((uri) => vscode.workspace.openTextDocument(uri))
  );
  const docs = [];
  const openFailures = [];
  openResults.forEach((r, i) => {
    if (r.status === "fulfilled") {
      docs.push(r.value);
    } else {
      openFailures.push({ uri: textUris[i], error: r.reason });
    }
  });
  if (openFailures.length) {
    console.warn(
      `[Moade] project report: ${openFailures.length} of ${textUris.length} file(s) could not be opened`,
      openFailures.map((f) => `${f.uri && f.uri.fsPath}: ${(f.error && f.error.message) || f.error}`)
    );
  }

  const citedKeys = new Set(); const unresolvedCitations = new Set();
  const usedLabels = new Set(); const unresolvedRefs = new Set();
  const glossaryDefs = new Set(); const glossaryUse = new Map();
  const acronymDefs  = new Map(); const acronymUse  = new Map();
  const annotationCounts = { todo: 0, revise: 0, question: 0, flag: 0, note: 0 };

  for (const doc of docs) {
    const text = doc.getText();
    for (const c of extractCitationMatches(doc)) {
      for (const ke of c.keyEntries) {
        citedKeys.add(ke.key);
        if (!bibIndex.keys.has(ke.key)) unresolvedCitations.add(ke.key);
      }
    }
    for (const r of extractReferenceMatches(doc)) {
      for (const ke of r.keyEntries) {
        usedLabels.add(ke.key);
        if (!labelIndex.byLabel.has(ke.key)) unresolvedRefs.add(ke.key);
      }
    }
    let m;
    const glossDefRe = /\\newglossaryentry\{([^}]+)\}/g;
    while ((m = glossDefRe.exec(text))) glossaryDefs.add(m[1]);
    const glossUseRe = /\\gls(?:pl|entrytext|name|desc)?\{([^}]+)\}/g;
    while ((m = glossUseRe.exec(text))) glossaryUse.set(m[1], (glossaryUse.get(m[1]) || 0) + 1);
    const acroDefRe = /\\newacronym\{([^}]+)\}\{([^}]+)\}\{([^}]+)\}/g;
    while ((m = acroDefRe.exec(text))) acronymDefs.set(m[1], { short: m[2], long: m[3] });
    const acroUseRe = /\\acr(?:short|long|full|plural|shortpl|longpl)?\{([^}]+)\}/g;
    while ((m = acroUseRe.exec(text))) acronymUse.set(m[1], (acronymUse.get(m[1]) || 0) + 1);
    for (const key of Object.keys(annotationCounts)) {
      const re = new RegExp(`@${key}[:\\s]`, "gi");
      const matches = text.match(re);
      if (matches) annotationCounts[key] += matches.length;
    }
  }

  function fmt(arr, max = 30) {
    if (!arr.length) return "- None";
    const vis = arr.slice(0, max).map((i) => `- ${i}`);
    if (arr.length > max) vis.push(`- ... ${arr.length - max} more`);
    return vis.join("\n");
  }

  const tvariants = [...terminologyIndex.byCanonical.entries()]
    .filter(([, forms]) => forms.size > 1)
    .map(([canonical, forms]) => {
      const v = [...forms.entries()].sort((a, b) => b[1] - a[1]).map(([f, c]) => `${f} (${c})`).join(", ");
      return `\`${canonical}\`: ${v}`;
    }).sort();

  const report = [
    "# Moade Project Report",
    `\nGenerated: ${new Date().toISOString()}`,
    "\n## Bibliography Health",
    `- Bibliography files: ${bibIndex.fileCount}`,
    `- Total entries: ${bibIndex.keys.size}`,
    `- Cited keys: ${citedKeys.size}`,
    `- Unresolved citations: ${unresolvedCitations.size}`,
    `- Duplicate keys: ${bibIndex.duplicates.size}`,
    `- Unused keys: ${bibIndex.keys.size - citedKeys.size}`,
    "\n### Unresolved Citations",
    fmt([...unresolvedCitations].sort().map((k) => `\`${k}\``)),
    "\n## Cross-Reference Health",
    `- Defined labels: ${labelIndex.byLabel.size}`,
    `- Referenced labels: ${usedLabels.size}`,
    `- Unresolved refs: ${unresolvedRefs.size}`,
    "\n### Unresolved References",
    fmt([...unresolvedRefs].sort().map((k) => `\`${k}\``)),
    "\n## Annotation Markers",
    ...Object.entries(annotationCounts).map(([k, v]) => `- @${k}: ${v}`),
    "\n## Glossary Index",
    `- Defined: ${glossaryDefs.size}`,
    fmt([...glossaryDefs].sort().map((k) => `\`${k}\``)),
    "\n## Acronym Tracker",
    `- Defined: ${acronymDefs.size}`,
    fmt([...acronymDefs.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([k, v]) => `\`${k}\` → ${v.short} (${v.long})`)),
    "\n## Terminology Consistency",
    `- Canonical forms with variants: ${tvariants.length}`,
    fmt(tvariants, 40)
  ].join("\n");

  const doc = await vscode.workspace.openTextDocument({ language: "markdown", content: report });
  await vscode.window.showTextDocument(doc, { preview: false });
}

function deactivate() {}

module.exports = { activate, deactivate };
