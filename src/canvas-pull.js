"use strict";

/**
 * Moade — Canvas Pull Course to Markdown
 *
 * Materializes a Canvas course (syllabus, assignments, modules, published
 * pages) as a Markdown directory tree under a destination folder whose
 * name sorts naturally by academic term.
 */

const os = require("os");
const path = require("path");
const vscode = require("vscode");
const canvasClient = require("./canvas-client");
const canvasPullClient = require("./canvas-pull-client");

const DEFAULT_DEST_RELATIVE = path.join("Documents", "Canvas Courses");

function resolveDestination() {
  const config = vscode.workspace.getConfiguration("moade");
  const configured = (config.get("canvas.pullDestination", "") || "").trim();
  if (configured) {
    return configured.startsWith("~")
      ? path.join(os.homedir(), configured.slice(1))
      : configured;
  }
  return path.join(os.homedir(), DEFAULT_DEST_RELATIVE);
}

async function canvasPullCourseCommand() {
  const dest = resolveDestination();
  const config = vscode.workspace.getConfiguration("moade");
  const disallowedPattern = (config.get("canvas.disallowedDestinationPattern", "") || "").trim();
  if (disallowedPattern) {
    try {
      const re = new RegExp(disallowedPattern, "i");
      if (re.test(dest)) {
        vscode.window.showErrorMessage(
          `Canvas pull refused: destination matches disallowed pattern (${disallowedPattern}). Update moade.canvas.pullDestination.`
        );
        return;
      }
    } catch (err) {
      vscode.window.showErrorMessage(`Invalid moade.canvas.disallowedDestinationPattern regex: ${err.message}`);
      return;
    }
  }

  let courses;
  try {
    await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: "Loading Canvas courses..." },
      async () => { courses = await canvasClient.listCourses({ enrollmentType: "teacher" }); }
    );
  } catch (err) {
    vscode.window.showErrorMessage(`Canvas: ${err.message}`);
    return;
  }

  if (!courses || !courses.length) {
    vscode.window.showInformationMessage("Canvas: No courses found where you are a teacher.");
    return;
  }

  const coursePicks = courses.map((c) => ({
    label: c.name || c.course_code || "(untitled)",
    description: `ID: ${c.id}`,
    detail: [
      c.course_code || "",
      c.workflow_state || "",
      c.term ? c.term.name : "",
    ].filter(Boolean).join(" · "),
    course: c,
  }));

  const selected = await vscode.window.showQuickPick(coursePicks, {
    placeHolder: `${courses.length} courses — select to pull to ${dest}`,
    matchOnDescription: true,
    matchOnDetail: true,
  });
  if (!selected) return;

  const replaceChoice = await vscode.window.showQuickPick(
    [
      {
        label: "Keep existing snapshot (fail if present)",
        description: "Default safe mode",
        replaceExisting: false,
      },
      {
        label: "Replace existing snapshot if present",
        description: "Overwrite the previous Markdown export",
        replaceExisting: true,
      },
    ],
    {
      placeHolder: "If this course was pulled before, choose whether to replace it",
    }
  );
  if (!replaceChoice) return;

  let result;
  let cancelled = false;
  try {
    await vscode.window.withProgress(
      {
        location: vscode.ProgressLocation.Notification,
        title: `Pulling ${selected.label} to Markdown...`,
        cancellable: true,
      },
      async (_progress, token) => {
        result = await canvasPullClient.pullCourse({
          courseId: selected.course.id,
          dest,
          includePages: true,
          replaceExisting: Boolean(replaceChoice.replaceExisting),
          cancellationToken: token,
        });
      }
    );
  } catch (err) {
    if (err && err.code === "ECANCELED") {
      cancelled = true;
      vscode.window.showInformationMessage("Canvas pull cancelled.");
    } else {
      vscode.window.showErrorMessage(`Canvas pull failed: ${err.message}`);
    }
    return;
  }
  if (cancelled) return;

  if (!result || !result.dest) {
    vscode.window.showWarningMessage("Canvas pull returned no result.");
    return;
  }

  const counts = result.counts || {};
  const summary = `Pulled ${result.course_code || result.course_name || "course"} — ${counts.assignments || 0} assignments, ${counts.modules || 0} modules, ${counts.pages || 0} pages.`;

  const action = await vscode.window.showInformationMessage(
    summary,
    "Open README",
    "Reveal in Finder"
  );

  if (action === "Open README") {
    const readme = vscode.Uri.file(path.join(result.dest, "README.md"));
    const doc = await vscode.workspace.openTextDocument(readme);
    await vscode.window.showTextDocument(doc, { preview: false });
  } else if (action === "Reveal in Finder") {
    await vscode.commands.executeCommand("revealFileInOS", vscode.Uri.file(result.dest));
  }
}

module.exports = { canvasPullCourseCommand };
