"use strict";

const vscode = require("vscode");
const { getConfiguredMarkers, preferredCitationCommandForProfile, normalizeCode, toTitleCase } = require("./config");
const { workspaceCache, getWorkspaceBibIndex, getWorkspaceLabelIndex } = require("./cache");

const NOMINALIZATION_REPLACEMENTS = {
  achievement: "achieving",
  assessment: "assessing",
  implementation: "implementing",
  development: "developing",
  establishment: "establishing",
  improvement: "improving",
  measurement: "measuring",
  performance: "performing",
  provision: "providing",
  reduction: "reducing",
  replacement: "replacing",
  utilization: "using",
};

function inMarkerCompletionContext(linePrefix) {
  return /(?:^|\s)(?:%|<!--\s*)\s*@([A-Za-z\-]*)$/.test(linePrefix);
}

function inCitationCompletionContext(linePrefix) {
  return /\\(?:[A-Za-z]*cite[A-Za-z]*|nocite)\*?(?:\[[^\]]*\]){0,2}\{[^{}]*$/i.test(linePrefix);
}

function inReferenceCompletionContext(linePrefix) {
  return /\\(?:ref|eqref|autoref|cref|Cref|pageref|nameref|vref)\*?\{[^{}]*$/i.test(linePrefix);
}

async function provideCompletionItems(document, position) {
  const linePrefix = document.lineAt(position.line).text.slice(0, position.character);
  const markers = getConfiguredMarkers();

  if (inMarkerCompletionContext(linePrefix)) {
    return markers.map((marker) => {
      const item = new vscode.CompletionItem(marker, vscode.CompletionItemKind.Keyword);
      item.insertText = marker;
      item.detail = "Moade marker";
      return item;
    });
  }

  if (inCitationCompletionContext(linePrefix)) {
    const bibIndex = await getWorkspaceBibIndex();
    const currentArg = linePrefix.match(/\{([^{}]*)$/);
    const used = new Set(
      currentArg && currentArg[1]
        ? currentArg[1].split(",").map((k) => k.trim()).filter(Boolean)
        : []
    );
    return [...bibIndex.byKey.keys()]
      .filter((key) => !used.has(key))
      .sort((a, b) => a.localeCompare(b))
      .map((key) => {
        const item = new vscode.CompletionItem(key, vscode.CompletionItemKind.Reference);
        const entries = bibIndex.byKey.get(key) || [];
        if (entries[0]) item.detail = `Bibliography key (${entries[0].type})`;
        return item;
      });
  }

  if (inReferenceCompletionContext(linePrefix)) {
    const labelIndex = await getWorkspaceLabelIndex();
    return [...labelIndex.byLabel.keys()].sort((a, b) => a.localeCompare(b)).map((label) => {
      const item = new vscode.CompletionItem(label, vscode.CompletionItemKind.Reference);
      item.detail = "Workspace label";
      return item;
    });
  }

  return undefined;
}

function getReferenceKeyAtPosition(document, position) {
  const lineText = document.lineAt(position.line).text;
  const regex = /\\(?:ref|eqref|autoref|cref|Cref|pageref|nameref|vref)\*?\{([^}]*)\}/g;
  let match;
  while ((match = regex.exec(lineText)) !== null) {
    const argStart = match.index + match[0].lastIndexOf("{") + 1;
    const argText = match[1] || "";
    const keyRegex = /[^,\s]+/g;
    let keyMatch;
    while ((keyMatch = keyRegex.exec(argText)) !== null) {
      const start = argStart + keyMatch.index;
      const end = start + keyMatch[0].length;
      if (position.character >= start && position.character <= end) return keyMatch[0];
    }
  }
  return null;
}

function getCitationKeyAtPosition(document, position) {
  const lineText = document.lineAt(position.line).text;
  const regex = /\\(?:[A-Za-z]*cite[A-Za-z]*|nocite)\*?(?:\[[^\]]*\]){0,2}\{([^}]*)\}/g;
  let match;
  while ((match = regex.exec(lineText)) !== null) {
    const argStart = match.index + match[0].lastIndexOf("{") + 1;
    const argText = match[1] || "";
    const keyRegex = /[^,\s]+/g;
    let keyMatch;
    while ((keyMatch = keyRegex.exec(argText)) !== null) {
      const start = argStart + keyMatch.index;
      const end = start + keyMatch[0].length;
      if (position.character >= start && position.character <= end) return keyMatch[0];
    }
  }
  return null;
}

