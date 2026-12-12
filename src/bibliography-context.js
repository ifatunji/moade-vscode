"use strict";

/**
 * Bibliography Context Module
 *
 * Fetches and manages Zotero bibliography context for citation-aware text completion
 */

const vscode = require("vscode");
const path = require("path");
const zotClient = require("./zot-client");

/**
 * In-memory cache for bibliography context
 */
let bibliographyCache = {
  collectionName: null,
  items: [],
  timestamp: null,
  summary: null
};

/**
 * Default map of manuscript filenames to Zotero collection names.
 * Users can override or extend via `moade.completion.collectionMap`.
 */
const FILE_TO_COLLECTION_MAP = {
  "01_intro.tex": "01 Literature",
  "02_theory.tex": "01 Literature",
  "03_methods.tex": "02 Methods",
  "04_results.tex": "03 Results",
  "05_discussion.tex": "04 Discussion",
};

function getEffectiveCollectionMap() {
  try {
    const cfg = vscode.workspace && vscode.workspace.getConfiguration("moade.completion");
    const custom = cfg && typeof cfg.get === "function" ? cfg.get("collectionMap", null) : null;
    if (custom && typeof custom === "object" && !Array.isArray(custom)) {
      return { ...FILE_TO_COLLECTION_MAP, ...custom };
    }
  } catch (_) {
    // fall back to built-in map
  }
  return FILE_TO_COLLECTION_MAP;
}

/**
 * Get collection name from current file
 * @param {string} filePath - Path to current file
 * @returns {string|null} Collection name or null
 */
function getCollectionNameFromFile(filePath) {
  const fileName = path.basename(filePath);
  const map = getEffectiveCollectionMap();

  if (map[fileName]) {
    return map[fileName];
  }

  const match = fileName.match(/^(\d+)[_-]/);
  if (match) {
    const number = match[1];
    for (const [, collection] of Object.entries(map)) {
      if (typeof collection === "string" && collection.startsWith(number)) {
        return collection;
      }
    }
  }

  return null;
}

/**
 * Format a single Zotero item for context
 * @param {Object} item - Zotero item
 * @returns {string} Formatted item string
 */
function formatItemForContext(item) {
  const data = item.data || {};

  // Extract key metadata
  const citationKey = data.key || "unknown";
  const itemType = data.itemType || "unknown";
  const title = data.title || "Untitled";

  // Authors
  let authors = "Unknown";
  if (data.creators && data.creators.length > 0) {
    const authorList = data.creators
      .filter(c => c.creatorType === "author")
      .map(c => c.lastName || c.name)
      .slice(0, 3); // First 3 authors
    authors = authorList.length > 0 ? authorList.join(", ") : "Unknown";
    if (data.creators.length > 3) authors += " et al.";
  }

  // Year
  const year = data.date ? data.date.match(/\d{4}/)?.[0] || "n.d." : "n.d.";

  // Abstract (first 150 chars)
  let abstract = "";
  if (data.abstractNote) {
    abstract = data.abstractNote.substring(0, 150).trim();
    if (data.abstractNote.length > 150) abstract += "...";
  }

  // Tags
  const tags = data.tags && data.tags.length > 0
    ? data.tags.map(t => t.tag).slice(0, 5).join(", ")
    : "";

  // Build compact format
  let formatted = `[${citationKey}] ${authors} (${year}). "${title}"`;
  if (abstract) {
    formatted += ` - ${abstract}`;
  }
  if (tags) {
    formatted += ` [Tags: ${tags}]`;
  }

  return formatted;
}

/**
 * Fetch bibliography from Zotero collection
 * @param {string} collectionName - Name of Zotero collection
 * @returns {Promise<Object>} Bibliography context
 */
async function fetchBibliography(collectionName) {
  try {
    // Search for collection by name
    const searchArgs = [
      "collections",
      "--search", collectionName,
      "--limit", "1"
    ];

    const collections = await zotClient.execZotCommand(searchArgs);

    if (!collections || collections.length === 0) {
      throw new Error(`Collection "${collectionName}" not found in Zotero`);
    }

    const collection = collections[0];
    const collectionKey = collection.key;

    // Fetch items from collection
    const itemsArgs = [
      "items",
      "--collection", collectionKey,
      "--limit", "200" // Reasonable limit for context
    ];

    const items = await zotClient.execZotCommand(itemsArgs);

    if (!items || items.length === 0) {
      return {
        collectionName,
        items: [],
        summary: `Collection "${collectionName}" is empty.`,
        count: 0
      };
    }

    // Format items for context
    const formattedItems = items.map(formatItemForContext);

    // Create summary
    const summary = `Bibliography from "${collectionName}" (${items.length} items):\n\n${formattedItems.join("\n\n")}`;

    return {
      collectionName,
      items,
      formattedItems,
      summary,
      count: items.length
    };

  } catch (error) {
    console.error("[Moade] Error fetching bibliography:", error);
    throw error;
  }
}

