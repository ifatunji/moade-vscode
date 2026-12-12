"use strict";

/**
 * Moade — Grants.gov Integration
 *
 * Provides VS Code commands for searching federal funding opportunities,
 * tracking deadlines, and discovering grants by agency or eligibility.
 */

const vscode = require("vscode");
const grantsClient = require("./grants-client");

/**
 * Command: Search federal grants and show results.
 * Allows browsing opportunities, viewing details, or opening in browser.
 */
async function grantsSearchCommand() {
  const query = await vscode.window.showInputBox({
    prompt: "Search Federal Grants (Grants.gov)",
    placeHolder: "e.g., artificial intelligence, health disparities, climate change"
  });

  if (!query) return;

  let searchResult;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Searching Grants.gov..."
    },
    async () => {
      try {
        searchResult = await grantsClient.searchOpportunities(query, null, 20);
      } catch (err) {
        vscode.window.showErrorMessage(`Grants.gov search failed: ${err.message}`);
        throw err;
      }
    }
  );

  if (!searchResult || !searchResult.data) {
    vscode.window.showInformationMessage("Moade: No grants found.");
    return;
  }

  const opportunities = searchResult.data || [];
  const totalItems = searchResult.pagination?.total_items || searchResult.pagination?.total || 0;

  if (!opportunities.length) {
    vscode.window.showInformationMessage("Moade: No grants found.");
    return;
  }

  // Format results for Quick Pick
  const picks = opportunities.map((opp) => {
    const title = opp.opportunity_title || "(no title)";
    const agency = opp.agency || "Unknown";
    const closeDate = opp.close_date || opp.closeDate || "Unknown";
    const oppNumber = opp.opportunity_number || "";

    // Format close date for display
    let closeDateDisplay = closeDate;
    if (closeDate && closeDate !== "Unknown") {
      try {
        const date = new Date(closeDate);
        closeDateDisplay = date.toLocaleDateString();
      } catch {
        // Keep original if parsing fails
      }
    }

    return {
      label: title.slice(0, 70),
      description: `${agency} • Closes: ${closeDateDisplay}`,
      detail: `${oppNumber}${totalItems ? " — " + totalItems.toLocaleString() + " total results" : ""}`,
      opportunity: opp
    };
  });

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${totalItems.toLocaleString()} results found — select a grant`,
    matchOnDescription: true,
    matchOnDetail: true
  });

  if (!selected) return;

  // Show actions for selected opportunity
  const actions = [
    { label: "$(info) View details", value: "details" },
    { label: "$(note) Copy opportunity number", value: "copy" },
    { label: "$(link-external) Open on Grants.gov", value: "browser" }
  ];

  const action = await vscode.window.showQuickPick(actions, {
    placeHolder: "What do you want to do?"
  });

  if (!action) return;

  // Handle actions
  if (action.value === "browser") {
    const oppNumber = selected.opportunity.opportunity_number;
    if (oppNumber) {
      const url = `https://www.grants.gov/search-results-detail/${oppNumber}`;
      vscode.env.openExternal(vscode.Uri.parse(url));
    } else {
      vscode.window.showWarningMessage("No URL available for this opportunity.");
    }
    return;
  }

  if (action.value === "copy") {
    const oppNumber = selected.opportunity.opportunity_number || "N/A";
    vscode.env.clipboard.writeText(oppNumber);
    vscode.window.showInformationMessage(`Copied: ${oppNumber}`);
    return;
  }

  if (action.value === "details") {
    await showGrantDetails(selected.opportunity);
    return;
  }
}

/**
 * Command: Search NSF grants specifically.
 */
async function searchNSFGrantsCommand() {
  let searchResult;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Searching NSF Grants..."
    },
    async () => {
      try {
        searchResult = await grantsClient.searchByAgency("NSF", 20);
      } catch (err) {
        vscode.window.showErrorMessage(`NSF grants search failed: ${err.message}`);
        throw err;
      }
    }
  );

  if (!searchResult || !searchResult.data || searchResult.data.length === 0) {
    vscode.window.showInformationMessage("Moade: No NSF grants found.");
    return;
  }

  const opportunities = searchResult.data;

  // Format results
  const picks = opportunities.map((opp) => {
    const title = opp.opportunity_title || "(no title)";
    const closeDate = opp.close_date || opp.closeDate || "Unknown";
    const oppNumber = opp.opportunity_number || "";

    let closeDateDisplay = closeDate;
    if (closeDate && closeDate !== "Unknown") {
      try {
        const date = new Date(closeDate);
        closeDateDisplay = date.toLocaleDateString();
      } catch {}
    }

    return {
      label: title.slice(0, 70),
      description: `NSF • Closes: ${closeDateDisplay}`,
      detail: oppNumber,
      opportunity: opp
    };
  });

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${opportunities.length} NSF grants found — select one`
  });

  if (!selected) return;

  await showGrantDetails(selected.opportunity);
}

/**
 * Command: Search university-eligible grants.
 */
async function searchUniversityGrantsCommand() {
  let searchResult;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Searching University-Eligible Grants..."
    },
    async () => {
      try {
        // Applicant type "99" = Universities
        searchResult = await grantsClient.searchByApplicantType("99", 20);
      } catch (err) {
        vscode.window.showErrorMessage(`University grants search failed: ${err.message}`);
        throw err;
      }
    }
  );

  if (!searchResult || !searchResult.data || searchResult.data.length === 0) {
    vscode.window.showInformationMessage("Moade: No university-eligible grants found.");
    return;
  }

  const opportunities = searchResult.data;

  // Format results
  const picks = opportunities.map((opp) => {
    const title = opp.opportunity_title || "(no title)";
    const agency = opp.agency || "Unknown";
    const closeDate = opp.close_date || opp.closeDate || "Unknown";
    const oppNumber = opp.opportunity_number || "";

    let closeDateDisplay = closeDate;
    if (closeDate && closeDate !== "Unknown") {
      try {
        const date = new Date(closeDate);
        closeDateDisplay = date.toLocaleDateString();
      } catch {}
    }

    return {
      label: title.slice(0, 70),
      description: `${agency} • Closes: ${closeDateDisplay}`,
      detail: `${oppNumber} — University-eligible`,
      opportunity: opp
    };
  });

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${opportunities.length} university-eligible grants found — select one`
  });

  if (!selected) return;

  await showGrantDetails(selected.opportunity);
}

