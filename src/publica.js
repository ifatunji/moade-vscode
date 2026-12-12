"use strict";

const vscode = require("vscode");
const publicaClient = require("./publica-client");

function geoDisplayParts(rawGeo) {
  const geo = rawGeo?.geo || rawGeo || {};
  const id = geo.id !== undefined && geo.id !== null ? String(geo.id) : "";
  const kind = String(geo.kind || "geo");
  const name = geo.name || "(unnamed geography)";
  const state = geo.postal_abbreviation ? ` (${geo.postal_abbreviation})` : "";
  const countyFips = kind.toLowerCase() === "county" && id ? id.padStart(5, "0") : null;

  return {
    id,
    kind,
    name,
    countyFips,
    label: `${name}${state}`,
    description: `${kind}${countyFips ? ` • FIPS ${countyFips}` : ""}`,
    detail: `id: ${id || "N/A"}`,
  };
}

function buildGeoMarkdown(geo, latestStats = null) {
  const medIds = Array.isArray(geo.medical_examiner_ids) ? geo.medical_examiner_ids : [];
  const coronerIds = Array.isArray(geo.coroner_ids) ? geo.coroner_ids : [];

  const lines = [
    `# ${geo.name || "(no name)"}`,
    "",
    `**Geo ID:** ${geo.id ?? "N/A"}`,
    `**County FIPS:** ${geo.county_fips || "N/A"}`,
    `**Kind:** ${geo.kind || "N/A"}`,
    `**State:** ${geo.state_abbreviation || "N/A"}`,
    `**Population:** ${geo.population ?? "N/A"}`,
    "",
    "## System Type",
    "",
    `- **Medical Examiner:** ${geo.medical_examiner_system || "N/A"}`,
    `- **Coroner:** ${geo.coroner_system || "N/A"}`,
    "",
    "## Linked Systems",
    "",
    `- **Medical Examiner IDs:** ${medIds.length ? medIds.join(", ") : "None"}`,
    `- **Coroner IDs:** ${coronerIds.length ? coronerIds.join(", ") : "None"}`,
    "",
    geo.note ? `## Note\n\n${geo.note}\n` : "",
    latestStats && Object.keys(latestStats).length
      ? [
        "## Latest System Stats (first linked ME)",
        "",
        ...Object.entries(latestStats).map(([kind, entry]) => `- **${kind}**: ${entry.value ?? "N/A"} (${entry.year ?? "N/A"})`),
        "",
      ].join("\n")
      : "",
    "## Links",
    "",
    geo.url ? `- **ProPublica Forensics:** ${geo.url}` : "",
    "",
    `*Retrieved on ${new Date().toISOString()}*`,
  ];

  return lines.filter(Boolean).join("\n");
}

function buildSystemMarkdown(system, latestStats) {
  const statLines = Object.keys(latestStats || {}).length
    ? Object.entries(latestStats).map(([kind, entry]) => `- **${kind}**: ${entry.value ?? "N/A"} (${entry.year ?? "N/A"})`)
    : ["- No stats available."];

  const lines = [
    `# ${system.name || "(no name)"}`,
    "",
    `**System ID:** ${system.id ?? "N/A"}`,
    `**Accreditation:** ${system.accreditation || "N/A"}`,
    `**Website:** ${system.website || "N/A"}`,
    "",
    "## Staffing",
    "",
    `- **Forensic Pathologists:** ${system.forensic_pathologists ?? "N/A"}`,
    `- **Board-Certified:** ${system.bc_forensic_pathologists ?? "N/A"}`,
    `- **Uncertified:** ${system.uc_forensic_pathologists ?? "N/A"}`,
    `- **Part-Time Board-Certified:** ${system.pt_bc_forensic_pathologists ?? "N/A"}`,
    `- **Part-Time Uncertified:** ${system.pt_uc_forensic_pathologists ?? "N/A"}`,
    `- **Fellows:** ${system.fellows ?? "N/A"}`,
    "",
    "## Workload",
    "",
    `- **Autopsies:** ${system.autopsies ?? "N/A"}`,
    `- **Pending:** ${system.pending ?? "N/A"}`,
    `- **Geo Coverage Count:** ${system.geo_count ?? 0}`,
    "",
    "## Latest Stats",
    "",
    ...statLines,
    "",
    system.note ? `## Note\n\n${system.note}\n` : "",
    "## Links",
    "",
    system.url ? `- **ProPublica Forensics:** ${system.url}` : "",
    system.website ? `- **System Website:** ${system.website}` : "",
    "",
    `*Retrieved on ${new Date().toISOString()}*`,
  ];

  return lines.filter(Boolean).join("\n");
}