/**
 * Get cached bibliography or fetch fresh
 * @param {string} collectionName - Collection name
 * @param {boolean} forceRefresh - Force refresh cache
 * @returns {Promise<Object>} Bibliography context
 */
async function getBibliography(collectionName, forceRefresh = false) {
  // Check cache
  if (!forceRefresh &&
      bibliographyCache.collectionName === collectionName &&
      bibliographyCache.timestamp &&
      Date.now() - bibliographyCache.timestamp < 3600000) { // 1 hour cache
    return bibliographyCache;
  }

  // Fetch fresh
  const bibliography = await fetchBibliography(collectionName);

  // Update cache
  bibliographyCache = {
    ...bibliography,
    timestamp: Date.now()
  };

  return bibliographyCache;
}

/**
 * Get bibliography for current editor
 * @param {vscode.TextEditor} editor - VS Code editor
 * @param {boolean} forceRefresh - Force refresh cache
 * @returns {Promise<Object|null>} Bibliography or null
 */
async function getBibliographyForEditor(editor, forceRefresh = false) {
  if (!editor || !editor.document) {
    return null;
  }

  const filePath = editor.document.fileName;
  const collectionName = getCollectionNameFromFile(filePath);

  if (!collectionName) {
    return null;
  }

  try {
    return await getBibliography(collectionName, forceRefresh);
  } catch (error) {
    vscode.window.showWarningMessage(
      `Could not fetch bibliography for "${collectionName}": ${error.message}`
    );
    return null;
  }
}

/**
 * Clear bibliography cache
 */
function clearCache() {
  bibliographyCache = {
    collectionName: null,
    items: [],
    timestamp: null,
    summary: null
  };
}

/**
 * Check if research mode is enabled
 * @returns {boolean}
 */
function isResearchModeEnabled() {
  const config = vscode.workspace.getConfiguration("moade.completion");
  return config.get("researchMode", false);
}

/**
 * Toggle research mode
 * @returns {Promise<boolean>} New state
 */
async function toggleResearchMode() {
  const config = vscode.workspace.getConfiguration("moade.completion");
  const current = config.get("researchMode", false);
  const newState = !current;

  await config.update("researchMode", newState, vscode.ConfigurationTarget.Global);

  const status = newState ? "enabled" : "disabled";
  vscode.window.showInformationMessage(`Research Mode: ${status}`);

  return newState;
}

/**
 * Get citation-aware system prompt
 * @param {string} baseCite the system prompt
 * @param {Object} bibliography - Bibliography context
 * @returns {string} Enhanced system prompt
 */
function getCitationAwarePrompt(basePrompt, bibliography) {
  if (!bibliography || !bibliography.summary) {
    return basePrompt;
  }

  const citationGuidance = `

IMPORTANT: You have access to the following bibliography from the author's Zotero collection. When relevant, suggest citations using LaTeX \\parencite{key} format.

${bibliography.summary}

Citation Format Rules:
- Use \\parencite{key} for parenthetical citations: (Author, Year)
- Use \\textcite{key} for narrative citations: Author (Year)
- Multiple citations: \\parencite{key1,key2,key3}
- Only suggest citations that appear in the bibliography above
- Match the academic writing style and citation practices of the field`;

  return basePrompt + citationGuidance;
}

/**
 * Update collection mapping
 * @param {string} fileName - File name
 * @param {string} collectionName - Collection name
 */
function updateCollectionMapping(fileName, collectionName) {
  FILE_TO_COLLECTION_MAP[fileName] = collectionName;
}

/**
 * Get all collection mappings
 * @returns {Object} Mapping object
 */
function getCollectionMappings() {
  return { ...FILE_TO_COLLECTION_MAP };
}

module.exports = {
  getBibliography,
  getBibliographyForEditor,
  getCollectionNameFromFile,
  clearCache,
  isResearchModeEnabled,
  toggleResearchMode,
  getCitationAwarePrompt,
  updateCollectionMapping,
  getCollectionMappings
};
