"use strict";

/**
 * Zotero / TeX Research Tools — VS Code command wrappers
 *
 * Delegates all citation translation, fuzzy section matching, quotes/notes
 * extraction, and multi-scale fractal search to the canonical `zot.py` client
 * (`scripts/zotero/research_tools.py` via `src/zot-client.js`).
 */

const path = require("path");
const vscode = require("vscode");
const zotClient = require("./zot-client");
const { listWorkspaceFilesByExtensions } = require("./cache");
const { getQueryText, preferredCitationCommandForProfile } = require("./config");
const { parseSections } = require("./markers");
const { extractCitationMatches } = require("./diagnostics");

async function discoverWorkspaceBibPaths() {
  try {
    const uris = await listWorkspaceFilesByExtensions([".bib", ".bibtex"]);
    return uris.map((u) => u.fsPath).filter(Boolean);
  } catch (_) {
    return [];
  }
}

function getSelectionOrSectionText(editor) {
  const doc = editor.document;
  if (!editor.selection.isEmpty) {
    return {
      text: doc.getText(editor.selection).trim(),
      label: "Selection",
    };
  }
  const line = editor.selection.active.line;
  const sections = parseSections(doc);
  let best = null;
  for (const sec of sections) {
    if (line >= sec.startLine && line <= sec.endLine) {
      if (!best || sec.level >= best.level) best = sec;
    }
  }
  if (best) {
    const start = new vscode.Position(best.startLine, 0);
    const end = new vscode.Position(best.endLine, doc.lineAt(best.endLine).text.length);
    return {
      text: doc.getText(new vscode.Range(start, end)).trim(),
      label: `Section: ${best.title || best.command}`,
    };
  }
  // Fallback to current paragraph
  let startLine = line;
  while (startLine > 0 && doc.lineAt(startLine - 1).text.trim().length > 0) startLine--;
  let endLine = line;
  while (endLine + 1 < doc.lineCount && doc.lineAt(endLine + 1).text.trim().length > 0) endLine++;
  const range = new vscode.Range(
    new vscode.Position(startLine, 0),
    new vscode.Position(endLine, doc.lineAt(endLine).text.length)
  );
  return {
    text: doc.getText(range).trim(),
    label: `Paragraph (lines ${startLine + 1}-${endLine + 1})`,
  };
}

function formatTranslationPreviewMarkdown(report) {
  const s = report.summary || {};
  const lines = [
    "# Moade In-Text Citation Translation Preview",
    "",
    `- Root file: \`${report.root_file || ""}\``,
    `- Files scanned (recursive): ${s.files_scanned || 0}`,
    `- Bibliography files loaded: ${(report.bib_files || []).length} (${report.bib_entries_loaded || 0} entries)`,
    `- Detected in-text citations: ${s.total_detected || 0}`,
    `- Exact matches ready to convert: ${s.translated || 0}`,
    `- Ambiguous (left untouched): ${s.ambiguous || 0}`,
    `- Unresolved (left untouched): ${s.unresolved || 0}`,
    "",
  ];

  for (const fileReport of report.files || []) {
    lines.push(`## ${path.basename(fileReport.file)}`);
    if (fileReport.replacements && fileReport.replacements.length) {
      lines.push("### Conversions");
      for (const rep of fileReport.replacements) {
        lines.push(`- \`${rep.raw}\` -> \`${rep.latex}\``);
      }
      lines.push("");
    }
    if (fileReport.ambiguous && fileReport.ambiguous.length) {
      lines.push("### Ambiguous (review manually)");
      for (const amb of fileReport.ambiguous) {
        const cands = (amb.details || []).flatMap((d) => d.candidates || []).join(", ");
        lines.push(`- \`${amb.raw}\` (candidates: ${cands || "none"})`);
      }
      lines.push("");
    }
    if (fileReport.unresolved && fileReport.unresolved.length) {
      lines.push("### Unresolved (not in linked .bib)");
      for (const unres of fileReport.unresolved) {
        lines.push(`- \`${unres.raw}\``);
      }
      lines.push("");
    }
  }
  return lines.join("\n");
}

async function applySingleFileReplacementsViaWorkspaceEdit(document, replacements) {
  if (!Array.isArray(replacements) || replacements.length === 0) return false;
  const edit = new vscode.WorkspaceEdit();
  // Apply back-to-front so offsets stay exact inside the undoable edit batch.
  const sorted = [...replacements].sort((a, b) => b.start - a.start);
  for (const rep of sorted) {
    const start = document.positionAt(rep.start);
    const end = document.positionAt(rep.end);
    edit.replace(document.uri, new vscode.Range(start, end), rep.latex);
  }
  return await vscode.workspace.applyEdit(edit);
}

/**
 * Command: recursively translate regular in-text citations (e.g., `(Ifatunji 2024)`)
 * across the active `.tex` / draft file tree into LaTeX citations backed by linked `.bib`.
 */
