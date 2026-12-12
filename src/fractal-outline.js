"use strict";

/**
 * Fractal Outlining & Writing Tool for Moade
 *
 * Models an academic draft as a self-similar multi-scale hierarchy (Scale 0
 * document thesis -> Scale 1 movements -> Scale 2 argument blocks -> Scale 3
 * paragraphs -> Scale 4 prose). Supports:
 *   - Recursive multi-scale parsing across LaTeX, Markdown, bracket, and
 *     2-space indented outlines
 *   - Per-node word rollups, citation counts, and rhetorical balance
 *     (@claim / @evidence / @objection / @reply)
 *   - Structural balance & branching metrics + imbalance detection
 *   - Self-similar node expansion (+1 scale), skeleton generation,
 *     zoom-to-scale (folding or distilled scale view), and subtree
 *     promote/demote
 *   - Live Explorer sidebar TreeView (`moade.fractalOutline`)
 */

const vscode = require("vscode");
const {
  SUPPORT_MARKERS,
  RESPONSE_MARKERS,
  ANNOTATION_MARKERS,
  CITE_REGEX,
  isSupportedDocument,
  buildMarkerRegexes,
  getConfiguredMarkers,
} = require("./config");
const { parseSections, parseMarkerEvents } = require("./markers");
const { countWords } = require("./search");

const LATEX_HEADING_ORDER = [
  "part",
  "chapter",
  "section",
  "subsection",
  "subsubsection",
  "paragraph",
  "subparagraph",
];

// ── pure fractal tree construction & metrics ─────────────────────────────────

function countCitationsInText(text) {
  CITE_REGEX.lastIndex = 0;
  let count = 0;
  let m;
  while ((m = CITE_REGEX.exec(text)) !== null) {
    const keys = (m[2] || "").split(",").map((k) => k.trim()).filter(Boolean);
    count += Math.max(1, keys.length);
  }
  return count;
}

function getSliceText(document, startLine, endLine) {
  if (startLine > endLine || document.lineCount === 0) return "";
  const s = Math.max(0, Math.min(startLine, document.lineCount - 1));
  const e = Math.max(s, Math.min(endLine, document.lineCount - 1));
  const lines = [];
  for (let i = s; i <= e; i++) {
    lines.push(document.lineAt(i).text);
  }
  return lines.join("\n");
}

function parseIndentFallbackNodes(document) {
  const nodes = [];
  for (let lineNumber = 0; lineNumber < document.lineCount; lineNumber++) {
    const line = document.lineAt(lineNumber).text;
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("%") || trimmed.startsWith("<!--")) continue;
    const indentCols = line.search(/\S/);
    const indentLevel = Math.floor(Math.max(0, indentCols) / 2) + 1;
    // Treat line as a structural node if the next non-blank line is indented deeper
    let nextNonBlank = -1;
    for (let j = lineNumber + 1; j < document.lineCount; j++) {
      if (document.lineAt(j).text.trim().length > 0) {
        nextNonBlank = j;
        break;
      }
    }
    const nextIndent = nextNonBlank >= 0 ? document.lineAt(nextNonBlank).text.search(/\S/) : -1;
    if (indentLevel === 1 || nextIndent > indentCols) {
      let endLine = document.lineCount - 1;
      for (let j = lineNumber + 1; j < document.lineCount; j++) {
        const t = document.lineAt(j).text;
        if (!t.trim()) continue;
        if (t.search(/\S/) <= indentCols) {
          endLine = j - 1;
          break;
        }
      }
      while (endLine > lineNumber && !document.lineAt(endLine).text.trim()) endLine--;
      nodes.push({
        command: `indent-${indentLevel}`,
        title: trimmed.length > 72 ? `${trimmed.slice(0, 69)}...` : trimmed,
        level: indentLevel,
        startLine: lineNumber,
        endLine,
        type: "indent",
      });
    }
  }
  return nodes;
}

/**
 * Parse `document` into a hierarchical fractal outline tree with recursive
 * word, citation, and rhetorical-marker rollups.
 */
