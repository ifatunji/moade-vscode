"use strict";

const vscode = require("vscode");
const {
  CITE_REGEX,
  REF_REGEX,
  SUPPORT_MARKERS,
  RESPONSE_MARKERS,
  getConfig,
  isSupportedDocument,
  preferredCitationCommandForProfile,
  toTitleCase,
  countWords,
  matchesExcludePattern
} = require("./config");
const {
  pendingDiagnosticTimers,
  getWorkspaceBibIndex,
  getWorkspaceLabelIndex,
  getWorkspaceTerminologyIndex,
  extractTerminologyVariantsFromText
} = require("./cache");
const { parseSections, parseMarkerEvents } = require("./markers");
const { getDiagnosticsSuppression } = require("./drafting-mode");

const TERMINOLOGY_PAIR_REGEX = /\b[A-Za-z]{4,}(?:[-\s])[A-Za-z]{4,}\b/;
const diagnosticRunStates = new Map();

// ── helpers ──────────────────────────────────────────────────────────────────

function toDiagnostic(document, startOffset, endOffset, message, severity, code) {
  const start = document.positionAt(startOffset);
  const end   = document.positionAt(endOffset);
  const d = new vscode.Diagnostic(new vscode.Range(start, end), message, severity);
  d.source = "moade";
  d.code   = code;
  return d;
}

function parseCommandArgumentKeys(argText, argStartOffset) {
  const keys = [];
  const keyRegex = /[^,\s]+/g;
  let m;
  while ((m = keyRegex.exec(argText)) !== null) {
    keys.push({ key: m[0], startOffset: argStartOffset + m.index, endOffset: argStartOffset + m.index + m[0].length });
  }
  return keys;
}

function extractCitationMatches(document, text = document.getText()) {
  const matches = [];
  CITE_REGEX.lastIndex = 0;
  let match;
  while ((match = CITE_REGEX.exec(text)) !== null) {
    const fullText = match[0];
    const command  = (match[1] || "cite").toLowerCase();
    const keyList  = match[2] || "";
    const argStart = match.index + fullText.lastIndexOf("{") + 1;
    matches.push({ command, keyList, keyEntries: parseCommandArgumentKeys(keyList, argStart), startOffset: match.index, endOffset: match.index + fullText.length, fullText });
  }
  return matches;
}

function extractReferenceMatches(document, text = document.getText()) {
  const matches = [];
  REF_REGEX.lastIndex = 0;
  let match;
  while ((match = REF_REGEX.exec(text)) !== null) {
    const fullText = match[0];
    const keyList  = match[1] || "";
    const argStart = match.index + fullText.lastIndexOf("{") + 1;
    matches.push({ keyList, keyEntries: parseCommandArgumentKeys(keyList, argStart), startOffset: match.index, endOffset: match.index + fullText.length });
  }
  return matches;
}

// ── citation diagnostics ─────────────────────────────────────────────────────

