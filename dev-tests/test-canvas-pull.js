#!/usr/bin/env node
"use strict";

/**
 * Smoke test for src/canvas-pull-client.js.
 *
 * Stubs the `vscode` module so the client can be required outside the
 * extension host, then drives a real `pullCourse` against canvas.wisc.edu
 * and asserts the on-disk artifacts. Run via `npm test` or directly.
 *
 * Requires Canvas credentials in the Moade .env folder:
 *   canvas_domain.key
 *   canvas_access_token.key
 *
 * Require the target course via CANVAS_TEST_COURSE_ID when running live.
 */

const Module = require("module");
const fs = require("fs");
const path = require("path");

const COURSE_ID = parseInt(process.env.CANVAS_TEST_COURSE_ID || "0", 10);
if (!COURSE_ID) {
  console.error("Set CANVAS_TEST_COURSE_ID=<course_id> when running live Canvas pull tests.");
  process.exit(1);
}
const DEST_ROOT = "/tmp/canvas-pull-jstest";

const vscodeStub = {
  workspace: {
    getConfiguration() {
      return { get: (_key, fallback) => fallback };
    },
  },
};

const originalLoad = Module._load;
Module._load = function patchedLoad(request, parent, isMain) {
  if (request === "vscode") return vscodeStub;
  return originalLoad.call(this, request, parent, isMain);
};

const { pullCourse } = require(path.resolve(__dirname, "..", "src", "canvas-pull-client"));

function assert(condition, message) {
  if (!condition) {
    throw new Error(`Assertion failed: ${message}`);
  }
}

function rimraf(target) {
  fs.rmSync(target, { recursive: true, force: true });
}

async function pullOnce(label) {
  console.log(`[test] ${label}: pullCourse(course_id=${COURSE_ID}, dest=${DEST_ROOT}, include_pages=false)`);
  const started = Date.now();
  const result = await pullCourse({
    courseId: COURSE_ID,
    dest: DEST_ROOT,
    includePages: false,
    timeout: 180_000,
  });
  console.log(`[test] ${label}: returned in ${Date.now() - started} ms`);
  return result;
}

