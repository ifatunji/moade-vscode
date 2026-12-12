# Moade — Academic Writing & Language Editor for VS Code

**Semantic writing intelligence for academic philosophy and the social sciences.**

Moade is a self-contained Visual Studio Code extension (compatible with VS Code, Cursor, and Antigravity IDE) that brings argument-aware diagnostics, multi-scale fractal outlining, citation intelligence, drafting mode, on-demand grammar analysis, research discovery, and scholarly templates to LaTeX, Markdown, and hybrid `.moade` / `.mtex` / `.mmd` manuscripts.

Licensed under MIT. Requires VS Code `1.85+`, Node.js `18+`, and Python `3.10+` (optional, for Zotero and scholarly API commands).

---

## Features

### Semantic Argument Markers
Annotate logical and rhetorical structure directly in LaTeX (`% @claim`) or Markdown (`<!-- @claim -->`):
- **Argument**: `@claim`, `@premise`, `@warrant`, `@rationale`
- **Evidence**: `@evidence`, `@data`, `@results`, `@methods`
- **Dialectic**: `@counterargument`, `@objection`, `@reply`, `@rebuttal`, `@concession`
- **Editorial**: `@todo`, `@revise`, `@question`, `@flag`, `@note`

```latex
% @claim:start
Institutional credentialing reproduces stratification across organizational tiers.
% @claim:end

% @evidence
Longitudinal audit data demonstrate persistent callback gaps \parencite{pager2003}.
```

### Real-Time & On-Demand Writing Diagnostics
- Citation and cross-reference validation (unresolved `.bib` keys, duplicate keys, style-profile consistency, missing `\label` / `\ref`).
- Argument and prose diagnostics (unsupported claims, missing objection handling, hedge overuse, weak transitions, passive voice, nominalizations, long quotes without attribution or page locators, terminology variants).
- **Drafting Mode** (`Moade: Toggle Drafting Mode`) mutes live LaTeX, writing, and cSpell/LTeX diagnostics while drafting (and auto-mutes `.d` draft files until converted via `Moade: Convert Draft (.d) to .tex`).
- **Multi-Level On-Demand Grammar** (`Moade: Grammar Check (On-Demand, Multi-Level)`) runs Surface, Prose & Clarity, or Full Academic checks on a sentence, paragraph, section, or document.
- **Bounded-Latency Quick Fix** (`Cmd+.` / `Ctrl+.`) provides instant local repairs and offline fuzzy `.bib` citekey suggestions.

### Fractal Outlining & Hybrid Markdown + LaTeX
- **Moade Fractal Outline** Explorer sidebar view with live word-count, citation, and rhetorical-marker rollups, `+1 Scale` node expansion, scale zoom/folding, subtree promote/demote, and structural balance reports.
- Unified syntax highlighting, outline symbols, and indentation/section folding across `.moade`, `.mtex`, `.mmd`, `.tex`, and `.md` files, with 11 light/dark/high-contrast theme color tokens.

### Zotero, TeX Research Tools, & Discovery
- **Zotero integration**: Search collections, hover-preview citekeys, pull item notes, export deterministic BibTeX, translate regular author-year in-text citations (`(Author 2024)`) into `.bib`-backed LaTeX commands (`Moade: TeX -> Translate In-Text Citations to .bib`), run fuzzy passage searches, generate `.tex`/`.log` quotes-and-notes reports, and run multi-scale fractal Zotero clustering.
- **Scholarly & public research APIs**: Inciteful citation-network lineage (`Moade: S -> Lineage`), OpenAlex metadata search, unified NIH / NSF / Grants.gov discovery, Google Books / ISBN lookup, Internet Archive, ProPublica Forensics, Deutsche Welle RSS, Feedly, Box, and Canvas LMS course-to-Markdown export.
- **Document templates & builds**: Journal articles, dissertation chapters, NIH Specific Aims / Research Strategy, NSF project descriptions, IRB protocols, literature reviews, plus LaTeX / Biber / Pandoc build pipelines and optional Claude-powered citation-aware completions.

---

## Installation

Full procedure, local Moade-tree paths, verification checklist, and troubleshooting: **[INSTALL.md](INSTALL.md)**.

### Option 1: Install from a local or release `.vsix` (Recommended)

1. Obtain `moade-0.1.0.vsix` from a **Releases** asset **or** from this tree at `dist/moade-0.1.0.vsix` (rebuild with `npm run package:vsix` if missing).
2. Install via the editor CLI (or **Extensions: Install from VSIX...** in the Command Palette):

```bash
# From a downloaded release asset in the current directory:
code --install-extension moade-0.1.0.vsix --force

# From a Moade umbrella checkout (extension root = Moade/_code/extension):
code --install-extension "$EXT/dist/moade-0.1.0.vsix" --force
```

3. Reload the editor window (**Developer: Reload Window**). Confirm with:

```bash
code --list-extensions --show-versions | grep -i moade
# expect: ifatunji.moade@0.1.0
```