function matchInitialCase(source, replacement) {
  if (!source || !replacement) return replacement;
  if (/^[A-Z]/.test(source) && !/^[A-Z]/.test(replacement)) {
    return replacement.charAt(0).toUpperCase() + replacement.slice(1);
  }
  return replacement;
}

function commentMarkerLine(document, markerText) {
  const isMarkdown = document.languageId === "markdown";
  return isMarkdown ? `<!-- ${markerText} -->` : `% ${markerText}`;
}

function makeReplaceAction(document, diagnostic, title, range, replacement, preferred = false) {
  const action = new vscode.CodeAction(title, vscode.CodeActionKind.QuickFix);
  action.diagnostics = [diagnostic];
  action.isPreferred = preferred;
  const edit = new vscode.WorkspaceEdit();
  edit.replace(document.uri, range, replacement);
  action.edit = edit;
  return action;
}

function createInsertCitationCodeAction(document, diagnostic) {
  const preferredCommand = preferredCitationCommandForProfile();
  const line = document.lineAt(diagnostic.range.end.line);
  if (/\\(?:[A-Za-z]*cite[A-Za-z]*|footcite|footnote)\b/.test(line.text)) return null;
  const action = new vscode.CodeAction(
    `Insert citation placeholder (\\${preferredCommand}{TODO})`,
    vscode.CodeActionKind.QuickFix
  );
  action.diagnostics = [diagnostic];
  action.isPreferred = true;
  const edit = new vscode.WorkspaceEdit();
  edit.insert(document.uri, new vscode.Position(diagnostic.range.end.line, line.text.length), ` \\${preferredCommand}{TODO}`);
  action.edit = edit;
  return action;
}

function createNormalizeHeadingCodeAction(document, diagnostic) {
  const lineNumber = diagnostic.range.start.line;
  const line = document.lineAt(lineNumber);
  const text = line.text;
  let originalTitle = null;

  const latexMatch = text.match(/^\s*\\(?:part|chapter|section|subsection|subsubsection|paragraph|subparagraph)\*?\{([^}]*)\}/);
  const mdMatch = text.match(/^[ \t]*#{1,}\s+(.+?)(?:\s+#+)?\s*$/);
  const bracketMatch = text.match(/^[ \t]*\[([^\]]+)\]\s*(.*?)\s*$/);

  if (latexMatch) {
    originalTitle = latexMatch[1];
  } else if (mdMatch) {
    originalTitle = mdMatch[1];
  } else if (bracketMatch) {
    originalTitle = bracketMatch[2] ? `${bracketMatch[1]} ${bracketMatch[2]}` : bracketMatch[1];
  } else {
    originalTitle = document.getText(diagnostic.range);
  }

  if (!originalTitle) return null;
  const normalizedTitle = toTitleCase(originalTitle);
  if (normalizedTitle === originalTitle) return null;

  const idx = text.indexOf(originalTitle);
  if (idx < 0) return null;

  const replaceRange = new vscode.Range(
    new vscode.Position(lineNumber, idx),
    new vscode.Position(lineNumber, idx + originalTitle.length)
  );
  return makeReplaceAction(document, diagnostic, `Normalize heading: '${normalizedTitle}'`, replaceRange, normalizedTitle, true);
}

function createDuplicateCitationCodeAction(document, diagnostic) {
  const lineNumber = diagnostic.range.start.line;
  const lineText = document.lineAt(lineNumber).text;
  const startChar = diagnostic.range.start.character;
  const endChar = diagnostic.range.end.character;

  // Remove the duplicate key along with its preceding comma/whitespace (or trailing comma)
  let removeStart = startChar;
  let removeEnd = endChar;
  const before = lineText.slice(0, startChar);
  const prevComma = before.match(/,\s*$/);
  if (prevComma) {
    removeStart -= prevComma[0].length;
  } else {
    const after = lineText.slice(endChar);
    const nextComma = after.match(/^\s*,\s*/);
    if (nextComma) removeEnd += nextComma[0].length;
  }
  const range = new vscode.Range(
    new vscode.Position(lineNumber, removeStart),
    new vscode.Position(lineNumber, removeEnd)
  );
  const dupKey = document.getText(diagnostic.range);
  return makeReplaceAction(document, diagnostic, `Remove duplicate citation key '${dupKey}'`, range, "", true);
}

