#!/usr/bin/env node
"use strict";

/**
 * Moade VSIX Builder
 *
 * Modes:
 *   node scripts/build-vsix.js                  -> dist/moade-<ver>.vsix (lean cross-platform default)
 *   node scripts/build-vsix.js --selfcontained  -> dist/moade-<ver>-selfcontained.vsix (embeds host Python site-packages)
 *   node scripts/build-vsix.js --no-validate    -> skip headless `code --install-extension` smoke check
 *   node scripts/build-vsix.js --output <path>  -> write VSIX to explicit path
 */

const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawnSync } = require("child_process");

const ROOT = path.resolve(__dirname, "..");
const PACKAGE_JSON_PATH = path.join(ROOT, "package.json");
const pkg = JSON.parse(fs.readFileSync(PACKAGE_JSON_PATH, "utf8"));

const ARGV = process.argv.slice(2);
const SELFCONTAINED = ARGV.includes("--selfcontained");
const SKIP_VALIDATE = ARGV.includes("--no-validate");

function readOutputFlag(argv) {
  const idx = argv.indexOf("--output");
  if (idx >= 0 && argv[idx + 1]) {
    return path.resolve(argv[idx + 1]);
  }
  const eq = argv.find((a) => a.startsWith("--output="));
  if (eq) {
    return path.resolve(eq.slice("--output=".length));
  }
  const defaultName = SELFCONTAINED
    ? `${pkg.name}-${pkg.version}-selfcontained.vsix`
    : `${pkg.name}-${pkg.version}.vsix`;
  return path.join(ROOT, "dist", defaultName);
}

const OUTPUT_FILE = readOutputFlag(ARGV);
const TEMP_ROOT = fs.mkdtempSync(path.join(os.tmpdir(), "moade-vsix-"));
const STAGING_ROOT = path.join(TEMP_ROOT, "package");
const EXTENSION_ROOT = path.join(STAGING_ROOT, "extension");
const BUNDLED_PYTHON_ROOT = path.join(EXTENSION_ROOT, "python-runtime", "site-packages");
const BUNDLED_REQUIREMENTS = path.join(ROOT, "requirements.vscode.txt");

const ROOT_FILES = [
  "CHANGELOG.md",
  "LICENSE",
  "README.md",
  "extension.js",
  "language-configuration.json",
  "package-lock.json",
  "package.json",
  "requirements.vscode.txt",
];

const ROOT_DIRECTORIES = [
  "images",
  "scripts",
  "snippets",
  "src",
  "syntaxes",
];

const NODE_MODULE_PRUNE_DIRS = new Set([
  ".github",
  ".history",
  "@types",
  "undici-types",
  "src",
  "test",
  "tests",
  "__tests__",
]);

const BUILD_AND_TEST_SCRIPTS = new Set([
  "scripts/build-vsix.js",
  "scripts/setup-python.js",
  "scripts/nih/test_nih.py",
  "scripts/canvas_lms/README.md",
  "scripts/canvas_lms/example.py",
  "scripts/canvas_lms/requirements.txt",
  "scripts/canvas_lms/test_canvas.py",
  "scripts/canvas_lms/test_export.py",
]);

const PYTHON_IMPORT_CHECKS = [
  "requests",
  "urllib3",
  "bs4",
  "markdownify",
  "yaml",
  "bibtexparser",
  "dotenv",
  "pyzotero",
  "feedparser",
  "httpx",
  "pydantic",
  "pydantic_core",
  "pypdf",
  "rich",
  "tenacity",
  "whenever",
  "box_sdk_gen",
];

function log(message) {
  process.stdout.write(`${message}\n`);
}

function normalize(relativePath) {
  return relativePath.split(path.sep).join("/");
}

function ensureDir(dirPath) {
  fs.mkdirSync(dirPath, { recursive: true });
}

function removePath(targetPath) {
  fs.rmSync(targetPath, { recursive: true, force: true });
}

function copyFile(srcPath, destPath) {
  ensureDir(path.dirname(destPath));
  fs.copyFileSync(srcPath, destPath);
}

