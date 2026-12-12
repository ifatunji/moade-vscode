"use strict";

/**
 * Moade — VS Code Zotero adapter
 *
 * The extension supplies its host APIs as dependencies. This source belongs to
 * the canonical Zotero client; the extension contains only a small host bridge.
 *
 * Zotero Web API v3 base: https://api.zotero.org
 */

const https  = require("https");

function createVscodeZoteroAdapter({ vscode, zotClient, config }) {

const ZOTERO_API_BASE = "https://api.zotero.org";

// ── low-level request ─────────────────────────────────────────────────────────

function httpsGet(url, headers = {}) {
  return new Promise((resolve, reject) => {
    const req = https.get(url, { headers }, (res) => {
      const chunks = [];
      res.on("data", (chunk) => chunks.push(chunk));
      res.on("end", () => {
        const body = Buffer.concat(chunks).toString("utf8");
        if (res.statusCode < 200 || res.statusCode >= 300) {
          reject(new Error(`Zotero API ${res.statusCode}: ${body.slice(0, 200)}`));
          return;
        }
        try { resolve({ status: res.statusCode, headers: res.headers, body: JSON.parse(body) }); }
        catch (_) { resolve({ status: res.statusCode, headers: res.headers, body }); }
      });
    });
    req.on("error", reject);
    req.setTimeout(15000, () => { req.destroy(); reject(new Error("Zotero request timed out")); });
  });
}

function httpsRequest(method, url, headers = {}, bodyObj = null) {
  return new Promise((resolve, reject) => {
    const parsed = new URL(url);
    const bodyStr = bodyObj ? JSON.stringify(bodyObj) : null;
    const opts = {
      hostname: parsed.hostname,
      path: parsed.pathname + parsed.search,
      method,
      headers: {
        "Content-Type": "application/json",
        ...headers,
        ...(bodyStr ? { "Content-Length": Buffer.byteLength(bodyStr) } : {})
      }
    };
    const req = https.request(opts, (res) => {
      const chunks = [];
      res.on("data", (chunk) => chunks.push(chunk));
      res.on("end", () => {
        const body = Buffer.concat(chunks).toString("utf8");
        if (res.statusCode < 200 || res.statusCode >= 300) {
          reject(new Error(`Zotero API ${res.statusCode}: ${body.slice(0, 200)}`));
          return;
        }
        try { resolve({ status: res.statusCode, headers: res.headers, body: body ? JSON.parse(body) : null }); }
        catch (_) { resolve({ status: res.statusCode, headers: res.headers, body }); }
      });
    });
    req.on("error", reject);
    req.setTimeout(15000, () => { req.destroy(); reject(new Error("Zotero request timed out")); });
    if (bodyStr) req.write(bodyStr);
    req.end();
  });
}

// ── config helpers ────────────────────────────────────────────────────────────

function getZoteroConfig() {
  const cfg = vscode.workspace.getConfiguration("moade.zotero");
  return {
    // Legacy direct-Web-API commands are deliberately unauthenticated. The
    // supported extension path is zoteroSearchZotPyCommand, which delegates to
    // the canonical Python client and its one approved key source.
    apiKey: "",
    userId: cfg.get("userId", ""),
    groupId: cfg.get("groupId", "")
  };
}

function makeHeaders(apiKey) {
  return {
    "Zotero-API-Key": apiKey,
    "Zotero-API-Version": "3",
    "Accept": "application/json"
  };
}

function userBase(userId) {
  return `${ZOTERO_API_BASE}/users/${userId}`;
}

function groupBase(groupId) {
  return `${ZOTERO_API_BASE}/groups/${groupId}`;
}

// ── library resolution ────────────────────────────────────────────────────────

/**
 * Returns base URL for the library — group if groupId set, otherwise user.
 */
function resolveLibraryBase(config) {
  if (config.groupId) return groupBase(config.groupId);
  return userBase(config.userId);
}

function assertZoteroLibraryConfig({ apiKey, userId, groupId }) {
  if (!apiKey) {
    throw new Error(
      "The legacy native Zotero transport is disabled. Use the canonical zot.py command."
    );
  }
  if (!userId && !groupId) {
    throw new Error("Set moade.zotero.userId or moade.zotero.groupId in settings.");
  }
}

// ── public API ────────────────────────────────────────────────────────────────

/**
 * GET /users/{userId}  — returns library info from API key.
 */
async function getLibraryInfo() {
  const { apiKey, userId, groupId } = getZoteroConfig();
  assertZoteroLibraryConfig({ apiKey, userId, groupId });
  const url = resolveLibraryBase({ userId, groupId });
  const res = await httpsGet(url, makeHeaders(apiKey));
  return res.body;
}

/**
 * Search items in the library.
 * @param {string} query
 * @param {object} options — { limit, start, itemType, tag, sort, direction, format, qmode }
 *   qmode: "titleCreatorYear" (default) | "everything" (includes abstract/notes)
 */
async function searchItems(query, options = {}) {
  const { apiKey, userId, groupId } = getZoteroConfig();
  assertZoteroLibraryConfig({ apiKey, userId, groupId });
  const base = resolveLibraryBase({ userId, groupId });
  const params = new URLSearchParams({ q: query, limit: options.limit || 25, start: options.start || 0 });
  if (options.itemType)  params.set("itemType", options.itemType);
  if (options.tag)       params.set("tag", options.tag);
  if (options.sort)      params.set("sort", options.sort);
  if (options.direction) params.set("direction", options.direction);
  if (options.format)    params.set("format", options.format);
  // qmode controls which fields Zotero searches:
  //   "titleCreatorYear" (default) — title, author names, year
  //   "everything"                 — all fields including abstract, tags, notes
  if (options.qmode)     params.set("qmode", options.qmode);
  const url = `${base}/items?${params.toString()}`;
  const res = await httpsGet(url, makeHeaders(apiKey));
  return res.body;
}

/**
 * List items (top-level or all).
 */
async function listItems(options = {}) {
  const { apiKey, userId, groupId } = getZoteroConfig();
  assertZoteroLibraryConfig({ apiKey, userId, groupId });
  const base = resolveLibraryBase({ userId, groupId });
  const endpoint = options.topOnly ? "items/top" : "items";
  const params = new URLSearchParams({ limit: options.limit || 50, start: options.start || 0 });
  if (options.sort)      params.set("sort", options.sort || "dateModified");
  if (options.direction) params.set("direction", options.direction || "desc");
  const url = `${base}/${endpoint}?${params.toString()}`;
  const res = await httpsGet(url, makeHeaders(apiKey));
  return res.body;
}

/**
 * Get a single item by key.
 */
async function getItem(itemKey) {
  const { apiKey, userId, groupId } = getZoteroConfig();
  assertZoteroLibraryConfig({ apiKey, userId, groupId });
  const base = resolveLibraryBase({ userId, groupId });
  const url = `${base}/items/${itemKey}`;
  const res = await httpsGet(url, makeHeaders(apiKey));
  return res.body;
}

/**
 * List collections.
 */
async function listCollections(options = {}) {
  const { apiKey, userId, groupId } = getZoteroConfig();
  assertZoteroLibraryConfig({ apiKey, userId, groupId });
  const base = resolveLibraryBase({ userId, groupId });
  const params = new URLSearchParams({ limit: options.limit || 100, start: options.start || 0 });
  const url = `${base}/collections?${params.toString()}`;
  const res = await httpsGet(url, makeHeaders(apiKey));
  return res.body;
}

/**
 * List items in a specific collection.
 */
async function listCollectionItems(collectionKey, options = {}) {
  const { apiKey, userId, groupId } = getZoteroConfig();
  assertZoteroLibraryConfig({ apiKey, userId, groupId });
  const base = resolveLibraryBase({ userId, groupId });
  const params = new URLSearchParams({ limit: options.limit || 50, start: options.start || 0 });
  const url = `${base}/collections/${collectionKey}/items?${params.toString()}`;
  const res = await httpsGet(url, makeHeaders(apiKey));
  return res.body;
}

/**
 * List all tags.
 */
async function listTags(options = {}) {
  const { apiKey, userId, groupId } = getZoteroConfig();
  assertZoteroLibraryConfig({ apiKey, userId, groupId });
  const base = resolveLibraryBase({ userId, groupId });
  const url = `${base}/tags?limit=${options.limit || 100}`;
  const res = await httpsGet(url, makeHeaders(apiKey));
  return res.body;
}

/**
 * Get item version (for optimistic locking on updates).
 */
async function getItemVersion(itemKey) {
  const item = await getItem(itemKey);
  return item.version;
}

/**
 * Update an item (PATCH).
 * @param {string} itemKey
 * @param {object} fields — partial data fields to update
 */
async function updateItem(itemKey, fields) {
  const { apiKey, userId, groupId } = getZoteroConfig();
  assertZoteroLibraryConfig({ apiKey, userId, groupId });
  const base = resolveLibraryBase({ userId, groupId });
  const item = await getItem(itemKey);
  const version = item.version;
  const url = `${base}/items/${itemKey}`;
  const headers = { ...makeHeaders(apiKey), "If-Unmodified-Since-Version": String(version) };
  const res = await httpsRequest("PATCH", url, headers, fields);
  return res.body;
}

/**
 * Create a new note on an item.
 */
async function createNote(parentItemKey, noteContent) {
  const { apiKey, userId, groupId } = getZoteroConfig();
  assertZoteroLibraryConfig({ apiKey, userId, groupId });
  const base = resolveLibraryBase({ userId, groupId });
  const url = `${base}/items`;
  const payload = [{ itemType: "note", parentItem: parentItemKey, note: noteContent, tags: [] }];
  const res = await httpsRequest("POST", url, makeHeaders(apiKey), payload);
  return res.body;
}

/**
 * Add tags to an item.
 */
async function addTags(itemKey, tags) {
  const { apiKey } = getZoteroConfig();
  const item = await getItem(itemKey);
  const existingTags = (item.data && item.data.tags) ? item.data.tags : [];
  const newTags = tags.map((t) => ({ tag: t, type: 1 }));
  const merged  = [...existingTags, ...newTags.filter((t) => !existingTags.find((e) => e.tag === t.tag))];
  return updateItem(itemKey, { tags: merged });
}

/**
 * Export items in a given format (bibtex, ris, csljson, etc.).
 * Returns raw text.
 */
async function exportItems(itemKeys, format = "bibtex") {
  const { apiKey, userId, groupId } = getZoteroConfig();
  assertZoteroLibraryConfig({ apiKey, userId, groupId });
  const base = resolveLibraryBase({ userId, groupId });
  const keys = Array.isArray(itemKeys) ? itemKeys.join(",") : itemKeys;
  const url  = `${base}/items?itemKey=${keys}&format=${format}`;
  return new Promise((resolve, reject) => {
    const req = https.get(url, { headers: makeHeaders(apiKey) }, (res) => {
      const chunks = [];
      res.on("data", (c) => chunks.push(c));
      res.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    });
    req.on("error", reject);
  });
}

/**
 * Render citations for item keys using a CSL style.
 * Returns formatted bibliography text via the /format endpoint.
 */
async function renderCitations(itemKeys, style = "chicago-author-date", locale = "en-US") {
  const { apiKey, userId, groupId } = getZoteroConfig();
  assertZoteroLibraryConfig({ apiKey, userId, groupId });
  const base = resolveLibraryBase({ userId, groupId });
  const keys = Array.isArray(itemKeys) ? itemKeys.join(",") : itemKeys;
  const params = new URLSearchParams({ itemKey: keys, format: "bib", style, locale });
  const url = `${base}/items?${params.toString()}`;
  return new Promise((resolve, reject) => {
    const req = https.get(url, { headers: makeHeaders(apiKey) }, (res) => {
      const chunks = [];
      res.on("data", (c) => chunks.push(c));
      res.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    });
    req.on("error", reject);
  });
}

/**
 * Get notes for an item — returns array of note objects.
 */
async function getItemNotes(parentItemKey) {
  return zotClient.getItemNotes(parentItemKey);
}

/**
 * Get the current library version number.
 */
async function getLibraryVersion() {
  const { apiKey, userId, groupId } = getZoteroConfig();
  assertZoteroLibraryConfig({ apiKey, userId, groupId });
  const base = resolveLibraryBase({ userId, groupId });
  const url  = `${base}/items?limit=1`;
  const res  = await httpsGet(url, makeHeaders(apiKey));
  return res.headers["last-modified-version"] || null;
}

// ── VS Code command wrappers ──────────────────────────────────────────────────

/**
 * Command: enhanced Zotero search with scope selection, abstract preview,
 * and a post-selection action menu (insert key / render citation / BibTeX / abstract).
 *
 * Flow:
 *   1. Query input — pre-populated from editor selection or word at cursor.
 *      Author and year can be included inline (Zotero searches all three by default).
 *   2. Scope Quick Pick — "title/author/year" or "all fields including abstract".
 *   3. Results Quick Pick — label shows author/year/title; detail shows abstract preview.
 *   4. Action menu — insert key, render formatted citation, export BibTeX, show full abstract.
 */
async function zoteroSearchAndInsertCommand() {
  const { apiKey, userId, groupId } = getZoteroConfig();
  if (!apiKey || (!userId && !groupId)) {
    const open = "Open Settings";
    const choice = await vscode.window.showWarningMessage(
      "Moade: Use S -> Zotero. It delegates to the canonical Zotero client.",
      open,
    );
    if (choice === open) vscode.commands.executeCommand("moade.zoteroSearchZotPy");
    return;
  }

  // ── Step 1: query ─────────────────────────────────────────────────────────
  const preQuery = config.getQueryText(vscode.window.activeTextEditor);

  const query = await vscode.window.showInputBox({
    prompt: "Search Zotero library — include author name and/or year to filter inline (e.g., 'racial capitalism bonilla-silva 2018')",
    placeHolder: "title, author, year, keyword…",
    value: preQuery || ""
  });
  if (query === undefined || !query.trim()) return;

  // ── Step 2: scope ─────────────────────────────────────────────────────────
  const scopePick = await vscode.window.showQuickPick(
    [
      { label: "$(search) Title, author, year (default)", value: "titleCreatorYear",
        description: "Fast — searches title, creator names, and publication year" },
      { label: "$(book) All fields including abstract", value: "everything",
        description: "Slower — also searches abstracts, tags, and notes" }
    ],
    { placeHolder: "Search scope (press Escape to use default)" }
  );
  // Escape = use default scope, not cancel
  const qmode = scopePick ? scopePick.value : "titleCreatorYear";

  // ── Step 3: search ────────────────────────────────────────────────────────
  let items;
  await vscode.window.withProgress(
    { location: vscode.ProgressLocation.Notification, title: "Searching Zotero…" },
    async () => { items = await searchItems(query.trim(), { limit: 30, qmode }); }
  );

  if (!items || !items.length) {
    vscode.window.showInformationMessage("Moade: No Zotero results found.");
    return;
  }

  // ── Step 4: results Quick Pick with abstract preview ─────────────────────
  const picks = items.map((item) => {
    const d       = item.data || {};
    const key     = item.key;
    const title   = d.title || "(no title)";
    const authors = (d.creators || [])
      .filter((c) => c.creatorType === "author")
      .map((c) => c.lastName || c.name || "")
      .slice(0, 2).join(", ");
    const year    = d.date ? d.date.slice(0, 4) : "";
    const abstract = d.abstractNote
      ? d.abstractNote.replace(/\s+/g, " ").trim().slice(0, 150) +
        (d.abstractNote.length > 150 ? "…" : "")
      : `(${d.itemType || "item"} — no abstract)`;
    return {
      label: `${authors ? `${authors} ` : ""}(${year}) ${title}`.slice(0, 80),
      description: key,
      detail: abstract,
      key,
      item
    };
  });

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${items.length} result(s) — select to act`,
    matchOnDescription: true,
    matchOnDetail: true
  });
  if (!selected) return;

  // ── Step 5: action menu ───────────────────────────────────────────────────
  const cmd = preferredCitationCommandForProfile();
  const action = await vscode.window.showQuickPick(
    [
      { label: `$(file-code) Insert \\${cmd}{${selected.key}}`, value: "insert",
        description: "Insert citation key at cursor" },
      { label: "$(book) Render formatted citation", value: "render",
        description: "Fetch and preview a formatted bibliography entry" },
      { label: "$(export) Export BibTeX for this item", value: "bibtex",
        description: "Open BibTeX entry in a new editor tab" },
      { label: "$(preview) Show full abstract", value: "abstract",
        description: "Display full abstract in the Output panel" }
    ],
    { placeHolder: "What do you want to do with this item?" }
  );
  if (!action) return;

  // insert citation key at cursor
  if (action.value === "insert") {
    const editor = vscode.window.activeTextEditor;
    if (!editor) return;
    await editor.edit((eb) => eb.insert(editor.selection.active, `\\${cmd}{${selected.key}}`));
    return;
  }

  // render formatted citation via Zotero CSL
  if (action.value === "render") {
    const style = await vscode.window.showInputBox({
      prompt: "CSL citation style ID",
      placeHolder: "chicago-author-date, apa, american-sociological-review…",
      value: "chicago-author-date"
    });
    if (!style) return;
    let rendered;
    await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: "Rendering citation…" },
      async () => { rendered = await renderCitations([selected.key], style.trim()); }
    );
    const doc = await vscode.workspace.openTextDocument({ language: "markdown", content: rendered });
    vscode.window.showTextDocument(doc, { preview: true });
    return;
  }

  // export BibTeX
  if (action.value === "bibtex") {
    let bib;
    await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: "Exporting BibTeX…" },
      async () => { bib = await exportItems([selected.key], "bibtex"); }
    );
    const doc = await vscode.workspace.openTextDocument({ language: "bibtex", content: bib });
    vscode.window.showTextDocument(doc, { preview: true });
    return;
  }

  // show full abstract in Output panel
  if (action.value === "abstract") {
    const d = selected.item.data || {};
    const authorsFull = (d.creators || [])
      .filter((c) => c.creatorType === "author")
      .map((c) => `${c.lastName || c.name || ""}, ${c.firstName || ""}`.trim().replace(/,$/, ""))
      .join("; ");
    const output = vscode.window.createOutputChannel("Zotero: Abstract");
    output.clear();
    output.appendLine(d.title || "(no title)");
    output.appendLine(authorsFull || "(no authors)");
    output.appendLine([d.date ? d.date.slice(0, 4) : "", d.publicationTitle || d.publisher || ""].filter(Boolean).join(" | "));
    if (d.DOI) output.appendLine(`DOI: ${d.DOI}`);
    output.appendLine("");
    output.appendLine(d.abstractNote || "(No abstract available for this item.)");
    output.show(true);
  }
}

/**
 * Command: show hover info for a Zotero citation key.
 * Returns a MarkdownString for use in hover providers.
 */
async function getZoteroCitationHover(citationKey) {
  try {
    const item = await zotClient.getItem(citationKey);
    const d = item && item.data ? item.data : {};
    if (!Object.keys(d).length) return null;
    const authors = (d.creators || []).filter((c) => c.creatorType === "author")
      .map((c) => `${c.lastName || c.name || ""}, ${c.firstName || ""}`.trim().replace(/,$/, ""))
      .join("; ");
    const lines = [
      `**${d.title || "(no title)"}**`,
      authors ? `*${authors}*` : null,
      d.publicationTitle ? `_${d.publicationTitle}_` : d.publisher || null,
      d.date ? `(${d.date.slice(0, 4)})` : null,
      d.DOI ? `DOI: ${d.DOI}` : null
    ].filter(Boolean);
    const md = new vscode.MarkdownString(lines.join("  \n"));
    md.isTrusted = false;
    return md;
  } catch (_) {
    return null;
  }
}

/**
 * Command: pull notes from a Zotero item key and insert as @note markers.
 */
async function pullZoteroNotesCommand() {
  const query = await vscode.window.showInputBox({ prompt: "Enter Zotero item key to pull notes from" });
  if (!query) return;
  let notes;
  try {
    notes = await getItemNotes(query);
  } catch (error) {
    const detail = error && error.message ? error.message : String(error);
    await vscode.window.showErrorMessage(`Moade: could not pull Zotero notes: ${detail}`);
    return;
  }
  if (!notes.length) { vscode.window.showInformationMessage("No notes found for that item key."); return; }
  const editor = vscode.window.activeTextEditor;
  if (!editor) return;
  const notesText = notes.map((n) => {
    const content = (n.data.note || "").replace(/<[^>]+>/g, "").trim();
    return `% @note:start\n${content}\n% @note:end`;
  }).join("\n\n");
  await editor.edit((eb) => eb.insert(editor.selection.active, notesText));
}

/**
 * Command: Zotero search using zot.py (advanced CLI tool).
 *
 * This command uses the zot.py integration to provide search functionality
 * with all the features available in the Python CLI tool.
 */
async function zoteroSearchZotPyCommand(initialQuery = "") {
  const zot = zotClient;

  // Check if zot.py is available
  const available = await zot.isAvailable();
  if (!available) {
    const response = await vscode.window.showErrorMessage(
      "Moade: zot.py is not available. Please check your Python installation and Zotero API credentials.",
      "Open Settings"
    );
    if (response === "Open Settings") {
      vscode.commands.executeCommand("workbench.action.openSettings", "moade.zotero");
    }
    return;
  }

  // Get query from user (prefilled when triggered from a Quick Fix or selection)
  const prefill = typeof initialQuery === "string" ? initialQuery.trim() : "";
  const query = await vscode.window.showInputBox({
    prompt: "Search Zotero library using zot.py",
    placeHolder: "Enter search query (title, author, keywords)...",
    value: prefill
  });

  if (!query || !query.trim()) return;

  // Perform search
  let results;
  try {
    await vscode.window.withProgress(
      {
        location: vscode.ProgressLocation.Notification,
        title: "Searching Zotero with zot.py..."
      },
      async () => {
        results = await zot.search(query.trim(), { limit: 30 });
      }
    );
  } catch (err) {
    vscode.window.showErrorMessage(`Zotero search failed: ${err.message}`);
    return;
  }

  if (!results || !Array.isArray(results) || results.length === 0) {
    vscode.window.showInformationMessage("Moade: No results found.");
    return;
  }

  // Format results for Quick Pick
  const picks = results.map((item) => {
    const d = item.data || {};
    const key = item.key;
    const title = d.title || "(no title)";
    const authors = (d.creators || [])
      .filter((c) => c.creatorType === "author")
      .map((c) => c.lastName || c.name || "")
      .slice(0, 2)
      .join(", ");
    const year = d.date ? d.date.slice(0, 4) : "";
    const itemType = d.itemType || "item";

    return {
      label: `${authors ? `${authors} ` : ""}(${year}) ${title}`.slice(0, 80),
      description: key,
      detail: `${itemType}${d.publicationTitle ? ` — ${d.publicationTitle}` : ""}`,
      key,
      item
    };
  });

  // Show results
  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${results.length} result(s) — select to insert citation`,
    matchOnDescription: true,
    matchOnDetail: true
  });

  if (!selected) return;

  // Insert citation at cursor
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showWarningMessage("No active editor to insert citation.");
    return;
  }

  const cmd = config.preferredCitationCommandForProfile();
  await editor.edit((editBuilder) => {
    editBuilder.insert(editor.selection.active, `\\${cmd}{${selected.key}}`);
  });

  vscode.window.showInformationMessage(`Inserted citation: ${selected.key}`);
}

return {
  getLibraryInfo,
  searchItems,
  listItems,
  getItem,
  listCollections,
  listCollectionItems,
  listTags,
  updateItem,
  createNote,
  addTags,
  exportItems,
  renderCitations,
  getItemNotes,
  getLibraryVersion,
  getZoteroCitationHover,
  zoteroSearchAndInsertCommand,
  pullZoteroNotesCommand,
  zoteroSearchZotPyCommand
};
}

module.exports = { createVscodeZoteroAdapter };