4. *(Optional — for Zotero and Python-backed research commands)* Provision the isolated Python runtime once from a checkout, or install `requirements.vscode.txt` into `~/.venvs/moade-extension`:

```bash
python3 -m venv ~/.venvs/moade-extension
~/.venvs/moade-extension/bin/pip install -r requirements.vscode.txt
```

### Option 2: Build and Install from Source

```bash
# Standalone clone (when published):
git clone https://github.com/ifatunji/moade-vscode.git
cd moade-vscode

# Or cd into Moade/_code/extension inside a Moade umbrella checkout:
# cd "$EXT"

npm ci
npm run setup:python      # creates ~/.venvs/moade-extension with Python deps
npm run install:vsix      # builds dist/moade-0.1.0.vsix and installs into detected editors
```

Useful build & verification commands:
- `npm run package:vsix` — build the portable cross-platform `dist/moade-0.1.0.vsix` (~1.2 MB).
- `npm run package:vsix:selfcontained` — build `dist/moade-0.1.0-selfcontained.vsix` with host-platform Python wheels embedded.
- `bash install-vsix.sh --check` — non-mutating check of all detected editors (VS Code, Cursor, Antigravity IDE).
- Command Palette -> **Moade: Check Installation Status** — verifies language activation, Node/Python runtime readiness, and optional API keys inside the active editor.
- `npm test` — offline diagnostics, language-feature, installer, and distribution gates (see [dev-tests/README.md](dev-tests/README.md)).
- Open `dev-tests/fixtures/moade-syntax-smoke.moade` and confirm status-bar language mode **Moade** plus marker/citation highlighting.

---

## Optional API Key Configuration

Core language-editor features (syntax, markers, diagnostics, drafting mode, on-demand grammar, fractal outline, quick fixes, templates, `.bib` completions, and LaTeX/Pandoc builds) require **no API keys**.

For external integrations, place single-line key files in your OS-specific VS Code user `.env` directory (or override the folder with `MOADE_ENV_FOLDER`):

- **macOS**: `~/Library/Application Support/Code/User/.env/`
- **Linux**: `~/.config/Code/User/.env/`
- **Windows**: `%APPDATA%\Code\User\.env\`

Common key filenames:
- `zotero_api.key` and `zotero_library.key` — Zotero Web API (`https://www.zotero.org/settings/keys`)
- `anthropic_api.key` — Claude sentence/paragraph completion (`https://console.anthropic.com/settings/keys`)
- `canvas_domain.key` and `canvas_access_token.key` — Canvas LMS export
- `openalex_email.key`, `nih_api.key`, `nsf_api.key`, `grants_gov_api.key`, `google_books_api.key`, `feedly_access_token.key`, `internet_archive_access.key`, `internet_archive_secret.key`

---

## Repository Layout

| Path | Contents |
|---|---|
| [`package.json`](package.json) | VS Code extension manifest (languages, grammars, commands, theme colors, settings). |
| [`extension.js`](extension.js) | Extension activation entry point. |
| [`language-configuration.json`](language-configuration.json) | Comment, bracket, and indentation rules for the `moade` language mode. |
| [`src/`](src/) | Extension modules (diagnostics, markers, completions, quick-fix, drafting-mode, grammar-check, fractal-outline, build, templates, installer, sync-now, and API bridges). |
| [`scripts/`](scripts/) | Bundled Python clients (`zot.py`, `zotero/`, `inciteful/`, `canvas_lms/`, `nih/`, `feedly_client/`, `lib/`, `shared_pdf/`, `openalex.py`, etc.) plus `build-vsix.js` and `setup-python.js`. |
| [`syntaxes/`](syntaxes/) | TextMate grammars (`moade.tmLanguage.json`, `moade-injection.tmLanguage.json`, `markdown-latex-combined-tweaks.tmLanguage.json`). |
| [`snippets/`](snippets/) | Academic marker and LaTeX/Markdown snippets (`moade.code-snippets`). |
| [`images/`](images/) | Extension icon (`icon.png`). |
| [`dev-tests/`](dev-tests/) | Offline Node and Python regression test suites (including privacy and distribution readiness gates). |
| [`.github/workflows/`](.github/workflows/) | Ready-to-use GitHub Actions workflows for cross-platform CI (`ci.yml`) and tagged VSIX releases (`release.yml`). |
| [`INSTALL.md`](INSTALL.md) | Canonical install, multi-editor VSIX flow, verification, and troubleshooting. |
| [`MANUAL.md`](MANUAL.md), [`API_INTEGRATION.md`](API_INTEGRATION.md), [`ZOT_INTEGRATION.md`](ZOT_INTEGRATION.md), [`CONTRIBUTING.md`](CONTRIBUTING.md), [`CHANGELOG.md`](CHANGELOG.md), [`LICENSE`](LICENSE) | User and developer documentation. |

---

## Testing

```bash
npm test                     # runs Python unit tests + all Node regression & distribution gates
npm run test:distribution    # verifies standalone containment, zero PII/path leaks, and manifest parity
```

## License

MIT — see [`LICENSE`](LICENSE).
