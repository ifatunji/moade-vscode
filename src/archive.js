"use strict";

/**
 * Moade — Internet Archive Search Integration
 *
 * Provides VS Code commands for searching and browsing the Internet Archive.
 */

const vscode = require("vscode");
const archClient = require("./arch-client");

/**
 * Command: Search Internet Archive collections and show results.
 * Allows browsing items, opening in browser, or viewing metadata.
 */
async function archSearchCommand() {
  const query = await vscode.window.showInputBox({
    prompt: "Search Internet Archive (40M+ items)",
    placeHolder: "e.g., subject:history, collection:prelinger, creator:wells"
  });

  if (!query) return;

  let searchResult;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Searching Internet Archive..."
    },
    async () => {
      try {
        searchResult = await archClient.search(query, { rows: 30, page: 1 });
      } catch (err) {
        vscode.window.showErrorMessage(`Internet Archive search failed: ${err.message}`);
        throw err;
      }
    }
  );

  if (!searchResult || !searchResult.response) {
    vscode.window.showInformationMessage("Moade: No results found.");
    return;
  }

  const docs = searchResult.response.docs || [];
  const numFound = searchResult.response.numFound || 0;

  if (!docs.length) {
    vscode.window.showInformationMessage("Moade: No items found.");
    return;
  }

  // Format results for Quick Pick
  const picks = docs.map((item) => {
    const identifier = item.identifier || "(no id)";
    const title = item.title || item.description || "(no title)";
    const creator = item.creator || "";
    const year = item.year || item.date || "";
    const mediatype = item.mediatype || "";

    return {
      label: title.slice(0, 80),
      description: `${creator ? creator + " • " : ""}${year}${mediatype ? " • " + mediatype : ""}`,
      detail: `${identifier} — ${numFound.toLocaleString()} total results`,
      identifier,
      item
    };
  });

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${numFound.toLocaleString()} results found — select an item`,
    matchOnDescription: true,
    matchOnDetail: true
  });

  if (!selected) return;

  // Show actions for selected item
  const actions = [
    { label: "$(link-external) Open in browser", value: "browser" },
    { label: "$(file-code) View metadata", value: "metadata" },
    { label: "$(files) List files", value: "files" },
    { label: "$(archive) View on Wayback Machine", value: "wayback" }
  ];

  const action = await vscode.window.showQuickPick(actions, {
    placeHolder: "What do you want to do?"
  });

  if (!action) return;

  // Handle actions
  if (action.value === "browser") {
    const url = archClient.getItemUrl(selected.identifier);
    vscode.env.openExternal(vscode.Uri.parse(url));
    return;
  }

  if (action.value === "metadata") {
    await vscode.window.withProgress(
      {
        location: vscode.ProgressLocation.Notification,
        title: "Fetching metadata..."
      },
      async () => {
        try {
          const metadata = await archClient.getMetadata(selected.identifier);
          const meta = metadata.metadata || {};

          const lines = [
            `# ${meta.title || selected.identifier}`,
            "",
            `**Identifier:** ${selected.identifier}`,
            `**URL:** ${archClient.getItemUrl(selected.identifier)}`,
            "",
            "## Metadata",
            "",
            `- **Creator:** ${meta.creator || "N/A"}`,
            `- **Date:** ${meta.date || "N/A"}`,
            `- **Media Type:** ${meta.mediatype || "N/A"}`,
            `- **Collection:** ${meta.collection ? (Array.isArray(meta.collection) ? meta.collection.join(", ") : meta.collection) : "N/A"}`,
            "",
            meta.description ? `## Description\n\n${meta.description}\n` : "",
            "",
            `*Fetched from Internet Archive on ${new Date().toISOString()}*`
          ];

          const doc = await vscode.workspace.openTextDocument({
            language: "markdown",
            content: lines.filter(Boolean).join("\n")
          });
          vscode.window.showTextDocument(doc, { preview: true });
        } catch (err) {
          vscode.window.showErrorMessage(`Failed to fetch metadata: ${err.message}`);
        }
      }
    );
    return;
  }

  if (action.value === "files") {
    await vscode.window.withProgress(
      {
        location: vscode.ProgressLocation.Notification,
        title: "Listing files..."
      },
      async () => {
        try {
          const files = await archClient.listFiles(selected.identifier);

          if (!files || !files.length) {
            vscode.window.showInformationMessage("No files found for this item.");
            return;
          }

          const fileLines = files.slice(0, 100).map((file) => {
            const name = file.name || "unknown";
            const size = file.size ? (file.size / 1024 / 1024).toFixed(2) + " MB" : "N/A";
            const format = file.format || "N/A";
            const url = archClient.getDownloadUrl(selected.identifier, name);
            return `- **${name}** (${size}, ${format})\n  [Download](${url})`;
          });

          const lines = [
            `# Files: ${selected.item.title || selected.identifier}`,
            "",
            `**Identifier:** ${selected.identifier}`,
            `**Total Files:** ${files.length}`,
            "",
            "## Files",
            "",
            ...fileLines,
            "",
            files.length > 100 ? "*Showing first 100 files*" : "",
            "",
            `*Fetched from Internet Archive on ${new Date().toISOString()}*`
          ];

          const doc = await vscode.workspace.openTextDocument({
            language: "markdown",
            content: lines.filter(Boolean).join("\n")
          });
          vscode.window.showTextDocument(doc, { preview: true });
        } catch (err) {
          vscode.window.showErrorMessage(`Failed to list files: ${err.message}`);
        }
      }
    );
    return;
  }

  if (action.value === "wayback") {
    // If the item has a URL, check Wayback Machine
    const url = selected.item.url || `https://archive.org/details/${selected.identifier}`;
    await vscode.window.withProgress(
      {
        location: vscode.ProgressLocation.Notification,
        title: "Checking Wayback Machine..."
      },
      async () => {
        try {
          const snapshot = await archClient.waybackSnapshotUrl(url);
          if (snapshot) {
            vscode.env.openExternal(vscode.Uri.parse(snapshot));
          } else {
            vscode.window.showInformationMessage("No Wayback Machine snapshot found for this URL.");
          }
        } catch (err) {
          vscode.window.showErrorMessage(`Wayback Machine lookup failed: ${err.message}`);
        }
      }
    );
  }
}

module.exports = {
  archSearchCommand
};