async function translateCitationsCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor || editor.document.isUntitled) {
    vscode.window.showWarningMessage("Moade: open and save a .tex or draft file to translate in-text citations.");
    return;
  }

  if (editor.document.isDirty) {
    const saveChoice = await vscode.window.showInformationMessage(
      "Save the current file before scanning for in-text citations?",
      "Save & Scan",
      "Cancel"
    );
    if (saveChoice !== "Save & Scan") return;
    await editor.document.save();
  }

  const bibPaths = await discoverWorkspaceBibPaths();
  const parenciteCmd = preferredCitationCommandForProfile();
  const textciteCmd = parenciteCmd === "footcite" ? "footcite" : "textcite";

  let report;
  try {
    await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: "Scanning in-text citations..." },
      async () => {
        report = await zotClient.translateCitations(editor.document.fileName, {
          bibPaths,
          apply: false,
          parenciteCmd,
          textciteCmd,
        });
      }
    );
  } catch (err) {
    vscode.window.showErrorMessage(`Moade citation translation failed: ${err.message}`);
    return;
  }

  const summary = report.summary || {};
  if (!summary.total_detected) {
    vscode.window.showInformationMessage("Moade: no author-year in-text citations detected in this file tree.");
    return;
  }

  const actions = [];
  if (summary.translated > 0) actions.push("Apply Conversions");
  actions.push("Open Preview Report");
  if (summary.unresolved > 0) actions.push("Retry with Zotero Lookup");

  const choice = await vscode.window.showInformationMessage(
    `Found ${summary.total_detected} in-text citation(s): ${summary.translated} exact, ${summary.ambiguous} ambiguous, ${summary.unresolved} unresolved.`,
    ...actions
  );
  if (!choice) return;

  if (choice === "Open Preview Report") {
    const doc = await vscode.workspace.openTextDocument({
      language: "markdown",
      content: formatTranslationPreviewMarkdown(report),
    });
    await vscode.window.showTextDocument(doc, { preview: false });
    return;
  }

  if (choice === "Retry with Zotero Lookup") {
    try {
      await vscode.window.withProgress(
        { location: vscode.ProgressLocation.Notification, title: "Translating with Zotero fallback lookup..." },
        async () => {
          report = await zotClient.translateCitations(editor.document.fileName, {
            bibPaths,
            apply: false,
            parenciteCmd,
            textciteCmd,
            zoteroFallback: true,
          });
        }
      );
      const doc = await vscode.workspace.openTextDocument({
        language: "markdown",
        content: formatTranslationPreviewMarkdown(report),
      });
      await vscode.window.showTextDocument(doc, { preview: false, viewColumn: vscode.ViewColumn.Beside });

      const fbSummary = report.summary || {};
      if (fbSummary.translated > 0) {
        const applyFb = await vscode.window.showInformationMessage(
          `Zotero lookup resolved ${fbSummary.translated} citation(s) (${fbSummary.bib_entries_added || 0} new .bib entry/entries). Apply conversions and append new entries to linked .bib?`,
          "Apply & Append to .bib",
          "Keep Preview Only"
        );
        if (applyFb === "Apply & Append to .bib") {
          const applied = await zotClient.translateCitations(editor.document.fileName, {
            bibPaths,
            apply: true,
            parenciteCmd,
            textciteCmd,
            zoteroFallback: true,
            appendBib: bibPaths[0] || undefined,
          });
          vscode.window.showInformationMessage(
            `Applied ${applied.summary.translated} citation conversion(s) across ${applied.summary.files_scanned} file(s)` +
            (applied.summary.bib_entries_added ? ` and appended ${applied.summary.bib_entries_added} entry/entries to .bib.` : ".")
          );
        }
      }
    } catch (err) {
      vscode.window.showErrorMessage(`Zotero fallback lookup failed: ${err.message}`);
    }
    return;
  }

  if (choice === "Apply Conversions") {
    try {
      const filesWithChanges = (report.files || []).filter((f) => f.changed);
      const isSingleActiveFile =
        filesWithChanges.length === 1 &&
        path.resolve(filesWithChanges[0].file) === path.resolve(editor.document.fileName);

      if (isSingleActiveFile) {
        const ok = await applySingleFileReplacementsViaWorkspaceEdit(
          editor.document,
          filesWithChanges[0].replacements
        );
        if (ok) {
          vscode.window.showInformationMessage(
            `Applied ${filesWithChanges[0].translated_count} citation conversion(s) via undoable WorkspaceEdit (Cmd+Z to undo).`
          );
        }
      } else {
        const applied = await zotClient.translateCitations(editor.document.fileName, {
          bibPaths,
          apply: true,
          parenciteCmd,
          textciteCmd,
        });
        vscode.window.showInformationMessage(
          `Applied ${applied.summary.translated} citation conversion(s) across ${applied.summary.files_scanned} file(s).`
        );
      }
    } catch (err) {
      vscode.window.showErrorMessage(`Failed to apply citation conversions: ${err.message}`);
    }
  }
}

