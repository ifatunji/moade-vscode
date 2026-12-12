"use strict";

/**
 * Moade — Unified Grants Search
 *
 * Provides VS Code commands for searching across NIH, NSF, and Grants.gov
 * simultaneously, with intelligent query translation and result merging.
 */

const vscode = require("vscode");
const unifiedClient = require("./unified-grants-client");

/**
 * Command: Unified grants search - search all sources simultaneously
 */
async function unifiedGrantsSearchCommand() {
  const query = await vscode.window.showInputBox({
    prompt: "Search Across NIH, NSF, and Grants.gov",
    placeHolder: "e.g., artificial intelligence, climate change, public health"
  });

  if (!query) return;

  let searchResults;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Searching NIH, NSF, and Grants.gov...",
      cancellable: false
    },
    async (progress) => {
      try {
        progress.report({ message: "Querying all sources..." });
        searchResults = await unifiedClient.quickSearch(query, 20);
      } catch (err) {
        vscode.window.showErrorMessage(`Unified search failed: ${err.message}`);
        throw err;
      }
    }
  );

  if (!searchResults || searchResults.unified.length === 0) {
    // Show status of each source
    const nihStatus = searchResults?.bySource?.NIH;
    const nsfStatus = searchResults?.bySource?.NSF;
    const grantsStatus = searchResults?.bySource?.["Grants.gov"];

    const statusMsg = [];
    if (nihStatus?.error) statusMsg.push(`NIH: ${nihStatus.error}`);
    if (nsfStatus?.error) statusMsg.push(`NSF: ${nsfStatus.error}`);
    if (grantsStatus?.error) statusMsg.push(`Grants.gov: ${grantsStatus.error}`);

    vscode.window.showInformationMessage(
      `Moade: No results found. ${statusMsg.length > 0 ? "Errors: " + statusMsg.join("; ") : ""}`
    );
    return;
  }

  // Show source breakdown
  const nihCount = searchResults.bySource.NIH.count;
  const nsfCount = searchResults.bySource.NSF.count;
  const grantsCount = searchResults.bySource["Grants.gov"].count;
  const totalCount = searchResults.unified.length;

  // Format results for Quick Pick
  const picks = searchResults.unified.map((result) => {
    const sourceIcon = result.source === "NIH" ? "$(microscope)" : result.source === "NSF" ? "$(beaker)" : "$(calendar)";
    const typeLabel = result.type === "opportunity" ? "[Opportunity]" : "[Award]";

    return {
      label: `${sourceIcon} ${result.title.substring(0, 60)}`,
      description: `${result.source} ${typeLabel} • ${result.institution?.substring(0, 30) || "N/A"}`,
      detail: `${result.id} | $${result.amount.toLocaleString()} | ${result.start_date?.substring(0, 10) || "N/A"}`,
      result: result
    };
  });

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${totalCount} results (NIH: ${nihCount}, NSF: ${nsfCount}, Grants.gov: ${grantsCount}) — select one`,
    matchOnDescription: true,
    matchOnDetail: true
  });

  if (!selected) return;

  // Show actions for selected result
  const actions = [
    { label: "$(info) View details", value: "details" },
    { label: "$(note) Copy ID", value: "copy" },
    { label: "$(link-external) Open on source website", value: "browser" }
  ];

  const action = await vscode.window.showQuickPick(actions, {
    placeHolder: "What do you want to do?"
  });

  if (!action) return;

  // Handle actions
  if (action.value === "browser") {
    const url = getSourceURL(selected.result);
    if (url) {
      vscode.env.openExternal(vscode.Uri.parse(url));
    }
    return;
  }

  if (action.value === "copy") {
    vscode.env.clipboard.writeText(selected.result.id);
    vscode.window.showInformationMessage(`Copied: ${selected.result.id}`);
    return;
  }

  if (action.value === "details") {
    await showResultDetails(selected.result);
    return;
  }
}

/**
 * Command: Search by PI name (NIH + NSF only)
 */
async function searchByPICommand() {
  const piName = await vscode.window.showInputBox({
    prompt: "Search by Principal Investigator (NIH + NSF)",
    placeHolder: "e.g., Smith, John or Smith"
  });

  if (!piName) return;

  let searchResults;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: `Searching for PI: ${piName}...`
    },
    async () => {
      try {
        searchResults = await unifiedClient.searchByPI(piName, 20);
      } catch (err) {
        vscode.window.showErrorMessage(`PI search failed: ${err.message}`);
        throw err;
      }
    }
  );

  if (!searchResults || searchResults.unified.length === 0) {
    vscode.window.showInformationMessage(`Moade: No awards found for PI: ${piName}`);
    return;
  }

  const nihCount = searchResults.bySource.NIH.count;
  const nsfCount = searchResults.bySource.NSF.count;

  // Format results
  const picks = searchResults.unified.map((result) => {
    const sourceIcon = result.source === "NIH" ? "$(microscope)" : "$(beaker)";

    return {
      label: `${sourceIcon} ${result.title.substring(0, 60)}`,
      description: `${result.source} • ${result.institution?.substring(0, 40) || "N/A"}`,
      detail: `${result.id} | $${result.amount.toLocaleString()} | ${result.start_date?.substring(0, 10) || "N/A"}`,
      result: result
    };
  });

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${searchResults.unified.length} awards (NIH: ${nihCount}, NSF: ${nsfCount}) — select one`
  });

  if (!selected) return;

  await showResultDetails(selected.result);
}