function buildFractalOutline(document, markerRegexes = buildMarkerRegexes(getConfiguredMarkers())) {
  let sections = parseSections(document);
  if (!sections.length) {
    sections = parseIndentFallbackNodes(document);
  }

  const markerEvents = parseMarkerEvents(document, markerRegexes).filter((e) => e.kind !== "end");

  const nodes = sections.map((sec, idx) => ({
    id: `node-${idx}-${sec.startLine}`,
    title: sec.title || sec.command || `Section ${idx + 1}`,
    command: sec.command,
    type: sec.type,
    rawLevel: sec.level,
    scale: 1,
    startLine: sec.startLine,
    endLine: sec.endLine,
    ownWords: 0,
    totalWords: 0,
    citationCount: 0,
    rhetorical: { claims: 0, evidence: 0, objections: 0, replies: 0, notes: 0 },
    children: [],
  }));

  // Build hierarchy stack
  const roots = [];
  const stack = [];
  for (const node of nodes) {
    while (stack.length && stack[stack.length - 1].rawLevel >= node.rawLevel) {
      stack.pop();
    }
    if (!stack.length) {
      node.scale = 1;
      roots.push(node);
    } else {
      const parent = stack[stack.length - 1];
      node.scale = parent.scale + 1;
      parent.children.push(node);
    }
    stack.push(node);
  }

  // Index marker events by line number once -> O(M) instead of O(nodes * M)
  const markersByLine = new Map();
  for (const ev of markerEvents) {
    let bucket = markersByLine.get(ev.lineNumber);
    if (!bucket) {
      bucket = [];
      markersByLine.set(ev.lineNumber, bucket);
    }
    bucket.push(ev.marker);
  }

  function tallyMarkersInSpan(startLine, endLine, target) {
    for (let ln = startLine; ln <= endLine; ln++) {
      const list = markersByLine.get(ln);
      if (!list) continue;
      for (const marker of list) {
        if (marker === "claim" || marker === "argument") target.claims++;
        else if (SUPPORT_MARKERS.has(marker)) target.evidence++;
        else if (marker === "reply" || marker === "rebuttal") target.replies++;
        else if (RESPONSE_MARKERS.has(marker)) target.objections++;
        else if (ANNOTATION_MARKERS.has(marker)) target.notes++;
      }
    }
  }

  // Strictly O(N) bottom-up rollup: every line in the document is scanned at most once.
  function populateMetrics(node) {
    const ownRhet = { claims: 0, evidence: 0, objections: 0, replies: 0, notes: 0 };
    tallyMarkersInSpan(node.startLine, node.startLine, ownRhet);

    let ownWords = 0;
    let ownCitations = 0;

    // Collect disjoint own-line gaps around direct children
    let cursor = node.startLine + 1;
    for (const child of node.children) {
      if (child.startLine > cursor) {
        const gapEnd = child.startLine - 1;
        const gapText = getSliceText(document, cursor, gapEnd);
        ownWords += countWords(gapText);
        ownCitations += countCitationsInText(gapText);
        tallyMarkersInSpan(cursor, gapEnd, ownRhet);
      }
      populateMetrics(child);
      cursor = Math.max(cursor, child.endLine + 1);
    }
    if (cursor <= node.endLine) {
      const tailText = getSliceText(document, cursor, node.endLine);
      ownWords += countWords(tailText);
      ownCitations += countCitationsInText(tailText);
      tallyMarkersInSpan(cursor, node.endLine, ownRhet);
    }

    node.ownWords = ownWords;
    node.totalWords = ownWords;
    node.citationCount = ownCitations;
    node.rhetorical = { ...ownRhet };

    for (const child of node.children) {
      node.totalWords += child.totalWords;
      node.citationCount += child.citationCount;
      node.rhetorical.claims += child.rhetorical.claims;
      node.rhetorical.evidence += child.rhetorical.evidence;
      node.rhetorical.objections += child.rhetorical.objections;
      node.rhetorical.replies += child.rhetorical.replies;
      node.rhetorical.notes += child.rhetorical.notes;
    }
  }

  for (const root of roots) populateMetrics(root);

  const metrics = computeFractalMetrics(roots, document);
  return { roots, flat: nodes, metrics };
}

