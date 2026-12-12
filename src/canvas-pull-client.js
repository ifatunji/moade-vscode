"use strict";

const path = require("path");
const vscode = require("vscode");
const apiKeys = require("./api-keys");
const { callPython } = require("./python-bridge");
const { getCanvasPackagePath } = require("./canvas-client");

const HARNESS = `
import sys, json, os, traceback
raw = sys.stdin.read() or "{}"
script_dir = os.environ.get("MOADE_SCRIPT_DIR", "")
if script_dir:
    sys.path.insert(0, script_dir)

try:
    payload = json.loads(raw)
    ctor = payload.get("ctor_kwargs", {}) or {}
    course_id = payload.get("course_id")
    dest = payload.get("dest")
    include_pages = bool(payload.get("include_pages", True))
    replace_existing = bool(payload.get("replace_existing", False))
    if course_id is None or not dest:
        raise ValueError("course_id and dest are required")
    from canvas_lms import CanvasClient
    from canvas_lms.export import pull_course
    with CanvasClient(**ctor, verbose=False) as client:
        result = pull_course(
            client,
            int(course_id),
            dest,
            include_pages=include_pages,
            replace_existing=replace_existing,
        )
    print(json.dumps(result, default=str))
except Exception as e:
    print(json.dumps({"error": str(e), "traceback": traceback.format_exc()}), file=sys.stderr)
    sys.exit(1)
`;

async function pullCourse({
  courseId,
  dest,
  includePages = true,
  replaceExisting = false,
  timeout = 600000,
  cancellationToken = null,
} = {}) {
  if (courseId == null) throw new Error("pullCourse: courseId is required");
  if (!dest) throw new Error("pullCourse: dest is required");

  const packagePath = getCanvasPackagePath();
  const config = vscode.workspace.getConfiguration("moade");
  const domain = apiKeys.getCanvasDomain() || config.get("canvas.domain", "");
  const accessToken = apiKeys.getCanvasAccessToken() || config.get("canvas.accessToken", "");

  if (!domain) {
    throw new Error("Canvas domain not configured. Set moade.canvas.domain or place canvas_domain.key in the .env folder.");
  }
  if (!accessToken) {
    throw new Error("Canvas access token not configured. Set moade.canvas.accessToken or place canvas_access_token.key in the .env folder.");
  }

  return callPython({
    harness: HARNESS,
    payload: {
      course_id: courseId,
      dest,
      include_pages: includePages,
      replace_existing: replaceExisting,
      ctor_kwargs: { domain, access_token: accessToken },
    },
    env: { MOADE_SCRIPT_DIR: path.dirname(packagePath) },
    cwd: packagePath,
    timeout,
    label: "canvas_lms.pull_course",
    cancellationToken,
  });
}

module.exports = { pullCourse };
