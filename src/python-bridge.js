"use strict";

const { spawn } = require("child_process");
const { injectPythonPath, resolvePythonExecutable } = require("./python-runtime");

/**
 * Call a Python client through a fixed harness, sending runtime data via stdin.
 *
 * The harness must be a constant Python source string. No user input, secrets,
 * or user-configured paths should be interpolated into it. All runtime values
 * travel as:
 *   - a JSON payload piped to stdin (method name, args, kwargs, arbitrary data)
 *   - env vars (credentials, script dir for sys.path injection)
 *
 * The subprocess is expected to print a single JSON document to stdout on
 * success, or an {"error": "..."} JSON document on failure (either to stdout
 * or to stderr with exit != 0).
 *
 * @param {Object}  config
 * @param {string}  config.harness              Constant Python source; runs with `python3 -c`.
 * @param {Object}  [config.payload]            JSON-serializable payload written to stdin.
 * @param {Object}  [config.env]                Extra env vars merged on top of process.env.
 * @param {string}  [config.cwd]                Working directory for the subprocess.
 * @param {number}  [config.timeout]            Timeout in ms (default 30000).
 * @param {string}  [config.python]             Python executable (default "python3").
 * @param {string}  [config.label]              Label used in error messages.
 * @param {Object}  [config.cancellationToken]  VS Code-style CancellationToken
 *                                              ({isCancellationRequested, onCancellationRequested}).
 *                                              When triggered, SIGTERM is sent and the promise
 *                                              rejects with an error tagged `code === "ECANCELED"`.
 * @returns {Promise<any>} Parsed JSON result.
 */
async function callPython({
  harness,
  payload = {},
  env: extraEnv = {},
  cwd,
  timeout = 30000,
  python = "python3",
  label = "python client",
  cancellationToken = null,
} = {}) {
  if (typeof harness !== "string" || harness.length === 0) {
    throw new Error("callPython: harness is required");
  }

  const pythonExecutable = python === "python3" ? resolvePythonExecutable(python) : (process.env.MOADE_PYTHON || python);

  return new Promise((resolve, reject) => {
    let settled = false;
    let timer = null;
    let cancelDisposable = null;
    const settle = (fn, value) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      if (cancelDisposable && typeof cancelDisposable.dispose === "function") {
        try { cancelDisposable.dispose(); } catch { /* best-effort */ }
        cancelDisposable = null;
      }
      fn(value);
    };

    let proc;
    try {
      proc = spawn(pythonExecutable, ["-B", "-c", harness], {
        cwd,
        env: injectPythonPath({ PYTHONDONTWRITEBYTECODE: "1", ...process.env, ...extraEnv }),
      });
    } catch (err) {
      settle(reject, new Error(`Failed to spawn Python for ${label}: ${err.message}`));
      return;
    }

    let stdout = "";
    let stderr = "";

    proc.stdout.on("data", (chunk) => {
      stdout += chunk.toString();
    });
    proc.stderr.on("data", (chunk) => {
      stderr += chunk.toString();
    });

    proc.on("error", (err) => {
      settle(reject, new Error(`Failed to spawn Python for ${label}: ${err.message}`));
    });

    // A stdin write to a subprocess that has already exited surfaces as an
    // `error` event on the stream (EPIPE). Without a listener Node escalates
    // it to an uncaught exception and would crash the extension host. The
    // close/error handlers on `proc` already settle the promise with a
    // meaningful message, so this listener only needs to absorb the event.
    proc.stdin.on("error", () => {
      /* intentionally no-op */
    });

    proc.on("close", (code) => {
      if (code !== 0) {
        let msg = stderr.trim();
        try {
          const errObj = JSON.parse(stderr);
          if (errObj && typeof errObj === "object" && errObj.error) {
            msg = errObj.error;
          }
        } catch {
          // stderr was not JSON; fall through with raw text.
        }
        settle(
          reject,
          new Error(`${label} exited with code ${code}: ${msg || "(no stderr)"}`)
        );
        return;
      }

      const trimmed = stdout.trim();
      if (trimmed.length === 0) {
        settle(resolve, null);
        return;
      }

      try {
        const parsed = JSON.parse(trimmed);
        if (parsed && typeof parsed === "object" && parsed.error) {
          settle(reject, new Error(parsed.error));
          return;
        }
        settle(resolve, parsed);
      } catch (err) {
        settle(
          reject,
          new Error(`Failed to parse ${label} JSON output: ${err.message}\nOutput: ${stdout}`)
        );
      }
    });

    timer = setTimeout(() => {
      try {
        proc.kill("SIGTERM");
      } catch {
        // best-effort
      }
      settle(reject, new Error(`${label} timed out after ${timeout}ms`));
    }, timeout);

    if (cancellationToken) {
      const onCancel = () => {
        try {
          proc.kill("SIGTERM");
        } catch {
          // best-effort
        }
        const err = new Error(`${label} cancelled by user`);
        err.code = "ECANCELED";
        settle(reject, err);
      };
      if (cancellationToken.isCancellationRequested) {
        onCancel();
      } else if (typeof cancellationToken.onCancellationRequested === "function") {
        // VS Code returns a Disposable. Capture it so we can release the
        // listener on settle and avoid keeping `proc` alive past completion.
        const disp = cancellationToken.onCancellationRequested(onCancel);
        if (disp && typeof disp.dispose === "function") {
          cancelDisposable = disp;
        }
      }
    }

    try {
      proc.stdin.write(JSON.stringify(payload));
      proc.stdin.end();
    } catch (err) {
      settle(reject, new Error(`Failed to write payload to ${label} stdin: ${err.message}`));
    }
  });
}

module.exports = { callPython };