function computeFractalMetrics(roots, document) {
  const scaleProfile = {};
  let maxScale = 0;
  let nodeCount = 0;
  const branchingFactors = [];
  const imbalances = [];

  function visit(node) {
    nodeCount++;
    maxScale = Math.max(maxScale, node.scale);
    if (!scaleProfile[node.scale]) scaleProfile[node.scale] = { nodes: 0, words: 0 };
    scaleProfile[node.scale].nodes++;
    scaleProfile[node.scale].words += node.ownWords;

    if (node.children.length > 0) {
      branchingFactors.push(node.children.length);
    }

    // Rhetorical balance warning: claims without evidence or citations
    if (node.rhetorical.claims > 0 && node.rhetorical.evidence === 0 && node.citationCount === 0) {
      imbalances.push({
        line: node.startLine,
        node: node.title,
        kind: "unsupported_claim_branch",
        message: `'${node.title}' (Scale ${node.scale}) has ${node.rhetorical.claims} claim(s) but no @evidence markers or citations.`,
      });
    }

    // Over-dense leaf branch: lots of prose with no deeper sub-scale breakdown
    if (node.children.length === 0 && node.totalWords >= 600 && node.scale <= 2) {
      imbalances.push({
        line: node.startLine,
        node: node.title,
        kind: "over_dense_leaf",
        message: `'${node.title}' (Scale ${node.scale}) has ${node.totalWords} words with no Scale ${node.scale + 1} sub-nodes; consider expanding one scale deeper.`,
      });
    }

    for (const child of node.children) visit(child);
  }

  for (const root of roots) visit(root);

  const totalWords = countWords(document.getText());

  // Normalized Shannon entropy across top-level sibling word counts
  let wordBalanceIndex = 1.0;
  if (roots.length > 1) {
    const positive = roots.map((r) => r.totalWords).filter((w) => w > 0);
    const sum = positive.reduce((a, b) => a + b, 0);
    if (sum > 0 && positive.length > 1) {
      const entropy = -positive.reduce((acc, w) => acc + (w / sum) * Math.log(w / sum), 0);
      wordBalanceIndex = Number((entropy / Math.log(roots.length)).toFixed(3));
    } else if (sum > 0) {
      wordBalanceIndex = 0.0;
    }

    // Flag grossly under-expanded siblings when peer sections are substantial
    const sortedWords = [...roots.map((r) => r.totalWords)].sort((a, b) => a - b);
    const median = sortedWords[Math.floor(sortedWords.length / 2)] || 0;
    if (median >= 150) {
      for (const r of roots) {
        if (r.totalWords < median * 0.2) {
          imbalances.push({
            line: r.startLine,
            node: r.title,
            kind: "under_expanded_branch",
            message: `'${r.title}' (${r.totalWords}w) is much shorter than sibling median (${median}w).`,
          });
        }
      }
    }
  }

  const meanBranchingFactor = branchingFactors.length
    ? Number((branchingFactors.reduce((a, b) => a + b, 0) / branchingFactors.length).toFixed(2))
    : 0;

  return {
    maxScale,
    nodeCount,
    totalWords,
    meanBranchingFactor,
    wordBalanceIndex,
    scaleProfile,
    imbalances,
  };
}

// ── skeleton & expansion generators (pure) ───────────────────────────────────