async function showGeoDetail(rawGeo) {
  let parsedGeo;
  try {
    parsedGeo = await publicaClient.parseGeo(rawGeo);
  } catch (err) {
    vscode.window.showErrorMessage(`Failed to parse geography: ${err.message}`);
    return;
  }

  let latestStats = null;
  if (Array.isArray(parsedGeo.medical_examiner_ids) && parsedGeo.medical_examiner_ids.length > 0) {
    try {
      const firstSystem = await publicaClient.getSystem(parsedGeo.medical_examiner_ids[0]);
      latestStats = await publicaClient.extractLatestStats(firstSystem, [
        "population",
        "autopsies",
        "forensic_pathologists",
        "pending",
      ]);
    } catch (_) {
      latestStats = null;
    }
  }

  const content = buildGeoMarkdown(parsedGeo, latestStats);
  const doc = await vscode.workspace.openTextDocument({
    language: "markdown",
    content,
  });
  await vscode.window.showTextDocument(doc, { preview: true });

  return parsedGeo;
}

async function showSystemDetail(rawSystem) {
  let parsedSystem;
  let latestStats;
  try {
    parsedSystem = await publicaClient.parseSystem(rawSystem);
    latestStats = await publicaClient.extractLatestStats(rawSystem);
  } catch (err) {
    vscode.window.showErrorMessage(`Failed to parse system: ${err.message}`);
    return;
  }

  const content = buildSystemMarkdown(parsedSystem, latestStats || {});
  const doc = await vscode.workspace.openTextDocument({
    language: "markdown",
    content,
  });
  await vscode.window.showTextDocument(doc, { preview: true });

  return parsedSystem;
}

async function geoActions(rawGeo) {
  const selectedAction = await vscode.window.showQuickPick(
    [
      { label: "$(info) View normalized details", value: "details" },
      { label: "$(copy) Copy county FIPS / ID", value: "copy" },
      { label: "$(link-external) Open in browser", value: "open" },
    ],
    { placeHolder: "Choose an action" }
  );

  if (!selectedAction) {
    return;
  }

  if (selectedAction.value === "details") {
    await showGeoDetail(rawGeo);
    return;
  }

  if (selectedAction.value === "copy") {
    try {
      const parsedGeo = await publicaClient.parseGeo(rawGeo);
      const toCopy = parsedGeo.county_fips || String(parsedGeo.id || "");
      await vscode.env.clipboard.writeText(toCopy);
      vscode.window.showInformationMessage(`Copied: ${toCopy}`);
    } catch (err) {
      vscode.window.showErrorMessage(`Copy failed: ${err.message}`);
    }
    return;
  }

  if (selectedAction.value === "open") {
    try {
      const parsedGeo = await publicaClient.parseGeo(rawGeo);
      if (!parsedGeo.url) {
        vscode.window.showWarningMessage("No URL available for selected geography.");
        return;
      }
      await vscode.env.openExternal(vscode.Uri.parse(parsedGeo.url));
    } catch (err) {
      vscode.window.showErrorMessage(`Open URL failed: ${err.message}`);
    }
  }
}