function createStyleProfileCitationCodeAction(document, diagnostic) {
  const preferredCmd = preferredCitationCommandForProfile();
  const original = document.getText(diagnostic.range);
  const rewritten = original.replace(/^\\([A-Za-z]*cite[A-Za-z]*)/, `\\${preferredCmd}`);
  if (rewritten === original) return null;
  return makeReplaceAction(
    document,
    diagnostic,
    `Convert to \\${preferredCmd}{...}`,
    diagnostic.range,
    rewritten,
    true
  );
}

function createTerminologyVariantCodeAction(document, diagnostic) {
  const match = String(diagnostic.message || "").match(/dominant workspace form '([^']+)'/);
  if (!match) return null;
  const preferred = matchInitialCase(document.getText(diagnostic.range), match[1]);
  return makeReplaceAction(
    document,
    diagnostic,
    `Use workspace form '${preferred}'`,
    diagnostic.range,
    preferred,
    true
  );
}

function createNominalizationCodeAction(document, diagnostic) {
  const raw = document.getText(diagnostic.range);
  const match = raw.match(/\bthe\s+([A-Za-z]+)\s+of\b/i);
  if (!match) return null;
  const verb = NOMINALIZATION_REPLACEMENTS[match[1].toLowerCase()];
  if (!verb) return null;
  const replacement = matchInitialCase(raw.trim(), verb);
  return makeReplaceAction(
    document,
    diagnostic,
    `Replace nominalization with '${replacement}'`,
    diagnostic.range,
    replacement,
    true
  );
}

function levenshteinDistance(a, b) {
  const s = String(a || "").toLowerCase();
  const t = String(b || "").toLowerCase();
  if (s === t) return 0;
  if (!s.length) return t.length;
  if (!t.length) return s.length;
  let prev = new Array(t.length + 1);
  let curr = new Array(t.length + 1);
  for (let j = 0; j <= t.length; j++) prev[j] = j;
  for (let i = 1; i <= s.length; i++) {
    curr[0] = i;
    for (let j = 1; j <= t.length; j++) {
      const cost = s[i - 1] === t[j - 1] ? 0 : 1;
      curr[j] = Math.min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost);
    }
    [prev, curr] = [curr, prev];
  }
  return prev[t.length];
}

function findNearestBibKeys(targetKey, cachedKeys, maxResults = 3) {
  const clean = String(targetKey || "").trim();
  if (!clean || !cachedKeys || !cachedKeys.size) return [];
  const maxDist = Math.max(2, Math.min(5, Math.ceil(clean.length * 0.45)));
  const scored = [];
  for (const cand of cachedKeys) {
    if (cand === clean) continue;
    if (Math.abs(cand.length - clean.length) > maxDist) continue;
    const dist = levenshteinDistance(clean, cand);
    if (dist <= maxDist) {
      scored.push({ key: cand, dist });
    }
  }
  scored.sort((a, b) => a.dist - b.dist || a.key.localeCompare(b.key));
  return scored.slice(0, maxResults).map((s) => s.key);
}

function createWeakTransitionCodeActions(document, diagnostic) {
  const raw = document.getText(diagnostic.range).trim();
  const lower = raw.toLowerCase();
  const actions = [];
  if (lower.startsWith("it should be noted") || lower.startsWith("it is important to note")) {
    const lineNum = diagnostic.range.end.line;
    const lineText = document.lineAt(lineNum).text;
    const afterText = lineText.slice(diagnostic.range.end.character);
    const trailingMatch = afterText.match(/^[, \t]+([a-zA-Z])?/);
    let replaceRange = diagnostic.range;
    let replacement = "";
    if (trailingMatch) {
      const consumedLen = trailingMatch[0].length;
      const nextChar = trailingMatch[1] || "";
      const atSentenceStart = /^[ \t]*$/.test(lineText.slice(0, diagnostic.range.start.character)) ||
        /[.!?][ \t]+$/.test(lineText.slice(0, diagnostic.range.start.character));
      replaceRange = new vscode.Range(
        diagnostic.range.start,
        new vscode.Position(lineNum, diagnostic.range.end.character + consumedLen)
      );
      replacement = nextChar ? (atSentenceStart ? nextChar.toUpperCase() : nextChar) : "";
    }
    actions.push(makeReplaceAction(document, diagnostic, `Remove filler '${raw}'`, replaceRange, replacement, true));
  } else {
    for (const candidate of ["In turn", "Consequently", "By contrast"]) {
      const replacement = matchInitialCase(raw, candidate);
      actions.push(
        makeReplaceAction(document, diagnostic, `Replace '${raw}' with '${replacement}'`, diagnostic.range, replacement)
      );
    }
  }
  return actions;
}

