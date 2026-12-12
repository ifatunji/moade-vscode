"use strict";

const vscode = require("vscode");
const {
  HEADING_LEVELS,
  THEOREM_LIKE_ENVS,
  QUOTE_ENVS,
  HEADING_REGEX,
  MARKDOWN_HEADING_REGEX,
  MARKDOWN_LIKE_HEADING_REGEX,
  MARKDOWN_HEADING_LEVELS,
  SUPPORT_MARKERS,
  RESPONSE_MARKERS,
  ANNOTATION_MARKERS,
  getConfig
} = require("./config");

const MARKDOWN_LIKE_LANGUAGE_IDS = new Set(["markdown_latex_combined", "moade"]);
const MOADE_INDENT_COLUMNS = 2;

function getMarkdownHeadingRegex(document) {
  return MARKDOWN_LIKE_LANGUAGE_IDS.has(document.languageId)
    ? MARKDOWN_LIKE_HEADING_REGEX
    : MARKDOWN_HEADING_REGEX;
}

function trimTrailingBlankLines(document, startLine, endLine) {
  let trimmedEndLine = endLine;
  while (
    trimmedEndLine > startLine &&
    document.lineAt(trimmedEndLine).text.trim().length === 0
  ) {
    trimmedEndLine--;
  }
  return trimmedEndLine;
}

function countIndentColumns(lineText) {
  let columns = 0;
  for (const char of lineText) {
    if (char === " ") {
      columns++;
    } else if (char === "\t") {
      columns += MOADE_INDENT_COLUMNS;
    } else {
      break;
    }
  }
  return columns;
}

function indentationLevel(lineText) {
  return Math.floor(countIndentColumns(lineText) / MOADE_INDENT_COLUMNS);
}

function getMarkdownHeadingLevel(document, lineText, hashes) {
  if (!MARKDOWN_LIKE_LANGUAGE_IDS.has(document.languageId)) {
    return MARKDOWN_HEADING_LEVELS[hashes] || hashes + 2;
  }
  return indentationLevel(lineText) + hashes;
}

function getBracketHeadingLevel(document, lineText) {
  if (MARKDOWN_LIKE_LANGUAGE_IDS.has(document.languageId)) {
    return indentationLevel(lineText) + 1;
  }
  const indent = lineText.search(/\S/);
  return Math.floor(indent / 2) + 1;
}

function getIndentColumns(lineText) {
  const firstTextColumn = lineText.search(/\S/);
  if (firstTextColumn < 0) return -1;
  return countIndentColumns(lineText.slice(0, firstTextColumn));
}

