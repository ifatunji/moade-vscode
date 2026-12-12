"use strict";

/**
 * Moade — Google Books Search Integration
 *
 * Provides VS Code commands for searching books, looking up ISBNs,
 * and inserting book citations for academic research.
 */

const vscode = require("vscode");
const booksClient = require("./books-client");

/**
 * Command: Search Google Books and show results.
 * Allows browsing books, viewing details, or inserting citations.
 */
async function booksSearchCommand() {
  const query = await vscode.window.showInputBox({
    prompt: "Search Google Books",
    placeHolder: "e.g., Clean Code, author:Bourdieu, subject:sociology, isbn:9780134494166"
  });

  if (!query) return;

  let searchResult;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Searching Google Books..."
    },
    async () => {
      try {
        searchResult = await booksClient.searchVolumes(query, 20);
      } catch (err) {
        vscode.window.showErrorMessage(`Google Books search failed: ${err.message}`);
        throw err;
      }
    }
  );

  if (!searchResult || !searchResult.items) {
    vscode.window.showInformationMessage("Moade: No books found.");
    return;
  }

  const items = searchResult.items || [];
  const totalItems = searchResult.totalItems || 0;

  if (!items.length) {
    vscode.window.showInformationMessage("Moade: No books found.");
    return;
  }

  // Format results for Quick Pick
  const picks = items.map((volume) => {
    const volumeInfo = volume.volumeInfo || {};
    const title = volumeInfo.title || "(no title)";
    const authors = volumeInfo.authors || [];
    const authorStr = authors.slice(0, 2).join(", ");
    const publishedDate = volumeInfo.publishedDate || "";
    const year = publishedDate.slice(0, 4);

    return {
      label: title.slice(0, 70),
      description: `${authorStr}${year ? " • " + year : ""}`,
      detail: `${volumeInfo.publisher || ""}${totalItems ? " — " + totalItems.toLocaleString() + " total results" : ""}`,
      volume,
      volumeId: volume.id
    };
  });

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${totalItems.toLocaleString()} results found — select a book`,
    matchOnDescription: true,
    matchOnDetail: true
  });

  if (!selected) return;

  // Show actions for selected book
  const actions = [
    { label: "$(book) View details", value: "details" },
    { label: "$(note) Insert citation", value: "citation" },
    { label: "$(link-external) Open preview in browser", value: "browser" }
  ];

  const action = await vscode.window.showQuickPick(actions, {
    placeHolder: "What do you want to do?"
  });

  if (!action) return;

  // Handle actions
  if (action.value === "browser") {
    const volumeInfo = selected.volume.volumeInfo || {};
    const previewLink = volumeInfo.previewLink;
    if (previewLink) {
      vscode.env.openExternal(vscode.Uri.parse(previewLink));
    } else {
      vscode.window.showWarningMessage("No preview link available for this book.");
    }
    return;
  }

  if (action.value === "details") {
    await showBookDetails(selected.volume);
    return;
  }

  if (action.value === "citation") {
    await insertBookCitation(selected.volume);
    return;
  }
}

/**
 * Command: Look up a book by ISBN.
 */
async function lookupISBNCommand() {
  const isbn = await vscode.window.showInputBox({
    prompt: "Enter ISBN",
    placeHolder: "ISBN-10 or ISBN-13 (with or without hyphens)"
  });

  if (!isbn) return;

  let searchResult;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Looking up ISBN..."
    },
    async () => {
      try {
        searchResult = await booksClient.searchByISBN(isbn);
      } catch (err) {
        vscode.window.showErrorMessage(`ISBN lookup failed: ${err.message}`);
        throw err;
      }
    }
  );

  if (!searchResult || !searchResult.items || searchResult.items.length === 0) {
    vscode.window.showInformationMessage(`Moade: No book found for ISBN: ${isbn}`);
    return;
  }

  const volume = searchResult.items[0];
  await showBookDetails(volume);
}

/**
 * Command: Insert a book citation at cursor.
 */
async function insertBookCitationCommand() {
  // First, search for a book
  const query = await vscode.window.showInputBox({
    prompt: "Search for a book to cite",
    placeHolder: "Enter title, author, or ISBN"
  });

  if (!query) return;

  let searchResult;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Searching Google Books..."
    },
    async () => {
      try {
        searchResult = await booksClient.searchVolumes(query, 10);
      } catch (err) {
        vscode.window.showErrorMessage(`Search failed: ${err.message}`);
        throw err;
      }
    }
  );

  if (!searchResult || !searchResult.items || searchResult.items.length === 0) {
    vscode.window.showInformationMessage("Moade: No books found.");
    return;
  }

  // Let user select book
  const picks = searchResult.items.map((volume) => {
    const volumeInfo = volume.volumeInfo || {};
    const title = volumeInfo.title || "(no title)";
    const authors = volumeInfo.authors || [];
    const authorStr = authors.slice(0, 2).join(", ");
    const year = (volumeInfo.publishedDate || "").slice(0, 4);

    return {
      label: title.slice(0, 60),
      description: `${authorStr}${year ? " (" + year + ")" : ""}`,
      detail: volumeInfo.publisher || "",
      volume
    };
  });

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: "Select the book to cite"
  });

  if (!selected) return;

  await insertBookCitation(selected.volume);
}

/**
 * Show detailed book information in a new document.
 */
async function showBookDetails(volume) {
  let parsed;
  try {
    parsed = await booksClient.parseVolumeInfo(volume);
  } catch (err) {
    vscode.window.showErrorMessage(`Failed to parse book info: ${err.message}`);
    return;
  }

  const volumeInfo = volume.volumeInfo || {};

  const lines = [
    `# ${parsed.title || "(no title)"}`,
    parsed.subtitle ? `## ${parsed.subtitle}` : "",
    "",
    `**Volume ID:** ${parsed.volume_id}`,
    `**Authors:** ${parsed.authors.join(", ") || "N/A"}`,
    `**Publisher:** ${parsed.publisher || "N/A"}`,
    `**Published:** ${parsed.published_date || "N/A"}`,
    `**Language:** ${parsed.language || "N/A"}`,
    `**Pages:** ${parsed.page_count || "N/A"}`,
    "",
    "## Identifiers",
    "",
    `- **ISBN-10:** ${parsed.isbn_10 || "N/A"}`,
    `- **ISBN-13:** ${parsed.isbn_13 || "N/A"}`,
    "",
    parsed.categories && parsed.categories.length > 0
      ? `## Categories\n\n${parsed.categories.map(c => `- ${c}`).join("\n")}\n`
      : "",
    "",
    "## Availability",
    "",
    `- **Ebook:** ${parsed.ebook_available ? "Yes" : "No"}`,
    parsed.preview_link ? `- **Preview:** ${parsed.preview_link}` : "",
    parsed.info_link ? `- **Info:** ${parsed.info_link}` : "",
    "",
    parsed.description ? `## Description\n\n${parsed.description}\n` : "",
    "",
    `*Retrieved from Google Books on ${new Date().toISOString()}*`
  ];

  const doc = await vscode.workspace.openTextDocument({
    language: "markdown",
    content: lines.filter(Boolean).join("\n")
  });
  vscode.window.showTextDocument(doc, { preview: true });
}

