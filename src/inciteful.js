"use strict";

/**
 * VS Code/Cursor presentation adapter for Inciteful.
 *
 * The canonical Python package owns every API request, retry, response model,
 * graph query, and export. This module only gathers editor input, invokes the
 * subprocess adapter, and renders the returned records.
 */

const vscode = require("vscode");
const incitefulClient = require("./inciteful-client");

function oneLine(value) {
  return String(value == null ? "" : value).replace(/\s+/g, " ").trim();
}

function paperId(paper) {
  return oneLine(paper && (paper.paper_id || paper.id));
}

function paperDoi(paper) {
  return oneLine(paper && paper.doi).replace(
    /^https?:\/\/(?:dx\.)?doi\.org\//i,
    ""
  );
}

function paperYear(paper) {
  return oneLine(paper && paper.published_year);
}

function paperAuthors(paper) {
  if (!paper) return "";
  const authors = Array.isArray(paper.authors) ? paper.authors : [];
  const structured = authors
    .map((entry) => {
      if (typeof entry === "string") return oneLine(entry);
      return oneLine(entry && entry.name);
    })
    .filter(Boolean)
    .join(", ");
  if (structured) return structured;
  if (typeof paper.author === "string") return oneLine(paper.author);
  if (typeof paper.authors === "string") return oneLine(paper.authors);
  return "";
}

function metric(value, digits) {
  if (value === null || value === undefined || value === "") return "n/a";
  const number = Number(value);
  return Number.isFinite(number) ? number.toFixed(digits) : "n/a";
}

function searchPick(paper) {
  const title = oneLine(paper && paper.title) || "(no title)";
  const authors = paperAuthors(paper);
  const year = paperYear(paper);
  const id = paperId(paper);
  const citation = [authors, year ? `(${year})` : "", title].filter(Boolean).join(" ");
  return {
    label: citation.slice(0, 120),
    description: id,
    detail: paperDoi(paper),
    paper,
    id,
  };
}

function renderPaperRows(title, subtitle, rows) {
  const lines = [`# ${oneLine(title)}`, ""];
  if (subtitle) lines.push(oneLine(subtitle), "");
  if (!rows.length) {
    lines.push("No papers were returned.", "");
    return lines.join("\n");
  }

  rows.forEach((paper, index) => {
    const titleText = oneLine(paper.title) || paperId(paper) || "Untitled paper";
    const year = paperYear(paper);
    const authors = paperAuthors(paper);
    const journal = oneLine(paper.journal);
    const doi = paperDoi(paper);
    const strategies = Array.isArray(paper.strategies)
      ? paper.strategies.map(oneLine).filter(Boolean).join(", ")
      : "";

    lines.push(`${index + 1}. **${titleText}**${year ? ` (${year})` : ""}`);
    if (authors) lines.push(`   - Authors: ${authors}`);
    if (journal) lines.push(`   - Journal: ${journal}`);
    if (doi) lines.push(`   - DOI: https://doi.org/${doi}`);
    lines.push(
      `   - Adamic-Adar: ${metric(paper.adamic_adar, 4)}; ` +
        `PageRank: ${metric(paper.page_rank, 6)}; ` +
        `Co-citation: ${metric(paper.cocite, 2)}`
    );
    if (strategies) lines.push(`   - Network views: ${strategies}`);
    lines.push("");
  });
  return lines.join("\n");
}

function browserUrl(paper) {
  const doi = paperDoi(paper);
  if (doi) return `https://doi.org/${encodeURI(doi)}`;
  const id = paperId(paper);
  return id ? `https://inciteful.xyz/p?ids[]=${encodeURIComponent(id)}` : "";
}

function errorMessage(error) {
  return oneLine(error && error.message ? error.message : error) || "Unknown error";
}