function isBracketHeadingTitle(label, trailingTitle = "") {
  const normalizedLabel = (label || "").trim();
  const normalizedTrailingTitle = (trailingTitle || "").trim();
  if (!normalizedLabel) return false;
  if (/^\d+(?:\.\d+)*$/.test(normalizedLabel)) return true;
  if (normalizedTrailingTitle) return false;

  const normalized = normalizedLabel;
  if (/^[A-Z0-9][A-Z0-9\s/&:.'"-]*$/.test(normalized)) return true;

  const words = normalized.split(/\s+/).filter(Boolean);
  return words.length > 0 && words.length <= 4;
}

function isQuotedTopicHeading(lineText) {
  const trimmed = lineText.trim();
  const match = trimmed.match(/^(["“])(.{1,120})(["”])\s+\([^)]+\)\s*$/);
  if (!match) return false;

  const openingQuote = match[1];
  const closingQuote = match[3];
  if ((openingQuote === "\"" && closingQuote !== "\"") ||
      (openingQuote === "“" && closingQuote !== "”")) {
    return false;
  }

  const quotedTitle = match[2].trim();
  return quotedTitle.length > 0 && !/[.!?]$/.test(quotedTitle);
}

function findNextNonBlankLine(document, startLine) {
  for (let lineNumber = startLine + 1; lineNumber < document.lineCount; lineNumber++) {
    if (document.lineAt(lineNumber).text.trim().length > 0) return lineNumber;
  }
  return -1;
}

function provideIndentedStartFolding(document, isFoldStartLine) {
  if (!MARKDOWN_LIKE_LANGUAGE_IDS.has(document.languageId)) return [];

  const ranges = [];
  for (let lineNumber = 0; lineNumber < document.lineCount; lineNumber++) {
    const line = document.lineAt(lineNumber).text;
    if (!isFoldStartLine(line)) continue;

    const startIndent = getIndentColumns(line);
    if (startIndent < 0) continue;

    const firstChildLine = findNextNonBlankLine(document, lineNumber);
    if (firstChildLine < 0) continue;
    if (getIndentColumns(document.lineAt(firstChildLine).text) <= startIndent) continue;

    let endLine = document.lineCount - 1;
    for (let nextLine = firstChildLine + 1; nextLine < document.lineCount; nextLine++) {
      const nextText = document.lineAt(nextLine).text;
      if (nextText.trim().length === 0) continue;
      if (getIndentColumns(nextText) <= startIndent) {
        endLine = nextLine - 1;
        break;
      }
    }

    const trimmedEndLine = trimTrailingBlankLines(document, lineNumber, endLine);
    if (trimmedEndLine > lineNumber) {
      ranges.push(new vscode.FoldingRange(lineNumber, trimmedEndLine, vscode.FoldingRangeKind.Region));
    }
  }
  return ranges;
}

function provideQuotedTopicFolding(document) {
  return provideIndentedStartFolding(document, isQuotedTopicHeading);
}

function isBibliographicEntryHeading(lineText) {
  const trimmed = lineText.trim();
  return /^[A-Z][\p{L}\p{M}'’.-]+(?:\s+[A-Z][\p{L}\p{M}'’.-]+)*,\s+.+\b(?:1[5-9]\d{2}|20\d{2})\.\s+\S.+/u.test(trimmed);
}

function provideBibliographicEntryFolding(document) {
  return provideIndentedStartFolding(document, isBibliographicEntryHeading);
}

// Memoize parseSections per document+version. parseSections is called from
// folding, outline/symbols, and heading diagnostics within the same debounce
// window — without this, a 2800-line manuscript runs the full multi-regex +
// O(sections×lines) indent-boundary scan three times per edit.
const sectionCache = new WeakMap();

function parseSections(document) {
  const cached = sectionCache.get(document);
  if (cached && cached.version === document.version) return cached.sections;
  const sections = computeSections(document);
  sectionCache.set(document, { version: document.version, sections });
  return sections;
}

