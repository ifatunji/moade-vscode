"use strict";

const { spawn } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { injectPythonPath, resolvePythonExecutable } = require("./python-runtime");

/**
 * Client for interacting with zot.py - a comprehensive Zotero CLI tool.
 *
 * This module provides a JavaScript interface to call the Python zot.py script,
 * enabling advanced Zotero operations beyond the basic Web API.
 */

/**
 * Get the path to the bundled zot.py script inside scripts/.
 */
function getZotScriptPath() {
  return path.resolve(__dirname, "..", "scripts", "zot.py");
}

/**
 * Execute a zot.py command and return the parsed result.
 *
 * @param {string[]} args - Command arguments for zot.py
 * @param {Object} options - Execution options
 * @param {boolean} [options.json=true] - Parse output as JSON
 * @param {number} [options.timeout=30000] - Timeout in milliseconds
 * @returns {Promise<any>} - Command output (parsed if JSON)
 */
async function execZotCommand(args, options = {}) {
  const { json = true, timeout = 30000, stdin = null } = options;

  const scriptPath = getZotScriptPath();
  // The canonical Python client reads its sole approved private key file.
  // This host bridge must not copy credentials into the child environment.
  const env = { ...process.env };
  delete env.ZOTERO_API_KEY;
  delete env.ZOTERO_DEFAULT_API_KEY;
  delete env.ZOTERO_BEARER_TOKEN;

  // Always add --json flag for programmatic use. Work with a copy so callers
  // can safely reuse an argument list without this helper mutating it.
  const commandArgs = [...args];
  // argparse accepts global flags before the subcommand. Put the flag at the
  // front rather than appending it after a command's own arguments.
  if (json && !commandArgs.includes("--json")) {
    commandArgs.unshift("--json");
  }

  return new Promise((resolve, reject) => {
    let settled = false;
    let timeoutId = null;
    const settle = (fn, value) => {
      if (settled) return;
      settled = true;
      if (timeoutId) clearTimeout(timeoutId);
      fn(value);
    };

    const python = spawn(resolvePythonExecutable(), ["-B", scriptPath, ...commandArgs], {
      env: injectPythonPath({ PYTHONDONTWRITEBYTECODE: "1", ...env }),
      timeout,
      cwd: path.dirname(scriptPath),
    });

    if (python.stdin) {
      python.stdin.on("error", () => { /* absorb EPIPE on early exit */ });
      if (stdin !== null && stdin !== undefined) {
        try {
          python.stdin.write(String(stdin));
          python.stdin.end();
        } catch (err) {
          settle(reject, new Error(`Failed to write stdin to zot.py: ${err.message}`));
          return;
        }
      } else {
        python.stdin.end();
      }
    }

    let stdout = "";
    let stderr = "";

    python.stdout.on("data", (data) => {
      stdout += data.toString();
    });

    python.stderr.on("data", (data) => {
      stderr += data.toString();
    });

    python.on("close", (code) => {
      if (code !== 0) {
        settle(reject, new Error(`zot.py exited with code ${code}\nStderr: ${stderr}`));
        return;
      }

      try {
        const result = json ? JSON.parse(stdout) : stdout.trim();
        settle(resolve, result);
      } catch (err) {
        settle(reject, new Error(`Failed to parse zot.py output: ${err.message}\nOutput: ${stdout}`));
      }
    });

    python.on("error", (err) => {
      settle(reject, new Error(`Failed to execute zot.py: ${err.message}`));
    });

    timeoutId = setTimeout(() => {
      try { python.kill("SIGTERM"); } catch { /* best-effort */ }
      settle(reject, new Error(`zot.py command timed out after ${timeout}ms`));
      return;
    }, timeout);
  });
}

/**
 * Search Zotero library using zot.py.
 *
 * @param {string} query - Search query
 * @param {Object} options - Search options
 * @returns {Promise<Object[]>} - Array of matching items
 */
async function search(query, options = {}) {
  const args = ["search", "--q", query];

  if (options.limit) {
    args.push("--limit", String(options.limit));
  }

  return await execZotCommand(args);
}

/**
 * Get a single item by key.
 *
 * @param {string} key - Item key
 * @returns {Promise<Object>} - Item data
 */
async function getItem(key) {
  const args = ["get", "--key", key];
  return await execZotCommand(args);
}

/**
 * Get all remote notes attached to an item through the canonical Web client.
 *
 * @param {string} itemKey - Parent Zotero item key
 * @returns {Promise<Object[]>} - Array of Zotero note records
 */
async function getItemNotes(itemKey) {
  return await execZotCommand(["notes", "--parent", itemKey, "--all"]);
}

/**
 * List recent items.
 *
 * @param {number} limit - Number of items to retrieve
 * @returns {Promise<Object[]>} - Array of recent items
 */
async function listRecent(limit = 30) {
  const args = ["recent", "--limit", String(limit)];
  return await execZotCommand(args);
}

/**
 * Download an attachment file.
 *
 * @param {string} key - Attachment key
 * @param {string} destPath - Destination file path
 * @returns {Promise<void>}
 */
async function downloadAttachment(key, destPath) {
  const args = ["download", "--key", key, "--out", destPath];
  return await execZotCommand(args, { json: false });
}

/**
 * Get item attachments.
 *
 * @param {string} itemKey - Parent item key
 * @returns {Promise<Object[]>} - Array of attachment items
 */
async function getAttachments(itemKey) {
  const args = ["attachments", "--key", itemKey];
  return await execZotCommand(args);
}