/**
 * Command: fuzzy-search Zotero and workspace `.bib` files for citations, notes,
 * and quotes relevant to the selected passage or current section.
 */
async function fuzzySearchSectionCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showInformationMessage("Moade: open a document and select a paragraph or section to fuzzy-search Zotero.");
    return;
  }

  const passage = getSelectionOrSectionText(editor);
  if (!passage.text) {
    vscode.window.showWarningMessage("Moade: no text found in selection or current section.");
    return;
  }

  const bibPaths = await discoverWorkspaceBibPaths();
  let result;
  try {
    await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: `Fuzzy-searching Zotero for ${passage.label}...` },
      async () => {
        result = await zotClient.fuzzySearchSection(passage.text, {
          bibPaths,
          limit: 15,
        });
      }
    );
  } catch (err) {
    vscode.window.showErrorMessage(`Moade fuzzy Zotero search failed: ${err.message}`);
    return;
  }

  const hits = (result && result.results) || [];
  const profile = (result && result.query_profile) || {};
  const memoLines = [
    `MOADE FUZZY SECTION SEARCH — ${passage.label}`,
    "=".repeat(64),
    `Corpus searched: ${result.corpus_size || 0} | Matches: ${hits.length}`,
    `Salient terms: ${(profile.terms || []).join(", ")}`,
    "",
  ];
  for (let i = 0; i < hits.length; i++) {
    const hit = hits[i];
    const authors = (hit.authors || []).join(", ") || "Unknown";
    memoLines.push(`[${i + 1}] ${authors} (${hit.year || "n.d."}). ${hit.title}`);
    memoLines.push(`    Score: ${hit.score} | Cite: ${hit.suggested_latex} | Key: ${hit.key}`);
    if (hit.reasons && hit.reasons.length) {
      memoLines.push(`    Why: ${hit.reasons.join("; ")}`);
    }
    for (const q of hit.matching_quotes || []) {
      memoLines.push(`    Quote${q.page ? ` (${q.page})` : ""}: "${q.quote}"`);
    }
    for (const n of hit.matching_notes || []) {
      memoLines.push(`    Note [${n.noteKey || ""}]: ${n.excerpt || ""}`);
    }
    memoLines.push("");
  }
  if (!hits.length) {
    memoLines.push("No relevant citations, notes, or quotes matched this passage.");
  }

  const doc = await vscode.workspace.openTextDocument({
    language: "plaintext",
    content: memoLines.join("\n"),
  });
  await vscode.window.showTextDocument(doc, { preview: false, viewColumn: vscode.ViewColumn.Beside });

  if (hits.length > 0) {
    const action = await vscode.window.showInformationMessage(
      `Found ${hits.length} matching reference(s) for ${passage.label}. Insert citation(s) into the draft?`,
      "Pick Citations to Insert",
      "Done"
    );
    if (action === "Pick Citations to Insert") {
      const picks = hits.map((h) => ({
        label: `${(h.authors || []).slice(0, 2).join(", ") || "Unknown"} (${h.year || "n.d."})`,
        description: h.citekey,
        detail: h.title,
        citekey: h.citekey,
      }));
      const selected = await vscode.window.showQuickPick(picks, {
        canPickMany: true,
        placeHolder: "Select citations to insert at cursor",
        matchOnDescription: true,
        matchOnDetail: true,
      });
      if (selected && selected.length > 0) {
        const cmd = preferredCitationCommandForProfile();
        const keys = selected.map((s) => s.citekey).join(",");
        await editor.edit((eb) => eb.insert(editor.selection.end, ` \\${cmd}{${keys}}`));
      }
    }
  }
}

/**
 * Command: generate a structured Zotero quotes-and-notes research report in `.tex` or `.log`.
 */