function isPrunableNodeModuleEntry(base, isDirectory) {
  if (isDirectory && NODE_MODULE_PRUNE_DIRS.has(base)) {
    return true;
  }
  if (!isDirectory) {
    if (
      base === ".package-lock.json" ||
      base.endsWith("package-lock.json") ||
      base.endsWith(".d.ts") ||
      base.endsWith(".d.mts") ||
      base.endsWith(".d.cts") ||
      base.endsWith(".map") ||
      base.endsWith(".md") ||
      base.endsWith(".ts") ||
      /^README/i.test(base) ||
      /^CHANGELOG/i.test(base)
    ) {
      return true;
    }
  }
  return false;
}

function shouldSkip(relativePath, isDirectory) {
  const rel = normalize(relativePath);
  const base = path.posix.basename(rel);
  const parts = rel.split("/");

  if (!rel || rel === ".") {
    return false;
  }

  if (
    base === ".DS_Store" ||
    base.startsWith("._") ||
    base === ".env" ||
    base === ".env.local" ||
    base === ".git" ||
    base === ".github" ||
    base === ".pytest_cache" ||
    base === ".ruff_cache" ||
    base === ".venv" ||
    base === ".vscode" ||
    base === ".vscode-test" ||
    base === "__pycache__" ||
    base.endsWith(".local") ||
    base.endsWith(".log") ||
    base.endsWith(".pyc")
  ) {
    return true;
  }

  if (parts.includes("_stale_backup")) {
    return true;
  }

  if (
    rel.startsWith("dev-tests/") ||
    rel.startsWith("dist/") ||
    rel.startsWith("out/")
  ) {
    return true;
  }

  if (BUILD_AND_TEST_SCRIPTS.has(rel)) {
    return true;
  }

  if (rel.startsWith("scripts/canvas_lms/") && parts.includes("examples")) {
    return true;
  }

  if (rel.startsWith("node_modules/") && isPrunableNodeModuleEntry(base, isDirectory)) {
    return true;
  }

  return false;
}

function copyTree(srcPath, destPath, relativePrefix = "") {
  const entries = fs.readdirSync(srcPath, { withFileTypes: true });
  ensureDir(destPath);

  for (const entry of entries) {
    const nextRelative = relativePrefix ? path.join(relativePrefix, entry.name) : entry.name;
    if (shouldSkip(nextRelative, entry.isDirectory())) {
      continue;
    }

    const srcEntry = path.join(srcPath, entry.name);
    const destEntry = path.join(destPath, entry.name);

    if (entry.isDirectory()) {
      copyTree(srcEntry, destEntry, nextRelative);
    } else if (entry.isFile()) {
      copyFile(srcEntry, destEntry);
    }
  }
}

function pruneNodeModulesTree(dirPath) {
  if (!fs.existsSync(dirPath)) return;
  for (const entry of fs.readdirSync(dirPath, { withFileTypes: true })) {
    const fullPath = path.join(dirPath, entry.name);
    if (isPrunableNodeModuleEntry(entry.name, entry.isDirectory())) {
      removePath(fullPath);
      continue;
    }
    if (entry.isDirectory()) {
      pruneNodeModulesTree(fullPath);
    }
  }
}

function runOrThrow(command, args, options = {}) {
  const result = spawnSync(command, args, {
    stdio: "inherit",
    ...options,
  });

  if (result.status !== 0) {
    throw new Error(`${command} ${args.join(" ")} failed with exit code ${result.status}`);
  }
}

function hasRuntimeNodeDependencies() {
  return Boolean(pkg.dependencies && Object.keys(pkg.dependencies).length > 0);
}

function bundleNodeRuntime() {
  if (!hasRuntimeNodeDependencies()) {
    return;
  }

  log("Bundling Node runtime dependencies into the VSIX...");
  runOrThrow("npm", [
    "ci",
    "--omit=dev",
    "--ignore-scripts",
    "--no-audit",
    "--no-fund",
  ], {
    cwd: EXTENSION_ROOT,
  });

  pruneNodeModulesTree(path.join(EXTENSION_ROOT, "node_modules"));
  removePath(path.join(EXTENSION_ROOT, "package-lock.json"));
}

