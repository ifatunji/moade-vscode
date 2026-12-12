# Changelog

All notable changes to the Moade extension will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **Installation guide** ([`INSTALL.md`](INSTALL.md)): local Moade-tree VSIX path, multi-editor `install-vsix.sh` flow, language-mode / syntax / diagnostics verification checklist, `npm test` gates, and troubleshooting. README installation section now points here and documents the on-disk `_code/extension` install path.
- **Drafting Mode & Multi-Level On-Demand Grammar** (`src/drafting-mode.js`, `src/grammar-check.js`):
  - `Moade: Toggle Drafting Mode` mutes live LaTeX, writing, and (via snapshot/restore) cSpell/LTeX diagnostics with a live status bar pill and Automations menu toggle.
  - `.d` draft files automatically mute LaTeX coding diagnostics until converted via `Moade: Convert Draft (.d) to .tex`.
  - `Moade: Grammar Check (On-Demand, Multi-Level)` (plus Sentence/Paragraph/Section direct commands) runs Surface, Prose & Clarity, and Full Academic checks in a dedicated `moade-grammar` diagnostic collection even while Drafting Mode is active or LTeX is absent.
- **Zotero & TeX Research Tools** (`scripts/zotero/research_tools.py`, `src/research-tools.js`):
  - `Moade: TeX -> Translate In-Text Citations to .bib` (`zot.py translate-citations`) recursively translates author-year in-text citations across `\input`/`\include` trees into LaTeX citations backed by linked `.bib` files (preserving comments/math and refusing silent rewrites on ambiguous/unresolved citations).
  - `Moade: S -> Fuzzy Search Zotero for Selection / Section` (`zot.py fuzzy-search`) ranks citations, notes, and quotes for a selected passage into a `.txt` memo with optional citation insertion.
  - `Moade: Zotero -> Quotes & Notes Report (.tex / .log)` (`zot.py quotes-report`) outputs structured `.tex` or `.log` quote/note reports with provenance and explicit page locators.
  - `Moade: S -> Fractal Search Zotero ('z)` (`zot.py fractal-search`) performs deterministic multi-scale recursive clustering with cross-scale bridge detection and branching entropy metrics.
- **Fractal Outlining & Writing Tool** (`src/fractal-outline.js`):
  - Explorer sidebar `Moade Fractal Outline` TreeView with live word-count, citation, and rhetorical-marker rollups.
  - Commands: `Fractal Outline: New Skeleton`, `Expand Node (+1 Scale)`, `Zoom to Scale` (folding or distilled scale view), `Structure & Balance Report`, and `Promote / Demote Subtree`.
- **Sync Now & Path Hygiene** (`src/sync-now.js`):
  - `Moade: Sync Now` and `Moade: Audit Path Hygiene` verify that extension path overrides are portable and present on disk, check installed VSIX freshness, refresh workspace caches and diagnostics, and invoke host Settings Sync when exposed.
- **Quick Fix repair & expanded code actions** (`src/quick-fix.js`, `src/completions.js`):
  - Bounded external provider timeout (`moade.quickFix.externalProviderTimeoutMs`, default 600ms) with instant synchronous local Moade fixes, narrowest-range diagnostic ordering, raw `vscode.Command` support, singleton problem OutputChannel, and quick fixes for Markdown/bracket/LaTeX headings, duplicate citation keys, style conversions, terminology variants, nominalizations, weak transitions, quote page locators, claim/objection scaffolds, and surface grammar findings.
- **Canvas pull portable default & destination guard** (`src/canvas-pull.js`): defaults pull destination to `~/Documents/Canvas Courses` (configurable via `moade.canvas.pullDestination` and `moade.canvas.disallowedDestinationPattern`) and prunes dev/test scripts from VSIX staging (`scripts/build-vsix.js`).
- **W3 Hardening pass**:
  - Zotero Web API research-tool fallback calls (`client.search`, `client.list_notes`, `client.list_items(..., api_format="bibtex")`) with bounded child-note enrichment and per-block BibTeX parsing (`@string` macro expansion, BibLaTeX `date`, `in-text_fallback`, immunity to `@comment`/`@preamble`/malformed misalignment).
  - Piped `fuzzySearchSection` passage text over `stdin` with EPIPE guard and `resolvePythonExecutable()` (`MOADE_PYTHON` → `~/.venvs/moade-extension/bin/python3` → `python3`); undoable single-file `WorkspaceEdit` citation translation and Zotero fallback `.bib` append workflow.
  - Drafting Mode re-entrancy guard, idempotent snapshot preservation, Settings UI external-mute synchronization, and startup orphaned-snapshot recovery; `.d` file association documented in `README.md`.
  - Quick Fix synchronous fuzzy `.bib` citekey suggestions, prefilled `moade.zoteroSearchZotPy` argument, sentence-start filler capitalization, and point-range external querying when multiple diagnostics overlap the cursor.
  - Strictly $O(N)$ bottom-up fractal outline metric rollups and `createTreeView` visibility-deferred refreshes; `Sync Now` VSIX freshness checks across Cursor, VS Code, and Antigravity IDE plus live diagnostics refresh.