function createIncitefulCommands({ client = incitefulClient, vscodeApi = vscode } = {}) {
  async function runWithProgress(title, task) {
    return vscodeApi.window.withProgress(
      {
        location: vscodeApi.ProgressLocation.Notification,
        title,
        cancellable: true,
      },
      (_progress, cancellationToken) => task(cancellationToken)
    );
  }

  async function openDocument(language, content, preview) {
    const document = await vscodeApi.workspace.openTextDocument({ language, content });
    await vscodeApi.window.showTextDocument(document, { preview });
  }

  async function showGraphResults(kind, seedLabel, rows) {
    const heading = kind === "important" ? "Important Papers" : "Similar Papers";
    const content = renderPaperRows(heading, `Seed: ${seedLabel}`, rows);
    await openDocument("markdown", content, true);
  }

  async function incitefulSearchCommand() {
    const query = await vscodeApi.window.showInputBox({
      prompt: "Search academic papers with Inciteful",
      placeHolder: "e.g. racial capitalism state theory",
    });
    if (!query) return;

    try {
      const results = await runWithProgress("Searching Inciteful...", (token) =>
        client.searchPapers(query, 30, { cancellationToken: token })
      );
      if (!Array.isArray(results) || results.length === 0) {
        vscodeApi.window.showInformationMessage("Moade: No papers found.");
        return;
      }

      const selected = await vscodeApi.window.showQuickPick(results.map(searchPick), {
        placeHolder: `${results.length} Inciteful results — select a paper`,
        matchOnDescription: true,
        matchOnDetail: true,
      });
      if (!selected) return;

      const action = await vscodeApi.window.showQuickPick(
        [
          { label: "$(search) Find similar papers", value: "similar" },
          { label: "$(graph) Find important papers", value: "important" },
          { label: "$(link) Open paper in browser", value: "browser" },
          { label: "$(file-code) Export BibTeX", value: "bibtex" },
        ],
        { placeHolder: "What do you want to do?" }
      );
      if (!action) return;

      if (action.value === "browser") {
        const url = browserUrl(selected.paper);
        if (!url) {
          vscodeApi.window.showWarningMessage("Moade: This result has no usable paper ID.");
          return;
        }
        await vscodeApi.env.openExternal(vscodeApi.Uri.parse(url));
        return;
      }

      if (!selected.id) {
        vscodeApi.window.showWarningMessage("Moade: This result has no usable paper ID.");
        return;
      }

      if (action.value === "similar" || action.value === "important") {
        const method = action.value === "similar"
          ? client.getSimilarPapers.bind(client)
          : client.getImportantPapers.bind(client);
        const rows = await runWithProgress(
          action.value === "similar" ? "Finding similar papers..." : "Finding important papers...",
          (token) => method(selected.id, 20, { cancellationToken: token })
        );
        await showGraphResults(
          action.value,
          selected.label,
          Array.isArray(rows) ? rows : []
        );
        return;
      }

      if (action.value === "bibtex") {
        const bibtex = await runWithProgress("Exporting BibTeX...", (token) =>
          client.exportBibtex([selected.id], { cancellationToken: token })
        );
        await openDocument("bibtex", bibtex, true);
      }
    } catch (error) {
      if (error && error.code === "ECANCELED") return;
      vscodeApi.window.showErrorMessage(`Moade Inciteful: ${errorMessage(error)}`);
    }
  }

  async function buildLitReviewSeedCommand() {
    const input = await vscodeApi.window.showInputBox({
      prompt: "Enter paper IDs (DOI, OpenAlex, PubMed, or arXiv) separated by commas",
      placeHolder: "10.1000/xyz, W2741809807, PMID:12345678",
    });
    if (!input) return;
    const ids = [...new Set(input.split(",").map(oneLine).filter(Boolean))];
    if (ids.length === 0) return;

    try {
      const result = await runWithProgress("Building the Inciteful literature network...", (token) =>
        client.harvestGraph(ids, {
          strategies: ["similar", "important", "cocite"],
          limit: 50,
          maxRecords: 30,
          includeAuthors: false,
          cancellationToken: token,
        })
      );
      const rows = result && Array.isArray(result.records) ? result.records : [];
      const diagnostics = result && result.diagnostics ? result.diagnostics : {};
      const stats = diagnostics.stats || {};
      const graphSize = stats.paper_count !== null &&
        stats.paper_count !== undefined &&
        Number.isFinite(Number(stats.paper_count))
        ? `; ${Number(stats.paper_count).toLocaleString()} papers in the seed graph`
        : "";
      let content = renderPaperRows(
        "Literature Review Seed Network",
        `${ids.length} seed paper${ids.length === 1 ? "" : "s"}${graphSize}`,
        rows
      );
      if (result && Array.isArray(result.errors) && result.errors.length > 0) {
        content += `\n## Partial-result notices\n\n${result.errors
          .map((entry) => `- ${oneLine(entry.stage || "query")}: ${oneLine(entry.error)}`)
          .join("\n")}\n`;
      }
      await openDocument("markdown", content, false);
    } catch (error) {
      if (error && error.code === "ECANCELED") return;
      vscodeApi.window.showErrorMessage(`Moade Inciteful: ${errorMessage(error)}`);
    }
  }

  return { incitefulSearchCommand, buildLitReviewSeedCommand };
}

const defaultCommands = createIncitefulCommands();

module.exports = {
  // Preserve programmatic client access while routing it through the canonical
  // package rather than a second JavaScript implementation.
  ...incitefulClient,
  ...defaultCommands,
  createIncitefulCommands,
  searchPick,
  renderPaperRows,
  browserUrl,
};