/**
 * Search items with full-text search (requires local database).
 *
 * @param {string} query - Full-text search query
 * @param {Object} options - Search options
 * @returns {Promise<Object[]>} - Array of matching items
 */
async function searchFulltext(query, options = {}) {
  const args = ["search-fulltext", query];

  if (options.limit) {
    args.push("--limit", String(options.limit));
  }

  return await execZotCommand(args);
}

/**
 * Analyze a PDF using AI (requires OPENAI_API_KEY).
 *
 * @param {string} itemKey - Item key with PDF attachment
 * @param {Object} options - Analysis options
 * @returns {Promise<string>} - AI analysis result
 */
async function analyzePdf(itemKey, options = {}) {
  const args = ["analyze-pdf", itemKey];

  if (options.prompt) {
    args.push("--prompt", options.prompt);
  }
  if (options.model) {
    args.push("--model", options.model);
  }

  return await execZotCommand(args, { json: false });
}

/**
 * Export notes in Markdown format.
 *
 * @param {string} outDir - Output directory for markdown files
 * @param {Object} options - Export options
 * @returns {Promise<void>}
 */
async function exportNotesMarkdown(outDir, options = {}) {
  const args = ["export-notes-md", "--out-dir", outDir];

  if (options.itemKeys) {
    args.push("--item-keys", options.itemKeys.join(","));
  }

  return await execZotCommand(args, { json: false });
}

/**
 * Check if zot.py is available and functional.
 *
 * @returns {Promise<boolean>} - True if zot.py is working
 */
async function isAvailable() {
  try {
    await execZotCommand(["--version"], { json: false, timeout: 5000 });
    return true;
  } catch (err) {
    console.error("[moade] zot.py not available:", err.message);
    return false;
  }
}

/**
 * Translate in-text author-year citations recursively across .tex files into LaTeX/.bib.
 */
async function translateCitations(filePath, options = {}) {
  const args = ["translate-citations", "--path", filePath];
  for (const bib of options.bibPaths || []) {
    args.push("--bib", bib);
  }
  if (options.apply) args.push("--apply");
  if (options.parenciteCmd) args.push("--parencite-cmd", options.parenciteCmd);
  if (options.textciteCmd) args.push("--textcite-cmd", options.textciteCmd);
  if (options.zoteroFallback) args.push("--zotero-fallback");
  if (options.appendBib) args.push("--append-bib", options.appendBib);
  if (options.noAuth) args.unshift("--no-auth");
  return await execZotCommand(args, { json: true, timeout: options.timeout || 60000 });
}

/**
 * Fuzzy-search Zotero and/or .bib files for a selected passage or section.
 * Passage text is piped via stdin to avoid argparse leading-dash collisions
 * and OS ARG_MAX limits on large selections.
 */
async function fuzzySearchSection(text, options = {}) {
  const args = ["fuzzy-search"];
  for (const bib of options.bibPaths || []) {
    args.push("--bib", bib);
  }
  if (options.collection) args.push("--collection", options.collection);
  if (options.limit) args.push("--limit", String(options.limit));
  if (options.minScore !== undefined) args.push("--min-score", String(options.minScore));
  if (options.noLocalDb) args.push("--no-local-db");
  if (options.out) args.push("--out", options.out);
  if (options.noAuth) args.unshift("--no-auth");
  return await execZotCommand(args, {
    json: true,
    timeout: options.timeout || 60000,
    stdin: String(text || ""),
  });
}

/**
 * Generate a quotes-and-notes research report (.tex or .log) from Zotero.
 */
async function quotesReport(options = {}) {
  const args = ["quotes-report"];
  if (options.query) args.push("--q", options.query);
  if (options.keys && options.keys.length) args.push("--keys", options.keys.join(","));
  for (const bib of options.bibPaths || []) {
    args.push("--bib", bib);
  }
  if (options.collection) args.push("--collection", options.collection);
  if (options.limit) args.push("--limit", String(options.limit));
  if (options.reportFormat) args.push("--report-format", options.reportFormat);
  if (options.title) args.push("--title", options.title);
  if (options.noLocalDb) args.push("--no-local-db");
  if (options.out) args.push("--out", options.out);
  if (options.noAuth) args.unshift("--no-auth");
  return await execZotCommand(args, { json: true, timeout: options.timeout || 60000 });
}

/**
 * Run multi-scale fractal search over Zotero / bibliography records.
 */
async function fractalSearch(query, options = {}) {
  const args = ["fractal-search", "--q", query];
  for (const bib of options.bibPaths || []) {
    args.push("--bib", bib);
  }
  if (options.collection) args.push("--collection", options.collection);
  if (options.depth) args.push("--depth", String(options.depth));
  if (options.branching) args.push("--branching", String(options.branching));
  if (options.minCluster) args.push("--min-cluster", String(options.minCluster));
  if (options.limit) args.push("--limit", String(options.limit));
  if (options.reportFormat) args.push("--report-format", options.reportFormat);
  if (options.noLocalDb) args.push("--no-local-db");
  if (options.out) args.push("--out", options.out);
  if (options.noAuth) args.unshift("--no-auth");
  return await execZotCommand(args, { json: true, timeout: options.timeout || 60000 });
}

module.exports = {
  resolvePythonExecutable,
  getZotScriptPath,
  execZotCommand,
  search,
  getItem,
  getItemNotes,
  listRecent,
  downloadAttachment,
  getAttachments,
  searchFulltext,
  analyzePdf,
  exportNotesMarkdown,
  isAvailable,
  translateCitations,
  fuzzySearchSection,
  quotesReport,
  fractalSearch,
};
