# Moade installation guide

This document is the canonical install and verification procedure for the Moade
language editor (VS Code extension id `ifatunji.moade`). It covers local VSIX
install from this tree, multi-editor install, Python runtime setup, and the
checks used to confirm syntax highlighting and diagnostics.

Supported editor CLIs: **VS Code** (`code`), **Cursor** (`cursor`), and
**Antigravity IDE** (`antigravity-ide`).

## Prerequisites

| Requirement | Notes |
|---|---|
| Editor | VS Code / compatible host `^1.85.0` |
| Node.js | `18+` recommended (`16+` declared); needed to build a VSIX from source |
| Python | `3.10+` optional; required for Zotero and scholarly API commands |
| Shell | macOS / Linux / Windows with bash for `install-vsix.sh` |

Core language features (`.moade` grammar, markers, diagnostics, drafting mode,
fractal outline, quick fixes, templates, LaTeX/Pandoc builds) need **no API
keys**. External integrations use key files under the editor user `.env`
directory — see [README.md](README.md#optional-api-key-configuration).

## Local path (this Moade tree)

On machines that keep Moade under iCloud, the extension source lives at:

```text
…/Moade/_code/extension/
```

Set `EXT` to that directory on your machine (the folder that contains `package.json`, `install-vsix.sh`, and `dist/`).

Prebuilt portable archive (when present):

```text
$EXT/dist/moade-0.1.0.vsix
```

`dist/` and `*.vsix` are gitignored build outputs. Rebuild with
`npm run package:vsix` if the archive is missing.

### Fast path: install an existing VSIX into VS Code

```bash
# EXT = path to this extension directory (Moade/_code/extension)
code --install-extension "$EXT/dist/moade-0.1.0.vsix" --force
code --list-extensions --show-versions | grep -i moade
# expect: ifatunji.moade@0.1.0
```

Reload the editor window after install:

- Command Palette → **Developer: Reload Window**

### Recommended path: build once, install into every detected editor

From the extension root:

```bash
cd "$EXT"                       # Moade/_code/extension
npm ci                          # first time / lockfile sync
npm run setup:python            # optional; creates ~/.venvs/moade-extension
npm run install:vsix            # builds dist/moade-0.1.0.vsix and installs
```

Equivalent direct script:

```bash
bash install-vsix.sh            # lean cross-platform VSIX + Python venv (default)
bash install-vsix.sh --check    # non-mutating status of all detected editors
bash install-vsix.sh --selfcontained   # embed host-platform Python wheels
bash install-vsix.sh --skip-python     # skip ~/.venvs/moade-extension provisioning
```

`install-vsix.sh` discovers `code`, `cursor`, and `antigravity-ide` (PATH or
standard macOS app bundle CLIs), builds one VSIX, installs with
`--install-extension … --force`, and verifies each editor lists
`ifatunji.moade@<version>`.

### UI install

1. Command Palette → **Extensions: Install from VSIX…**
2. Choose `dist/moade-0.1.0.vsix`
3. Reload the window

### Install locations (typical)

| Host | Extension folder |
|---|---|
| VS Code | `~/.vscode/extensions/ifatunji.moade-0.1.0/` |
| Cursor | `~/.cursor/extensions/ifatunji.moade-0.1.0/` |

## Language association

After install, these extensions map to language id `moade`:

- `.moade`
- `.mtex`
- `.mmd`

Status bar language mode should read **Moade** (not Markdown / Plain Text).
If it does not, click the language mode indicator and choose **Moade**, or
reload the window.

Moade also activates on `latex`, `markdown`, `plaintext`, and
`markdown_latex_combined` for injection grammars, diagnostics, and commands.

## Verification checklist

### 1. CLI presence

```bash
code --list-extensions --show-versions | grep -i moade
# and/or
bash install-vsix.sh --check
```

### 2. In-editor health

Command Palette → **Moade: Check Installation Status**

Reviews language activation, Node runtime (`@anthropic-ai/sdk`), managed Python
venv, and optional API key files. Output channel: **Moade Status**.

### 3. Sample file + syntax highlighting

Tracked smoke fixture:

```text
dev-tests/fixtures/moade-syntax-smoke.moade
```

Or create any `*.moade` file with markers such as:

```markdown
<!-- @claim:start -->
A short claim with a citation \parencite{author2024}.
<!-- @claim:end -->

% @methods:start
Methods note with \eqref{eq:1}.
% @methods:end
```

Confirm:

1. Language mode is **Moade**
2. Markers (`@claim`, `@evidence`, `@methods`, `@objection`, `@reply`, `@todo`) are colored
3. Citations (`\parencite`, `\textcite`) and refs (`\ref`, `\eqref`, `\label`) highlight
4. Markdown headings, bold/italic, and fenced code highlight
5. Command Palette → **Moade: # Characters and Words** runs on the buffer

Token scopes are defined in `syntaxes/moade.tmLanguage.json` (`source.moade`).

### 4. Diagnostics engine

Command Palette → **Moade: Refresh Diagnostics**

Moade does **not** ship a separate Language Server Protocol process. Diagnostics
run in the extension host (`src/diagnostics.js`, `computeDiagnostics`). With no
workspace `.bib` / labels, unresolved citation and reference warnings on a smoke
file are expected and show the engine is live.

### 5. Automated offline suite

```bash
cd "$EXT"    # Moade/_code/extension
npm test
```

Includes Python export tests, python-runtime isolation, Inciteful adapters,
installer checks, diagnostics performance, language-feature smoke, language
editor features (drafting, quick fix, fractal outline, sync/hygiene), and
distribution/privacy gates. Live Canvas pull remains opt-in
(`MOADE_CANVAS_LIVE=1`).

## Build-only commands

| Command | Result |
|---|---|
| `npm run package:vsix` | `dist/moade-0.1.0.vsix` (~portable) |
| `npm run package:vsix:selfcontained` | `dist/moade-0.1.0-selfcontained.vsix` |
| `npm run setup:python` | `~/.venvs/moade-extension` + `requirements.vscode.txt` |
| `npm run clean` | remove `dist/` |

## Troubleshooting

| Symptom | What to try |
|---|---|
| Extension not listed | Re-run `code --install-extension … --force`; confirm CLI targets the intended host (`code` vs `cursor`) |
| Language mode is Markdown | Reload window; check `files.associations` does not override `*.moade` |
| No marker colors | Confirm `ifatunji.moade` enabled; open **Developer: Inspect Editor Tokens and Scopes** on a marker |
| Python research commands fail | Run `npm run setup:python` or set `MOADE_PYTHON` to a 3.10+ interpreter |
| Install script finds no editor | Install a supported CLI on `PATH` or the standard macOS app bundle CLI |
| Stale features after upgrade | Reload window; `bash install-vsix.sh --check` should show matching version |

## Related docs

- [README.md](README.md) — overview and high-level install options
- [MANUAL.md](MANUAL.md) — feature manual (markers, diagnostics, builds)
- [CONTRIBUTING.md](CONTRIBUTING.md) — development host and contribution workflow
- [dev-tests/README.md](dev-tests/README.md) — offline test inventory
- `install-vsix.sh` — multi-editor build/install/check implementation