function pushCitationDiagnostics(document, diagnostics, citationMatches, bibIndex) {
  const styleProfile   = String(getConfig().get("styleProfile", "apa")).toLowerCase();
  const preferredCmd   = preferredCitationCommandForProfile();

  for (const citation of citationMatches) {
    const command   = citation.command;
    const seenInCmd = new Set();
    for (const keyEntry of citation.keyEntries) {
      const key = keyEntry.key;
      if (seenInCmd.has(key)) {
        diagnostics.push(toDiagnostic(document, keyEntry.startOffset, keyEntry.endOffset,
          `Duplicate citation key '${key}' in the same command.`,
          vscode.DiagnosticSeverity.Warning, "moade.duplicateCitationKey"));
      }
      seenInCmd.add(key);
      if (!bibIndex.keys.has(key)) {
        diagnostics.push(toDiagnostic(document, keyEntry.startOffset, keyEntry.endOffset,
          `Citation key '${key}' not found in workspace bibliography files.`,
          vscode.DiagnosticSeverity.Warning, "moade.unresolvedCitation"));
      }
    }
    if (styleProfile === "apa" && command.includes("footcite")) {
      diagnostics.push(toDiagnostic(document, citation.startOffset, citation.endOffset,
        "APA profile prefers parenthetical citation commands over footnote citations.",
        vscode.DiagnosticSeverity.Information, "moade.styleProfileCitation"));
    }
    if (styleProfile === "chicago" && ["parencite", "textcite", "autocite"].includes(command)) {
      diagnostics.push(toDiagnostic(document, citation.startOffset, citation.endOffset,
        "Chicago profile commonly uses note-style citation commands (e.g., \\footcite).",
        vscode.DiagnosticSeverity.Information, "moade.styleProfileCitation"));
    }
    if (styleProfile === "department" && command !== "nocite" && command !== preferredCmd) {
      diagnostics.push(toDiagnostic(document, citation.startOffset, citation.endOffset,
        `Department profile prefers \\${preferredCmd}{...} instead of \\${command}{...}.`,
        vscode.DiagnosticSeverity.Information, "moade.styleProfileCitation"));
    }
  }
}

// ── reference diagnostics ────────────────────────────────────────────────────

function pushReferenceDiagnostics(document, diagnostics, refMatches, labelIndex) {
  for (const reference of refMatches) {
    for (const keyEntry of reference.keyEntries) {
      const locations = labelIndex.byLabel.get(keyEntry.key) || [];
      if (!locations.length) {
        diagnostics.push(toDiagnostic(document, keyEntry.startOffset, keyEntry.endOffset,
          `Reference '${keyEntry.key}' has no matching \\label{${keyEntry.key}} in the workspace.`,
          vscode.DiagnosticSeverity.Warning, "moade.unresolvedReference"));
      }
    }
  }
  for (const [label, locations] of labelIndex.duplicates.entries()) {
    for (const location of locations.filter((l) => l.uri.toString() === document.uri.toString())) {
      const d = new vscode.Diagnostic(location.range,
        `Label '${label}' is defined multiple times in this workspace.`,
        vscode.DiagnosticSeverity.Warning);
      d.code = "moade.duplicateLabel";
      d.source = "moade";
      diagnostics.push(d);
    }
  }
}

// ── heading diagnostics ───────────────────────────────────────────────────────

function isHeadingStyleCandidate(title) {
  return !!title && !/[\\$]/.test(title);
}

function pushHeadingDiagnostics(document, diagnostics, sections) {
  for (const section of sections) {
    if (!isHeadingStyleCandidate(section.title)) continue;
    const normalized = toTitleCase(section.title);
    if (normalized === section.title) continue;
    const lineText = document.lineAt(section.startLine).text;
    const titleIndex = lineText.indexOf(section.title);
    if (titleIndex < 0) continue;
    const lineStart = document.offsetAt(new vscode.Position(section.startLine, 0));
    diagnostics.push(toDiagnostic(document, lineStart + titleIndex, lineStart + titleIndex + section.title.length,
      `Heading can be normalized to '${normalized}'.`,
      vscode.DiagnosticSeverity.Information, "moade.headingNormalization"));
  }
}

// ── writing quality diagnostics ───────────────────────────────────────────────

