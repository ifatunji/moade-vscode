"use strict";

/**
 * Centralized API Key Management for Moade (m)
 *
 * Reads API keys from (in priority order):
 * 1. Environment variables (highest priority)
 * 2. Consolidated .env file (MOADE_DOTENV or <VS Code User config dir>/.env/.env)
 * 3. Per-key files in <VS Code User config dir>/.env/<key>.key
 * 4. VS Code settings (lowest priority)
 */

const fs = require("fs");
const os = require("os");
const path = require("path");
const vscode = require("vscode");

function defaultEnvFolder() {
  if (process.platform === "win32") {
    const appData = process.env.APPDATA || path.join(os.homedir(), "AppData", "Roaming");
    return path.join(appData, "Code", "User", ".env");
  }
  if (process.platform === "darwin") {
    return path.join(os.homedir(), "Library", "Application Support", "Code", "User", ".env");
  }
  const xdgConfig = process.env.XDG_CONFIG_HOME || path.join(os.homedir(), ".config");
  return path.join(xdgConfig, "Code", "User", ".env");
}

// Legacy per-key file directory (override with MOADE_ENV_FOLDER when needed)
const ENV_FOLDER = process.env.MOADE_ENV_FOLDER || defaultEnvFolder();

// Optional consolidated .env file (override with MOADE_DOTENV; defaults to .env inside ENV_FOLDER).
function defaultConsolidatedDotenv() {
  return path.join(ENV_FOLDER, ".env");
}
const CONSOLIDATED_DOTENV = process.env.MOADE_DOTENV || defaultConsolidatedDotenv();

/**
 * API key file names in the .env folder
 */
const API_KEY_FILES = {
  NIH_API_KEY: "nih_api.key",
  NSF_API_KEY: "nsf_api.key",
  GRANTS_GOV_API_KEY: "grants_gov_api.key",
  GOOGLE_BOOKS_API_KEY: "google_books_api.key",
  OPENALEX_EMAIL: "openalex_email.key",
  PROPUBLICA_API_KEY: "propublica_api.key",
  INTERNET_ARCHIVE_ACCESS_KEY: "internet_archive_access.key",
  INTERNET_ARCHIVE_SECRET_KEY: "internet_archive_secret.key",
  ANTHROPIC_API_KEY: "anthropic_api.key",
  CANVAS_ACCESS_TOKEN: "canvas_access_token.key",
  CANVAS_DOMAIN: "canvas_domain.key",
  FEEDLY_ACCESS_TOKEN: "feedly_access_token.key"
};

/**
 * Read an API key from the .env folder (legacy per-key file).
 * @param {string} filename - The filename in the .env folder
 * @returns {string|null} The API key or null if not found
 */
function readKeyFromFile(filename) {
  try {
    const filePath = path.join(ENV_FOLDER, filename);
    if (fs.existsSync(filePath)) {
      const content = fs.readFileSync(filePath, "utf8").trim();
      return content || null;
    }
  } catch (error) {
    console.error(`[Moade] Error reading API key from ${filename}:`, error.message);
  }
  return null;
}

/**
 * Read a value from the consolidated .env file.
 *
 * Handles common .env conventions:
 *   - plain KEY=value
 *   - export KEY=value (Bash-style export prefix; stripped)
 *   - quoted values: KEY="value" or KEY='value' (parsed via JSON.parse for
 *     double-quoted with escapes; falls back to outer-quote stripping)
 *   - inline comments after a value (` #` or `\t#`)
 *   - blank lines and lines starting with # are skipped
 *
 * @param {string} keyName - The environment variable name (e.g., "OPENAI_API_KEY")
 * @returns {string|null} The value or null if not found / not present
 */
