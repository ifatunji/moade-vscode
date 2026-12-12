"use strict";

/**
 * Moade — Feedly Integration
 *
 * Provides VS Code commands for searching feeds, browsing subscriptions,
 * and reading stream contents via the Feedly REST API.
 */

const vscode = require("vscode");
const feedlyClient = require("./feedly-client");

// ── Helpers ───────────────────────────────────────────────────────────────────

function truncate(text, max = 90) {
  const value = String(text || "");
  if (value.length <= max) return value;
  return `${value.slice(0, max - 1)}…`;
}

function buildEntryMarkdown(entry) {
  const lines = [
    `# ${entry.title || "(Untitled)"}`,
    "",
    entry.origin ? `**Source:** ${entry.origin.title || entry.origin.stream_id || ""}` : "",
    entry.author ? `**Author:** ${entry.author}` : "",
    entry.published ? `**Published:** ${new Date(entry.published).toLocaleString()}` : "",
    entry.crawled ? `**Crawled:** ${new Date(entry.crawled).toLocaleString()}` : "",
    entry.categories && entry.categories.length
      ? `**Categories:** ${entry.categories.map((c) => c.label || c.id).join(", ")}`
      : "",
    "",
    entry.summary && entry.summary.content
      ? `## Summary\n\n${entry.summary.content.replace(/<[^>]+>/g, "")}`
      : "",
    "",
    entry.content && entry.content.content
      ? `## Content\n\n${entry.content.content.replace(/<[^>]+>/g, "")}`
      : "",
    "",
    entry.alternate && entry.alternate.length
      ? `## Link\n\n- ${entry.alternate[0].href}`
      : "",
    "",
    `*Retrieved on ${new Date().toISOString()}*`,
  ];
  return lines.filter(Boolean).join("\n");
}

async function presentEntry(entry) {
  const articleUrl =
    (entry.alternate && entry.alternate.length && entry.alternate[0].href) ||
    (entry.canonical && entry.canonical.length && entry.canonical[0].href) ||
    null;

  const actions = [
    { label: "$(info) View details", value: "details" },
    { label: "$(link-external) Open article", value: "open" },
    { label: "$(copy) Copy article URL", value: "copy" },
  ];

  const action = await vscode.window.showQuickPick(actions, {
    placeHolder: "Choose an action",
  });
  if (!action) return;

  if (action.value === "details") {
    const doc = await vscode.workspace.openTextDocument({
      language: "markdown",
      content: buildEntryMarkdown(entry),
    });
    await vscode.window.showTextDocument(doc, { preview: true });
    return;
  }

  if (!articleUrl) {
    vscode.window.showWarningMessage("No article link available for this entry.");
    return;
  }

  if (action.value === "open") {
    await vscode.env.openExternal(vscode.Uri.parse(articleUrl));
    return;
  }

  if (action.value === "copy") {
    await vscode.env.clipboard.writeText(articleUrl);
    vscode.window.showInformationMessage("Feedly: URL copied to clipboard.");
  }
}

async function browseEntries(entries, titleOverride = null) {
  if (!entries || !entries.length) {
    vscode.window.showInformationMessage("Feedly: No entries found.");
    return;
  }

  const feedTitle = titleOverride || "Feedly Results";
  const picks = entries.map((entry, index) => ({
    label: truncate(entry.title || "(Untitled)", 90),
    description: entry.published
      ? new Date(entry.published).toLocaleDateString()
      : "",
    detail: truncate(
      (entry.origin && entry.origin.title) || "",
      120
    ),
    entry,
    index,
  }));

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${feedTitle} — ${entries.length} entries`,
    matchOnDescription: true,
    matchOnDetail: true,
  });

  if (!selected) return;
  await presentEntry(selected.entry);
}

// ── Commands ──────────────────────────────────────────────────────────────────

/**
 * Command: Search for feeds on Feedly.
 */
async function feedlySearchCommand() {
  const query = await vscode.window.showInputBox({
    prompt: "Search Feedly for feeds",
    placeHolder: "e.g. machine learning, sociology, philosophy",
  });
  if (!query) return;

  let results;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Searching Feedly feeds...",
    },
    async () => {
      try {
        results = await feedlyClient.searchFeeds(query.trim(), 20);
      } catch (err) {
        vscode.window.showErrorMessage(`Feedly search failed: ${err.message}`);
        throw err;
      }
    }
  );

  const feeds = results && results.results ? results.results : [];
  if (!feeds.length) {
    vscode.window.showInformationMessage("Feedly: No feeds found for that query.");
    return;
  }

  const picks = feeds.map((feed) => ({
    label: feed.title || feed.feed_id || "(untitled)",
    description: feed.subscribers ? `${feed.subscribers} subscribers` : "",
    detail: truncate(feed.description || feed.website || feed.feed_id || "", 120),
    feed,
  }));

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${feeds.length} feeds found — select to browse`,
    matchOnDescription: true,
    matchOnDetail: true,
  });
  if (!selected) return;

  // Fetch stream contents for the selected feed
  let stream;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: `Loading ${selected.label}...`,
    },
    async () => {
      try {
        stream = await feedlyClient.getStreamContents(selected.feed.feed_id, 20);
      } catch (err) {
        vscode.window.showErrorMessage(`Feedly stream load failed: ${err.message}`);
        throw err;
      }
    }
  );

  const items = stream && stream.items ? stream.items : [];
  await browseEntries(items, selected.label);
}

/**
 * Command: Browse Feedly subscriptions.
 */
async function feedlySubscriptionsCommand() {
  let subs;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Loading Feedly subscriptions...",
    },
    async () => {
      try {
        subs = await feedlyClient.listSubscriptions();
      } catch (err) {
        vscode.window.showErrorMessage(`Feedly subscriptions failed: ${err.message}`);
        throw err;
      }
    }
  );

  if (!subs || !subs.length) {
    vscode.window.showInformationMessage("Feedly: No subscriptions found.");
    return;
  }

  const picks = subs.map((sub) => ({
    label: sub.title || sub.id || "(untitled)",
    description: sub.categories
      ? sub.categories.map((c) => c.label || c.id).join(", ")
      : "",
    detail: truncate(sub.website || sub.id || "", 120),
    sub,
  }));

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${subs.length} subscriptions — select to browse`,
    matchOnDescription: true,
    matchOnDetail: true,
  });
  if (!selected) return;

  // Fetch stream contents for the selected subscription
  let stream;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: `Loading ${selected.label}...`,
    },
    async () => {
      try {
        stream = await feedlyClient.getStreamContents(selected.sub.id, 20);
      } catch (err) {
        vscode.window.showErrorMessage(`Feedly stream load failed: ${err.message}`);
        throw err;
      }
    }
  );

  const items = stream && stream.items ? stream.items : [];
  await browseEntries(items, selected.label);
}

/**
 * Command: Search content in Feedly subscriptions.
 */
async function feedlyContentSearchCommand() {
  const query = await vscode.window.showInputBox({
    prompt: "Search content in your Feedly subscriptions",
    placeHolder: "e.g. racial inequality, causal inference",
  });
  if (!query) return;

  let results;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Searching Feedly content...",
    },
    async () => {
      try {
        results = await feedlyClient.searchContent(query.trim(), 20);
      } catch (err) {
        vscode.window.showErrorMessage(`Feedly content search failed: ${err.message}`);
        throw err;
      }
    }
  );

  const items = results && results.items ? results.items : [];
  await browseEntries(items, `Feedly: "${query}"`);
}

module.exports = {
  feedlySearchCommand,
  feedlySubscriptionsCommand,
  feedlyContentSearchCommand,
};
