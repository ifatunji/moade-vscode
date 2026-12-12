"use strict";

/**
 * Moade — NSF API Integration
 *
 * Provides VS Code commands for searching NSF awards, viewing details,
 * tracking PIs and institutions, and accessing project outcomes.
 */

const vscode = require("vscode");
const nsfClient = require("./nsf-client");

/**
 * Command: Search NSF awards and show results.
 * Allows browsing awards, viewing details, or opening on NSF.gov.
 */
async function nsfSearchAwardsCommand() {
  const query = await vscode.window.showInputBox({
    prompt: "Search NSF Awards",
    placeHolder: "e.g., artificial intelligence, climate science, sociology"
  });

  if (!query) return;

  let searchResult;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Searching NSF Awards..."
    },
    async () => {
      try {
        searchResult = await nsfClient.searchAwards({ keyword: query, rpp: 20 });
      } catch (err) {
        vscode.window.showErrorMessage(`NSF search failed: ${err.message}`);
        throw err;
      }
    }
  );

  const awards = searchResult?.response?.award || [];

  if (!awards.length) {
    vscode.window.showInformationMessage("Moade: No NSF awards found.");
    return;
  }

  // Format results for Quick Pick
  const picks = awards.map((award) => {
    const title = award.title || "(no title)";
    const piName = award.pdPIName || "Unknown PI";
    const institution = award.awardeeName || "";
    const amount = award.fundsObligatedAmt || 0;

    return {
      label: title.substring(0, 70),
      description: `${piName} • ${institution.substring(0, 30)}`,
      detail: `${award.id} | $${amount.toLocaleString()}`,
      award: award
    };
  });

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${awards.length} NSF awards found — select one`,
    matchOnDescription: true,
    matchOnDetail: true
  });

  if (!selected) return;

  // Show actions for selected award
  const actions = [
    { label: "$(info) View details", value: "details" },
    { label: "$(note) Copy award ID", value: "copy" },
    { label: "$(link-external) Open on NSF.gov", value: "browser" }
  ];

  const action = await vscode.window.showQuickPick(actions, {
    placeHolder: "What do you want to do?"
  });

  if (!action) return;

  // Handle actions
  if (action.value === "browser") {
    const awardId = selected.award.id;
    if (awardId) {
      const url = `https://www.nsf.gov/awardsearch/showAward?AWD_ID=${awardId}`;
      vscode.env.openExternal(vscode.Uri.parse(url));
    }
    return;
  }

  if (action.value === "copy") {
    const awardId = selected.award.id || "N/A";
    vscode.env.clipboard.writeText(awardId);
    vscode.window.showInformationMessage(`Copied: ${awardId}`);
    return;
  }

  if (action.value === "details") {
    await showAwardDetails(selected.award);
    return;
  }
}

/**
 * Command: Search NSF awards by PI name.
 */