- Pull Canvas Course `MANIFEST.json` now carries a `lossy_index` (`{kind: {canvas_id: [constructs]}}`) and each manifest entry surfaces its own `lossy_constructs` list. An LLM can answer "which assignments need html_url fallback?" without parsing every `.md` frontmatter.
- Pull Canvas Course now retries transient Canvas errors (5xx, rate-limit, connection drops) up to 3 attempts with exponential backoff. 4xx (auth, not-found, validation) still fail fast.
- Pull Canvas Course fetches page bodies in parallel (8 workers by default). On a 103-page course the pull dropped from a projected ~120s to ~43s end-to-end. Sort order is preserved so `NNNN-` prefixes still track Canvas's natural ordering.
- Pull Canvas Course writability check: the destination is probed (temp-file create) before any network calls, so an offline cloud drive or read-only mount fails immediately instead of after a 30-second pull.
- Pull Canvas Course atomic-swap rollback now writes a `.canvas-pull-recovery-<ts>.txt` next to the destination if both the swap and the rollback fail. The note names the surviving snapshot directory and gives a `mv` command to recover.
- Pull Canvas Course now writes a `MANIFEST.json` next to the human-readable `README.md`. It is a stable, machine-readable index intended for LLM-mediated tooling: `schema_version`, full course block, counts, the entry list, an `id_index` (`{kind: {canvas_id: relative_path}}` for O(1) lookup), and any `errors` collected during the pull. The README links to it.
- Pull Canvas Course frontmatter now carries a `lossy_constructs` list whenever the source HTML referenced Canvas-specific constructs that `markdownify` drops or flattens (math, file links, video/audio, module redirects, iframes, `data-api-endpoint` references). Downstream tooling can use the flag to fall back to `html_url` for those artifacts instead of trusting the rendered Markdown.
- Pull Canvas Course module frontmatter now carries a structured `items:` list (canvas_id, type, title, url, indent, position, published) alongside the existing prose bullets. Lets LLMs walk modules without parsing Markdown.
- **Pull Canvas Course to Markdown** (`moade.canvasPullCourse`): materializes a Canvas course (syllabus, assignments, modules, published pages) as a sortable Markdown directory tree under a destination of your choosing. Each artifact carries a YAML frontmatter block with Canvas IDs, URLs, and a `pulled_at` timestamp; the course README lists a full manifest. Destination defaults to `~/Documents/Canvas Courses` and is overridable via the `moade.canvas.pullDestination` setting. Backed by `markdownify` for HTML→Markdown conversion (now bundled in the VSIX Python runtime).
- Pull Canvas Course is now cancellable from the progress notification; cancelling sends SIGTERM to the Python subprocess and rejects with `code === "ECANCELED"`. The staging directory is cleaned up so the previous on-disk snapshot is left intact.
- Per-page fetch failures during a pull are now captured per-entry (URL slug, title, error) and surfaced in a `## Page fetch errors` section of the course README; previously they were silently swallowed.
- Unit tests for the pure `canvas_lms.export` helpers (`slugify`, `parse_term_prefix`, `course_dirname`, `_frontmatter`, `html_to_markdown`, alphanumeric-prefix dedup, term-token generation). Run via `npm test` (chains with the JS dev test) or directly: `python3 scripts/canvas_lms/test_export.py`.
- Light/dark theme support for Moade syntax coloring. Marker, citation, reference, heading, and bracket/parenthesis colors now adapt automatically to the active VS Code theme via 11 theme-color contributions (`moade.argumentColor`, `moade.methodsColor`, `moade.objectionColor`, `moade.replyColor`, `moade.definitionColor`, `moade.annotationColor`, `moade.domainColor`, `moade.referenceColor`, `moade.theoremColor`, `moade.bracketColor`, `moade.parenthesisColor`). Each ships light/dark/high-contrast defaults; users can override per theme via `workbench.colorCustomizations`.
- Marker, citation, reference, section-heading, appendix, quote-block, and theorem-block coloring is now decoration-driven so the theme colors take effect across all VS Code themes — not just specific named ones.
- Full standalone Markdown syntax support (all standard Markdown features)
- Markdown heading detection in outline panel and folding
- Auto-closing pairs for Markdown syntax (backticks, bold, italic)
- HTML-style block comments for Markdown
- Indentation rules for Markdown lists
- Test files for Markdown and Moade integration
- Folding provider now covers plain `markdown` language ID so tab-indented ATX headings fold in `.md` files
- Indentation-based outline folding is now on by default; every line with deeper indentation than its predecessor folds under the nearest shallower (parent) line