function pushWritingDiagnostics(document, diagnostics, markerEvents, text = document.getText()) {
  const maxHedges = Number(getConfig().get("maxHedgesPerParagraph", 3));

  // Hedge overuse
  const paraRegex  = /[\s\S]+?(?:\n\s*\n|$)/g;
  const hedgeRegex = /\b(maybe|perhaps|possibly|likely|arguably|somewhat|appears to|seems to|might|could|may)\b/gi;
  let paraMatch;
  while ((paraMatch = paraRegex.exec(text)) !== null) {
    const para = paraMatch[0];
    const hedgeCount = (para.match(hedgeRegex) || []).length;
    if (hedgeCount > maxHedges) {
      diagnostics.push(toDiagnostic(document, paraMatch.index, paraMatch.index + para.length,
        `Paragraph uses ${hedgeCount} hedging terms; consider tightening claims or evidentiary support.`,
        vscode.DiagnosticSeverity.Information, "moade.hedgeOveruse"));
    }
  }

  // Weak transitions
  const weakTransitionRegex = /(^|[.!?]\s+|\n)\s*(Additionally|Also|Furthermore|Moreover|In addition|It should be noted that|It is important to note that)\b/gi;
  let transitionMatch;
  while ((transitionMatch = weakTransitionRegex.exec(text)) !== null) {
    const phrase = transitionMatch[2];
    const phraseIndex = transitionMatch.index + transitionMatch[0].lastIndexOf(phrase);
    diagnostics.push(toDiagnostic(document, phraseIndex, phraseIndex + phrase.length,
      `Weak transition '${phrase}'; consider a stronger logical connector.`,
      vscode.DiagnosticSeverity.Information, "moade.weakTransition"));
  }

  // Passive voice
  const passiveRegex = /\b(?:is|are|was|were|be|been|being)\s+[a-z]+ed\b/gi;
  let passiveMatch;
  while ((passiveMatch = passiveRegex.exec(text)) !== null) {
    diagnostics.push(toDiagnostic(document, passiveMatch.index, passiveMatch.index + passiveMatch[0].length,
      "Possible passive voice; consider active framing where clarity benefits.",
      vscode.DiagnosticSeverity.Information, "moade.passiveVoice"));
  }

  // Nominalization overuse (verb-to-noun transforms)
  const nominalizationRegex = /\b(the\s+(?:achievement|assessment|implementation|development|establishment|improvement|measurement|performance|provision|reduction|replacement|utilization)\s+of)\b/gi;
  let nomMatch;
  while ((nomMatch = nominalizationRegex.exec(text)) !== null) {
    diagnostics.push(toDiagnostic(document, nomMatch.index, nomMatch.index + nomMatch[0].length,
      `Nominalization '${nomMatch[0].trim()}' detected; consider a direct verbal form.`,
      vscode.DiagnosticSeverity.Information, "moade.nominalization"));
  }

  // Undefined terms (repeated quoted terms without @definition marker)
  const hasDefinitionMarker = markerEvents.some((e) => e.marker === "definition");
  const quotedTermRegex = /[""]([A-Za-z][A-Za-z\s-]{2,40})[""]/g;
  const termStats = new Map();
  let termMatch;
  while ((termMatch = quotedTermRegex.exec(text)) !== null) {
    const term = termMatch[1].trim().toLowerCase();
    if (!termStats.has(term)) termStats.set(term, { count: 1, start: termMatch.index + termMatch[0].indexOf(termMatch[1]), raw: termMatch[1] });
    else termStats.get(term).count++;
  }
  if (!hasDefinitionMarker) {
    for (const stat of termStats.values()) {
      if (stat.count < 2) continue;
      const ctxStart = Math.max(0, stat.start - 250);
      if (/\bdefine\b|\bdefined\b|\bdefinition\b/.test(text.slice(ctxStart, stat.start).toLowerCase())) continue;
      diagnostics.push(toDiagnostic(document, stat.start, stat.start + stat.raw.length,
        `Term '${stat.raw}' appears repeatedly without a nearby @definition marker.`,
        vscode.DiagnosticSeverity.Hint, "moade.undefinedTerm"));
    }
  }

  // Annotation markers as warnings/hints
  const annotationRegex = /(?:^|\n)[ \t]*(?:%|<!--\s*)[ \t]*@(todo|revise|question|flag)(?::start)?[ \t]*:?[ \t]*([^\n]*)/gi;
  let annotMatch;
  while ((annotMatch = annotationRegex.exec(text)) !== null) {
    const marker = annotMatch[1].toLowerCase();
    const content = (annotMatch[2] || "").trim();
    // The `(?:^|\n)` prefix puts annotMatch.index on the preceding newline
    // when not at start-of-text; step past it so positionAt lands on the
    // annotation's own line, not the line above.
    const contentOffset = annotMatch[0].startsWith("\n") ? annotMatch.index + 1 : annotMatch.index;
    const lineStart = document.positionAt(contentOffset).line;
    const lineTextObj = document.lineAt(lineStart);
    diagnostics.push(toDiagnostic(document,
      document.offsetAt(lineTextObj.range.start),
      document.offsetAt(lineTextObj.range.end),
      `@${marker}${content ? `: ${content}` : ""}`,
      marker === "todo" || marker === "revise" ? vscode.DiagnosticSeverity.Warning : vscode.DiagnosticSeverity.Information,
      `moade.annotation.${marker}`));
  }
}