async function searchByPICommand() {
  const piName = await vscode.window.showInputBox({
    prompt: "Enter Principal Investigator name",
    placeHolder: "e.g., Smith, John or Smith"
  });

  if (!piName) return;

  let searchResult;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: `Searching awards for PI: ${piName}...`
    },
    async () => {
      try {
        searchResult = await nsfClient.searchByPI(piName, 20);
      } catch (err) {
        vscode.window.showErrorMessage(`PI search failed: ${err.message}`);
        throw err;
      }
    }
  );

  const awards = searchResult?.response?.award || [];

  if (!awards.length) {
    vscode.window.showInformationMessage(`Moade: No awards found for PI: ${piName}`);
    return;
  }

  // Format results
  const picks = awards.map((award) => {
    const title = award.title || "(no title)";
    const institution = award.awardeeName || "";
    const amount = award.fundsObligatedAmt || 0;
    const startDate = award.startDate || "";

    return {
      label: title.substring(0, 70),
      description: `${institution.substring(0, 40)} • ${startDate.substring(0, 10)}`,
      detail: `${award.id} | $${amount.toLocaleString()}`,
      award: award
    };
  });

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${awards.length} awards found for ${piName} — select one`
  });

  if (!selected) return;

  await showAwardDetails(selected.award);
}

/**
 * Command: Search NSF awards by institution.
 */
async function searchByInstitutionCommand() {
  const instName = await vscode.window.showInputBox({
    prompt: "Enter institution name",
    placeHolder: "e.g., University of Wisconsin"
  });

  if (!instName) return;

  let searchResult;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: `Searching awards for: ${instName}...`
    },
    async () => {
      try {
        searchResult = await nsfClient.searchByInstitution(instName, 20);
      } catch (err) {
        vscode.window.showErrorMessage(`Institution search failed: ${err.message}`);
        throw err;
      }
    }
  );

  const awards = searchResult?.response?.award || [];

  if (!awards.length) {
    vscode.window.showInformationMessage(`Moade: No awards found for: ${instName}`);
    return;
  }

  // Format results
  const picks = awards.map((award) => {
    const title = award.title || "(no title)";
    const piName = award.pdPIName || "Unknown PI";
    const amount = award.fundsObligatedAmt || 0;

    return {
      label: title.substring(0, 70),
      description: piName,
      detail: `${award.id} | $${amount.toLocaleString()}`,
      award: award
    };
  });

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${awards.length} awards found for ${instName} — select one`
  });

  if (!selected) return;

  await showAwardDetails(selected.award);
}

/**
 * Show detailed award information in a new document.
 */
async function showAwardDetails(award) {
  let parsed;
  try {
    parsed = await nsfClient.parseAward(award);
  } catch (err) {
    vscode.window.showErrorMessage(`Failed to parse award info: ${err.message}`);
    return;
  }

  const lines = [
    `# ${parsed.title || "(no title)"}`,
    "",
    `**Award ID:** ${parsed.id || "N/A"}`,
    `**Award Number:** ${parsed.award_number || "N/A"}`,
    "",
    "## Principal Investigator",
    "",
    `**PI:** ${parsed.pi_name || "N/A"}`,
    parsed.co_pi_name ? `**Co-PI:** ${parsed.co_pi_name}` : "",
    parsed.program_officer ? `**Program Officer:** ${parsed.program_officer}` : "",
    "",
    "## Institution",
    "",
    `**Awardee:** ${parsed.awardee_name || "N/A"}`,
    `**Location:** ${parsed.awardee_city || "N/A"}, ${parsed.awardee_state || "N/A"} ${parsed.awardee_zip || ""}`,
    "",
    "## Award Information",
    "",
    `- **Amount:** $${parsed.award_amount ? parsed.award_amount.toLocaleString() : "N/A"}`,
    `- **Start Date:** ${parsed.start_date || "N/A"}`,
    `- **End Date:** ${parsed.end_date || "N/A"}`,
    `- **Expiration:** ${parsed.expiration_date || "N/A"}`,
    "",
    "## Agency and Program",
    "",
    `- **Agency:** ${parsed.agency || "NSF"}`,
    parsed.nsf_directorate ? `- **NSF Directorate:** ${parsed.nsf_directorate}` : "",
    parsed.nsf_organization ? `- **NSF Organization:** ${parsed.nsf_organization}` : "",
    parsed.fund_program_name ? `- **Program:** ${parsed.fund_program_name}` : "",
    "",
    parsed.abstract_text ? `## Abstract\n\n${parsed.abstract_text}\n` : "",
    "",
    "## Links",
    "",
    `- **NSF Award Page:** https://www.nsf.gov/awardsearch/showAward?AWD_ID=${parsed.id}`,
    "",
    `*Retrieved from NSF.gov on ${new Date().toISOString()}*`
  ];

  const doc = await vscode.workspace.openTextDocument({
    language: "markdown",
    content: lines.filter(Boolean).join("\n")
  });
  vscode.window.showTextDocument(doc, { preview: true });
}

module.exports = {
  nsfSearchAwardsCommand,
  searchByPICommand,
  searchByInstitutionCommand
};