/**
 * Insert a formatted book citation at cursor position.
 */
async function insertBookCitation(volume) {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showWarningMessage("No active editor to insert citation.");
    return;
  }

  let parsed;
  try {
    parsed = await booksClient.parseVolumeInfo(volume);
  } catch (err) {
    vscode.window.showErrorMessage(`Failed to parse book info: ${err.message}`);
    return;
  }

  // Generate a simple citation key
  const firstAuthor = parsed.authors[0] || "Unknown";
  const lastNameMatch = firstAuthor.match(/\b(\w+)$/);
  const lastName = lastNameMatch ? lastNameMatch[1] : firstAuthor.replace(/\s+/g, "");
  const year = (parsed.published_date || "").slice(0, 4) || "n.d.";
  const citationKey = `${lastName}${year}`;

  // Format citation based on file type
  const document = editor.document;
  const fileExt = document.fileName.split(".").pop();

  let citationText = "";

  if (fileExt === "tex" || fileExt === "latex") {
    // LaTeX format
    citationText = `\\cite{${citationKey}}`;
  } else if (fileExt === "md" || fileExt === "markdown") {
    // Markdown format
    citationText = `[@${citationKey}]`;
  } else {
    // Plain text format
    const authorsStr = parsed.authors.join(", ");
    citationText = `${authorsStr}. (${year}). ${parsed.title}. ${parsed.publisher || ""}.`;
  }

  // Insert at cursor
  await editor.edit((editBuilder) => {
    editBuilder.insert(editor.selection.active, citationText);
  });

  // Show info message with full citation
  const fullCitation = formatFullCitation(parsed);
  vscode.window.showInformationMessage(
    `Citation inserted. Full reference: ${fullCitation.slice(0, 100)}...`,
    "Copy Full Citation"
  ).then((selection) => {
    if (selection === "Copy Full Citation") {
      vscode.env.clipboard.writeText(fullCitation);
      vscode.window.showInformationMessage("Full citation copied to clipboard.");
    }
  });
}

/**
 * Format a full citation from parsed volume info.
 */
function formatFullCitation(parsed) {
  const authors = parsed.authors.join(", ") || "Unknown";
  const year = (parsed.published_date || "").slice(0, 4) || "n.d.";
  const title = parsed.title || "(no title)";
  const subtitle = parsed.subtitle ? `: ${parsed.subtitle}` : "";
  const publisher = parsed.publisher || "";
  const location = "";  // Google Books doesn't usually have publication location

  // APA-style citation
  return `${authors}. (${year}). ${title}${subtitle}. ${publisher}.`;
}

module.exports = {
  booksSearchCommand,
  lookupISBNCommand,
  insertBookCitationCommand
};
