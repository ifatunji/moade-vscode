#!/usr/bin/env node
"use strict";

/**
 * Distribution Readiness, Containment, & Privacy Regression Gate
 *
 * Ensures `_code/extension/` remains 100% self-contained, free of unrelated
 * umbrella artifacts, free of personal filesystem paths / Zotero IDs / private
 * names, and ready for standalone GitHub distribution.
 */

const assert = require("assert");
const fs = require("fs");
const Module = require("module");
const os = require("os");
const path = require("path");

const ROOT = path.resolve(__dirname, "..");
const SELF_REL = "dev-tests/test-distribution-readiness.js";

// Forbidden paths/entries anywhere inside the extension root
const FORBIDDEN_TOP_LEVEL = new Set([
  "apple-cal-mcp",
  "docker-compose.yml",
  "plan",
  "install.sh",
  "install-completion.sh",
]);

const FORBIDDEN_RELATIVE_PATHS = new Set([
  "scripts/sync-from-meta.js",
  "scripts/wisc_fetch_translator_fractals.py",
  "scripts/test-zotero-auth.sh",
  "src/cursor-health.js",
  "src/cursor-health-core.js",
  "dev-tests/test-cursor-health.js",
]);

// Build sensitive patterns dynamically so this test file itself never embeds raw literals
const FORBIDDEN_CONTENT_PATTERNS = [
  { label: "personal macOS home path", re: new RegExp("/Users/" + "[Ii]fatunji\\b") },
  { label: "personal iCloud Moade path", re: new RegExp("com~apple~CloudDocs/" + "Moade") },
  { label: "personal OneDrive mount", re: new RegExp("OneDrive-" + "UW-Madison") },
  { label: "personal course path", re: new RegExp("271 \\[" + "Health\\]") },
  { label: "personal lab name", re: new RegExp("(?:Ethnoracism|Philosophy) " + "Lab") },
  { label: "personal being/finance folder", re: new RegExp("Ifatunji/" + "(?:being|finance)") },
  { label: "personal Zotero/Canvas numeric IDs", re: new RegExp("\\b(?:1106060|6028311|6078353|6454136|6674112|" + "460849)\\b") },
  { label: "private student/mentee names", re: new RegExp("\\b(?:Randolph " + "Carr|Ashley " + "White|Andrene " + "Wright|Natalie " + "Rivadeneira|Rivadeneria|Jessica " + "Stovall|Natasha " + "Bruner)\\b") },
  { label: "out-of-branch ../meta or ../integrations reference", re: /\.\.\/(?:meta|integrations)\b/ },
  { label: "umbrella _code/meta or _code/integrations path", re: /_code\/(?:meta|integrations|_profile|_agent)\b/ },
  { label: "umbrella sync-from-meta or meta-mcp dependency", re: /\b(?:sync-from-meta|meta-mcp)\b/ },
  { label: "retired moade.cursorHealth command", re: /\bmoade\.cursorHealth\b/ },
];

function walkTree(rootDir) {
  const files = [];
  const dirs = [];
  const visit = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      const rel = path.relative(rootDir, full).split(path.sep).join("/");
      if (entry.name === ".DS_Store") continue;
      if (rel === ".git") continue; // checkout directory or worktree pointer
      assert.notStrictEqual(entry.name, ".git", `No nested .git entry should exist in extension/: ${rel}`);
      if (rel === "node_modules" || rel.startsWith("node_modules/")) continue;
      if (rel === "dist" || rel.startsWith("dist/")) continue;
      if (entry.isDirectory()) {
        dirs.push(rel);
        visit(full);
      } else if (entry.isFile()) {
        files.push(rel);
      }
    }
  };
  visit(rootDir);
  return { files: files.sort(), dirs: dirs.sort() };
}