function verifyNodeRuntime() {
  if (!hasRuntimeNodeDependencies()) {
    return;
  }

  const checkScript = `
const modules = ${JSON.stringify(Object.keys(pkg.dependencies || {}))};
const missing = modules.filter((name) => {
  try {
    require.resolve(name);
    return false;
  } catch {
    return true;
  }
});
if (missing.length) {
  throw new Error("Missing bundled Node modules: " + missing.join(", "));
}
console.log("bundled-node-runtime-ok");
`;

  runOrThrow("node", ["-e", checkScript], { cwd: EXTENSION_ROOT });
}

function bundlePythonRuntime() {
  ensureDir(BUNDLED_PYTHON_ROOT);
  log("Bundling platform-specific Python site-packages into the VSIX (--selfcontained)...");
  runOrThrow("python3", [
    "-m",
    "pip",
    "install",
    "--disable-pip-version-check",
    "--no-input",
    "--upgrade",
    "--target",
    BUNDLED_PYTHON_ROOT,
    "-r",
    BUNDLED_REQUIREMENTS,
  ]);
  // Strip __pycache__ and .pyc inside bundled site-packages
  const stripPycache = (dir) => {
    if (!fs.existsSync(dir)) return;
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        if (entry.name === "__pycache__") removePath(full);
        else stripPycache(full);
      } else if (entry.name.endsWith(".pyc")) {
        removePath(full);
      }
    }
  };
  stripPycache(BUNDLED_PYTHON_ROOT);
}

function verifyPythonRuntime() {
  const checkScript = `
import importlib.util
modules = ${JSON.stringify(PYTHON_IMPORT_CHECKS)}
missing = [name for name in modules if importlib.util.find_spec(name) is None]
if missing:
    raise SystemExit("Missing bundled Python modules: " + ", ".join(missing))
print("bundled-python-runtime-ok")
`;

  const env = {
    ...process.env,
    PYTHONPATH: [BUNDLED_PYTHON_ROOT, process.env.PYTHONPATH || ""]
      .filter(Boolean)
      .join(path.delimiter),
  };

  runOrThrow("python3", ["-c", checkScript], { env });
}