async function run() {
  rimraf(DEST_ROOT);

  const result = await pullOnce("first pull");

  assert(result && typeof result === "object", "result is an object");
  assert(result.course_id === COURSE_ID, `course_id matches (got ${result.course_id})`);
  assert(typeof result.dest === "string" && result.dest.includes(DEST_ROOT.replace(/^\/tmp/, "")), "dest is under DEST_ROOT");
  assert(result.counts && typeof result.counts === "object", "counts present");
  assert(result.counts.assignments >= 1, `assignments >= 1 (got ${result.counts.assignments})`);
  assert(result.counts.modules >= 1, `modules >= 1 (got ${result.counts.modules})`);
  assert(Array.isArray(result.manifest) && result.manifest.length >= 2, "manifest non-trivial");

  const courseDir = result.dest;
  assert(fs.existsSync(courseDir), `course dir exists: ${courseDir}`);

  // No duplicated tokens in directory name (e.g., the old "fa25-...--afroamer151..." bug).
  const dirname = path.basename(courseDir);
  const dirParts = dirname.split("--");
  assert(dirParts.length === 3, `directory name has term--code--name form (got ${dirParts.length} parts: ${dirname})`);
  const [termPart, codePart, namePart] = dirParts;
  assert(/^\d{4}-[A-Z]{2}$/.test(termPart), `term part looks like YYYY-XX (got ${termPart})`);
  // Code shouldn't lead with the term token (e.g., "fa25" or "2025fa")
  const termAlnum = termPart.replace(/-/g, "").toLowerCase();
  const codeAlnum = codePart.replace(/-/g, "").toLowerCase();
  const nameAlnum = namePart.replace(/-/g, "").toLowerCase();
  assert(
    !codeAlnum.startsWith(termAlnum.slice(0, 4)) && !codeAlnum.startsWith(termAlnum.slice(4)),
    `code part should not lead with term token (term=${termPart}, code=${codePart})`
  );
  assert(!nameAlnum.startsWith(codeAlnum), `name part should not lead with code (code=${codePart}, name=${namePart})`);

  const readmePath = path.join(courseDir, "README.md");
  assert(fs.existsSync(readmePath), "README.md exists");
  const readme = fs.readFileSync(readmePath, "utf8");
  assert(readme.includes(`canvas_id: ${COURSE_ID}`), "README frontmatter has canvas_id");
  assert(readme.includes("## Manifest"), "README has manifest section");

  const syllabusPath = path.join(courseDir, "syllabus.md");
  assert(fs.existsSync(syllabusPath), "syllabus.md exists");

  const assignmentsDir = path.join(courseDir, "assignments");
  assert(fs.existsSync(assignmentsDir), "assignments/ dir exists");
  const firstAssignment = fs.readdirSync(assignmentsDir)[0];
  assert(firstAssignment && firstAssignment.match(/^\d{4}-.+\.md$/), `first assignment matches NNNN-slug.md (got ${firstAssignment})`);

  const modulesDir = path.join(courseDir, "modules");
  assert(fs.existsSync(modulesDir), "modules/ dir exists");

  for (const entry of result.manifest) {
    const entryPath = path.join(courseDir, entry.path);
    assert(fs.existsSync(entryPath), `manifest entry exists on disk: ${entry.path}`);
  }

  // MANIFEST.json regression: the LLM-fitness payload must exist with stable
  // schema and a working id_index for at least one assignment + module.
  const manifestJsonPath = path.join(courseDir, "MANIFEST.json");
  assert(fs.existsSync(manifestJsonPath), "MANIFEST.json exists");
  const mj = JSON.parse(fs.readFileSync(manifestJsonPath, "utf8"));
  assert(mj.schema_version === 1, `schema_version is 1 (got ${mj.schema_version})`);
  assert(mj.course && mj.course.canvas_id === COURSE_ID, "course.canvas_id matches");
  assert(typeof mj.course.html_url === "string" && mj.course.html_url.includes(`/courses/${COURSE_ID}`), "course.html_url present");
  assert(mj.counts && typeof mj.counts.assignments === "number", "counts.assignments numeric");
  assert(Array.isArray(mj.manifest) && mj.manifest.length === result.manifest.length, "manifest length matches");
  assert(mj.id_index && typeof mj.id_index === "object", "id_index present");
  assert(mj.id_index.assignment && Object.keys(mj.id_index.assignment).length >= 1, "id_index.assignment populated");
  assert(mj.id_index.module && Object.keys(mj.id_index.module).length >= 1, "id_index.module populated");
  // Each indexed path must point to a real file
  for (const [kind, byId] of Object.entries(mj.id_index)) {
    for (const [canvasId, rel] of Object.entries(byId)) {
      assert(fs.existsSync(path.join(courseDir, rel)), `id_index ${kind}/${canvasId} resolves: ${rel}`);
    }
  }
  // lossy_index must be present (may be empty depending on course content)
  assert(mj.lossy_index && typeof mj.lossy_index === "object", "lossy_index present");
  for (const byId of Object.values(mj.lossy_index)) {
    for (const [canvasId, constructs] of Object.entries(byId)) {
      assert(Array.isArray(constructs) && constructs.length > 0,
        `lossy_index entry is non-empty array (${canvasId})`);
      for (const c of constructs) {
        assert(typeof c === "string", `lossy construct is a string (${canvasId})`);
      }
    }
  }
  // Per-entry lossy_constructs in manifest is null or a string array
  for (const entry of mj.manifest) {
    if (entry.lossy_constructs == null) continue;
    assert(Array.isArray(entry.lossy_constructs),
      `manifest[${entry.path}].lossy_constructs is array or null`);
  }
  // README must reference the JSON manifest so LLM tools find it
  assert(readme.includes("MANIFEST.json"), "README references MANIFEST.json");

  // Atomic-swap regression: a second pull into the same destination must succeed
  // and leave no .pulling-* staging dir behind.
  const result2 = await pullOnce("second pull (overwrite)");
  assert(result2.dest === result.dest, "second pull writes to the same destination");
  const rootEntries = fs.readdirSync(DEST_ROOT);
  const stragglers = rootEntries.filter((n) => n.startsWith(`.${dirname}.pulling-`) || n.startsWith(`${dirname}.old-`));
  assert(stragglers.length === 0, `no leftover staging or .old- dirs (got: ${stragglers.join(", ")})`);

  rimraf(DEST_ROOT);
  console.log(
    `[test] PASS — ${result.counts.assignments} assignments, ` +
      `${result.counts.modules} modules, ${result.manifest.length} manifest entries; ` +
      `MANIFEST.json id_index verified; atomic re-pull verified`
  );
}

run().catch((err) => {
  const message = String(err && err.message ? err.message : err);
  if (
    message.includes("Canvas domain not configured") ||
    message.includes("Canvas access token not configured")
  ) {
    console.log(`[test] SKIP: ${message}`);
    process.exit(0);
  }

  console.error(`[test] FAIL: ${message}`);
  if (err.stack) console.error(err.stack);
  process.exit(1);
});