function generateFractalSkeleton({ title, thesis = "", format = "markdown", depth = 2 }) {
  const safeTitle = (title || "Untitled Working Paper").trim();
  const safeThesis = (thesis || "State the central claim in 1-2 crisp sentences.").trim();
  const movements = [
    { name: "The Problem and Core Claim", role: "Establish the puzzle, stakes, and central thesis." },
    { name: "Theoretical Framework", role: "Define key constructs and situate mechanisms." },
    { name: "Evidence and Analysis", role: "Present primary data, empirical patterns, or cases." },
    { name: "Objections and Replies", role: "Engage strongest counterarguments and boundary conditions." },
    { name: "Implications and Conclusion", role: "Synthesize larger theoretical significance." },
  ];

  if (format === "latex") {
    const lines = [
      `% @fractal:scale=0 ${safeTitle}`,
      `% @claim`,
      `% ${safeThesis}`,
      "",
    ];
    for (const mov of movements) {
      lines.push(`\\section{${mov.name}}`);
      lines.push(`% @fractal:scale=1 ${mov.role}`);
      lines.push("");
      if (depth >= 2) {
        lines.push(`\\subsection{Core Claim}`);
        lines.push("% @claim");
        lines.push("");
        lines.push(`\\subsection{Evidence and Support}`);
        lines.push("% @evidence");
        lines.push("");
        lines.push(`\\subsection{Counterargument and Reply}`);
        lines.push("% @objection");
        lines.push("% @reply");
        lines.push("");
      }
      if (depth >= 3) {
        lines.push(`\\subsubsection{Paragraph Slot 1 — Topic Sentence and Mechanism}`);
        lines.push("");
        lines.push(`\\subsubsection{Paragraph Slot 2 — Evidence and Citation}`);
        lines.push("");
      }
    }
    return lines.join("\n");
  }

  // Default: Moade / Markdown with 2-space prose indent lock
  const lines = [
    `# ${safeTitle}`,
    "",
    `<!-- @claim -->`,
    `  ${safeThesis}`,
    "",
  ];
  for (const mov of movements) {
    lines.push(`## ${mov.name}`);
    lines.push(`  <!-- @note ${mov.role} -->`);
    lines.push("");
    if (depth >= 2) {
      lines.push(`  ### Core Claim`);
      lines.push(`    <!-- @claim -->`);
      lines.push("");
      lines.push(`  ### Evidence and Support`);
      lines.push(`    <!-- @evidence -->`);
      lines.push("");
      lines.push(`  ### Counterargument and Reply`);
      lines.push(`    <!-- @objection -->`);
      lines.push(`    <!-- @reply -->`);
      lines.push("");
    }
    if (depth >= 3) {
      lines.push(`    #### Paragraph 1 — Mechanism`);
      lines.push("");
      lines.push(`    #### Paragraph 2 — Citation & Evidence`);
      lines.push("");
    }
  }
  return lines.join("\n");
}

