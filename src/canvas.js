"use strict";

/**
 * Moade — Canvas LMS Integration
 *
 * Provides VS Code commands for browsing Canvas courses, assignments,
 * users, modules, and exporting grades.
 */

const vscode = require("vscode");
const canvasClient = require("./canvas-client");

// ── Commands ──────────────────────────────────────────────────────────────────

/**
 * Command: Browse Canvas LMS — list courses, then drill into course details.
 */
async function canvasSearchCommand() {
  let courses;
  try {
    await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: "Loading Canvas courses..." },
      async () => { courses = await canvasClient.listCourses(); }
    );
  } catch (err) {
    vscode.window.showErrorMessage(`Canvas: ${err.message}`);
    return;
  }

  if (!courses || !courses.length) {
    vscode.window.showInformationMessage("Canvas: No courses found.");
    return;
  }

  // Show course picker
  const coursePicks = courses.map((c) => ({
    label: c.name || c.course_code || "(untitled)",
    description: `ID: ${c.id}`,
    detail: [
      c.course_code || "",
      c.workflow_state || "",
      c.term ? c.term.name : ""
    ].filter(Boolean).join(" · "),
    course: c
  }));

  const selectedCourse = await vscode.window.showQuickPick(coursePicks, {
    placeHolder: `${courses.length} courses — select to explore`,
    matchOnDescription: true
  });
  if (!selectedCourse) return;

  // Show action picker for the selected course
  const actions = [
    { label: "$(list-unordered) Assignments", value: "assignments" },
    { label: "$(person) Students", value: "students" },
    { label: "$(book) Modules", value: "modules" },
    { label: "$(table) Export Grades (CSV)", value: "grades" },
    { label: "$(link-external) Open in Browser", value: "browser" }
  ];

  const action = await vscode.window.showQuickPick(actions, {
    placeHolder: `${selectedCourse.label} — choose action`
  });
  if (!action) return;

  const courseId = selectedCourse.course.id;

  if (action.value === "browser") {
    const config = vscode.workspace.getConfiguration("moade");
    const domain = config.get("canvas.domain", "");
    if (domain) {
      vscode.env.openExternal(vscode.Uri.parse(`https://${domain}/courses/${courseId}`));
    }
    return;
  }

  if (action.value === "assignments") {
    await showAssignments(courseId, selectedCourse.label);
    return;
  }

  if (action.value === "students") {
    await showStudents(courseId, selectedCourse.label);
    return;
  }

  if (action.value === "modules") {
    await showModules(courseId, selectedCourse.label);
    return;
  }

  if (action.value === "grades") {
    await exportGrades(courseId, selectedCourse.label);
    return;
  }
}

/**
 * Show assignments for a course in a Quick Pick.
 */
async function showAssignments(courseId, courseName) {
  let assignments;
  try {
    await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: "Loading assignments..." },
      async () => { assignments = await canvasClient.listAssignments(courseId); }
    );
  } catch (err) {
    vscode.window.showErrorMessage(`Canvas: ${err.message}`);
    return;
  }

  if (!assignments || !assignments.length) {
    vscode.window.showInformationMessage(`No assignments found in ${courseName}.`);
    return;
  }

  const picks = assignments.map((a) => ({
    label: a.name || "(untitled)",
    description: a.due_at ? `Due: ${new Date(a.due_at).toLocaleDateString()}` : "No due date",
    detail: `${a.points_possible || 0} pts · ${a.submission_types ? a.submission_types.join(", ") : ""}`,
    assignment: a
  }));

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: `${assignments.length} assignments in ${courseName}`,
    matchOnDescription: true
  });
  if (!selected) return;

  // Show assignment detail as markdown
  const a = selected.assignment;
  const lines = [
    `# ${a.name || "Assignment"}`,
    "",
    `**Course:** ${courseName}`,
    `**Due:** ${a.due_at || "No due date"}`,
    `**Points:** ${a.points_possible || 0}`,
    `**Published:** ${a.published ? "Yes" : "No"}`,
    `**Submission Types:** ${(a.submission_types || []).join(", ")}`,
    "",
    "## Description",
    "",
    a.description ? a.description.replace(/<[^>]+>/g, "") : "(no description)"
  ];
  const doc = await vscode.workspace.openTextDocument({ language: "markdown", content: lines.join("\n") });
  vscode.window.showTextDocument(doc, { preview: true });
}

