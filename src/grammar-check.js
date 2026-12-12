"use strict";

/**
 * Multi-Level On-Demand Grammar & Prose Checker for Moade
 *
 * Works immediately without external extensions and runs even while Drafting
 * Mode is active. Publishes diagnostics to its own `moade-grammar` collection
 * so on-demand passes never clobber muted live diagnostics.
 *
 * Scopes:  selection | sentence | paragraph | section | document
 * Levels:  surface (mechanics/grammar) | prose (surface + clarity/style) | academic (full + LTeX if installed)
 */

const vscode = require("vscode");
const { getConfig, buildMarkerRegexes, getConfiguredMarkers } = require("./config");
const { parseSections } = require("./markers");
const { computeDiagnostics } = require("./diagnostics");

const WORDY_PHRASES = [
  { pattern: /\bin order to\b/gi, replacement: "to", label: "in order to" },
  { pattern: /\bdue to the fact that\b/gi, replacement: "because", label: "due to the fact that" },
  { pattern: /\bat this point in time\b/gi, replacement: "now", label: "at this point in time" },
  { pattern: /\bfor the purpose of\b/gi, replacement: "for", label: "for the purpose of" },
  { pattern: /\bin the event that\b/gi, replacement: "if", label: "in the event that" },
  { pattern: /\ba large number of\b/gi, replacement: "many", label: "a large number of" },
  { pattern: /\bin spite of the fact that\b/gi, replacement: "although", label: "in spite of the fact that" },
  { pattern: /\bhas the ability to\b/gi, replacement: "can", label: "has the ability to" },
  { pattern: /\bit is worth noting that\b/gi, replacement: "", label: "it is worth noting that" },
];

// Words that begin with a vowel letter but a consonant sound ("a university")
const A_BEFORE_VOWEL_EXCEPTIONS = /^(?:uni[a-z]*|use[a-z]*|user[a-z]*|usual[a-z]*|util[a-z]*|utop[a-z]*|euro[a-z]*|eul[a-z]*|eup[a-z]*|one|once|ubiquit[a-z]*|uran[a-z]*)$/i;
// Words that begin with a silent 'h' ("an hour")
const AN_BEFORE_SILENT_H = /^(?:hour[a-z]*|honest[a-z]*|honor[a-z]*|honour[a-z]*|heir[a-z]*|herb[a-z]*)$/i;
// Consonant letters whose spoken names start with a vowel sound (acronyms like "an NIH", "an NSF")
const VOWEL_SOUND_ACRONYM_START = /^[AEFHILMNORSX][A-Z0-9.-]*$/;

let grammarCollection = null;
let grammarOutputChannel = null;

function getGrammarDiagnosticCollection() {
  if (!grammarCollection) {
    grammarCollection = vscode.languages.createDiagnosticCollection("moade-grammar");
  }
  return grammarCollection;
}

function getGrammarOutputChannel() {
  if (!grammarOutputChannel) {
    grammarOutputChannel = vscode.window.createOutputChannel("Moade: Grammar Check");
  }
  return grammarOutputChannel;
}

function registerGrammarCheck(context) {
  const collection = getGrammarDiagnosticCollection();
  context.subscriptions.push(collection);
  context.subscriptions.push(
    vscode.workspace.onDidCloseTextDocument((doc) => {
      collection.delete(doc.uri);
    })
  );
  return collection;
}

/**
 * Mask LaTeX comments (`%...`), HTML comments (`<!-- ... -->`), inline/display
 * math (`$...$`, `$$...$$`), and inline code spans (`` `...` ``) with spaces
 * of identical length so character offsets remain exact.
 */
