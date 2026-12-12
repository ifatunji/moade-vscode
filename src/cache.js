"use strict";

const path = require("path");
const vscode = require("vscode");
const {
  TEXT_FILE_EXTENSIONS,
  DEFAULT_EXCLUDE_GLOB,
  LABEL_REGEX
} = require("./config");

function createWorkspaceCache() {
  return {
    dirty: true,
    data: null,
    promise: null,
    pendingPaths: new Set(),
    fullRebuild: true
  };
}

const workspaceCache = {
  bib: createWorkspaceCache(),
  labels: createWorkspaceCache(),
  terminology: createWorkspaceCache()
};

const pendingDiagnosticTimers = new Map();

function allWorkspaceCaches() {
  return [workspaceCache.bib, workspaceCache.labels, workspaceCache.terminology];
}

function normalizeFilePath(filePath) {
  if (!filePath) return "";
  return path.normalize(String(filePath));
}

function documentCacheKey(documentOrUri) {
  const uri = documentOrUri && (documentOrUri.uri || documentOrUri);
  if (uri && uri.fsPath) return normalizeFilePath(uri.fsPath);
  if (uri && typeof uri.toString === "function") return uri.toString();
  return String(uri || "");
}

function uriForFilePath(filePath) {
  if (vscode.Uri && typeof vscode.Uri.file === "function") return vscode.Uri.file(filePath);
  return {
    fsPath: filePath,
    toString() { return `file://${filePath}`; }
  };
}

function markCachePathDirty(cache, filePath) {
  cache.dirty = true;
  if (!cache.data || !filePath) {
    cache.fullRebuild = true;
    return;
  }
  cache.pendingPaths.add(normalizeFilePath(filePath));
}

function invalidateCachesForPath(filePath) {
  const ext = path.extname(filePath || "").toLowerCase();
  if (ext === ".bib" || ext === ".bibtex") {
    markCachePathDirty(workspaceCache.bib, filePath);
  }
  if (TEXT_FILE_EXTENSIONS.has(ext)) {
    markCachePathDirty(workspaceCache.labels, filePath);
    markCachePathDirty(workspaceCache.terminology, filePath);
  }
}

function clearCachePromises() {
  // Kept for callers that historically cleared a stale promise after save.
  // Do not discard an in-flight build: that used to let the next diagnostic
  // start a second full workspace scan while the first was still reading.
  // `ensureWorkspaceIndex` observes `dirty` and performs the latest pending
  // update before its shared promise resolves.
}

function markAllDirty() {
  for (const cache of allWorkspaceCaches()) {
    cache.dirty = true;
    cache.fullRebuild = true;
    cache.pendingPaths.clear();
  }
  clearCachePromises();
}

function uniqueUris(uris) {
  const seen = new Set();
  return uris.filter((uri) => {
    if (!uri || seen.has(uri.toString())) return false;
    seen.add(uri.toString());
    return true;
  });
}

async function listWorkspaceFilesByExtensions(extensions) {
  const groups = await Promise.all(
    extensions.map((ext) => vscode.workspace.findFiles(`**/*${ext}`, DEFAULT_EXCLUDE_GLOB))
  );
  return uniqueUris(groups.flat());
}

async function openWorkspaceDocumentsByExtensions(extensions) {
  const uris = await listWorkspaceFilesByExtensions(extensions);
  const documents = [];
  for (const uri of uris) {
    try {
      documents.push(await vscode.workspace.openTextDocument(uri));
    } catch (err) {
      // A file can disappear after findFiles returns (for example, a Git
      // checkout or rename). Skipping it mirrors VS Code's live workspace
      // state and avoids failing every editor diagnostic for one stale URI.
      console.warn("[moade] skipped unreadable workspace file", uri.toString(), err);
    }
  }
  return documents;
}

