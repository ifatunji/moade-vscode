"use strict";

const assert = require("assert");
const { choosePython } = require("./python-for-tests");

// Use literal expected paths and a synthetic probe. Never depend on host interpreters.
function fixture(platform, available, env = {}) {
  const attempted = [];
  const home = platform === "win32" ? "D:\\CI Home" : "/ci home";
  function spawn(cmd, args, options) {
    attempted.push(cmd);
    assert.deepStrictEqual(args.slice(0, 2), ["-B", "-c"]);
    assert.match(args[2], /import requests/);
    assert(!options.shell);
    assert.strictEqual(options.env.PYTHONIOENCODING, "utf-8");
    const executable = available[cmd];
    if (executable === undefined) return { status: null, error: new Error("ENOENT") };
    if (executable === null) return { status: 1, stderr: "No module named requests" };
    return { status: 0, stdout: executable + "\r\n" };
  }
  return { attempted, select: () => choosePython({ platform, home, env, spawn }) };
}

for (const [platform, managed, system, binary] of [
  ["win32", "D:\\CI Home\\.venvs\\moade-extension\\Scripts\\python.exe", "python", "C:\\Python312\\python.exe"],
  ["linux", "/ci home/.venvs/moade-extension/bin/python3", "python3", "/usr/bin/python3"],
  ["darwin", "/ci home/.venvs/moade-extension/bin/python3", "python3", "/opt/python/bin/python3"],
]) {
  const provisioned = fixture(platform, { [managed]: managed, [system]: binary });
  assert.strictEqual(provisioned.select(), managed);
  assert.deepStrictEqual(provisioned.attempted, [managed]);

  const fallback = fixture(platform, { [system]: binary });
  assert.strictEqual(fallback.select(), binary);
  const pinned = fixture(platform, { [managed]: managed, [binary]: binary }, { MOADE_PYTHON: binary });
  assert.strictEqual(pinned.select(), binary);
  assert.deepStrictEqual(pinned.attempted, [binary]);

  const broken = fixture(platform, { [managed]: managed, [binary]: null }, { MOADE_PYTHON: binary });
  assert.throws(broken.select, /requests.*MOADE_PYTHON/);
  assert.deepStrictEqual(broken.attempted, [binary], "An explicit override must not silently fall back");
  assert.throws(fixture(platform, { [managed]: null, [system]: null }).select, /requests/);
}

const custom = "E:\\Test Env\\Scripts\\python.exe";
assert.strictEqual(fixture("win32", { [custom]: custom }, { MOADE_VENV_DIR: "E:\\Test Env" }).select(), custom);
assert.strictEqual(fixture("win32", { py: custom }).select(), custom);
assert.throws(fixture("win32", {}).select, /requests/);
const legacy = "/ci home/.venvs/meta/bin/python";
assert.strictEqual(fixture("linux", { [legacy]: legacy }).select(), legacy);
assert.throws(fixture("linux", { python3: "relative/path" }).select, /requests/);
assert.throws(fixture("linux", { python3: "/a\n/b" }).select, /requests/);
console.log("[test] PASS: Python selection, overrides and requests checks on synthetic Windows and POSIX hosts");