async function quotesNotesReportCommand() {
  const editor = vscode.window.activeTextEditor;
  const sourceChoices = [
    { label: "$(search) Search by Topic Query", value: "query", description: "Pull notes and quotes matching a keyword query" },
    ...(editor
      ? [{ label: "$(file-code) Cited Keys in Active Document", value: "active", description: "Pull quotes/notes for keys cited in this file" }]
      : []),
    { label: "$(key) Specific Zotero Item Keys", value: "keys", description: "Comma-separated Zotero item keys" },
  ];

  const sourcePick = await vscode.window.showQuickPick(sourceChoices, {
    placeHolder: "Select scope for Zotero Quotes & Notes Report",
  });
  if (!sourcePick) return;

  let query = "";
  let keys = [];

  if (sourcePick.value === "query") {
    const prefill = getQueryText(editor);
    const input = await vscode.window.showInputBox({
      prompt: "Topic query for Zotero quotes and notes",
      placeHolder: "e.g., racial capitalism, credentialing, upper echelons",
      value: prefill || "",
    });
    if (!input || !input.trim()) return;
    query = input.trim();
  } else if (sourcePick.value === "active" && editor) {
    const matches = extractCitationMatches(editor.document);
    const keySet = new Set();
    for (const m of matches) {
      for (const ke of m.keyEntries) keySet.add(ke.key);
    }
    keys = [...keySet];
    if (!keys.length) {
      vscode.window.showWarningMessage("Moade: no citation keys found in the active document.");
      return;
    }
  } else if (sourcePick.value === "keys") {
    const input = await vscode.window.showInputBox({
      prompt: "Enter comma-separated Zotero item keys",
      placeHolder: "e.g., ABC12345, DEF67890",
    });
    if (!input || !input.trim()) return;
    keys = input.split(",").map((k) => k.trim()).filter(Boolean);
  }

  const fmtPick = await vscode.window.showQuickPick(
    [
      { label: "$(file-code) LaTeX (.tex)", value: "tex", description: "Formatted with \\begin{quote}, \\parencite, and @note markers" },
      { label: "$(output) Research Log (.log)", value: "log", description: "Structured plain-text provenance log" },
    ],
    { placeHolder: "Select output format" }
  );
  if (!fmtPick) return;

  const bibPaths = await discoverWorkspaceBibPaths();
  let result;
  try {
    await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: "Building Zotero quotes & notes report..." },
      async () => {
        result = await zotClient.quotesReport({
          query: query || undefined,
          keys: keys.length ? keys : undefined,
          bibPaths,
          reportFormat: fmtPick.value,
          limit: 50,
        });
      }
    );
  } catch (err) {
    vscode.window.showErrorMessage(`Moade quotes/notes report failed: ${err.message}`);
    return;
  }

  const content = (result && result.rendered) || "No matching notes or quotes found.\n";
  const doc = await vscode.workspace.openTextDocument({
    language: fmtPick.value === "tex" ? "latex" : "plaintext",
    content,
  });
  await vscode.window.showTextDocument(doc, { preview: false });
  vscode.window.showInformationMessage(
    `Quotes & Notes report: ${result.item_count || 0} item(s), ${result.quote_count || 0} quote(s), ${result.note_count || 0} note(s).`
  );
}

/**
 * Command: run multi-scale recursive ('fractal') search across Zotero ('z).
 */
async function fractalSearchZoteroCommand() {
  const editor = vscode.window.activeTextEditor;
  const prefill = getQueryText(editor);
  const query = await vscode.window.showInputBox({
    prompt: "Fractal search across Zotero ('z) — enter concept, theme, or question",
    placeHolder: "e.g., credentialing whiteness corporate governance",
    value: prefill || "",
  });
  if (!query || !query.trim()) return;

  const fmtPick = await vscode.window.showQuickPick(
    [
      { label: "$(list-tree) Multi-scale Tree (.txt)", value: "txt", description: "Indented fractal hierarchy + cross-scale bridge works" },
      { label: "$(file-code) LaTeX Literature Outline (.tex)", value: "tex", description: "Nested LaTeX sections with \\parencite commands" },
    ],
    { placeHolder: "Select fractal search output format" }
  );
  if (!fmtPick) return;

  const bibPaths = await discoverWorkspaceBibPaths();
  let result;
  try {
    await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: "Running fractal search on Zotero..." },
      async () => {
        result = await zotClient.fractalSearch(query.trim(), {
          bibPaths,
          depth: 3,
          branching: 3,
          limit: 30,
          reportFormat: fmtPick.value,
        });
      }
    );
  } catch (err) {
    vscode.window.showErrorMessage(`Moade fractal Zotero search failed: ${err.message}`);
    return;
  }

  const content = (result && result.rendered) || "No matching records found.\n";
  const doc = await vscode.workspace.openTextDocument({
    language: fmtPick.value === "tex" ? "latex" : "plaintext",
    content,
  });
  await vscode.window.showTextDocument(doc, { preview: false });
  const metrics = result.metrics || {};
  vscode.window.showInformationMessage(
    `Fractal Zotero search: ${result.retrieved_count || 0} item(s), depth ${metrics.depth_reached || 0}, ${(result.bridges || []).length} bridge work(s).`
  );
}

module.exports = {
  discoverWorkspaceBibPaths,
  getSelectionOrSectionText,
  formatTranslationPreviewMarkdown,
  applySingleFileReplacementsViaWorkspaceEdit,
  translateCitationsCommand,
  fuzzySearchSectionCommand,
  quotesNotesReportCommand,
  fractalSearchZoteroCommand,
};