### Changed
- Inciteful commands now delegate provider requests, graph SQL, normalization,
  and export behavior to the canonical `scripts/inciteful/` Python
  package. The extension bundles that package's complete runtime closure and
  retains JavaScript only for subprocess transport and VS Code presentation.
- Removed the global `editor.tokenColorCustomizations.textMateRules` block from `configurationDefaults`. Coloring now flows through the theme-color contributions above instead of force-applied hex values, so user-level `textMateRules` in `settings.json` no longer get clobbered by the extension's defaults.
- Removed the `moade.markdownHeadingColor`, `moade.markdownBracketColor`, and `moade.markdownParenthesisColor` settings; the corresponding theme colors (`moade.argumentColor`, `moade.bracketColor`, `moade.parenthesisColor`) replace them. To customize per theme, set `workbench.colorCustomizations` instead.
- Extended `parseSections()` to detect both LaTeX and Markdown headings
- Updated language configuration to support both LaTeX and Markdown comment styles
- Improved pattern priority order in grammar for better syntax highlighting
- `moade.enableParagraphFolding` default flipped from `false` to `true` (see Added above)
- Automations submenu: split the 3-state Text Completion cycle into a binary on/off toggle (`Text Completion: [YES] / NO`) plus a separate `Level: [Sentence] / Paragraph` picker that only appears when completion is on. Toggling off then on restores the previously-chosen level via a new hidden `moade.completion.lastLevel` setting.
- The Text Completion toggle now also flips VS Code's `editor.inlineSuggest.enabled` setting for the writing languages Moade activates on (`markdown`, `latex`, `markdown_latex_combined`, `moade`). Turning Text Completion off silences ghost-text suggestions from third-party AI extensions (Gemini Code Assist, Copilot, etc.) inside writing files; turning it back on removes the language-scoped override so the user's global default applies. Code-file workflows in other languages are unaffected.

### Removed
- `Moade: S -> Lineage` no longer silently falls back to OpenAlex, and
  `src/inciteful.js` no longer exports `openAlexTitleSearch`, `openAlexSearch`,
  `openAlexAutocomplete`, `openAlexGetWork`, `openAlexGetWorks`, or
  `searchPapersCombined`. Inciteful and OpenAlex now have explicit provider
  boundaries. Extension callers should import `src/openalex-client.js` and use
  `titleSearch`, `search`, `autocomplete`, `getWork`, or `getWorks`; callers
  that still want fallback behavior must compose Inciteful `searchPapers()`
  and OpenAlex `search()` explicitly and normalize the two result types at
  their own boundary.

### Fixed
- Inciteful similarity and importance results now use the live
  `adamic_adar`/`page_rank` schema, and the generated package imports
  successfully without an Inciteful API key.