async function systemActions(rawSystem) {
  const selectedAction = await vscode.window.showQuickPick(
    [
      { label: "$(info) View normalized details", value: "details" },
      { label: "$(copy) Copy system ID", value: "copy" },
      { label: "$(link-external) Open in browser", value: "open" },
    ],
    { placeHolder: "Choose an action" }
  );

  if (!selectedAction) {
    return;
  }

  if (selectedAction.value === "details") {
    await showSystemDetail(rawSystem);
    return;
  }

  if (selectedAction.value === "copy") {
    try {
      const parsedSystem = await publicaClient.parseSystem(rawSystem);
      await vscode.env.clipboard.writeText(String(parsedSystem.id || ""));
      vscode.window.showInformationMessage(`Copied: ${parsedSystem.id}`);
    } catch (err) {
      vscode.window.showErrorMessage(`Copy failed: ${err.message}`);
    }
    return;
  }

  if (selectedAction.value === "open") {
    try {
      const parsedSystem = await publicaClient.parseSystem(rawSystem);
      if (!parsedSystem.url) {
        vscode.window.showWarningMessage("No URL available for selected system.");
        return;
      }
      await vscode.env.openExternal(vscode.Uri.parse(parsedSystem.url));
    } catch (err) {
      vscode.window.showErrorMessage(`Open URL failed: ${err.message}`);
    }
  }
}

async function publicaListGeosCommand() {
  const filter = await vscode.window.showInputBox({
    prompt: "Optional filter for geography name, state, or ID",
    placeHolder: "e.g., Texas, Bexar, 48029",
  });

  let geos = [];
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "Loading ProPublica Forensics geographies...",
    },
    async () => {
      try {
        geos = await publicaClient.listGeos();
      } catch (err) {
        vscode.window.showErrorMessage(`ProPublica geos request failed: ${err.message}`);
        throw err;
      }
    }
  );

  if (!Array.isArray(geos) || geos.length === 0) {
    vscode.window.showInformationMessage("Moade: No ProPublica geographies found.");
    return;
  }

  const normalizedFilter = (filter || "").trim().toLowerCase();
  const picks = geos
    .map((rawGeo) => {
      const parts = geoDisplayParts(rawGeo);
      return {
        label: parts.label,
        description: parts.description,
        detail: parts.detail,
        rawGeo,
      };
    })
    .filter((pick) => {
      if (!normalizedFilter) {
        return true;
      }
      return [pick.label, pick.description, pick.detail].join(" ").toLowerCase().includes(normalizedFilter);
    });

  if (!picks.length) {
    vscode.window.showInformationMessage(`Moade: No geographies matched "${filter}".`);
    return;
  }

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${picks.length} geographies available — select one`,
    matchOnDescription: true,
    matchOnDetail: true,
  });

  if (!selected) {
    return;
  }

  await geoActions(selected.rawGeo);
}

async function publicaGeoByFipsCommand() {
  const countyFips = await vscode.window.showInputBox({
    prompt: "County FIPS to look up in ProPublica Forensics",
    value: "48029",
    placeHolder: "e.g., 48029",
  });

  if (!countyFips) {
    return;
  }

  let rawGeo;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: `Fetching ProPublica geo ${countyFips}...`,
    },
    async () => {
      try {
        rawGeo = await publicaClient.getGeo(countyFips.trim());
      } catch (err) {
        vscode.window.showErrorMessage(`Geo lookup failed: ${err.message}`);
        throw err;
      }
    }
  );

  await geoActions(rawGeo);
}

async function publicaSystemByIdCommand() {
  const systemId = await vscode.window.showInputBox({
    prompt: "Medical examiner system ID to look up",
    value: "39",
    placeHolder: "e.g., 39",
  });

  if (!systemId) {
    return;
  }

  let rawSystem;
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: `Fetching ProPublica system ${systemId}...`,
    },
    async () => {
      try {
        rawSystem = await publicaClient.getSystem(systemId.trim());
      } catch (err) {
        vscode.window.showErrorMessage(`System lookup failed: ${err.message}`);
        throw err;
      }
    }
  );

  await systemActions(rawSystem);
}

module.exports = {
  publicaListGeosCommand,
  publicaGeoByFipsCommand,
  publicaSystemByIdCommand,
};

