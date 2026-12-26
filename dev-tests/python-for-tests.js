"use strict";

const { spawnSync } = require("child_process");
const os = require("os");
const path = require("path");

// The suite and standalone adapter need the same requests-capable interpreter.
function choosePython({
  env = process.env,
  platform = process.platform,
  home = os.homedir(),
  spawn = spawnSync,
} = {}) {
  const windows = platform === "win32";
  const paths = windows ? path.win32 : path.posix;
  const override = env.MOADE_PYTHON?.trim();
  const venv = paths.join(home, ".venvs");
  const extension = env.MOADE_VENV_DIR || paths.join(venv, "moade-extension");
  const candidates = override ? [override] : [
    paths.join(extension, windows ? "Scripts/python.exe" : "bin/python3"),
    paths.join(venv, "meta", windows ? "Scripts/python.exe" : "bin/python"),
    ...(windows ? ["python", "py", "python3"] : ["python3", "python"]),
  ];

  for (const candidate of candidates) {
    // Pass the actual executable across processes, even when PATH selected a launcher.
    const probe = spawn(candidate, ["-B", "-c", "import requests, sys; print(sys.executable)"], {
      encoding: "utf8",
      env: { ...env, PYTHONIOENCODING: "utf-8" },
      timeout: 10000,
    });
    const executable = probe.stdout?.trim();
    if (probe.status === 0 && executable && !/[\r\n]/.test(executable) && paths.isAbsolute(executable)) {
      return executable;
    }
  }
  const source = override ? "MOADE_PYTHON" : "the test virtual environments or PATH";
  throw new Error(`No working Python with requests found via ${source}. Run npm run setup:python or check MOADE_PYTHON.`);
}

module.exports = { choosePython };