- Pull Canvas Course `python-bridge` no longer leaks the cancellation listener (and the `proc` reference it captures) on completion. The Disposable returned by `vscode.CancellationToken.onCancellationRequested` is now released in the `settle` path.
- Pull Canvas Course VSIX bundle no longer ships `scripts/canvas_lms/test_export.py` — dev tests are pruned alongside `test_canvas.py`.
- Pull Canvas Course directory naming no longer duplicates term tokens (`fa25-...`) inside the course-code component, nor course-code tokens (`afroamer151-...`) at the start of the name component. The `<term>--<code>--<name>` triple now strips the longest common alphanumeric prefix between adjacent components.
- Pull Canvas Course slug truncation now snaps back to the last word boundary instead of cutting mid-word (no more `...afro-american-socie`).
- Pull Canvas Course page filenames now carry the same `NNNN-` ordering prefix as assignments and modules, eliminating the silent overwrite when two pages share a slugified title.
- Pull Canvas Course YAML frontmatter is now emitted by `PyYAML.safe_dump`, which correctly escapes all YAML-significant characters (leading `!`, `-`, `{`, `|`, `>`, `?`, `,`, `%`, `@`, backticks, etc.) instead of the prior hand-rolled `_yaml_scalar` that only handled `:#\n"'`. LLM tools that parse the frontmatter will no longer choke on edge cases.
- Pull Canvas Course is now atomic: contents are written to a hidden `.<dirname>.pulling-<pid>-<ts>` staging directory and swapped into place via `rename`. A killed or crashed pull leaves the previous snapshot untouched, and stale staging directories older than 24 hours are cleaned up at the start of each pull.
- Indented Markdown headings (e.g., a 4-tab-deep `# Footnote` inside a nested outline) no longer claim ownership of shallower prose that follows them. Section `endLine` calculation now terminates at the first subsequent non-blank line whose indent is less than the heading's own indent, in addition to the existing heading-hierarchy termination.
- Paragraph/indent folding now trims trailing blank lines from each fold range, so the blank line immediately before the next sibling stays visible when a section is collapsed — folded sections no longer slam directly into the next one.
- Spelling & Grammar submenu: `Spell Check: [YES] / NO` and `Grammar Check: [YES] / NO` no longer falsely show `[YES]` when the underlying cSpell or LTeX extension isn't installed. The status checks now short-circuit to `false` when the extension is absent, so the bracket reflects actual enablement.
- The "install LTeX" prompt that fires when grammar commands run on a system without LTeX now defaults to suggesting the maintained fork `neo-ltex.ltex` instead of the abandoned-since-2022 original `valentjn.vscode-ltex`.

## [0.1.0] - 2026-02-15

### Added
- Initial release of Moade
- Semantic marker system (@claim, @evidence, @methods, etc.)
- Citation diagnostics and completions
- Cross-reference validation
- Argument flow analysis
- Writing quality diagnostics (hedges, passive voice, nominalizations)
- Quote diagnostics (length, attribution, page locators)
- Terminology consistency checking
- Zotero integration (search, hover, notes)
- Inciteful + OpenAlex paper discovery
- Research templates (journal, dissertation, NIH, NSF, IRB)
- Document outline with markers
- Folding for sections, markers, and environments
- Build system with LaTeX and Pandoc support
- Word and character count with live status bar
- Project report generation
- Wikipedia and OED search commands

### Language Support
- LaTeX (`.tex`)
- Markdown (`.md`)
- Moade native (`.moade`, `.mtex`, `.mmd`)

### Diagnostics
- Citation validation
- Reference validation
- Heading normalization
- Hedge overuse detection
- Weak transition detection
- Passive voice detection
- Nominalization detection
- Undefined repeated terms
- Claims without support
- Missing objection handling
- Long quotes
- Missing quote attribution
- Quote page locators
- Terminology variants

### Integrations
- Zotero Web API
- Inciteful API
- OpenAlex API

### Commands
- Insert Document Template
- Build Active Document
- Build with Biber
- Convert with Pandoc
- View Active PDF
- Build and View PDF
- Refresh Diagnostics
- Pull Zotero Item Notes
- Search Papers (Inciteful + OpenAlex)
- Build Literature Review Seed Network
- Search Wikipedia
- Search OED
- Count Words and Characters
- Generate Project Report

---

## Version History Summary

- **0.1.0** (2026-02-15) - Initial release with full LaTeX support and Moade markers
- **Unreleased** - Added comprehensive Markdown support

---

## Upgrade Notes

### From Pre-Release to 0.1.0
No migration needed. First official release.

### Adding Markdown Support (Unreleased)
- All existing LaTeX functionality preserved
- Markdown headings now appear in outline alongside LaTeX sections
- `.mmd`, `.mtex`, and `.moade` files now have full Markdown syntax highlighting
- No configuration changes required

---

## Contributing

See `CONTRIBUTING.md` for how to suggest changes or report issues.