function createQuotePageLocatorCodeAction(document, diagnostic) {
  const lineNumber = diagnostic.range.start.line;
  const lineText = document.lineAt(lineNumber).text;
  const citeMatch = lineText.match(/\\([A-Za-z]*cite[A-Za-z]*|footcite)(\*?)\{([^}]+)\}/);
  if (!citeMatch) return null;
  const idx = citeMatch.index;
  const full = citeMatch[0];
  const updated = `\\${citeMatch[1]}${citeMatch[2]}[p. ]{${citeMatch[3]}}`;
  const range = new vscode.Range(
    new vscode.Position(lineNumber, idx),
    new vscode.Position(lineNumber, idx + full.length)
  );
  return makeReplaceAction(document, diagnostic, "Add page locator placeholder [p. ]", range, updated, true);
}

function createUnresolvedCitationCodeActions(document, diagnostic) {
  const key = document.getText(diagnostic.range).trim();
  const actions = [];

  // Synchronous fuzzy nearest-key .bib suggestions from the already-cached index (zero I/O)
  const cachedKeys = workspaceCache && workspaceCache.bib && workspaceCache.bib.data
    ? workspaceCache.bib.data.keys
    : null;
  const suggestions = findNearestBibKeys(key, cachedKeys, 3);
  suggestions.forEach((candidate, idx) => {
    actions.push(
      makeReplaceAction(
        document,
        diagnostic,
        `Replace citation key with '${candidate}'`,
        diagnostic.range,
        candidate,
        idx === 0
      )
    );
  });

  const searchAction = new vscode.CodeAction(
    `Search Zotero for '${key || "citation"}'`,
    vscode.CodeActionKind.QuickFix
  );
  searchAction.diagnostics = [diagnostic];
  searchAction.command = {
    title: "Search Zotero",
    command: "moade.zoteroSearchZotPy",
    arguments: key ? [key] : [],
  };
  actions.push(searchAction);
  return actions;
}

function createClaimSupportCodeAction(document, diagnostic) {
  const lineNumber = diagnostic.range.end.line;
  const line = document.lineAt(lineNumber);
  const indent = (line.text.match(/^[ \t]*/) || [""])[0];
  const markerLine = commentMarkerLine(document, "@evidence");
  const action = new vscode.CodeAction("Insert @evidence marker below claim", vscode.CodeActionKind.QuickFix);
  action.diagnostics = [diagnostic];
  const edit = new vscode.WorkspaceEdit();
  edit.insert(document.uri, new vscode.Position(lineNumber, line.text.length), `\n${indent}${markerLine}`);
  action.edit = edit;
  return action;
}

function createObjectionScaffoldCodeAction(document, diagnostic) {
  const lineNumber = diagnostic.range.end.line;
  const line = document.lineAt(lineNumber);
  const indent = (line.text.match(/^[ \t]*/) || [""])[0];
  const objLine = commentMarkerLine(document, "@objection");
  const repLine = commentMarkerLine(document, "@reply");
  const action = new vscode.CodeAction("Insert @objection / @reply scaffold", vscode.CodeActionKind.QuickFix);
  action.diagnostics = [diagnostic];
  const edit = new vscode.WorkspaceEdit();
  edit.insert(document.uri, new vscode.Position(lineNumber, line.text.length), `\n${indent}${objLine}\n${indent}${repLine}`);
  action.edit = edit;
  return action;
}