function computeSections(document) {
  const text = document.getText();
  const sections = [];

  // Parse LaTeX headings
  HEADING_REGEX.lastIndex = 0;
  let match;
  while ((match = HEADING_REGEX.exec(text)) !== null) {
    const command = (match[1] || "section").toLowerCase();
    const title = (match[2] || "").trim();
    const startLine = document.positionAt(match.index).line;
    sections.push({
      command,
      title,
      level: HEADING_LEVELS[command] || 99,
      startLine,
      endLine: document.lineCount - 1,
      type: "latex"
    });
  }

  // Parse Markdown headings
  const markdownHeadingRegex = getMarkdownHeadingRegex(document);
  markdownHeadingRegex.lastIndex = 0;
  while ((match = markdownHeadingRegex.exec(text)) !== null) {
    const hashes = match[1].length;
    const title = (match[2] || "").trim();
    const startLine = document.positionAt(match.index).line;
    const lineText = document.lineAt(startLine).text;
    sections.push({
      command: `h${hashes}`,
      title,
      level: getMarkdownHeadingLevel(document, lineText, hashes),
      startLine,
      endLine: document.lineCount - 1,
      type: "markdown"
    });
  }

  // Parse bracket-based headings like [THE PROBLEM], [STATE-OF-THE-ART], [Firm-Level]
  // Level determined by leading whitespace: no indent=1, 2 spaces=2, 4 spaces=3, etc.
  for (let lineNumber = 0; lineNumber < document.lineCount; lineNumber++) {
    const line = document.lineAt(lineNumber).text;
    const trimmed = line.trim();

    // Check for bracket headings: [THE PROBLEM], [5.1.3], [5.1.3] Title, or [5.1.3]"Title".
    const bracketMatch = trimmed.match(/^\[([^\]]+)\]\s*(.*?)\s*$/);
    if (!bracketMatch) continue;

    const label = bracketMatch[1].trim();
    const trailingTitle = (bracketMatch[2] || "").trim();
    if (!isBracketHeadingTitle(label, trailingTitle)) continue;

    const title = trailingTitle ? `${label} ${trailingTitle}` : label;
    const level = getBracketHeadingLevel(document, line);

    sections.push({
      command: `bracket-${level}`,
      title,
      level: level,
      startLine: lineNumber,
      endLine: document.lineCount - 1,
      type: "bracket"
    });
  }

  // Sort by line number
  sections.sort((a, b) => a.startLine - b.startLine);

  // Calculate end lines based on hierarchy AND indentation.
  // A section ends at whichever comes first:
  //   (a) the next section whose level is <= this section's level
  //   (b) the first subsequent non-blank line whose indent is strictly
  //       less than the heading's own indent — prevents an indented
  //       heading (e.g., a 4-tab `# Footnote` inside a deeply nested
  //       outline) from claiming ownership of the shallower prose that
  //       follows it.
  for (let i = 0; i < sections.length; i++) {
    const section = sections[i];
    let endLine = document.lineCount - 1;

    // (a) hierarchy-based termination
    for (let j = i + 1; j < sections.length; j++) {
      if (sections[j].level <= section.level) {
        endLine = Math.max(section.startLine, sections[j].startLine - 1);
        break;
      }
    }

    // (b) indent-boundary termination (skip when heading is at column 0 —
    //     nothing can be shallower than the root, so there's no boundary
    //     to find, and this preserves standard Markdown behavior for
    //     unindented headings with unindented prose underneath).
    const headingIndent = countIndentColumns(document.lineAt(section.startLine).text);
    if (headingIndent > 0) {
      for (let k = section.startLine + 1; k <= endLine; k++) {
        const lineText = document.lineAt(k).text;
        if (lineText.trim().length === 0) continue;
        if (countIndentColumns(lineText) < headingIndent) {
          endLine = k - 1;
          break;
        }
      }
    }

    section.endLine = trimTrailingBlankLines(document, section.startLine, endLine);
  }

  return sections;
}

function parseMarkerEvents(document, markerRegexes) {
  const events = [];
  for (let lineNumber = 0; lineNumber < document.lineCount; lineNumber++) {
    const line = document.lineAt(lineNumber).text;
    const match = line.match(markerRegexes.event);
    if (!match) continue;
    events.push({
      marker: (match[1] || "").toLowerCase(),
      kind: (match[2] || "inline").toLowerCase(),
      lineNumber,
      line
    });
  }
  return events;
}

function provideMarkerFolding(document, markerRegexes) {
  const ranges = [];
  const stack = [];
  for (let lineNumber = 0; lineNumber < document.lineCount; lineNumber++) {
    const line = document.lineAt(lineNumber).text;
    const startMatch = line.match(markerRegexes.start);
    if (startMatch) { stack.push({ marker: startMatch[1].toLowerCase(), lineNumber }); continue; }
    const endMatch = line.match(markerRegexes.end);
    if (!endMatch) continue;
    const marker = endMatch[1].toLowerCase();
    for (let i = stack.length - 1; i >= 0; i--) {
      if (stack[i].marker !== marker) continue;
      const start = stack[i].lineNumber;
      stack.splice(i, 1);
      if (lineNumber > start) ranges.push(new vscode.FoldingRange(start, lineNumber, vscode.FoldingRangeKind.Region));
      break;
    }
  }
  return ranges;
}

function provideSectionFolding(document) {
  return parseSections(document)
    .filter((s) => s.endLine > s.startLine)
    .map((s) => new vscode.FoldingRange(s.startLine, s.endLine, vscode.FoldingRangeKind.Region));
}