// ── argument flow diagnostics ─────────────────────────────────────────────────

function pushArgumentFlowDiagnostics(document, diagnostics, markerEvents, citationMatches) {
  const supportLines = new Set();
  for (const event of markerEvents) {
    if (SUPPORT_MARKERS.has(event.marker)) supportLines.add(event.lineNumber);
  }
  for (const citation of citationMatches) {
    supportLines.add(document.positionAt(citation.startOffset).line);
  }

  const claimEvents = markerEvents.filter((e) => e.marker === "claim" && e.kind !== "end");
  for (let i = 0; i < claimEvents.length; i++) {
    const claimLine = claimEvents[i].lineNumber;
    const nextClaimLine = i + 1 < claimEvents.length ? claimEvents[i + 1].lineNumber : claimLine + 60;
    const searchEnd = Math.min(document.lineCount - 1, nextClaimLine);
    let hasSupport = false;
    for (let line = claimLine + 1; line <= searchEnd; line++) {
      if (supportLines.has(line)) { hasSupport = true; break; }
    }
    if (!hasSupport) {
      const lineText = document.lineAt(claimLine).text;
      const lineStart = document.offsetAt(new vscode.Position(claimLine, 0));
      diagnostics.push(toDiagnostic(document, lineStart, lineStart + lineText.length,
        "Claim appears without nearby support marker or citation evidence.",
        vscode.DiagnosticSeverity.Warning, "moade.claimWithoutSupport"));
    }
  }

  const inferenceRegex = /\b(therefore|thus|hence|consequently)\b/i;
  for (let lineNumber = 0; lineNumber < document.lineCount; lineNumber++) {
    const lineText = document.lineAt(lineNumber).text;
    if (!inferenceRegex.test(lineText)) continue;
    let hasRecentSupport = false;
    for (let line = Math.max(0, lineNumber - 4); line <= lineNumber; line++) {
      if (supportLines.has(line)) { hasRecentSupport = true; break; }
    }
    if (!hasRecentSupport) {
      const lineStart = document.offsetAt(new vscode.Position(lineNumber, 0));
      diagnostics.push(toDiagnostic(document, lineStart, lineStart + lineText.length,
        "Inference marker found without recent support cue (data/evidence/citation).",
        vscode.DiagnosticSeverity.Information, "moade.unsupportedInference"));
    }
  }

  const hasClaim    = claimEvents.length > 0;
  const hasResponse = markerEvents.some((e) => RESPONSE_MARKERS.has(e.marker));
  if (hasClaim && !hasResponse) {
    const claimLine = claimEvents[0].lineNumber;
    const lineText  = document.lineAt(claimLine).text;
    const lineStart = document.offsetAt(new vscode.Position(claimLine, 0));
    diagnostics.push(toDiagnostic(document, lineStart, lineStart + lineText.length,
      "Claims detected without objection/counterargument/reply markers.",
      vscode.DiagnosticSeverity.Information, "moade.missingObjectionHandling"));
  }
}

// ── quote diagnostics ─────────────────────────────────────────────────────────