function createGrammarCodeActions(document, diagnostic, code) {
  const raw = document.getText(diagnostic.range);
  if (code === "moade.grammar.repeatedWord") {
    const first = raw.split(/\s+/)[0];
    if (first) {
      return [makeReplaceAction(document, diagnostic, `Remove repeated word ('${first}')`, diagnostic.range, first, true)];
    }
  }
  if (code === "moade.grammar.spaceBeforePunctuation") {
    const trimmed = raw.trim();
    return [makeReplaceAction(document, diagnostic, `Remove space before '${trimmed}'`, diagnostic.range, trimmed, true)];
  }
  if (code === "moade.grammar.doubleSpace") {
    return [makeReplaceAction(document, diagnostic, "Collapse to single space", diagnostic.range, " ", true)];
  }
  if (code === "moade.grammar.missingSpaceAfterPeriod") {
    const fixed = raw.replace(/([.!?])([A-Z])/, "$1 $2");
    if (fixed !== raw) {
      return [makeReplaceAction(document, diagnostic, `Insert space: '${fixed}'`, diagnostic.range, fixed, true)];
    }
  }
  if (code === "moade.grammar.articleAgreement") {
    const msgMatch = String(diagnostic.message || "").match(/Use '([^']+)'/);
    if (msgMatch) {
      return [makeReplaceAction(document, diagnostic, `Change to '${msgMatch[1]}'`, diagnostic.range, msgMatch[1], true)];
    }
  }
  if (code === "moade.grammar.wordiness") {
    const msgMatch = String(diagnostic.message || "").match(/with '([^']+)'/);
    if (msgMatch) {
      const replacement = matchInitialCase(raw, msgMatch[1]);
      return [makeReplaceAction(document, diagnostic, `Replace with '${replacement}'`, diagnostic.range, replacement, true)];
    }
    return [makeReplaceAction(document, diagnostic, `Remove '${raw}'`, diagnostic.range, "", false)];
  }
  return [];
}

function createCodeActions(document, context) {
  const actions = [];
  const diagnostics = (context && Array.isArray(context.diagnostics)) ? context.diagnostics : [];
  for (const diagnostic of diagnostics) {
    const code = normalizeCode(diagnostic.code);
    if (code === "moade.missingCitationAfterQuote") {
      const action = createInsertCitationCodeAction(document, diagnostic);
      if (action) actions.push(action);
    } else if (code === "moade.headingNormalization") {
      const action = createNormalizeHeadingCodeAction(document, diagnostic);
      if (action) actions.push(action);
    } else if (code === "moade.duplicateCitationKey") {
      const action = createDuplicateCitationCodeAction(document, diagnostic);
      if (action) actions.push(action);
    } else if (code === "moade.styleProfileCitation") {
      const action = createStyleProfileCitationCodeAction(document, diagnostic);
      if (action) actions.push(action);
    } else if (code === "moade.terminologyVariant") {
      const action = createTerminologyVariantCodeAction(document, diagnostic);
      if (action) actions.push(action);
    } else if (code === "moade.nominalization") {
      const action = createNominalizationCodeAction(document, diagnostic);
      if (action) actions.push(action);
    } else if (code === "moade.weakTransition") {
      actions.push(...createWeakTransitionCodeActions(document, diagnostic));
    } else if (code === "moade.quoteNeedsPageNumber") {
      const action = createQuotePageLocatorCodeAction(document, diagnostic);
      if (action) actions.push(action);
    } else if (code === "moade.unresolvedCitation") {
      actions.push(...createUnresolvedCitationCodeActions(document, diagnostic));
    } else if (code === "moade.claimWithoutSupport") {
      actions.push(createClaimSupportCodeAction(document, diagnostic));
    } else if (code === "moade.missingObjectionHandling") {
      actions.push(createObjectionScaffoldCodeAction(document, diagnostic));
    } else if (code.startsWith("moade.grammar.")) {
      actions.push(...createGrammarCodeActions(document, diagnostic, code));
    }
  }
  return actions;
}

module.exports = {
  provideCompletionItems,
  getReferenceKeyAtPosition,
  getCitationKeyAtPosition,
  levenshteinDistance,
  findNearestBibKeys,
  createCodeActions
};