function buildExpansionSnippetForNode(node, document) {
  const lineText = document.lineAt(node.startLine).text;
  const baseIndent = (lineText.match(/^[ \t]*/) || [""])[0];
  const childIndent = `${baseIndent}  `;

  if (node.type === "latex") {
    const idx = LATEX_HEADING_ORDER.indexOf(node.command);
    const childCmd = idx >= 0 && idx + 1 < LATEX_HEADING_ORDER.length
      ? LATEX_HEADING_ORDER[idx + 1]
      : "paragraph";
    return [
      "",
      `\\${childCmd}{${node.title} — Claim}`,
      "% @claim",
      "",
      `\\${childCmd}{${node.title} — Evidence}`,
      "% @evidence",
      "",
      `\\${childCmd}{${node.title} — Objection and Reply}`,
      "% @objection",
      "% @reply",
      "",
    ].join("\n");
  }

  if (node.type === "bracket") {
    return [
      "",
      `${childIndent}[CLAIM]`,
      `${childIndent}  % @claim`,
      "",
      `${childIndent}[EVIDENCE]`,
      `${childIndent}  % @evidence`,
      "",
      `${childIndent}[OBJECTION & REPLY]`,
      `${childIndent}  % @objection`,
      `${childIndent}  % @reply`,
      "",
    ].join("\n");
  }

  if (node.type === "markdown") {
    const hashMatch = lineText.trim().match(/^(#+)/);
    const hashes = hashMatch ? "#".repeat(Math.min(6, hashMatch[1].length + 1)) : "###";
    return [
      "",
      `${childIndent}${hashes} ${node.title} — Claim`,
      `${childIndent}  <!-- @claim -->`,
      "",
      `${childIndent}${hashes} ${node.title} — Evidence`,
      `${childIndent}  <!-- @evidence -->`,
      "",
      `${childIndent}${hashes} ${node.title} — Objection and Reply`,
      `${childIndent}  <!-- @objection -->`,
      `${childIndent}  <!-- @reply -->`,
      "",
    ].join("\n");
  }

  // Indented prose fallback
  return [
    "",
    `${childIndent}Claim: `,
    `${childIndent}Evidence: `,
    `${childIndent}Objection / Reply: `,
    "",
  ].join("\n");
}

function shiftHeadingLine(lineText, delta) {
  // LaTeX heading
  const latexMatch = lineText.match(/^(\s*)\\(part|chapter|section|subsection|subsubsection|paragraph|subparagraph)(\*?\{[\s\S]*)$/);
  if (latexMatch) {
    const idx = LATEX_HEADING_ORDER.indexOf(latexMatch[2]);
    if (idx < 0) return lineText;
    const nextIdx = Math.max(0, Math.min(LATEX_HEADING_ORDER.length - 1, idx + delta));
    return `${latexMatch[1]}\\${LATEX_HEADING_ORDER[nextIdx]}${latexMatch[3]}`;
  }
  // Markdown heading
  const mdMatch = lineText.match(/^([ \t]*)(#{1,6})(\s+.*)$/);
  if (mdMatch) {
    const nextHashes = Math.max(1, Math.min(6, mdMatch[2].length + delta));
    return `${mdMatch[1]}${"#".repeat(nextHashes)}${mdMatch[3]}`;
  }
  // Bracket heading: shift 2-space indent
  const bracketMatch = lineText.match(/^([ \t]*)(\[[^\]]+\].*)$/);
  if (bracketMatch) {
    if (delta > 0) return `  ${lineText}`;
    if (bracketMatch[1].startsWith("  ")) return lineText.slice(2);
    if (bracketMatch[1].startsWith("\t")) return lineText.slice(1);
    return lineText;
  }
  return lineText;
}

function renderZoomedScaleView(outline, maxScale, document) {
  const lines = [
    `# Moade Fractal Zoom View — Scale 1..${maxScale}`,
    "",
    `- Document lines: ${document.lineCount} | Total words: ${outline.metrics.totalWords}`,
    `- Visible nodes (up to Scale ${maxScale}) | Max depth: ${outline.metrics.maxScale} | Balance index: ${outline.metrics.wordBalanceIndex}`,
    "",
  ];

  function emit(node) {
    if (node.scale > maxScale) return;
    const indent = "  ".repeat(Math.max(0, node.scale - 1));
    const r = node.rhetorical;
    const badges = [
      `${node.totalWords}w`,
      node.citationCount ? `cite:${node.citationCount}` : null,
      r.claims ? `C:${r.claims}` : null,
      r.evidence ? `E:${r.evidence}` : null,
      r.objections ? `O:${r.objections}` : null,
      r.replies ? `R:${r.replies}` : null,
    ].filter(Boolean).join(" · ");

    lines.push(`${indent}- **[S${node.scale}] ${node.title}** *(L${node.startLine + 1} · ${badges})*`);

    // Include first non-comment sentence under node as a micro-thesis preview
    for (let ln = node.startLine + 1; ln <= Math.min(node.endLine, node.startLine + 6); ln++) {
      const t = document.lineAt(ln).text.trim();
      if (!t || t.startsWith("%") || t.startsWith("<!--") || t.startsWith("#") || t.startsWith("\\")) continue;
      const preview = t.length > 140 ? `${t.slice(0, 137)}...` : t;
      lines.push(`${indent}  > ${preview}`);
      break;
    }

    for (const child of node.children) emit(child);
  }

  if (!outline.roots.length) {
    lines.push("No structural headings or outline nodes detected.");
  } else {
    for (const root of outline.roots) emit(root);
  }
  return lines.join("\n") + "\n";
}

function renderFractalBalanceReport(outline, document) {
  const m = outline.metrics;
  const lines = [
    "# Moade Fractal Structure & Balance Report",
    "",
    `- Total words: ${m.totalWords}`,
    `- Total structural nodes: ${m.nodeCount}`,
    `- Max scale depth: ${m.maxScale}`,
    `- Mean branching factor: ${m.meanBranchingFactor}`,
    `- Top-level word balance index (0-1): ${m.wordBalanceIndex}`,
    "",
    "## Scale Distribution",
    "",
    "| Scale | Nodes | Direct Words |",
    "|---|---|---|",
  ];

  for (const scale of Object.keys(m.scaleProfile).map(Number).sort((a, b) => a - b)) {
    const info = m.scaleProfile[scale];
    lines.push(`| Scale ${scale} | ${info.nodes} | ${info.words} |`);
  }

  lines.push("", "## Fractal Hierarchy", "");
  function emitTree(node) {
    const indent = "  ".repeat(Math.max(0, node.scale - 1));
    const r = node.rhetorical;
    lines.push(
      `${indent}- [S${node.scale}] **${node.title}** (L${node.startLine + 1}-${node.endLine + 1}) — ` +
      `${node.totalWords}w total (${node.ownWords}w own), ${node.citationCount} cite(s), ` +
      `C:${r.claims} E:${r.evidence} O:${r.objections} R:${r.replies}`
    );
    for (const child of node.children) emitTree(child);
  }
  for (const root of outline.roots) emitTree(root);

  lines.push("", "## Structural & Rhetorical Imbalances", "");
  if (!m.imbalances.length) {
    lines.push("- No structural or rhetorical imbalances detected.");
  } else {
    for (const imb of m.imbalances) {
      lines.push(`- **L${imb.line + 1}** [${imb.kind}]: ${imb.message}`);
    }
  }
  return lines.join("\n") + "\n";
}

function findInnermostNodeAtLine(flatNodes, line) {
  let best = null;
  for (const node of flatNodes) {
    if (line >= node.startLine && line <= node.endLine) {
      if (!best || node.scale >= best.scale) best = node;
    }
  }
  return best;
}

// ── Explorer sidebar TreeView provider ───────────────────────────────────────

class FractalOutlineProvider {
  constructor() {
    this._onDidChangeTreeData = new vscode.EventEmitter();
    this.onDidChangeTreeData = this._onDidChangeTreeData.event;
    this._cachedOutline = null;
    this._cachedUri = null;
  }

  refresh() {
    this._cachedOutline = null;
    this._cachedUri = null;
    this._onDidChangeTreeData.fire();
  }

  _getActiveOutline() {
    const editor = vscode.window.activeTextEditor;
    if (!editor || !editor.document) return null;
    const uriStr = editor.document.uri.toString();
    if (this._cachedOutline && this._cachedUri === uriStr) {
      return this._cachedOutline;
    }
    this._cachedOutline = buildFractalOutline(editor.document);
    this._cachedUri = uriStr;
    return this._cachedOutline;
  }

  getTreeItem(node) {
    const collapsible = node.children && node.children.length > 0
      ? vscode.TreeItemCollapsibleState.Expanded
      : vscode.TreeItemCollapsibleState.None;
    const item = new vscode.TreeItem(node.title, collapsible);
    const r = node.rhetorical || {};
    const parts = [`S${node.scale}`, `${node.totalWords}w`];
    if (r.claims || r.evidence) parts.push(`C:${r.claims || 0}/E:${r.evidence || 0}`);
    item.description = parts.join(" · ");
    item.tooltip =
      `${node.title}\nScale ${node.scale} (lines ${node.startLine + 1}-${node.endLine + 1})\n` +
      `Words: ${node.totalWords} total (${node.ownWords} direct) | Citations: ${node.citationCount}`;
    item.command = {
      command: "moade.fractalRevealLine",
      title: "Jump to Section",
      arguments: [node.startLine],
    };
    return item;
  }

  getChildren(element) {
    if (element) return element.children || [];
    const outline = this._getActiveOutline();
    return outline ? outline.roots : [];
  }
}

function registerFractalOutlineView(context) {
  const provider = new FractalOutlineProvider();
  let isVisible = true;
  let pendingRefresh = false;

  const triggerRefresh = () => {
    if (!isVisible) {
      pendingRefresh = true;
      return;
    }
    pendingRefresh = false;
    provider.refresh();
  };

  if (vscode.window && typeof vscode.window.createTreeView === "function") {
    const treeView = vscode.window.createTreeView("moade.fractalOutline", {
      treeDataProvider: provider,
      showCollapseAll: true,
    });
    isVisible = treeView.visible !== false;
    context.subscriptions.push(treeView);
    if (typeof treeView.onDidChangeVisibility === "function") {
      context.subscriptions.push(
        treeView.onDidChangeVisibility((event) => {
          isVisible = !!(event && event.visible);
          if (isVisible && pendingRefresh) {
            pendingRefresh = false;
            provider.refresh();
          }
        })
      );
    }
  } else if (vscode.window && typeof vscode.window.registerTreeDataProvider === "function") {
    context.subscriptions.push(
      vscode.window.registerTreeDataProvider("moade.fractalOutline", provider)
    );
  }

  let refreshTimer = null;
  const scheduleRefresh = (delay = 250) => {
    if (!isVisible) {
      pendingRefresh = true;
      return;
    }
    if (refreshTimer) clearTimeout(refreshTimer);
    refreshTimer = setTimeout(() => {
      refreshTimer = null;
      triggerRefresh();
    }, delay);
  };

  const isActiveSupportedDoc = (doc) => {
    const active = vscode.window && vscode.window.activeTextEditor;
    return !!(active && active.document === doc && isSupportedDocument(doc));
  };

  context.subscriptions.push(
    vscode.window.onDidChangeActiveTextEditor(() => triggerRefresh()),
    vscode.workspace.onDidSaveTextDocument((doc) => {
      if (isActiveSupportedDoc(doc)) triggerRefresh();
    }),
    vscode.workspace.onDidChangeTextDocument((event) => {
      if (event && event.document && isActiveSupportedDoc(event.document)) {
        scheduleRefresh(350);
      }
    }),
    {
      dispose() {
        if (refreshTimer) clearTimeout(refreshTimer);
      },
    }
  );
  return provider;
}

// ── VS Code commands ─────────────────────────────────────────────────────────

async function fractalRevealLineCommand(lineNumber) {
  const editor = vscode.window.activeTextEditor;
  if (!editor || typeof lineNumber !== "number") return;
  const bounded = Math.max(0, Math.min(lineNumber, editor.document.lineCount - 1));
  const pos = new vscode.Position(bounded, 0);
  editor.selection = new vscode.Selection(pos, pos);
  editor.revealRange(new vscode.Range(pos, pos), vscode.TextEditorRevealType.InCenter);
}

async function fractalNewSkeletonCommand() {
  const title = await vscode.window.showInputBox({
    prompt: "Working title for fractal outline skeleton",
    placeHolder: "e.g., Credentialing Whiteness in Corporate Governance",
  });
  if (!title || !title.trim()) return;

  const thesis = await vscode.window.showInputBox({
    prompt: "Scale 0 central thesis (1-2 sentences; optional)",
    placeHolder: "State the core claim to expand recursively...",
  });
  if (thesis === undefined) return;

  const fmtPick = await vscode.window.showQuickPick(
    [
      { label: "$(markdown) Moade / Markdown", value: "markdown", lang: "moade" },
      { label: "$(file-code) LaTeX", value: "latex", lang: "latex" },
    ],
    { placeHolder: "Select document syntax for skeleton" }
  );
  if (!fmtPick) return;

  const depthPick = await vscode.window.showQuickPick(
    [
      { label: "Depth 1 — Macro Movements (Scale 0-1)", depth: 1 },
      { label: "Depth 2 — Movements + Claim/Evidence/Objection/Reply (Scale 0-2)", depth: 2 },
      { label: "Depth 3 — Full Recursive Paragraph Slots (Scale 0-3)", depth: 3 },
    ],
    { placeHolder: "Select initial fractal depth" }
  );
  if (!depthPick) return;

  const content = generateFractalSkeleton({
    title: title.trim(),
    thesis: thesis.trim(),
    format: fmtPick.value,
    depth: depthPick.depth,
  });

  const doc = await vscode.workspace.openTextDocument({ language: fmtPick.lang, content });
  await vscode.window.showTextDocument(doc, { preview: false });
}

async function fractalExpandNodeCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showInformationMessage("Moade: open a document and place the cursor inside a section to expand.");
    return;
  }

  const outline = buildFractalOutline(editor.document);
  const node = findInnermostNodeAtLine(outline.flat, editor.selection.active.line);
  if (!node) {
    vscode.window.showWarningMessage("Moade: no outline node found at cursor. Create a heading or use Fractal New Skeleton first.");
    return;
  }

  const snippet = buildExpansionSnippetForNode(node, editor.document);
  const insertLine = node.children.length ? node.children[0].startLine - 1 : node.endLine;
  const boundedLine = Math.max(node.startLine, Math.min(insertLine, editor.document.lineCount - 1));
  const insertPos = new vscode.Position(boundedLine, editor.document.lineAt(boundedLine).text.length);

  await editor.edit((eb) => eb.insert(insertPos, snippet));
  vscode.window.showInformationMessage(`Expanded '${node.title}' to Scale ${node.scale + 1}.`);
}

async function fractalZoomScaleCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showInformationMessage("Moade: open a document to zoom its fractal scale.");
    return;
  }

  const outline = buildFractalOutline(editor.document);
  const maxScale = Math.max(2, outline.metrics.maxScale || 3);

  const scaleChoices = [];
  for (let s = 1; s <= Math.min(5, maxScale); s++) {
    scaleChoices.push({
      label: `$(zoom-out) Scale ${s}`,
      description: s === 1 ? "Top-level movements only" : `Visible down to Scale ${s}`,
      scale: s,
    });
  }
  scaleChoices.push({ label: "$(unfold) Unfold All Scales", description: "Expand entire document", scale: 0 });

  const pickedScale = await vscode.window.showQuickPick(scaleChoices, {
    placeHolder: "Select target fractal scale",
  });
  if (!pickedScale) return;

  if (pickedScale.scale === 0) {
    await vscode.commands.executeCommand("editor.unfoldAll");
    return;
  }

  const modePick = await vscode.window.showQuickPick(
    [
      { label: "$(preview) Open Distilled Scale View (Beside)", value: "view", description: "Read-only macro overview with word counts & thesis previews" },
      { label: "$(fold) Fold Current Editor to Scale", value: "fold", description: "Fold editor ranges below the selected scale" },
    ],
    { placeHolder: `How should Moade display Scale ${pickedScale.scale}?` }
  );
  if (!modePick) return;

  if (modePick.value === "fold") {
    await vscode.commands.executeCommand("editor.unfoldAll");
    const foldCmd = `editor.foldLevel${Math.min(7, pickedScale.scale)}`;
    try {
      await vscode.commands.executeCommand(foldCmd);
    } catch (_) {
      await vscode.commands.executeCommand("editor.foldAll");
    }
    return;
  }

  const content = renderZoomedScaleView(outline, pickedScale.scale, editor.document);
  const doc = await vscode.workspace.openTextDocument({ language: "markdown", content });
  await vscode.window.showTextDocument(doc, { preview: false, viewColumn: vscode.ViewColumn.Beside });
}