/**
 * Show students for a course in a Quick Pick.
 */
async function showStudents(courseId, courseName) {
  let users;
  try {
    await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: "Loading students..." },
      async () => {
        users = await canvasClient.listUsers(courseId, { enrollmentType: ["student"] });
      }
    );
  } catch (err) {
    vscode.window.showErrorMessage(`Canvas: ${err.message}`);
    return;
  }

  if (!users || !users.length) {
    vscode.window.showInformationMessage(`No students found in ${courseName}.`);
    return;
  }

  const picks = users.map((u) => ({
    label: u.sortable_name || u.name || "(unknown)",
    description: u.email || u.login_id || "",
    detail: `ID: ${u.id}`
  }));

  await vscode.window.showQuickPick(picks, {
    placeHolder: `${users.length} students in ${courseName}`,
    matchOnDescription: true
  });
}

/**
 * Show modules for a course in a Quick Pick.
 */
async function showModules(courseId, courseName) {
  let modules;
  try {
    await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: "Loading modules..." },
      async () => { modules = await canvasClient.listModules(courseId); }
    );
  } catch (err) {
    vscode.window.showErrorMessage(`Canvas: ${err.message}`);
    return;
  }

  if (!modules || !modules.length) {
    vscode.window.showInformationMessage(`No modules found in ${courseName}.`);
    return;
  }

  const picks = modules.map((m) => ({
    label: m.name || "(untitled)",
    description: `${m.items_count || 0} items`,
    detail: m.state || ""
  }));

  await vscode.window.showQuickPick(picks, {
    placeHolder: `${modules.length} modules in ${courseName}`,
    matchOnDescription: true
  });
}

// ── Grade Export ───────────────────────────────────────────────────────────────

/**
 * Command: Export grades for a Canvas course as CSV displayed in a new document.
 */
async function canvasGradesCommand() {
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
    course: c
  }));

  const selectedCourse = await vscode.window.showQuickPick(coursePicks, {
    placeHolder: "Select course to export grades"
  });
  if (!selectedCourse) return;

  await exportGrades(selectedCourse.course.id, selectedCourse.label);
}

/**
 * Export grades for a specific course to a CSV document.
 */
async function exportGrades(courseId, courseName) {
  let assignments, submissions;

  try {
    await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: `Exporting grades for ${courseName}...` },
      async () => {
        assignments = await canvasClient.listAssignments(courseId);
        submissions = await canvasClient.listStudentSubmissions(courseId);
      }
    );
  } catch (err) {
    vscode.window.showErrorMessage(`Canvas: ${err.message}`);
    return;
  }

  if (!submissions || !submissions.length) {
    vscode.window.showInformationMessage(`No submissions found in ${courseName}.`);
    return;
  }

  // Build CSV
  const rows = [["Student", "Assignment", "Score", "Grade", "Submitted", "Late"].join(",")];

  for (const sub of submissions) {
    const studentName = (sub.user ? sub.user.name : sub.user_id) || "";
    const assignmentName = (sub.assignment ? sub.assignment.name : sub.assignment_id) || "";
    const csvRow = [
      `"${String(studentName).replace(/"/g, '""')}"`,
      `"${String(assignmentName).replace(/"/g, '""')}"`,
      sub.score != null ? sub.score : "",
      sub.grade || "",
      sub.submitted_at || "",
      sub.late ? "Yes" : "No"
    ];
    rows.push(csvRow.join(","));
  }

  const doc = await vscode.workspace.openTextDocument({
    language: "csv",
    content: rows.join("\n")
  });
  await vscode.window.showTextDocument(doc, { preview: false });
  vscode.window.showInformationMessage(`Exported ${submissions.length} grade records from ${courseName}.`);
}

module.exports = {
  canvasSearchCommand,
  canvasGradesCommand,
};
