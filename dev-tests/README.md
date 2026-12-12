# `dev-tests/`

Offline Node and Python regression tests for the Moade VS Code extension. Tests stub the `vscode` host API so the full suite runs deterministically in CI and terminal environments without launching an editor GUI. Excluded from the packaged `.vsix` by [`scripts/build-vsix.js`](../scripts/build-vsix.js).

## Directory Contents

| Path | Contents |
|---|---|
| [`run-all.js`](run-all.js) | Main test runner invoked by `npm test`. Runs Python unit tests and all offline Node suites; exits non-zero on the first failure. |
| [`test-distribution-readiness.js`](test-distribution-readiness.js) | Standalone GitHub distribution gate: verifies containment (zero out-of-branch dependencies, zero unrelated umbrella files, zero `__pycache__`), privacy/PII hygiene (zero personal home paths, personal IDs, or private names), documentation relative links, and `package.json` / `installer` health checks. |
| [`test-language-editor-features.js`](test-language-editor-features.js) | Regression suite covering Drafting Mode, multi-level on-demand grammar, Quick Fix code actions, Zotero research tools, Fractal Outline tree/operations, and Sync Now / Path Hygiene. |
| [`test-language-features-smoke.js`](test-language-features-smoke.js) | Diagnostics and completions smoke suite against [`fixtures/moade-syntax-smoke.moade`](fixtures/moade-syntax-smoke.moade). |
| [`test-diagnostics-performance.js`](test-diagnostics-performance.js) | Verifies lazy index construction, incremental cache refresh, and coalesced per-document diagnostic scheduling. |
| [`test-python-runtime.js`](test-python-runtime.js) | Environment-isolation tests for `src/python-runtime.js` (`PYTHONPATH` injection without host-process mutation). |
| [`test-inciteful-adapter.js`](test-inciteful-adapter.js) | Verifies bundled `scripts/inciteful/` import closure and thin JS subprocess adapters. |
| [`test-install-vsix.js`](test-install-vsix.js) | Multi-editor CLI verification tests for `install-vsix.sh`. |
| [`test-canvas-pull.js`](test-canvas-pull.js) | Opt-in live Canvas pull integration test (`MOADE_CANVAS_LIVE=1 npm test`). |
| [`fixtures/moade-syntax-smoke.moade`](fixtures/moade-syntax-smoke.moade) | Tracked `.moade` hybrid Markdown + LaTeX fixture. |

## Usage

```bash
npm test
npm run test:distribution
```