function pushQuoteDiagnostics(document, diagnostics, citationMatches, { muteLatex = false } = {}) {
  const maxQuoteWords = Number(getConfig().get("maxQuoteWords", 80));
  const beginRegex = /^\s*\\begin\{(quote|quotation|displayquote|verse)\}/i;
  const endRegex   = /^\s*\\end\{(quote|quotation|displayquote|verse)\}/i;
  const quoteStack = [];

  for (let lineNumber = 0; lineNumber < document.lineCount; lineNumber++) {
    const lineText = document.lineAt(lineNumber).text;
    const beginMatch = lineText.match(beginRegex);
    if (beginMatch) { quoteStack.push({ env: beginMatch[1].toLowerCase(), lineNumber }); continue; }
    const endMatch = lineText.match(endRegex);
    if (!endMatch) continue;
    const env = endMatch[1].toLowerCase();
    for (let i = quoteStack.length - 1; i >= 0; i--) {
      if (quoteStack[i].env !== env) continue;
      const startLine = quoteStack[i].lineNumber;
      quoteStack.splice(i, 1);
      const contentStart = Math.min(document.lineCount - 1, startLine + 1);
      const contentEnd   = Math.max(contentStart, lineNumber - 1);
      const contentRange = new vscode.Range(new vscode.Position(contentStart, 0), new vscode.Position(contentEnd, document.lineAt(contentEnd).text.length));
      const words = countWords(document.getText(contentRange));
      if (words > maxQuoteWords) {
        const sOffset = document.offsetAt(new vscode.Position(startLine, 0));
        const eOffset = document.offsetAt(new vscode.Position(lineNumber, document.lineAt(lineNumber).text.length));
        diagnostics.push(toDiagnostic(document, sOffset, eOffset,
          `Quote block contains ${words} words (configured limit: ${maxQuoteWords}).`,
          vscode.DiagnosticSeverity.Warning, "moade.longQuote"));
      }
      if (!muteLatex) {
        const attrWindowEnd = Math.min(document.lineCount - 1, lineNumber + 2);
        const attrText = document.getText(new vscode.Range(new vscode.Position(lineNumber, 0), new vscode.Position(attrWindowEnd, document.lineAt(attrWindowEnd).text.length)));
        if (!/\\(?:[A-Za-z]*cite[A-Za-z]*|footcite|footnote)\b/.test(attrText)) {
          const lineStart = document.offsetAt(new vscode.Position(lineNumber, 0));
          diagnostics.push(toDiagnostic(document, lineStart, lineStart + document.lineAt(lineNumber).text.length,
            "Quote block appears without nearby attribution/citation.",
            vscode.DiagnosticSeverity.Warning, "moade.missingCitationAfterQuote"));
        }
      }
      break;
    }
  }

  if (muteLatex) return;

  // Inline direct quotes missing page locators
  for (let lineNumber = 0; lineNumber < document.lineCount; lineNumber++) {
    const lineText = document.lineAt(lineNumber).text;
    if (!/[""][^""]{15,}[""]/.test(lineText)) continue;
    if (!/\\(?:[A-Za-z]*cite[A-Za-z]*|footcite)\*?(?:\[[^\]]*\]){0,2}\{[^}]+\}/.test(lineText)) continue;
    if (/\bp{1,2}\.\s*\d+/.test(lineText) || /\[[^\]]*\d+[^\]]*\]/.test(lineText)) continue;
    const quoteStart = lineText.search(/[""]/);
    const quoteEnd   = Math.max(lineText.lastIndexOf('"'), lineText.lastIndexOf('\u201d'));
    const lineStartOffset = document.offsetAt(new vscode.Position(lineNumber, 0));
    diagnostics.push(toDiagnostic(document,
      lineStartOffset + Math.max(0, quoteStart),
      lineStartOffset + (quoteEnd > quoteStart ? quoteEnd + 1 : lineText.length),
      "Direct quote citation may need a page locator (e.g., [p. 10]).",
      vscode.DiagnosticSeverity.Information, "moade.quoteNeedsPageNumber"));
  }
}

// ── terminology diagnostics ───────────────────────────────────────────────────