function maskNonProseSpans(text) {
  let masked = text;
  const blank = (match) => match.replace(/[^\n]/g, " ");
  masked = masked.replace(/<!--[\s\S]*?-->/g, blank);
  masked = masked.replace(/\$\$[\s\S]*?\$\$/g, blank);
  masked = masked.replace(/\$[^$\n]*?\$/g, blank);
  masked = masked.replace(/`[^`\n]*?`/g, blank);
  masked = masked.replace(/(?<!\\)%[^\n]*/g, blank);
  masked = masked.replace(/\\(?:begin|end)\{[^}]*\}/g, blank);
  masked = masked.replace(/\\[A-Za-z]+\*?(?:\[[^\]]*\]){0,2}\{[^}]*\}/g, blank);
  return masked;
}

/**
 * Resolve a scope name (`selection`, `sentence`, `paragraph`, `section`,
 * `document`) into a `{ startOffset, endOffset, label }` span inside `document`.
 */
function resolveScopeRange(document, selection, scope) {
  const fullText = document.getText();
  const docLen = fullText.length;

  if (scope === "document" || docLen === 0) {
    return { startOffset: 0, endOffset: docLen, label: "Document" };
  }

  if (scope === "selection" && selection && !selection.isEmpty) {
    return {
      startOffset: document.offsetAt(selection.start),
      endOffset: document.offsetAt(selection.end),
      label: "Selection",
    };
  }

  const cursorPos = selection ? selection.active : new vscode.Position(0, 0);
  const cursorOffset = document.offsetAt(cursorPos);

  if (scope === "section") {
    const sections = parseSections(document);
    let best = null;
    for (const sec of sections) {
      if (cursorPos.line >= sec.startLine && cursorPos.line <= sec.endLine) {
        if (!best || sec.level >= best.level) best = sec;
      }
    }
    if (best) {
      const startOffset = document.offsetAt(new vscode.Position(best.startLine, 0));
      const endLineText = document.lineAt(best.endLine).text;
      const endOffset = document.offsetAt(new vscode.Position(best.endLine, endLineText.length));
      return { startOffset, endOffset, label: `Section (${best.title || best.command})` };
    }
    // Fall back to paragraph when cursor is outside any heading section
    scope = "paragraph";
  }

  if (scope === "paragraph") {
    let startLine = cursorPos.line;
    while (startLine > 0 && document.lineAt(startLine - 1).text.trim().length > 0) {
      startLine--;
    }
    let endLine = cursorPos.line;
    while (endLine + 1 < document.lineCount && document.lineAt(endLine + 1).text.trim().length > 0) {
      endLine++;
    }
    const startOffset = document.offsetAt(new vscode.Position(startLine, 0));
    const endOffset = document.offsetAt(new vscode.Position(endLine, document.lineAt(endLine).text.length));
    return { startOffset, endOffset, label: `Paragraph (lines ${startLine + 1}-${endLine + 1})` };
  }

  // Default: sentence around cursor within the current paragraph
  const para = resolveScopeRange(document, selection, "paragraph");
  const paraText = fullText.slice(para.startOffset, para.endOffset);
  const relCursor = Math.max(0, Math.min(cursorOffset - para.startOffset, paraText.length));

  let sentStart = 0;
  for (let i = relCursor - 1; i >= 0; i--) {
    if (/[.!?]/.test(paraText[i]) && (i + 1 >= paraText.length || /\s/.test(paraText[i + 1]))) {
      sentStart = i + 1;
      while (sentStart < paraText.length && /\s/.test(paraText[sentStart])) sentStart++;
      break;
    }
  }

  let sentEnd = paraText.length;
  for (let i = relCursor; i < paraText.length; i++) {
    if (/[.!?]/.test(paraText[i]) && (i + 1 >= paraText.length || /\s/.test(paraText[i + 1]))) {
      sentEnd = i + 1;
      break;
    }
  }

  return {
    startOffset: para.startOffset + sentStart,
    endOffset: para.startOffset + sentEnd,
    label: `Sentence (line ${cursorPos.line + 1})`,
  };
}

function makeGrammarDiagnostic(document, startOffset, endOffset, message, severity, code) {
  const start = document.positionAt(startOffset);
  const end = document.positionAt(endOffset);
  const diag = new vscode.Diagnostic(new vscode.Range(start, end), message, severity);
  diag.source = "moade-grammar";
  diag.code = code;
  return diag;
}

/**
 * Level 1: Surface grammar & mechanics checks (pure, local, fast).
 */
function runSurfaceChecks(document, startOffset, endOffset) {
  const rawSlice = document.getText().slice(startOffset, endOffset);
  const prose = maskNonProseSpans(rawSlice);
  const results = [];

  // 1. Repeated consecutive words ("the the", "in in")
  const repeatRe = /\b([A-Za-z]{2,})[ \t]+\1\b/gi;
  let m;
  while ((m = repeatRe.exec(prose)) !== null) {
    results.push(
      makeGrammarDiagnostic(
        document,
        startOffset + m.index,
        startOffset + m.index + m[0].length,
        `Repeated word '${m[1]}'.`,
        vscode.DiagnosticSeverity.Warning,
        "moade.grammar.repeatedWord"
      )
    );
  }

  // 2. Space before punctuation ("word ,")
  const spacePunctRe = /(?<=\S)[ \t]+([,.;:!?])(?=\s|$)/g;
  while ((m = spacePunctRe.exec(prose)) !== null) {
    results.push(
      makeGrammarDiagnostic(
        document,
        startOffset + m.index,
        startOffset + m.index + m[0].length,
        `Unexpected space before '${m[1]}'.`,
        vscode.DiagnosticSeverity.Information,
        "moade.grammar.spaceBeforePunctuation"
      )
    );
  }

  // 3. Double spaces between words (ignoring leading indentation)
  const doubleSpaceRe = /(?<=\S) {2,}(?=\S)/g;
  while ((m = doubleSpaceRe.exec(prose)) !== null) {
    results.push(
      makeGrammarDiagnostic(
        document,
        startOffset + m.index,
        startOffset + m.index + m[0].length,
        "Multiple consecutive spaces between words.",
        vscode.DiagnosticSeverity.Information,
        "moade.grammar.doubleSpace"
      )
    );
  }

  // 4. Missing space after sentence terminator ("end.Next")
  const missingSpaceRe = /\b([a-z]{2,})([.!?])([A-Z][a-z]{2,})\b/g;
  while ((m = missingSpaceRe.exec(prose)) !== null) {
    results.push(
      makeGrammarDiagnostic(
        document,
        startOffset + m.index,
        startOffset + m.index + m[0].length,
        `Missing space after '${m[2]}' in '${m[0]}'.`,
        vscode.DiagnosticSeverity.Information,
        "moade.grammar.missingSpaceAfterPeriod"
      )
    );
  }

  // 5. Indefinite article agreement ("a apple" / "an book")
  const articleRe = /\b(a|an)[ \t]+([A-Za-z][A-Za-z'-]*)\b/gi;
  while ((m = articleRe.exec(prose)) !== null) {
    const article = m[1];
    const articleLower = article.toLowerCase();
    const nextWord = m[2];
    if (nextWord.length < 2) continue;
    // Skip all-caps acronyms except known consonant-letter vowel-sound cases
    const isAcronym = /^[A-Z]{2,}$/.test(nextWord);
    const startsVowelLetter = /^[aeiou]/i.test(nextWord);

    if (articleLower === "a") {
      if (isAcronym) {
        if (VOWEL_SOUND_ACRONYM_START.test(nextWord)) {
          const suggested = article === "A" ? "An" : "an";
          results.push(
            makeGrammarDiagnostic(
              document,
              startOffset + m.index,
              startOffset + m.index + m[0].length,
              `Use '${suggested} ${nextWord}' before vowel-sound acronym.`,
              vscode.DiagnosticSeverity.Information,
              "moade.grammar.articleAgreement"
            )
          );
        }
      } else if ((startsVowelLetter && !A_BEFORE_VOWEL_EXCEPTIONS.test(nextWord)) || AN_BEFORE_SILENT_H.test(nextWord)) {
        const suggested = article === "A" ? "An" : "an";
        results.push(
          makeGrammarDiagnostic(
            document,
            startOffset + m.index,
            startOffset + m.index + m[0].length,
            `Use '${suggested} ${nextWord}' instead of '${article} ${nextWord}'.`,
            vscode.DiagnosticSeverity.Information,
            "moade.grammar.articleAgreement"
          )
        );
      }
    } else if (articleLower === "an") {
      if (!isAcronym && !startsVowelLetter && !AN_BEFORE_SILENT_H.test(nextWord)) {
        const suggested = article === "An" ? "A" : "a";
        results.push(
          makeGrammarDiagnostic(
            document,
            startOffset + m.index,
            startOffset + m.index + m[0].length,
            `Use '${suggested} ${nextWord}' instead of '${article} ${nextWord}'.`,
            vscode.DiagnosticSeverity.Information,
            "moade.grammar.articleAgreement"
          )
        );
      }
    }
  }

  // 6. Unbalanced parentheses within each paragraph
  const paraRe = /[^\n]+(?:\n[^\n]+)*/g;
  while ((m = paraRe.exec(prose)) !== null) {
    const para = m[0];
    let depth = 0;
    let firstOpen = -1;
    let extraClose = -1;
    for (let i = 0; i < para.length; i++) {
      if (para[i] === "(") {
        if (depth === 0) firstOpen = i;
        depth++;
      } else if (para[i] === ")") {
        depth--;
        if (depth < 0) {
          extraClose = i;
          break;
        }
      }
    }
    if (extraClose >= 0) {
      results.push(
        makeGrammarDiagnostic(
          document,
          startOffset + m.index + extraClose,
          startOffset + m.index + extraClose + 1,
          "Unmatched closing parenthesis ')'.",
          vscode.DiagnosticSeverity.Warning,
          "moade.grammar.unbalancedDelimiter"
        )
      );
    } else if (depth > 0 && firstOpen >= 0) {
      results.push(
        makeGrammarDiagnostic(
          document,
          startOffset + m.index + firstOpen,
          startOffset + m.index + firstOpen + 1,
          "Unclosed opening parenthesis '(' in paragraph.",
          vscode.DiagnosticSeverity.Warning,
          "moade.grammar.unbalancedDelimiter"
        )
      );
    }
  }

  return results;
}

/**
 * Level 2: Prose clarity & style checks (wordiness + overly long sentences).
 */
function runProseClarityChecks(document, startOffset, endOffset) {
  const rawSlice = document.getText().slice(startOffset, endOffset);
  const prose = maskNonProseSpans(rawSlice);
  const results = [];
  const maxSentenceWords = Number(getConfig().get("grammar.maxSentenceWords", 45));

  // Wordiness phrases
  for (const rule of WORDY_PHRASES) {
    rule.pattern.lastIndex = 0;
    let m;
    while ((m = rule.pattern.exec(prose)) !== null) {
      const suggestion = rule.replacement
        ? `Consider replacing '${m[0]}' with '${rule.replacement}'.`
        : `Wordy phrase '${m[0]}'; consider removing or tightening.`;
      results.push(
        makeGrammarDiagnostic(
          document,
          startOffset + m.index,
          startOffset + m.index + m[0].length,
          suggestion,
          vscode.DiagnosticSeverity.Information,
          "moade.grammar.wordiness"
        )
      );
    }
  }

  // Overly long sentences
  const sentenceRe = /[^.!?\n]+(?:[.!?]|(?=\n\s*\n|$))/g;
  let sm;
  while ((sm = sentenceRe.exec(prose)) !== null) {
    const chunk = sm[0].trim();
    if (!chunk) continue;
    const words = chunk.match(/[A-Za-z0-9'-]+/g) || [];
    if (words.length > maxSentenceWords) {
      const leadOffset = sm[0].search(/\S/);
      const sStart = startOffset + sm.index + Math.max(0, leadOffset);
      const sEnd = startOffset + sm.index + sm[0].trimEnd().length;
      results.push(
        makeGrammarDiagnostic(
          document,
          sStart,
          sEnd,
          `Long sentence (${words.length} words; threshold: ${maxSentenceWords}). Consider splitting for readability.`,
          vscode.DiagnosticSeverity.Information,
          "moade.grammar.longSentence"
        )
      );
    }
  }

  return results;
}

function diagnosticOverlapsOffsets(document, diag, startOffset, endOffset) {
  const dStart = document.offsetAt(diag.range.start);
  const dEnd = document.offsetAt(diag.range.end);
  return dEnd >= startOffset && dStart <= endOffset;
}

/**
 * Run an on-demand grammar/prose/academic check on `document` for the given
 * `scope` and `level`, returning the resulting diagnostics array.
 */
async function evaluateOnDemandGrammar(document, { scope = "paragraph", level = "prose", selection = null } = {}) {
  const span = resolveScopeRange(document, selection, scope);
  const diags = [...runSurfaceChecks(document, span.startOffset, span.endOffset)];

  if (level === "prose" || level === "academic") {
    diags.push(...runProseClarityChecks(document, span.startOffset, span.endOffset));

    // Reuse Moade's full diagnostic engine bypassing Drafting Mode mute,
    // filtered to the requested scope and level.
    const markerRegexes = buildMarkerRegexes(getConfiguredMarkers());
    const fullMoade = await computeDiagnostics(document, markerRegexes, {
      bypassDraftingMode: true,
      bypassEnableFlag: true,
    });
    const proseCodes = new Set([
      "moade.hedgeOveruse",
      "moade.weakTransition",
      "moade.passiveVoice",
      "moade.nominalization",
      "moade.undefinedTerm",
    ]);
    for (const d of fullMoade) {
      if (!diagnosticOverlapsOffsets(document, d, span.startOffset, span.endOffset)) continue;
      if (level === "prose" && !proseCodes.has(String(d.code || ""))) continue;
      const cloned = new vscode.Diagnostic(d.range, d.message, d.severity);
      cloned.source = "moade-grammar";
      cloned.code = d.code;
      diags.push(cloned);
    }
  }

  return { span, level, diagnostics: diags };
}

async function runAndDisplayGrammarCheck(editor, { scope, level }) {
  const result = await evaluateOnDemandGrammar(editor.document, {
    scope,
    level,
    selection: editor.selection,
  });

  const collection = getGrammarDiagnosticCollection();
  collection.set(editor.document.uri, result.diagnostics);

  // For full academic document checks, also trigger LTeX if installed.
  let ltexTriggered = false;
  if (level === "academic" && vscode.extensions && typeof vscode.extensions.getExtension === "function") {
    const hasLtex = !!(
      vscode.extensions.getExtension("neo-ltex.ltex") ||
      vscode.extensions.getExtension("valentjn.vscode-ltex")
    );
    if (hasLtex) {
      const cmd = scope === "selection" ? "ltex.checkSelection" : "ltex.checkCurrentDocument";
      try {
        const allCmds = await vscode.commands.getCommands(true);
        if (allCmds.includes(cmd)) {
          await vscode.commands.executeCommand(cmd);
          ltexTriggered = true;
        }
      } catch (_) {
        // Non-fatal: Moade's local diagnostics already populated.
      }
    }
  }

  const out = getGrammarOutputChannel();
  out.clear();
  out.appendLine(`Moade On-Demand Grammar Check`);
  out.appendLine(`Scope: ${result.span.label} | Level: ${level}${ltexTriggered ? " (+ LTeX)" : ""}`);
  out.appendLine(`Findings: ${result.diagnostics.length}`);
  out.appendLine("");

  if (result.diagnostics.length === 0) {
    out.appendLine("No grammar or style issues found in this scope.");
  } else {
    const sorted = [...result.diagnostics].sort((a, b) => a.range.start.line - b.range.start.line);
    for (const d of sorted) {
      const lineNum = d.range.start.line + 1;
      const colNum = d.range.start.character + 1;
      out.appendLine(`  L${lineNum}:${colNum} [${d.code}] ${d.message}`);
    }
  }
  out.show(true);

  vscode.window.showInformationMessage(
    `Moade Grammar (${result.span.label}, ${level}): ${result.diagnostics.length} finding(s)${ltexTriggered ? " (+ LTeX triggered)" : ""}.`
  );
  return result;
}

async function grammarCheckOnDemandCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showInformationMessage("Moade: open a document to run an on-demand grammar check.");
    return;
  }

  const hasSelection = !editor.selection.isEmpty;
  const scopeItems = [
    ...(hasSelection
      ? [{ label: "$(selection) Selection", description: "Check highlighted text", scope: "selection" }]
      : []),
    { label: "$(symbol-string) Sentence", description: "Check the sentence at the cursor", scope: "sentence" },
    { label: "$(list-flat) Paragraph", description: "Check the paragraph at the cursor", scope: "paragraph" },
    { label: "$(symbol-namespace) Section", description: "Check the enclosing heading section", scope: "section" },
    { label: "$(file-text) Document", description: "Check the entire document", scope: "document" },
  ];

  const pickedScope = await vscode.window.showQuickPick(scopeItems, {
    placeHolder: "Select grammar check scope"
  });
  if (!pickedScope) return;

  const levelItems = [
    {
      label: "$(check) Level 1 — Surface Mechanics & Grammar",
      description: "Repeated words, spacing, punctuation, a/an agreement, unbalanced parens",
      level: "surface",
    },
    {
      label: "$(edit) Level 2 — Prose & Clarity",
      description: "Surface grammar + wordiness, long sentences, hedges, weak transitions, passive voice, nominalizations",
      level: "prose",
    },
    {
      label: "$(mortar-board) Level 3 — Full Academic Review",
      description: "Prose & clarity + argument flow, quotes, citations/refs, headings (+ LTeX if installed)",
      level: "academic",
    },
  ];

  const pickedLevel = await vscode.window.showQuickPick(levelItems, {
    placeHolder: `Select check depth for ${pickedScope.label.replace(/^\$\([^)]+\)\s*/, "")}`
  });
  if (!pickedLevel) return;

  await runAndDisplayGrammarCheck(editor, {
    scope: pickedScope.scope,
    level: pickedLevel.level,
  });
}

async function grammarCheckSentenceCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) return;
  await runAndDisplayGrammarCheck(editor, { scope: "sentence", level: "prose" });
}

async function grammarCheckParagraphCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) return;
  await runAndDisplayGrammarCheck(editor, { scope: "paragraph", level: "prose" });
}

async function grammarCheckSectionCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) return;
  await runAndDisplayGrammarCheck(editor, { scope: "section", level: "prose" });
}

function grammarClearOnDemandCommand() {
  const editor = vscode.window.activeTextEditor;
  const collection = getGrammarDiagnosticCollection();
  if (editor) {
    collection.delete(editor.document.uri);
  } else {
    collection.clear();
  }
  vscode.window.showInformationMessage("Cleared Moade on-demand grammar diagnostics.");
}

module.exports = {
  WORDY_PHRASES,
  maskNonProseSpans,
  resolveScopeRange,
  runSurfaceChecks,
  runProseClarityChecks,
  evaluateOnDemandGrammar,
  registerGrammarCheck,
  getGrammarDiagnosticCollection,
  grammarCheckOnDemandCommand,
  grammarCheckSentenceCommand,
  grammarCheckParagraphCommand,
  grammarCheckSectionCommand,
  grammarClearOnDemandCommand,
};