function verifyContainment(files, dirs) {
  for (const top of fs.readdirSync(ROOT)) {
    assert(
      !FORBIDDEN_TOP_LEVEL.has(top),
      `Unrelated or retired top-level entry must not exist in extension/: ${top}`
    );
    assert(
      !top.endsWith(".vsix"),
      `Built .vsix artifacts belong under gitignored dist/, not root: ${top}`
    );
  }

  for (const d of dirs) {
    const base = path.posix.basename(d);
    assert.notStrictEqual(base, "__pycache__", `Python __pycache__ must not exist in tree: ${d}`);
  }

  for (const rel of files) {
    const base = path.posix.basename(rel);
    assert.notStrictEqual(base, ".DS_Store", `macOS .DS_Store must not exist in tree: ${rel}`);
    assert(!base.endsWith(".pyc"), `Compiled .pyc must not exist in tree: ${rel}`);
    assert(
      !FORBIDDEN_RELATIVE_PATHS.has(rel),
      `Retired/umbrella-coupled file must not exist in extension/: ${rel}`
    );
  }
}

function verifyPrivacyAndSelfContainment(files, rootDir = ROOT) {
  const violations = [];
  for (const rel of files) {
    if (rel === SELF_REL) continue;
    if (rel.endsWith(".png") || rel.endsWith(".ico")) continue;
    const content = fs.readFileSync(path.join(rootDir, rel), "utf8");
    for (const { label, re } of FORBIDDEN_CONTENT_PATTERNS) {
      const m = content.match(re);
      if (m) {
        violations.push(`${rel}: matched ${label} (${JSON.stringify(m[0])})`);
      }
    }
  }
  assert.strictEqual(
    violations.length,
    0,
    `Privacy or self-containment violations detected:\n  - ${violations.join("\n  - ")}`
  );
}

function verifyGitBoundaries() {
  for (const directory of [true, false]) {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), "distribution-test-"));
    try {
      const marker = path.join(root, ".git");
      const source = path.join(root, "src", "ordinary.js");
      fs.mkdirSync(path.dirname(source));
      if (directory) {
        fs.mkdirSync(marker);
        fs.writeFileSync(path.join(marker, "config"), "../" + "meta");
      } else {
        fs.writeFileSync(marker, "gitdir: ../" + "meta");
      }
      fs.writeFileSync(source, "com~apple~CloudDocs/" + "Moade");
      const { files, dirs } = walkTree(root);
      assert.deepStrictEqual(dirs, ["src"]);
      assert.deepStrictEqual(files, ["src/ordinary.js"]);
      assert.throws(() => verifyPrivacyAndSelfContainment(files, root), /ordinary\.js: matched/);

      const nested = path.join(root, "src", ".git");
      if (directory) fs.mkdirSync(nested);
      else fs.writeFileSync(nested, "gitdir: ../fixture");
      assert.throws(() => walkTree(root), /No nested \.git entry .*src\/\.git/);
    } finally {
      fs.rmSync(root, { recursive: true, force: true });
    }
  }
}