function readKeyFromConsolidatedEnv(keyName) {
  if (!CONSOLIDATED_DOTENV) {
    return null;
  }
  try {
    if (!fs.existsSync(CONSOLIDATED_DOTENV)) {
      return null;
    }
    const content = fs.readFileSync(CONSOLIDATED_DOTENV, "utf8");
    for (const raw of content.split(/\r?\n/)) {
      let line = raw.trim();
      if (!line || line.startsWith("#")) {
        continue;
      }
      if (line.startsWith("export ")) {
        line = line.slice("export ".length).trimStart();
      }
      if (!line.startsWith(`${keyName}=`)) {
        continue;
      }
      let value = line.slice(keyName.length + 1).trim();
      if (value.length === 0) {
        return null;
      }
      const first = value[0];
      if (first === '"' || first === "'") {
        if (first === '"') {
          try {
            // JSON.parse handles escapes like "a\nb"; only valid if double-quoted.
            value = JSON.parse(value);
            return value || null;
          } catch {
            /* fall through to manual strip */
          }
        }
        const end = value.lastIndexOf(first);
        value = end > 0 ? value.slice(1, end) : value.slice(1);
      } else {
        // Strip inline comments: " #" or "\t#"
        const m = value.match(/[ \t]#/);
        if (m) {
          value = value.slice(0, m.index).trimEnd();
        }
      }
      return value || null;
    }
  } catch (error) {
    console.error(
      `[Moade] Error reading ${keyName} from consolidated .env:`,
      error.message
    );
  }
  return null;
}

/**
 * Get an API key with fallback priority:
 *   1. Environment variable
 *   2. Consolidated .env file (MOADE_DOTENV or <VS Code User config dir>/.env/.env)
 *   3. Per-key file in .env folder
 *   4. VS Code settings
 *
 * @param {string} keyName - The environment variable name.
 * @param {string} [settingPath] - Optional VS Code setting path.
 * @returns {string|null} The API key or null if not found
 */
function getApiKey(keyName, settingPath = null) {
  // Priority 1: Environment variable
  if (process.env[keyName]) {
    return process.env[keyName];
  }

  // Priority 2: Consolidated .env file
  const fromConsolidated = readKeyFromConsolidatedEnv(keyName);
  if (fromConsolidated) {
    return fromConsolidated;
  }

  // Priority 3: Legacy per-key file (.env folder)
  const filename = API_KEY_FILES[keyName];
  if (filename) {
    const keyFromFile = readKeyFromFile(filename);
    if (keyFromFile) {
      return keyFromFile;
    }
  }

  // Priority 4: VS Code settings
  if (settingPath) {
    const config = vscode.workspace.getConfiguration();
    const keyFromSettings = config.get(settingPath);
    if (keyFromSettings) {
      return keyFromSettings;
    }
  }

  return null;
}

/**
 * Get Grants.gov API key
 * @returns {string|null}
 */
function getGrantsGovApiKey() {
  return getApiKey("GRANTS_GOV_API_KEY", "moade.grants.apiKey");
}

/**
 * Get Google Books API key
 * @returns {string|null}
 */
function getGoogleBooksApiKey() {
  return getApiKey("GOOGLE_BOOKS_API_KEY", "moade.books.apiKey");
}

/**
 * Get OpenAlex email (for polite pool access)
 * @returns {string|null}
 */
function getOpenAlexEmail() {
  return getApiKey("OPENALEX_EMAIL", "moade.openalex.mailto");
}

/**
 * Get ProPublica API key (future-proofing for authenticated endpoints).
 * @returns {string|null}
 */
function getProPublicaApiKey() {
  return getApiKey("PROPUBLICA_API_KEY", "moade.publica.apiKey");
}

/**
 * Get Internet Archive access key
 * @returns {string|null}
 */
function getInternetArchiveAccessKey() {
  return getApiKey("INTERNET_ARCHIVE_ACCESS_KEY", "moade.arch.accessKey");
}

/**
 * Get Internet Archive secret key
 * @returns {string|null}
 */
function getInternetArchiveSecretKey() {
  return getApiKey("INTERNET_ARCHIVE_SECRET_KEY", "moade.arch.secretKey");
}

/**
 * Get Anthropic (Claude) API key for text completion
 * @returns {string|null}
 */
function getAnthropicApiKey() {
  return getApiKey("ANTHROPIC_API_KEY", "moade.anthropic.apiKey");
}

/**
 * Get Canvas LMS access token
 * @returns {string|null}
 */
function getCanvasAccessToken() {
  return getApiKey("CANVAS_ACCESS_TOKEN", "moade.canvas.accessToken");
}

/**
 * Get Canvas LMS domain (e.g. "myschool.instructure.com")
 * @returns {string|null}
 */
function getCanvasDomain() {
  return getApiKey("CANVAS_DOMAIN", "moade.canvas.domain");
}

/**
 * Get Feedly access token
 * @returns {string|null}
 */
function getFeedlyAccessToken() {
  return getApiKey("FEEDLY_ACCESS_TOKEN", "moade.feedly.accessToken");
}

/**
 * Get OpenAI API key
 * @returns {string|null}
 */
function getOpenAIApiKey() {
  return getApiKey("OPENAI_API_KEY", "moade.openai.apiKey");
}

/**
 * Check if .env folder exists and is accessible
 * @returns {boolean}
 */
function isEnvFolderAccessible() {
  try {
    if (!fs.statSync(ENV_FOLDER).isDirectory()) return false;
    fs.accessSync(ENV_FOLDER, fs.constants.R_OK | fs.constants.W_OK);
    return true;
  } catch {
    return false;
  }
}

/**
 * Get the path to the .env folder
 * @returns {string}
 */
function getEnvFolderPath() {
  return ENV_FOLDER;
}

/**
 * List all API key files that exist in the .env folder
 * @returns {Array<{name: string, file: string, exists: boolean}>}
 */
function listApiKeyFiles() {
  const keys = [];
  for (const [name, file] of Object.entries(API_KEY_FILES)) {
    const filePath = path.join(ENV_FOLDER, file);
    keys.push({
      name,
      file,
      path: filePath,
      exists: fs.existsSync(filePath)
    });
  }
  return keys;
}

/**
 * Create the .env folder if it doesn't exist
 * @returns {boolean} True if successful
 */
function ensureEnvFolder() {
  try {
    if (!fs.existsSync(ENV_FOLDER)) {
      fs.mkdirSync(ENV_FOLDER, { recursive: true });
    }
    return true;
  } catch (error) {
    console.error("[Moade] Error creating .env folder:", error.message);
    return false;
  }
}

/**
 * Write an API key to the .env folder
 * @param {string} keyName - The key name.
 * @param {string} value - The API key value
 * @returns {boolean} True if successful
 */
function writeApiKey(keyName, value) {
  try {
    ensureEnvFolder();
    const filename = API_KEY_FILES[keyName];
    if (!filename) {
      console.error(`[Moade] Unknown API key name: ${keyName}`);
      return false;
    }
    const filePath = path.join(ENV_FOLDER, filename);
    fs.writeFileSync(filePath, value.trim(), "utf8");
    return true;
  } catch (error) {
    console.error(`[Moade] Error writing API key ${keyName}:`, error.message);
    return false;
  }
}

module.exports = {
  getApiKey,
  getGrantsGovApiKey,
  getGoogleBooksApiKey,
  getOpenAlexEmail,
  getProPublicaApiKey,
  getInternetArchiveAccessKey,
  getInternetArchiveSecretKey,
  getAnthropicApiKey,
  getCanvasAccessToken,
  getCanvasDomain,
  getFeedlyAccessToken,
  getOpenAIApiKey,
  isEnvFolderAccessible,
  getEnvFolderPath,
  listApiKeyFiles,
  ensureEnvFolder,
  writeApiKey,
  API_KEY_FILES
};