function shouldFoldEnvironment(envName) {
  const env = (envName || "").toLowerCase();
  if (!env) return false;
  return QUOTE_ENVS.has(env) || THEOREM_LIKE_ENVS.has(env) ||
    /(theorem|lemma|proof|quote|quotation|appendix|objection|argument|reply)/i.test(env);
}

function provideEnvironmentFolding(document) {
  const ranges = [];
  const stack = [];
  const beginRegex = /^\s*\\begin\{([A-Za-z*@]+)\}/;
  const endRegex = /^\s*\\end\{([A-Za-z*@]+)\}/;
  for (let lineNumber = 0; lineNumber < document.lineCount; lineNumber++) {
    const line = document.lineAt(lineNumber).text;
    const beginMatch = line.match(beginRegex);
    if (beginMatch) { stack.push({ env: beginMatch[1].toLowerCase(), lineNumber }); continue; }
    const endMatch = line.match(endRegex);
    if (!endMatch) continue;
    const env = endMatch[1].toLowerCase();
    for (let i = stack.length - 1; i >= 0; i--) {
      if (stack[i].env !== env) continue;
      const start = stack[i].lineNumber;
      stack.splice(i, 1);
      if (lineNumber > start && shouldFoldEnvironment(env))
        ranges.push(new vscode.FoldingRange(start, lineNumber, vscode.FoldingRangeKind.Region));
      break;
    }
  }
  return ranges;
}

function provideAppendixFolding(document) {
  const ranges = [];
  let appendixLine = -1;
  let documentEnd = document.lineCount - 1;
  for (let lineNumber = 0; lineNumber < document.lineCount; lineNumber++) {
    const line = document.lineAt(lineNumber).text;
    if (appendixLine < 0 && /^\s*\\appendix\b/.test(line)) { appendixLine = lineNumber; continue; }
    if (/^\s*\\end\{document\}/.test(line)) { documentEnd = Math.max(0, lineNumber - 1); break; }
  }
  if (appendixLine >= 0 && documentEnd > appendixLine)
    ranges.push(new vscode.FoldingRange(appendixLine, documentEnd, vscode.FoldingRangeKind.Region));
  return ranges;
}

/**
 * Provide hierarchical indentation-based folding for nested paragraphs.
 * VS Code folding is line-based, so this only creates multi-line ranges
 * where a line owns deeper-indented lines beneath it.
 */
function provideParagraphFolding(document) {
  try {
    const ranges = [];
    const indentStack = []; // Stack of {indent, startLine} for tracking nesting

    for (let lineNumber = 0; lineNumber < document.lineCount; lineNumber++) {
      const line = document.lineAt(lineNumber).text;
      const trimmed = line.trim();

      // Skip blank lines
      if (trimmed.length === 0) {
        continue;
      }

      // Skip bracket headings - they're handled by section folding
      if (/^\[.+\]$/.test(trimmed)) {
        continue;
      }

      // Get indentation level (number of spaces before first non-whitespace)
      const indent = line.search(/\S/);
      if (indent < 0) continue; // Skip whitespace-only lines

      // Close any folds for lines that are deeper than current indentation
      while (indentStack.length > 0 && indentStack[indentStack.length - 1].indent >= indent) {
        const block = indentStack.pop();
        // Trim trailing blank lines so the blank immediately preceding the
        // next sibling stays visible when the block is collapsed — gives
        // breathing room between folded sections instead of everything
        // slamming together.
        const endLine = trimTrailingBlankLines(document, block.startLine, lineNumber - 1);

        // Create fold if the block spans at least 2 lines
        if (endLine > block.startLine) {
          ranges.push(new vscode.FoldingRange(
            block.startLine,
            endLine,
            vscode.FoldingRangeKind.Region
          ));
        }
      }

      // Start tracking this line as a potential fold start
      indentStack.push({
        indent: indent,
        startLine: lineNumber
      });

    }

    // Close any remaining folds at end of document
    while (indentStack.length > 0) {
      const block = indentStack.pop();
      // Same trailing-blank trim as in the main loop (see above).
      const endLine = trimTrailingBlankLines(document, block.startLine, document.lineCount - 1);

      if (endLine > block.startLine) {
        ranges.push(new vscode.FoldingRange(
          block.startLine,
          endLine,
          vscode.FoldingRangeKind.Region
        ));
      }
    }

    return ranges;
  } catch (error) {
    console.error('[Moade] Paragraph folding error:', error);
    return [];
  }
}

