"use strict";

const path = require("path");
const vscode = require("vscode");
const apiKeys = require("./api-keys");
const { callPython } = require("./python-bridge");

function getCanvasPackagePath() {
  const config = vscode.workspace.getConfiguration("moade");
  const configuredPath = config.get("canvas.packagePath", "");
  if (configuredPath) return configuredPath;
  const extensionPath = path.resolve(__dirname, "..");
  return path.join(extensionPath, "scripts", "canvas_lms");
}

const HARNESS = `
import sys, json, os, traceback
raw = sys.stdin.read() or "{}"
script_dir = os.environ.get("MOADE_SCRIPT_DIR", "")
if script_dir:
    sys.path.insert(0, script_dir)

try:
    from canvas_lms import CanvasClient
    payload = json.loads(raw)
    ctor = payload.get("ctor_kwargs", {}) or {}
    with CanvasClient(**ctor, verbose=False) as client:
        method = payload.get("method")
        if method == "__ping__":
            print(json.dumps({"status": "ok"})); sys.exit(0)
        args = payload.get("args", []) or []
        kwargs = payload.get("kwargs", {}) or {}
        result = getattr(client, method)(*args, **kwargs)
        print(json.dumps(result, default=str))
except Exception as e:
    print(json.dumps({"error": str(e), "traceback": traceback.format_exc()}), file=sys.stderr)
    sys.exit(1)
`;

async function callCanvas(method, { args = [], kwargs = {}, timeout = 30000 } = {}) {
  const packagePath = getCanvasPackagePath();
  const config = vscode.workspace.getConfiguration("moade");

  const domain = apiKeys.getCanvasDomain() || config.get("canvas.domain", "");
  const accessToken = apiKeys.getCanvasAccessToken() || config.get("canvas.accessToken", "");

  if (!domain) {
    throw new Error("Canvas domain not configured. Set moade.canvas.domain in settings.");
  }
  if (!accessToken) {
    throw new Error("Canvas access token not configured. Set moade.canvas.accessToken or CANVAS_ACCESS_TOKEN env var.");
  }

  return callPython({
    harness: HARNESS,
    payload: {
      method,
      args,
      kwargs,
      ctor_kwargs: { domain, access_token: accessToken },
    },
    env: { MOADE_SCRIPT_DIR: path.dirname(packagePath) },
    cwd: packagePath,
    timeout,
    label: "canvas_lms",
  });
}

async function listCourses(options = {}) {
  const { enrollmentType = null, perPage = 50 } = options;
  const kwargs = { per_page: perPage };
  if (enrollmentType) kwargs.enrollment_type = enrollmentType;
  return callCanvas("list_courses", { kwargs });
}

async function getCourse(courseId) {
  return callCanvas("get_course", { args: [courseId] });
}

async function listAssignments(courseId, perPage = 50) {
  return callCanvas("list_assignments", {
    args: [courseId],
    kwargs: { per_page: perPage },
  });
}

async function listUsers(courseId, options = {}) {
  const { enrollmentType = null, perPage = 50 } = options;
  const kwargs = { per_page: perPage };
  if (enrollmentType) kwargs.enrollment_type = enrollmentType;
  return callCanvas("list_users", { args: [courseId], kwargs });
}

async function getUserProfile() {
  return callCanvas("get_user", { args: ["self"] });
}

async function listSubmissions(courseId, assignmentId, perPage = 50) {
  return callCanvas("list_submissions", {
    args: [courseId, assignmentId],
    kwargs: { include: ["user"], per_page: perPage },
  });
}

async function listStudentSubmissions(courseId, perPage = 50) {
  return callCanvas("list_student_submissions", {
    args: [courseId],
    kwargs: {
      student_ids: ["all"],
      include: ["user", "assignment"],
      per_page: perPage,
    },
  });
}

async function listModules(courseId, perPage = 50) {
  return callCanvas("list_modules", {
    args: [courseId],
    kwargs: { include: ["items"], per_page: perPage },
  });
}

async function isAvailable() {
  try {
    await callCanvas("__ping__", { timeout: 8000 });
    return true;
  } catch (err) {
    console.error("[moade] Canvas client not available:", err.message);
    return false;
  }
}

module.exports = {
  getCanvasPackagePath,
  listCourses,
  getCourse,
  listAssignments,
  listUsers,
  getUserProfile,
  listSubmissions,
  listStudentSubmissions,
  listModules,
  isAvailable,
};
