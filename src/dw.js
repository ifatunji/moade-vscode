"use strict";

const vscode = require("vscode");
const dwClient = require("./dw-client");

function formatDate(value) {
  if (!value) {
    return "Unknown date";
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return parsed.toLocaleString();
}

function truncate(text, max = 90) {
  const value = String(text || "");
  if (value.length <= max) {
    return value;
  }
  return `${value.slice(0, max - 1)}…`;
}

function buildEntryMarkdown(feedPayload, entry) {
  const feed = feedPayload?.feed || {};
  const lines = [
    `# ${entry.title || "(Untitled)"} `,
    "",
    `**Feed:** ${feed.title || "DW RSS"}`,
    `**Published:** ${entry.published || entry.updated || "N/A"}`,
    `**Updated:** ${entry.updated || "N/A"}`,
    `**Author:** ${entry.author || "N/A"}`,
    entry.categories && entry.categories.length
      ? `**Categories:** ${entry.categories.join(", ")}`
      : "",
    "",
    entry.summary ? `## Summary\n\n${entry.summary}` : "",
    "",
    entry.content ? `## Content\n\n${entry.content}` : "",
    "",
    entry.link ? `## Link\n\n- ${entry.link}` : "",
    "",
    `*Retrieved on ${new Date().toISOString()}*`,
  ];
  return lines.filter(Boolean).join("\n");
}

async function presentEntry(feedPayload, entry) {
  const action = await vscode.window.showQuickPick(
    [
      { label: "$(info) View details", value: "details" },
      { label: "$(link-external) Open article", value: "open" },
      { label: "$(copy) Copy article URL", value: "copy" },
    ],
    { placeHolder: "Choose an action" }
  );

  if (!action) {
    return;
  }

  if (action.value === "details") {
    const doc = await vscode.workspace.openTextDocument({
      language: "markdown",
      content: buildEntryMarkdown(feedPayload, entry),
    });
    await vscode.window.showTextDocument(doc, { preview: true });
    return;
  }

  if (!entry.link) {
    vscode.window.showWarningMessage("No article link available for this entry.");
    return;
  }

  if (action.value === "open") {
    await vscode.env.openExternal(vscode.Uri.parse(entry.link));
    return;
  }

  if (action.value === "copy") {
    await vscode.env.clipboard.writeText(entry.link);
    vscode.window.showInformationMessage("DW RSS: URL copied to clipboard.");
  }
}

async function browseFeedEntries(feedPayload, titleOverride = null) {
  const entries = Array.isArray(feedPayload?.entries) ? feedPayload.entries : [];
  if (!entries.length) {
    vscode.window.showInformationMessage("DW RSS: No entries found in this feed.");
    return;
  }

  const feedTitle = titleOverride || feedPayload?.feed?.title || "DW RSS Feed";
  const picks = entries.map((entry, index) => ({
    label: truncate(entry.title || "(Untitled)", 90),
    description: formatDate(entry.published || entry.updated),
    detail: truncate(entry.link || feedPayload?.feed?.link || "", 120),
    entry,
    index,
  }));

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${feedTitle} — ${entries.length} entries`,
    matchOnDescription: true,
    matchOnDetail: true,
  });

  if (!selected) {
    return;
  }

  await presentEntry(feedPayload, selected.entry);
}

async function dwListFeedsCommand() {
  const formatPick = await vscode.window.showQuickPick(
    [
      { label: "All Formats", value: null },
      { label: "Atom", value: "atom" },
      { label: "RDF", value: "rdf" },
      { label: "XML (RSS2)", value: "xml" },
    ],
    { placeHolder: "Choose feed format (optional filter)" }
  );

  if (!formatPick) {
    return;
  }

  let feeds = [];
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Loading DW RSS feeds...",
    },
    async () => {
      try {
        feeds = await dwClient.listFeeds(formatPick.value);
      } catch (err) {
        vscode.window.showErrorMessage(`DW RSS feed list failed: ${err.message}`);
        throw err;
      }
    }
  );

  if (!Array.isArray(feeds) || !feeds.length) {
    vscode.window.showInformationMessage("DW RSS: No feeds available.");
    return;
  }

  const feedPicks = feeds.map((feed) => ({
    label: feed.title || feed.key,
    description: `${feed.category || "feed"} • ${String(feed.format || "").toUpperCase()}`,
    detail: `${feed.key} • ${feed.url}`,
    feed,
  }));

  const selectedFeed = await vscode.window.showQuickPick(feedPicks, {
    placeHolder: "Select a DW feed",
    matchOnDescription: true,
    matchOnDetail: true,
  });

  if (!selectedFeed) {
    return;
  }

  let parsed;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: `Loading ${selectedFeed.feed.title}...`,
    },
    async () => {
      try {
        parsed = await dwClient.getFeedByKey(
          selectedFeed.feed.key,
          selectedFeed.feed.format,
          30
        );
      } catch (err) {
        vscode.window.showErrorMessage(`DW RSS feed load failed: ${err.message}`);
        throw err;
      }
    }
  );

  await browseFeedEntries(parsed, selectedFeed.feed.title);
}

async function dwFetchFeedByUrlCommand() {
  const url = await vscode.window.showInputBox({
    prompt: "DW RSS feed URL",
    placeHolder: "https://rss.dw.com/atom/rss-en-top",
    value: "https://rss.dw.com/atom/rss-en-top",
  });

  if (!url) {
    return;
  }

  let parsed;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Loading DW RSS URL...",
    },
    async () => {
      try {
        parsed = await dwClient.getFeedByUrl(url.trim(), 30);
      } catch (err) {
        vscode.window.showErrorMessage(`DW RSS URL load failed: ${err.message}`);
        throw err;
      }
    }
  );

  await browseFeedEntries(parsed, parsed?.feed?.title || "DW RSS Feed");
}

async function dwTopNewsCommand() {
  let parsed;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Loading DW Top Stories...",
    },
    async () => {
      try {
        parsed = await dwClient.getFeedByKey("top_stories", "atom", 30);
      } catch (err) {
        vscode.window.showErrorMessage(`DW Top Stories load failed: ${err.message}`);
        throw err;
      }
    }
  );

  await browseFeedEntries(parsed, "DW Top Stories");
}

module.exports = {
  dwListFeedsCommand,
  dwFetchFeedByUrlCommand,
  dwTopNewsCommand,
};