/**
 * Command: Search by institution (all sources)
 */
async function searchByInstitutionCommand() {
  const institution = await vscode.window.showInputBox({
    prompt: "Search by Institution (all sources)",
    placeHolder: "e.g., University of Wisconsin"
  });

  if (!institution) return;

  let searchResults;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: `Searching for: ${institution}...`
    },
    async () => {
      try {
        searchResults = await unifiedClient.searchByInstitution(institution, 20);
      } catch (err) {
        vscode.window.showErrorMessage(`Institution search failed: ${err.message}`);
        throw err;
      }
    }
  );

  if (!searchResults || searchResults.unified.length === 0) {
    vscode.window.showInformationMessage(`Moade: No results found for: ${institution}`);
    return;
  }

  const nihCount = searchResults.bySource.NIH.count;
  const nsfCount = searchResults.bySource.NSF.count;
  const grantsCount = searchResults.bySource["Grants.gov"].count;

  // Format results
  const picks = searchResults.unified.map((result) => {
    const sourceIcon = result.source === "NIH" ? "$(microscope)" : result.source === "NSF" ? "$(beaker)" : "$(calendar)";
    const typeLabel = result.type === "opportunity" ? "[Opp]" : "[Award]";

    return {
      label: `${sourceIcon} ${result.title.substring(0, 60)}`,
      description: `${result.source} ${typeLabel} • ${result.pi_name || "N/A"}`,
      detail: `${result.id} | $${result.amount.toLocaleString()} | ${result.start_date?.substring(0, 10) || "N/A"}`,
      result: result
    };
  });

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${searchResults.unified.length} results (NIH: ${nihCount}, NSF: ${nsfCount}, Grants.gov: ${grantsCount})`
  });

  if (!selected) return;

  await showResultDetails(selected.result);
}

/**
 * Command: Configure unified search settings
 */
async function configureSearchCommand() {
  const config = vscode.workspace.getConfiguration("moade.unifiedGrants");

  const options = [
    {
      label: "$(beaker) Toggle NIH",
      description: `Currently: ${config.get("enableNIH", true) ? "Enabled" : "Disabled"}`,
      value: "toggleNIH"
    },
    {
      label: "$(microscope) Toggle NSF",
      description: `Currently: ${config.get("enableNSF", true) ? "Enabled" : "Disabled"}`,
      value: "toggleNSF"
    },
    {
      label: "$(calendar) Toggle Grants.gov",
      description: `Currently: ${config.get("enableGrantsGov", true) ? "Enabled" : "Disabled"}`,
      value: "toggleGrants"
    },
    {
      label: "$(arrow-swap) Change Merge Strategy",
      description: `Currently: ${config.get("mergeStrategy", "chronological")}`,
      value: "mergeStrategy"
    },
    {
      label: "$(git-merge) Toggle Deduplication",
      description: `Currently: ${config.get("deduplication", true) ? "Enabled" : "Disabled"}`,
      value: "toggleDedup"
    }
  ];

  const selected = await vscode.window.showQuickPick(options, {
    placeHolder: "Configure Unified Grants Search"
  });

  if (!selected) return;

  switch (selected.value) {
    case "toggleNIH": {
      const next = !config.get("enableNIH", true);
      await config.update("enableNIH", next, vscode.ConfigurationTarget.Global);
      vscode.window.showInformationMessage(`NIH search ${next ? "enabled" : "disabled"}`);
      break;
    }
    case "toggleNSF": {
      const next = !config.get("enableNSF", true);
      await config.update("enableNSF", next, vscode.ConfigurationTarget.Global);
      vscode.window.showInformationMessage(`NSF search ${next ? "enabled" : "disabled"}`);
      break;
    }
    case "toggleGrants": {
      const next = !config.get("enableGrantsGov", true);
      await config.update("enableGrantsGov", next, vscode.ConfigurationTarget.Global);
      vscode.window.showInformationMessage(`Grants.gov search ${next ? "enabled" : "disabled"}`);
      break;
    }

    case "mergeStrategy":
      const strategies = [
        { label: "Chronological (most recent first)", value: "chronological" },
        { label: "By Amount (highest funding first)", value: "amount" },
        { label: "Grouped by Source", value: "grouped" },
        { label: "Interleaved (alternate sources)", value: "interleaved" }
      ];

      const strategy = await vscode.window.showQuickPick(strategies, {
        placeHolder: "Select merge strategy"
      });

      if (strategy) {
        await config.update("mergeStrategy", strategy.value, vscode.ConfigurationTarget.Global);
        vscode.window.showInformationMessage(`Merge strategy set to: ${strategy.label}`);
      }
      break;

    case "toggleDedup": {
      const next = !config.get("deduplication", true);
      await config.update("deduplication", next, vscode.ConfigurationTarget.Global);
      vscode.window.showInformationMessage(`Deduplication ${next ? "enabled" : "disabled"}`);
      break;
    }
  }
}

/**
 * Show detailed information for a result
 */
async function showResultDetails(result) {
  const lines = [
    `# ${result.title || "(no title)"}`,
    "",
    `**Source:** ${result.source}`,
    `**Type:** ${result.type === "opportunity" ? "Funding Opportunity" : "Past Award"}`,
    `**ID:** ${result.id}`,
    "",
    "## Key Information",
    "",
    result.pi_name ? `**Principal Investigator:** ${result.pi_name}` : "",
    `**Institution:** ${result.institution || "N/A"}`,
    `**Agency:** ${result.agency || "N/A"}`,
    "",
    "## Funding",
    "",
    `- **Amount:** $${result.amount ? result.amount.toLocaleString() : "N/A"}`,
    `- **Start/Post Date:** ${result.start_date || "N/A"}`,
    `- **End/Close Date:** ${result.end_date || "N/A"}`,
    "",
    result.abstract ? `## Abstract\n\n${result.abstract}\n` : "",
    "",
    "## Links",
    "",
    `- **Source Page:** ${getSourceURL(result)}`,
    "",
    `*Retrieved via Moade Unified Grants Search on ${new Date().toISOString()}*`
  ];

  const doc = await vscode.workspace.openTextDocument({
    language: "markdown",
    content: lines.filter(Boolean).join("\n")
  });
  vscode.window.showTextDocument(doc, { preview: true });
}

/**
 * Get source URL for a result
 */
function getSourceURL(result) {
  if (result.source === "NIH") {
    return `https://reporter.nih.gov/project-details/${result.id}`;
  } else if (result.source === "NSF") {
    return `https://www.nsf.gov/awardsearch/showAward?AWD_ID=${result.id}`;
  } else if (result.source === "Grants.gov") {
    return `https://www.grants.gov/web/grants/view-opportunity.html?oppId=${result.id}`;
  }
  return null;
}

module.exports = {
  unifiedGrantsSearchCommand,
  searchByPICommand,
  searchByInstitutionCommand,
  configureSearchCommand
};