function verifyMarkdownRelativeLinks(files) {
  const mdFiles = files.filter((f) => f.endsWith(".md"));
  const linkRe = /\[[^\]]*\]\(([^)#\s]+)(?:#[^)]*)?\)/g;
  const broken = [];

  for (const mdRel of mdFiles) {
    const absMd = path.join(ROOT, mdRel);
    const raw = fs.readFileSync(absMd, "utf8");
    // Strip fenced code blocks before checking links
    const prose = raw.replace(/```[\s\S]*?```/g, "");
    let match;
    while ((match = linkRe.exec(prose)) !== null) {
      const target = match[1];
      if (/^(?:https?:|mailto:|vscode:|command:|file:)/i.test(target)) continue;
      const resolved = path.resolve(path.dirname(absMd), target);
      if (!resolved.startsWith(ROOT + path.sep) && resolved !== ROOT) {
        broken.push(`${mdRel} -> ${target} (escapes extension root)`);
      } else if (!fs.existsSync(resolved)) {
        broken.push(`${mdRel} -> ${target} (missing target)`);
      }
    }
  }

  assert.strictEqual(
    broken.length,
    0,
    `Broken or out-of-branch Markdown links:\n  - ${broken.join("\n  - ")}`
  );
}

function verifyGitignoreTracksScripts() {
  const gitignore = fs.readFileSync(path.join(ROOT, ".gitignore"), "utf8");
  assert(!/^scripts\/zotero\/?$/m.test(gitignore), ".gitignore must not exclude scripts/zotero/");
  assert(!/^scripts\/zot\.py$/m.test(gitignore), ".gitignore must not exclude scripts/zot.py");
  assert(!/^scripts\/inciteful\/?$/m.test(gitignore), ".gitignore must not exclude scripts/inciteful/");
  assert(/^dist\/$/m.test(gitignore), ".gitignore must exclude dist/");
  assert(/^\*\.vsix$/m.test(gitignore), ".gitignore must exclude *.vsix");
}

function verifyManifestAndInstallerHealth() {
  const pkg = JSON.parse(fs.readFileSync(path.join(ROOT, "package.json"), "utf8"));
  assert(pkg.repository && pkg.repository.url, "package.json must declare repository.url");
  assert(pkg.homepage, "package.json must declare homepage");
  assert(pkg.bugs && pkg.bugs.url, "package.json must declare bugs.url");
  assert(!pkg.scripts.pretest, "package.json must not require pretest sync-from-meta");
  assert(!pkg.scripts["prepackage:vsix"], "package.json must not require prepackage:vsix sync-from-meta");

  // Stub vscode to exercise src/installer.js health checks
  const origLoad = Module._load;
  Module._load = function (req, parent, isMain) {
    if (req === "vscode") {
      return {
        env: { appName: "Visual Studio Code" },
        window: {
          createOutputChannel: () => ({ clear() {}, show() {}, append() {}, appendLine() {} }),
          showInformationMessage: () => Promise.resolve(),
          showWarningMessage: () => Promise.resolve(),
          showErrorMessage: () => Promise.resolve(),
        },
        workspace: { getConfiguration: () => ({ get: (_k, d) => d }) },
        commands: { executeCommand: () => Promise.resolve() },
      };
    }
    return origLoad.call(this, req, parent, isMain);
  };

  try {
    const installer = require(path.join(ROOT, "src", "installer"));
    const healthyReport = installer.inspectInstallationHealth({
      appName: "Visual Studio Code",
      extensionPath: ROOT,
    });
    assert.strictEqual(healthyReport.healthy, true, `Expected healthy report: ${JSON.stringify(healthyReport.checks)}`);

    const missingDepsReport = installer.inspectInstallationHealth({
      appName: "Visual Studio Code",
      extensionPath: ROOT,
      exists: (p) => !String(p).includes("node_modules") && fs.existsSync(p),
    });
    assert.strictEqual(missingDepsReport.healthy, false, "Missing node_modules must mark installation check unhealthy");
  } finally {
    Module._load = origLoad;
  }
}

function main() {
  verifyGitBoundaries();
  console.log("[test] Starting distribution readiness, containment, and privacy checks...");
  const { files, dirs } = walkTree(ROOT);
  verifyContainment(files, dirs);
  console.log("  OK: zero unrelated umbrella files, .DS_Store, __pycache__, or nested .git");
  verifyPrivacyAndSelfContainment(files);
  console.log("  OK: zero personal home paths, Zotero/Canvas IDs, private names, or ../meta couplings");
  verifyMarkdownRelativeLinks(files);
  console.log("  OK: all Markdown relative links resolve inside extension/");
  verifyGitignoreTracksScripts();
  console.log("  OK: .gitignore tracks bundled scripts/ and ignores dist/ and *.vsix");
  verifyManifestAndInstallerHealth();
  console.log("  OK: package.json GitHub metadata and installer health checks verified");
  console.log("[test] PASS: distribution readiness suite completed successfully.");
}

main();