function xmlEscape(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/"/g, "&quot;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function buildVsixManifest() {
  const identity = `${pkg.publisher}.${pkg.name}`;
  const categories = Array.isArray(pkg.categories) ? pkg.categories.join(",") : "";
  const tags = Array.isArray(pkg.keywords) ? pkg.keywords.join(",") : "";
  const engine = pkg.engines && pkg.engines.vscode ? pkg.engines.vscode : "*";
  const executesCode = pkg.main ? "true" : "false";
  const hasIcon = Boolean(pkg.icon && fs.existsSync(path.join(ROOT, pkg.icon)));

  const assets = [
    '<Asset Type="Microsoft.VisualStudio.Code.Manifest" d:Source="File" Path="extension/package.json" Addressable="true" />',
    '<Asset Type="Microsoft.VisualStudio.Code.Extension" d:Source="File" Path="extension" />',
  ];

  if (fs.existsSync(path.join(ROOT, "README.md"))) {
    assets.push('<Asset Type="Microsoft.VisualStudio.Services.Content.Details" d:Source="File" Path="extension/README.md" Addressable="true" />');
  }
  if (fs.existsSync(path.join(ROOT, "CHANGELOG.md"))) {
    assets.push('<Asset Type="Microsoft.VisualStudio.Services.Content.Changelog" d:Source="File" Path="extension/CHANGELOG.md" Addressable="true" />');
  }
  if (fs.existsSync(path.join(ROOT, "LICENSE"))) {
    assets.push('<Asset Type="Microsoft.VisualStudio.Services.Content.License" d:Source="File" Path="extension/LICENSE" Addressable="true" />');
  }
  if (hasIcon) {
    assets.push(`<Asset Type="Microsoft.VisualStudio.Services.Icons.Default" d:Source="File" Path="extension/${xmlEscape(normalize(pkg.icon))}" Addressable="true" />`);
  }

  const properties = [
    `<Property Id="Microsoft.VisualStudio.Code.Engine" Value="${xmlEscape(engine)}" />`,
    `<Property Id="Microsoft.VisualStudio.Code.ExecutesCode" Value="${executesCode}" />`,
  ];

  const repoUrl = pkg.repository && (typeof pkg.repository === "string" ? pkg.repository : pkg.repository.url);
  if (repoUrl) {
    properties.push(`<Property Id="Microsoft.VisualStudio.Services.Links.Source" Value="${xmlEscape(repoUrl.replace(/^git\+/, "").replace(/\.git$/, ""))}" />`);
  }
  if (pkg.bugs && pkg.bugs.url) {
    properties.push(`<Property Id="Microsoft.VisualStudio.Services.Links.BugReports" Value="${xmlEscape(pkg.bugs.url)}" />`);
  }

  return `<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">
  <Metadata>
    <Identity Language="en-US" Id="${xmlEscape(identity)}" Version="${xmlEscape(pkg.version)}" Publisher="${xmlEscape(pkg.publisher)}" />
    <DisplayName>${xmlEscape(pkg.displayName || pkg.name)}</DisplayName>
    <Description xml:space="preserve">${xmlEscape(pkg.description || "")}</Description>
    <Tags>${xmlEscape(tags)}</Tags>
    <Categories>${xmlEscape(categories)}</Categories>
    <Properties>
      ${properties.join("\n      ")}
    </Properties>
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Code" Version="${xmlEscape(engine)}" />
  </Installation>
  <Dependencies />
  <Assets>
    ${assets.join("\n    ")}
  </Assets>
</PackageManifest>
`;
}

function contentTypeForExtension(extension) {
  const lookup = {
    ".bin": "application/octet-stream",
    ".code-snippets": "application/json",
    ".css": "text/css",
    ".dylib": "application/octet-stream",
    ".gif": "image/gif",
    ".html": "text/html",
    ".ico": "image/x-icon",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".js": "application/javascript",
    ".json": "application/json",
    ".log": "text/plain",
    ".md": "text/markdown",
    ".node": "application/octet-stream",
    ".pem": "application/x-pem-file",
    ".png": "image/png",
    ".py": "text/x-python",
    ".pyi": "text/x-python",
    ".rst": "text/plain",
    ".so": "application/octet-stream",
    ".svg": "image/svg+xml",
    ".txt": "text/plain",
    ".xml": "application/xml",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
  };

  return lookup[extension.toLowerCase()] || "application/octet-stream";
}

function walkFiles(rootPath, relativePrefix = "") {
  const files = [];
  const entries = fs.readdirSync(rootPath, { withFileTypes: true });
  for (const entry of entries) {
    const nextRelative = relativePrefix ? path.join(relativePrefix, entry.name) : entry.name;
    const absolutePath = path.join(rootPath, entry.name);
    if (entry.isDirectory()) {
      files.push(...walkFiles(absolutePath, nextRelative));
    } else if (entry.isFile()) {
      files.push(normalize(nextRelative));
    }
  }
  return files;
}

function buildContentTypesXml() {
  const files = walkFiles(STAGING_ROOT);
  const defaults = new Map();
  const overrides = [];

  for (const relFile of files) {
    const extension = path.extname(relFile);
    if (!extension) {
      overrides.push(
        `<Override PartName="/${xmlEscape(relFile)}" ContentType="text/plain" />`
      );
      continue;
    }

    if (!defaults.has(extension)) {
      defaults.set(extension, contentTypeForExtension(extension));
    }
  }

  defaults.set(".vsixmanifest", "text/xml");

  const defaultEntries = [...defaults.entries()]
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([extension, contentType]) => {
      const cleaned = extension.startsWith(".") ? extension.slice(1) : extension;
      return `<Default Extension="${xmlEscape(cleaned)}" ContentType="${xmlEscape(contentType)}" />`;
    });

  return `<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  ${defaultEntries.join("\n  ")}
  ${overrides.join("\n  ")}
</Types>
`;
}