function pushTerminologyDiagnostics(document, diagnostics, workspaceTerminologyIndex, text = document.getText()) {
  if (!getConfig().get("enableTerminologyDiagnostics", true)) return;

  // Single pass over the document: bucket each 4+letter-word pair by its
  // canonical form, then emit at most one diagnostic per occurrence when the
  // canonical has a workspace-preferred form and the local form differs.
  // The previous implementation rescanned the entire document once per
  // canonical form, which was O(canonicals × documentLength) — quadratic on
  // long drafts with many compound terms.
  const occurrenceRegex = /\b([A-Za-z]{4,})([-\s])([A-Za-z]{4,})\b/g;
  const occurrencesByCanonical = new Map();
  let match;
  while ((match = occurrenceRegex.exec(text)) !== null) {
    const canonical = `${match[1]}${match[3]}`.toLowerCase();
    const form = `${match[1]}${match[2]}${match[3]}`.toLowerCase();
    let bucket = occurrencesByCanonical.get(canonical);
    if (!bucket) {
      bucket = { forms: new Set(), hits: [] };
      occurrencesByCanonical.set(canonical, bucket);
    }
    bucket.forms.add(form);
    bucket.hits.push({ index: match.index, length: match[0].length, raw: match[0], form });
  }

  for (const [canonical, bucket] of occurrencesByCanonical.entries()) {
    if (bucket.forms.size < 2 && !workspaceTerminologyIndex.byCanonical.has(canonical)) continue;
    const workspacePreferred = workspaceTerminologyIndex.preferredByCanonical.get(canonical);
    if (!workspacePreferred) continue;
    for (const hit of bucket.hits) {
      if (hit.form === workspacePreferred) continue;
      diagnostics.push(toDiagnostic(document, hit.index, hit.index + hit.length,
        `Terminology variant '${hit.raw}' differs from dominant workspace form '${workspacePreferred}'.`,
        vscode.DiagnosticSeverity.Information, "moade.terminologyVariant"));
    }
  }
}

// ── main compute entry ────────────────────────────────────────────────────────

async function computeDiagnostics(document, markerRegexes, options = {}) {
  const bypassEnableFlag = !!options.bypassEnableFlag;
  const bypassDraftingMode = !!options.bypassDraftingMode;
  if ((!bypassEnableFlag && !getConfig().get("enableDiagnostics", true)) || !isSupportedDocument(document)) {
    return [];
  }
  const excludePatterns = getConfig().get("diagnosticsExclude", []);
  if (!bypassDraftingMode && matchesExcludePattern(document.fileName, excludePatterns)) return [];

  const suppression = bypassDraftingMode
    ? { active: false, muteLatex: false, muteWriting: false }
    : getDiagnosticsSuppression(document);

  if (suppression.muteLatex && suppression.muteWriting) {
    return [];
  }

  const text = document.getText();
  const diagnostics     = [];
  const markerEvents    = parseMarkerEvents(document, markerRegexes);
  const citationMatches = extractCitationMatches(document, text);
  const refMatches      = suppression.muteLatex ? [] : extractReferenceMatches(document, text);
  const sections        = suppression.muteWriting ? [] : parseSections(document);
  const needsBibIndex   = !suppression.muteLatex && citationMatches.length > 0;
  const needsLabelIndex = !suppression.muteLatex && (refMatches.length > 0 || text.includes("\\label{"));
  const needsTerminologyIndex = !suppression.muteWriting &&
    getConfig().get("enableTerminologyDiagnostics", true) &&
    TERMINOLOGY_PAIR_REGEX.test(text);

  // Workspace indexes can each open every manuscript in a large project.
  // Build them only for a feature present in the active document; completion,
  // definition, and project-report commands retain their own on-demand calls.
  const [bibIndex, labelIndex, terminologyIndex] = await Promise.all([
    needsBibIndex ? getWorkspaceBibIndex() : null,
    needsLabelIndex ? getWorkspaceLabelIndex() : null,
    needsTerminologyIndex ? getWorkspaceTerminologyIndex() : null
  ]);
  if (bibIndex) pushCitationDiagnostics(document, diagnostics, citationMatches, bibIndex);
  if (labelIndex) pushReferenceDiagnostics(document, diagnostics, refMatches, labelIndex);
  if (!suppression.muteWriting) {
    pushHeadingDiagnostics(document, diagnostics, sections);
    pushWritingDiagnostics(document, diagnostics, markerEvents, text);
    pushArgumentFlowDiagnostics(document, diagnostics, markerEvents, citationMatches);
    pushQuoteDiagnostics(document, diagnostics, citationMatches, { muteLatex: suppression.muteLatex });
    if (terminologyIndex) pushTerminologyDiagnostics(document, diagnostics, terminologyIndex, text);
  }
  return diagnostics;
}