/**
 * Command: Search active grants with upcoming deadlines.
 */
async function searchActiveGrantsCommand() {
  let searchResult;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Searching Active Grants..."
    },
    async () => {
      try {
        searchResult = await grantsClient.searchActiveOpportunities(30);
      } catch (err) {
        vscode.window.showErrorMessage(`Active grants search failed: ${err.message}`);
        throw err;
      }
    }
  );

  if (!searchResult || !searchResult.data || searchResult.data.length === 0) {
    vscode.window.showInformationMessage("Moade: No active grants found.");
    return;
  }

  const opportunities = searchResult.data;

  // Sort by close date
  const sorted = opportunities.sort((a, b) => {
    const dateA = a.close_date || a.closeDate || "9999";
    const dateB = b.close_date || b.closeDate || "9999";
    return dateA.localeCompare(dateB);
  });

  // Format results
  const picks = sorted.map((opp) => {
    const title = opp.opportunity_title || "(no title)";
    const agency = opp.agency || "Unknown";
    const closeDate = opp.close_date || opp.closeDate || "Unknown";
    const oppNumber = opp.opportunity_number || "";

    // Calculate days until close
    let daysUntil = "";
    if (closeDate && closeDate !== "Unknown") {
      try {
        const date = new Date(closeDate);
        const now = new Date();
        const diff = Math.ceil((date - now) / (1000 * 60 * 60 * 24));
        daysUntil = ` (${diff} days)`;
      } catch {}
    }

    let closeDateDisplay = closeDate;
    if (closeDate && closeDate !== "Unknown") {
      try {
        const date = new Date(closeDate);
        closeDateDisplay = date.toLocaleDateString();
      } catch {}
    }

    return {
      label: title.slice(0, 60),
      description: `${agency} • ${closeDateDisplay}${daysUntil}`,
      detail: oppNumber,
      opportunity: opp
    };
  });

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${opportunities.length} active grants found (sorted by deadline) — select one`
  });

  if (!selected) return;

  await showGrantDetails(selected.opportunity);
}

/**
 * Show detailed grant information in a new document.
 */
async function showGrantDetails(opportunity) {
  let parsed;
  try {
    parsed = await grantsClient.parseOpportunity(opportunity);
  } catch (err) {
    vscode.window.showErrorMessage(`Failed to parse grant info: ${err.message}`);
    return;
  }

  const lines = [
    `# ${parsed.opportunity_title || "(no title)"}`,
    "",
    `**Opportunity Number:** ${parsed.opportunity_number || "N/A"}`,
    `**Opportunity ID:** ${parsed.opportunity_id || "N/A"}`,
    `**Agency:** ${parsed.agency || "N/A"}`,
    `**Status:** ${parsed.opportunity_status || "N/A"}`,
    "",
    "## Timeline",
    "",
    `- **Posted:** ${parsed.post_date || "N/A"}`,
    `- **Close Date:** ${parsed.close_date || "N/A"}`,
    `- **Archive Date:** ${parsed.archive_date || "N/A"}`,
    "",
    "## Award Information",
    "",
    `- **Award Floor:** ${parsed.award_floor ? "$" + parsed.award_floor.toLocaleString() : "N/A"}`,
    `- **Award Ceiling:** ${parsed.award_ceiling ? "$" + parsed.award_ceiling.toLocaleString() : "N/A"}`,
    `- **Estimated Awards:** ${parsed.estimated_funding || "N/A"}`,
    "",
    "## Eligibility",
    "",
    parsed.applicant_types && parsed.applicant_types.length > 0
      ? `Applicant Types:\n${parsed.applicant_types.map(t => `- ${t}`).join("\n")}`
      : "No applicant type information available.",
    "",
    "## Funding Categories",
    "",
    parsed.funding_categories && parsed.funding_categories.length > 0
      ? parsed.funding_categories.map(c => `- ${c}`).join("\n")
      : "No funding category information available.",
    "",
    parsed.description ? `## Description\n\n${parsed.description}\n` : "",
    "",
    "## Links",
    "",
    `- **Grants.gov:** https://www.grants.gov/search-results-detail/${parsed.opportunity_number}`,
    parsed.additional_info_url ? `- **Additional Info:** ${parsed.additional_info_url}` : "",
    "",
    `*Retrieved from Grants.gov on ${new Date().toISOString()}*`
  ];

  const doc = await vscode.workspace.openTextDocument({
    language: "markdown",
    content: lines.filter(Boolean).join("\n")
  });
  vscode.window.showTextDocument(doc, { preview: true });
}

module.exports = {
  grantsSearchCommand,
  searchNSFGrantsCommand,
  searchUniversityGrantsCommand,
  searchActiveGrantsCommand
};