function stageExtension() {
  ensureDir(EXTENSION_ROOT);

  for (const relativeFile of ROOT_FILES) {
    const srcFile = path.join(ROOT, relativeFile);
    if (fs.existsSync(srcFile)) {
      copyFile(srcFile, path.join(EXTENSION_ROOT, relativeFile));
    }
  }

  for (const relativeDir of ROOT_DIRECTORIES) {
    const srcDir = path.join(ROOT, relativeDir);
    if (fs.existsSync(srcDir)) {
      copyTree(srcDir, path.join(EXTENSION_ROOT, relativeDir), relativeDir);
    }
  }
}

function writeVsixMetadata() {
  fs.writeFileSync(path.join(STAGING_ROOT, "extension.vsixmanifest"), buildVsixManifest(), "utf8");
  fs.writeFileSync(path.join(STAGING_ROOT, "[Content_Types].xml"), buildContentTypesXml(), "utf8");
}

function createVsixArchive() {
  ensureDir(path.dirname(OUTPUT_FILE));
  removePath(OUTPUT_FILE);
  if (process.platform === "win32") {
    const psCmd = `Compress-Archive -Path * -DestinationPath '${OUTPUT_FILE.replace(/'/g, "''")}' -Force`;
    runOrThrow("powershell", ["-NoProfile", "-Command", psCmd], { cwd: STAGING_ROOT });
  } else {
    runOrThrow("zip", ["-X", "-q", "-r", OUTPUT_FILE, "."], { cwd: STAGING_ROOT });
  }
}

function validateVsixInstall() {
  if (SKIP_VALIDATE) {
    log("Skipping VS Code install validation (--no-validate).");
    return;
  }

  let codePath = "";
  if (process.platform !== "win32") {
    const codeBinary = spawnSync("bash", ["-lc", "command -v code"], { encoding: "utf8" });
    codePath = (codeBinary.stdout || "").trim();
    if (!codePath && fs.existsSync("/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code")) {
      codePath = "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code";
    }
  }
  if (!codePath) {
    log("Skipping VS Code install validation because the `code` CLI is not available.");
    return;
  }

  const validationRoot = fs.mkdtempSync(path.join(os.tmpdir(), "moade-vsix-validate-"));
  const extensionsDir = path.join(validationRoot, "extensions");
  const userDataDir = path.join(validationRoot, "userdata");
  ensureDir(extensionsDir);
  ensureDir(userDataDir);

  try {
    runOrThrow(codePath, [
      "--extensions-dir",
      extensionsDir,
      "--user-data-dir",
      userDataDir,
      "--install-extension",
      OUTPUT_FILE,
      "--force",
    ]);

    const listResult = spawnSync(codePath, [
      "--extensions-dir",
      extensionsDir,
      "--list-extensions",
      "--show-versions",
    ], { encoding: "utf8" });

    const expected = `${pkg.publisher}.${pkg.name}@${pkg.version}`.toLowerCase();
    if (listResult.status !== 0 || !(listResult.stdout || "").toLowerCase().includes(expected)) {
      throw new Error("VS Code did not report the packaged extension after install validation.");
    }
  } finally {
    removePath(validationRoot);
  }
}

function main() {
  try {
    const modeLabel = SELFCONTAINED ? "self-contained (host Python wheels)" : "portable cross-platform";
    log(`Building ${modeLabel} VSIX: ${path.basename(OUTPUT_FILE)}`);
    stageExtension();
    bundleNodeRuntime();
    verifyNodeRuntime();
    if (SELFCONTAINED) {
      bundlePythonRuntime();
      verifyPythonRuntime();
    }
    writeVsixMetadata();
    createVsixArchive();
    validateVsixInstall();
    log(`Created ${OUTPUT_FILE}`);
  } finally {
    removePath(TEMP_ROOT);
  }
}

main();