function dedupeFoldingRanges(ranges) {
  const seen = new Set();
  return ranges.filter((r) => {
    const key = `${r.start}:${r.end}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function markerSymbolKind(marker) {
  if (["claim", "argument", "premise", "warrant"].includes(marker)) return vscode.SymbolKind.Event;
  if (["evidence", "data", "results", "methods", "support"].includes(marker)) return vscode.SymbolKind.Struct;
  if (["counterargument", "objection", "reply", "rebuttal", "concession"].includes(marker)) return vscode.SymbolKind.Interface;
  if (["definition", "citation", "quote"].includes(marker)) return vscode.SymbolKind.Key;
  if (["todo", "revise", "question", "flag", "note"].includes(marker)) return vscode.SymbolKind.Property;
  return vscode.SymbolKind.Field;
}

function buildDocumentSymbols(document, markerRegexes) {
  const sections = parseSections(document);
  const sectionNodes = sections.map((section) => {
    const endChar = document.lineAt(section.endLine).text.length;
    const range = new vscode.Range(new vscode.Position(section.startLine, 0), new vscode.Position(section.endLine, endChar));
    const selRange = new vscode.Range(new vscode.Position(section.startLine, 0), new vscode.Position(section.startLine, document.lineAt(section.startLine).text.length));
    return {
      section,
      symbol: new vscode.DocumentSymbol(
        section.title || (section.type === "markdown" ? `${"#".repeat(parseInt(section.command.slice(1)))} ${section.command}` : section.type === "bracket" ? `[${section.title}]` : `\\${section.command}`),
        section.type === "markdown" ? section.command : section.type === "bracket" ? `level ${section.level}` : `\\${section.command}`,
        vscode.SymbolKind.Namespace,
        range,
        selRange
      )
    };
  });

  const markerEvents = parseMarkerEvents(document, markerRegexes).filter((e) => e.kind !== "end");
  const markerSymbols = markerEvents.map((event) => {
    const start = new vscode.Position(event.lineNumber, 0);
    const end = new vscode.Position(event.lineNumber, document.lineAt(event.lineNumber).text.length);
    return {
      lineNumber: event.lineNumber,
      symbol: new vscode.DocumentSymbol(
        `@${event.marker}`,
        event.kind === "start" ? "block start" : "inline",
        markerSymbolKind(event.marker),
        new vscode.Range(start, end),
        new vscode.Range(start, end)
      )
    };
  });

  const roots = [];
  const sectionStack = [];
  for (const node of sectionNodes) {
    while (sectionStack.length && sectionStack[sectionStack.length - 1].section.level >= node.section.level)
      sectionStack.pop();
    if (!sectionStack.length) roots.push(node.symbol);
    else sectionStack[sectionStack.length - 1].symbol.children.push(node.symbol);
    sectionStack.push(node);
  }
  for (const marker of markerSymbols) {
    let targetNode = null;
    for (const node of sectionNodes) {
      if (marker.lineNumber >= node.section.startLine && marker.lineNumber <= node.section.endLine &&
        (!targetNode || node.section.level > targetNode.section.level)) targetNode = node;
    }
    if (targetNode) targetNode.symbol.children.push(marker.symbol);
    else roots.push(marker.symbol);
  }
  return roots;
}

module.exports = {
  parseSections,
  parseMarkerEvents,
  provideMarkerFolding,
  provideSectionFolding,
  provideQuotedTopicFolding,
  provideBibliographicEntryFolding,
  provideEnvironmentFolding,
  provideAppendixFolding,
  provideParagraphFolding,
  dedupeFoldingRanges,
  buildDocumentSymbols
};