async function ensureWorkspaceIndex(cache, buildFull, updatePaths) {
  if (!cache.dirty && cache.data) return cache.data;
  if (cache.promise) return cache.promise;

  cache.promise = (async () => {
    try {
      while (cache.dirty || !cache.data) {
        const useIncrementalUpdate = !!cache.data && !cache.fullRebuild && cache.pendingPaths.size > 0;
        const pendingPaths = [...cache.pendingPaths];

        // Capture and clear this generation before awaiting I/O. If another
        // save arrives meanwhile, it marks the cache dirty again and this
        // loop processes the newer generation before publishing a result.
        cache.dirty = false;
        cache.fullRebuild = false;
        cache.pendingPaths.clear();

        const nextData = useIncrementalUpdate
          ? await updatePaths(cache.data, pendingPaths)
          : await buildFull();

        if (cache.dirty) continue;
        cache.data = nextData;
      }
      return cache.data;
    } catch (err) {
      // A transient workspace read must remain retryable rather than making
      // the last successful index look current after a rejected build.
      cache.dirty = true;
      throw err;
    } finally {
      cache.promise = null;
    }
  })();

  return cache.promise;
}

function parseBibEntries(document) {
  const text = document.getText();
  const regex = /@\s*([A-Za-z]+)\s*\{\s*([^,\s]+)\s*,/g;
  const entries = [];
  let match;
  while ((match = regex.exec(text)) !== null) {
    const key = (match[2] || "").trim();
    if (!key) continue;
    const keyOffset = match.index + match[0].indexOf(key);
    entries.push({
      key,
      type: match[1] || "entry",
      location: new vscode.Location(
        document.uri,
        new vscode.Range(document.positionAt(keyOffset), document.positionAt(keyOffset + key.length))
      )
    });
  }
  return entries;
}

function buildBibIndex(fileEntries) {
  const byKey = new Map();
  const duplicates = new Map();
  for (const entries of fileEntries.values()) {
    for (const entry of entries) {
      if (!byKey.has(entry.key)) {
        byKey.set(entry.key, [entry]);
      } else {
        byKey.get(entry.key).push(entry);
        duplicates.set(entry.key, byKey.get(entry.key));
      }
    }
  }
  return {
    byKey,
    keys: new Set(byKey.keys()),
    duplicates,
    fileCount: fileEntries.size,
    fileEntries
  };
}

async function buildBibIndexFromWorkspace() {
  const fileEntries = new Map();
  for (const document of await openWorkspaceDocumentsByExtensions([".bib", ".bibtex"])) {
    fileEntries.set(documentCacheKey(document), parseBibEntries(document));
  }
  return buildBibIndex(fileEntries);
}

async function updateBibIndexForPaths(previous, filePaths) {
  if (!previous.fileEntries) return buildBibIndexFromWorkspace();
  const fileEntries = new Map(previous.fileEntries);
  for (const filePath of filePaths) {
    const normalizedPath = normalizeFilePath(filePath);
    fileEntries.delete(normalizedPath);
    try {
      const document = await vscode.workspace.openTextDocument(uriForFilePath(filePath));
      fileEntries.set(documentCacheKey(document), parseBibEntries(document));
    } catch (err) {
      // A removed bibliography file is represented by its absence from the
      // next index, which is the only update required for this path.
    }
  }
  return buildBibIndex(fileEntries);
}

async function getWorkspaceBibIndex() {
  return ensureWorkspaceIndex(workspaceCache.bib, buildBibIndexFromWorkspace, updateBibIndexForPaths);
}

function parseLabelsFromDocument(document) {
  const text = document.getText();
  const labels = [];
  LABEL_REGEX.lastIndex = 0;
  let match;
  while ((match = LABEL_REGEX.exec(text)) !== null) {
    const label = (match[1] || "").trim();
    if (!label) continue;
    const offset = match.index + match[0].indexOf(label);
    labels.push({
      label,
      location: new vscode.Location(
        document.uri,
        new vscode.Range(document.positionAt(offset), document.positionAt(offset + label.length))
      )
    });
  }
  return labels;
}

function buildLabelIndex(fileEntries) {
  const byLabel = new Map();
  for (const labels of fileEntries.values()) {
    for (const item of labels) {
      if (!byLabel.has(item.label)) byLabel.set(item.label, [item.location]);
      else byLabel.get(item.label).push(item.location);
    }
  }
  const duplicates = new Map([...byLabel.entries()].filter(([, locs]) => locs.length > 1));
  return { byLabel, duplicates, fileEntries };
}

async function buildLabelIndexFromWorkspace() {
  const fileEntries = new Map();
  for (const document of await openWorkspaceDocumentsByExtensions([".tex", ".md", ".moade", ".mtex", ".mmd"])) {
    fileEntries.set(documentCacheKey(document), parseLabelsFromDocument(document));
  }
  return buildLabelIndex(fileEntries);
}

async function updateLabelIndexForPaths(previous, filePaths) {
  if (!previous.fileEntries) return buildLabelIndexFromWorkspace();
  const fileEntries = new Map(previous.fileEntries);
  for (const filePath of filePaths) {
    const normalizedPath = normalizeFilePath(filePath);
    fileEntries.delete(normalizedPath);
    try {
      const document = await vscode.workspace.openTextDocument(uriForFilePath(filePath));
      fileEntries.set(documentCacheKey(document), parseLabelsFromDocument(document));
    } catch (err) {
      // Deleted documents simply stop contributing labels.
    }
  }
  return buildLabelIndex(fileEntries);
}

async function getWorkspaceLabelIndex() {
  return ensureWorkspaceIndex(workspaceCache.labels, buildLabelIndexFromWorkspace, updateLabelIndexForPaths);
}

function extractTerminologyVariantsFromText(text) {
  const variants = new Map();
  const regex = /\b([A-Za-z]{4,})([-\s])([A-Za-z]{4,})\b/g;
  let match;
  while ((match = regex.exec(text)) !== null) {
    const surface = `${match[1]}${match[2]}${match[3]}`;
    const canonical = `${match[1]}${match[3]}`.toLowerCase();
    if (!variants.has(canonical)) variants.set(canonical, new Map());
    const fc = variants.get(canonical);
    const norm = surface.toLowerCase();
    fc.set(norm, (fc.get(norm) || 0) + 1);
  }
  return variants;
}

function buildTerminologyIndex(fileEntries) {
  const byCanonical = new Map();
  for (const variants of fileEntries.values()) {
    for (const [canonical, formCounts] of variants.entries()) {
      if (!byCanonical.has(canonical)) byCanonical.set(canonical, new Map());
      const workspaceForms = byCanonical.get(canonical);
      for (const [form, count] of formCounts.entries()) {
        workspaceForms.set(form, (workspaceForms.get(form) || 0) + count);
      }
    }
  }
  const preferredByCanonical = new Map();
  for (const [canonical, formCounts] of byCanonical.entries()) {
    const sorted = [...formCounts.entries()].sort((a, b) => b[1] - a[1]);
    preferredByCanonical.set(canonical, sorted[0] ? sorted[0][0] : null);
  }
  return { byCanonical, preferredByCanonical, fileEntries };
}

async function buildTerminologyIndexFromWorkspace() {
  const fileEntries = new Map();
  for (const document of await openWorkspaceDocumentsByExtensions([".tex", ".md", ".moade", ".mtex", ".mmd", ".txt"])) {
    fileEntries.set(documentCacheKey(document), extractTerminologyVariantsFromText(document.getText()));
  }
  return buildTerminologyIndex(fileEntries);
}

async function updateTerminologyIndexForPaths(previous, filePaths) {
  if (!previous.fileEntries) return buildTerminologyIndexFromWorkspace();
  const fileEntries = new Map(previous.fileEntries);
  for (const filePath of filePaths) {
    const normalizedPath = normalizeFilePath(filePath);
    fileEntries.delete(normalizedPath);
    try {
      const document = await vscode.workspace.openTextDocument(uriForFilePath(filePath));
      fileEntries.set(documentCacheKey(document), extractTerminologyVariantsFromText(document.getText()));
    } catch (err) {
      // Deleted documents simply stop contributing terminology forms.
    }
  }
  return buildTerminologyIndex(fileEntries);
}

async function getWorkspaceTerminologyIndex() {
  return ensureWorkspaceIndex(
    workspaceCache.terminology,
    buildTerminologyIndexFromWorkspace,
    updateTerminologyIndexForPaths
  );
}

module.exports = {
  workspaceCache,
  pendingDiagnosticTimers,
  invalidateCachesForPath,
  clearCachePromises,
  markAllDirty,
  listWorkspaceFilesByExtensions,
  getWorkspaceBibIndex,
  getWorkspaceLabelIndex,
  getWorkspaceTerminologyIndex,
  extractTerminologyVariantsFromText
};