// ── scheduling ────────────────────────────────────────────────────────────────

function queueDiagnosticsRun(key, document, runDiagnosticsFn) {
  let state = diagnosticRunStates.get(key);
  if (!state || state.cancelled) {
    state = {
      cancelled: false,
      document,
      runDiagnosticsFn,
      requestVersion: 0,
      running: false
    };
    diagnosticRunStates.set(key, state);
  }

  state.document = document;
  state.runDiagnosticsFn = runDiagnosticsFn;
  state.requestVersion++;
  if (state.running) return;
  state.running = true;

  // A diagnostic pass can await workspace indexes. Serialize per document so
  // rapid edits coalesce into one follow-up pass instead of running multiple
  // full-document scans concurrently in the extension host.
  void (async () => {
    try {
      while (!state.cancelled) {
        const requestVersion = state.requestVersion;
        const currentDocument = state.document;
        const currentRun = state.runDiagnosticsFn;
        try {
          await currentRun(currentDocument);
        } catch (err) {
          console.error("[moade] scheduled diagnostics failed", err);
        }
        if (state.cancelled || state.requestVersion === requestVersion) break;
      }
    } finally {
      state.running = false;
      if (diagnosticRunStates.get(key) === state) diagnosticRunStates.delete(key);
    }
  })();
}

function scheduleDiagnostics(document, runDiagnosticsFn, delayMs = 450) {
  if (!isSupportedDocument(document)) return;
  const key = document.uri.toString();
  if (pendingDiagnosticTimers.has(key)) clearTimeout(pendingDiagnosticTimers.get(key));
  const timer = setTimeout(() => {
    if (pendingDiagnosticTimers.get(key) !== timer) return;
    pendingDiagnosticTimers.delete(key);
    queueDiagnosticsRun(key, document, runDiagnosticsFn);
  }, delayMs);
  pendingDiagnosticTimers.set(key, timer);
}

function clearScheduledDiagnostics(document) {
  const key = document.uri.toString();
  if (pendingDiagnosticTimers.has(key)) {
    clearTimeout(pendingDiagnosticTimers.get(key));
    pendingDiagnosticTimers.delete(key);
  }
  const state = diagnosticRunStates.get(key);
  if (state) {
    state.cancelled = true;
    state.requestVersion++;
    diagnosticRunStates.delete(key);
  }
}

async function refreshAllDiagnostics(runDiagnostics, markAllDirty) {
  try {
    markAllDirty();
    const docs = vscode.workspace.textDocuments.filter(isSupportedDocument);
    await Promise.all(docs.map(runDiagnostics));
    vscode.window.showInformationMessage("Moade diagnostics refreshed.");
  } catch (err) {
    console.error("[moade] refresh diagnostics failed", err);
    vscode.window.showErrorMessage(
      `Moade diagnostics refresh failed: ${err.message || String(err)}`
    );
  }
}

module.exports = {
  computeDiagnostics,
  scheduleDiagnostics,
  clearScheduledDiagnostics,
  refreshAllDiagnostics,
  extractCitationMatches,
  extractReferenceMatches
};