async function fractalBalanceReportCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showInformationMessage("Moade: open a document to generate a fractal structure & balance report.");
    return;
  }
  const outline = buildFractalOutline(editor.document);
  const content = renderFractalBalanceReport(outline, editor.document);
  const doc = await vscode.workspace.openTextDocument({ language: "markdown", content });
  await vscode.window.showTextDocument(doc, { preview: false, viewColumn: vscode.ViewColumn.Beside });
}

async function shiftActiveSubtree(delta) {
  const editor = vscode.window.activeTextEditor;
  if (!editor) return;
  const outline = buildFractalOutline(editor.document);
  const node = findInnermostNodeAtLine(outline.flat, editor.selection.active.line);
  if (!node) {
    vscode.window.showWarningMessage("Moade: place cursor inside a fractal outline node to promote/demote.");
    return;
  }

  // Collect node and all descendants
  const targetLines = [];
  function collect(n) {
    targetLines.push(n.startLine);
    for (const c of n.children) collect(c);
  }
  collect(node);

  const edit = new vscode.WorkspaceEdit();
  let changed = 0;
  for (const lineNum of targetLines) {
    const lineObj = editor.document.lineAt(lineNum);
    const updated = shiftHeadingLine(lineObj.text, delta);
    if (updated !== lineObj.text) {
      edit.replace(editor.document.uri, lineObj.range, updated);
      changed++;
    }
  }
  if (changed > 0) {
    await vscode.workspace.applyEdit(edit);
    vscode.window.showInformationMessage(
      `${delta < 0 ? "Promoted" : "Demoted"} '${node.title}' subtree (${changed} heading line(s)).`
    );
  } else {
    vscode.window.showInformationMessage("Subtree is already at the boundary scale level.");
  }
}

async function fractalPromoteNodeCommand() {
  await shiftActiveSubtree(-1);
}

async function fractalDemoteNodeCommand() {
  await shiftActiveSubtree(1);
}

module.exports = {
  LATEX_HEADING_ORDER,
  buildFractalOutline,
  computeFractalMetrics,
  generateFractalSkeleton,
  buildExpansionSnippetForNode,
  shiftHeadingLine,
  renderZoomedScaleView,
  renderFractalBalanceReport,
  findInnermostNodeAtLine,
  FractalOutlineProvider,
  registerFractalOutlineView,
  fractalRevealLineCommand,
  fractalNewSkeletonCommand,
  fractalExpandNodeCommand,
  fractalZoomScaleCommand,
  fractalBalanceReportCommand,
  fractalPromoteNodeCommand,
  fractalDemoteNodeCommand,
};
