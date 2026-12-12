# Moade — User Manual

**Moade** is a VS Code extension for academic writing in philosophy and the social sciences. It works inside LaTeX (`.tex`), Markdown (`.md`), and native Moade (`.moade`, `.mtex`, `.mmd`) files, providing argument-aware diagnostics, citation intelligence, research discovery, document templates, a build system, and context-menu reference lookups.

---

## Table of Contents

1. [Setup and Activation](#1-setup-and-activation)
2. [The @marker System](#2-the-marker-system)
3. [Folding](#3-folding)
4. [Outline Panel](#4-outline-panel)
5. [Completions](#5-completions)
6. [Go to Definition — Labels](#6-go-to-definition--labels)
7. [Diagnostics](#7-diagnostics)
8. [Code Actions (Quick Fixes)](#8-code-actions-quick-fixes)
9. [Zotero Integration](#9-zotero-integration)
10. [Inciteful Integration](#10-inciteful-integration)
11. [Wikipedia and OED Search](#11-wikipedia-and-oed-search)
12. [Word and Character Count](#12-word-and-character-count)
13. [Context Menu (Right-Click)](#13-context-menu-right-click)
14. [Templates](#14-templates)
15. [Snippets](#15-snippets)
16. [Build System](#16-build-system)
17. [Project Report](#17-project-report)
18. [Configuration Reference](#18-configuration-reference)
19. [Text Completion](#19-text-completion)

---

## 1. Setup and Activation

Install and verify the extension (VSIX, multi-editor CLI, Python runtime, smoke file, diagnostics) using **[INSTALL.md](INSTALL.md)**. After install, reload the window and confirm status-bar language mode **Moade** on a `.moade` / `.mtex` / `.mmd` file. Command Palette → **Moade: Check Installation Status** reports host health; **Moade: Refresh Diagnostics** runs the extension-host diagnostic engine (not a separate LSP).

### Supported file types

Moade activates automatically on these language IDs and extensions:

| Language ID                   | File extensions           |
|-------------------------------|---------------------------|
| `moade`                       | `.moade`, `.mtex`, `.mmd` |
| `latex`                       | `.tex`                    |
| `markdown`                    | `.md`                     |
| `markdown_latex_combined`     | `.md` (with LaTeX)        |

### Using Moade with `.tex` files

VS Code uses its built-in `latex` language ID for `.tex` files by default. Moade fully supports that language ID — diagnostics, completions, and markers all work without any extra configuration. If you want `.tex` files to carry the Moade language ID explicitly (for example, to use Moade-only snippets), add a file association to your VS Code user `settings.json`:

```json
"files.associations": {
  "*.tex": "moade"
}
```

### Workspace prerequisites

Moade scans your workspace automatically. Place these files anywhere inside the workspace:

- **`.bib` / `.bibtex`** — bibliography files (for citation completions and diagnostics)
- **`\label{...}` definitions** in any `.tex`, `.md`, `.moade`, `.mtex`, or `.mmd` file (for cross-reference completions and go-to-definition)

---

## 2. The @marker System

Markers are the foundation of Moade. They annotate the argumentative, evidential, or editorial function of any passage directly in your source file, as comments that are invisible in the compiled output.

### Marker syntax

**Inline marker** — annotates a single line:
```latex
% @claim
The racial state reproduces stratification through credentialing.
```

**Block marker** — wraps a multi-line passage:
```latex
% @claim:start
Whiteness functions as a form of property that accrues economic and
symbolic capital independently of individual intention.
% @claim:end
```

In Markdown files, use HTML comment syntax:
```markdown
<!-- @evidence:start -->
Survey data from Pew 2022 shows...
<!-- @evidence:end -->
```

### Default marker set

| Category       | Markers                                                                         |
|----------------|---------------------------------------------------------------------------------|
| **Argument**   | `claim`, `premise`, `warrant`, `rationale`, `argument`                          |
| **Evidence**   | `evidence`, `data`, `results`, `methods`, `support`, `citation`                 |
| **Dialectic**  | `counterargument`, `objection`, `rebuttal`, `reply`, `concession`               |
| **Content**    | `definition`, `quote`                                                            |
| **Disciplinary** | `stereotype`, `quantitative`, `qualitative`, `discipline`, `liberal`, `conservative` |
| **Editorial**  | `todo`, `revise`, `question`, `flag`, `note`                                    |

### Custom markers

Add or replace the default set by editing `moade.markers` in settings:

```json
"moade.markers": [
  "claim", "evidence", "objection", "reply",
  "fieldnote", "memo", "positionality"
]
```

Markers are case-insensitive at recognition time but stored lowercase.

### Marker semantics that affect diagnostics

Some markers carry analytical weight. Moade tracks three semantic groups:

- **Support markers**: `rationale`, `data`, `evidence`, `methods`, `results`, `citation`, `support`, `warrant`, `premise` — count as evidence backing a claim
- **Response markers**: `reply`, `counterargument`, `objection`, `rebuttal`, `concession` — signal dialectical engagement
- **Annotation markers**: `todo`, `revise`, `question`, `flag`, `note` — editorial reminders that appear in the Problems panel

---

## 3. Folding

Moade registers a folding provider that adds four folding layers on top of VS Code's built-in folding.

### Marker block folding

Any `% @marker:start` / `% @marker:end` pair becomes a foldable region:

```latex
% @evidence:start        ← fold start
The 1968 Fair Housing Act...
\parencite{massey1993}
% @evidence:end          ← fold end
```

Click the fold gutter or press `Ctrl+Shift+[` / `Cmd+Option+[` to fold.

### Section folding

LaTeX heading commands fold their entire content range:

```latex
\section{Introduction}   ← folds everything until the next same-level section
\subsection{Background}
```

Supported: `\part`, `\chapter`, `\section`, `\subsection`, `\subsubsection`, `\paragraph`, `\subparagraph`.

### Environment folding

These LaTeX environments fold automatically:

- Quote environments: `quote`, `quotation`, `displayquote`, `verse`
- Theorem-like: `theorem`, `lemma`, `proposition`, `corollary`, `proof`, `definition`, `remark`, `example`, `axiom`, `claim`, `argument`, `objection`, `reply`

```latex
\begin{quote}            ← fold start
"The relation between the races in the United States..."
\end{quote}              ← fold end
```

### Appendix folding

The entire `\appendix` block through `\end{document}` folds as a single region.

### Disabling folding

```json
"moade.enableFoldingProvider": false
```

---

## 4. Outline Panel

Open the Outline panel with `View → Outline` or `Ctrl+Shift+O`. Moade populates it with two layers:

### Section hierarchy

LaTeX sections appear as a nested tree, mirroring the document structure:

```
Chapter 1: Introduction to Whiteness Studies
  └─ Section: The Wages of Whiteness
       └─ Subsection: Material and Symbolic Capital
```

### Argument markers

Markers within each section appear as children of that section. The icon reflects the marker type:

| Icon type   | Markers                                              |
|-------------|------------------------------------------------------|
| Event       | `claim`, `argument`, `premise`, `warrant`            |
| Struct      | `evidence`, `data`, `results`, `methods`, `support`  |
| Interface   | `counterargument`, `objection`, `reply`, `rebuttal`, `concession` |
| Key         | `definition`, `citation`, `quote`                    |
| Property    | `todo`, `revise`, `question`, `flag`, `note`         |

**Example** — a section with two markers:

```
Section: Methods
  ├─ @data (inline)
  └─ @methods (block start)
```

Click any outline entry to jump directly to that line.

### Disabling the outline

```json
"moade.enableOutlineProvider": false
```

---

## 5. Completions

Moade provides three completion contexts, all triggered automatically as you type.

### Marker completions

Triggered after `% @` or `<!-- @`. Moade shows the full configured marker list:

```latex
% @ev|   ← type here
         evidence   Moade marker
         events     Moade marker (if added to moade.markers)
```

Selecting a marker inserts it. Use `mblock` or `mmark` snippets (see §12) for full block scaffolding.

### Citation key completions

Triggered inside any `\cite{...}`, `\parencite{...}`, `\footcite{...}`, `\textcite{...}`, `\autocite{...}`, `\nocite{...}` (and any `\*cite*` variant) after the opening brace:

```latex
\parencite{bon|
              bonilla-silva2006    Bibliography key (article)
              bonilla-silva2014    Bibliography key (book)
```

Completions are drawn from all `.bib` / `.bibtex` files in the workspace. Already-used keys in the same command argument are excluded from suggestions.

### Cross-reference completions

Triggered inside `\ref{...}`, `\eqref{...}`, `\autoref{...}`, `\cref{...}`, `\Cref{...}`, `\pageref{...}`, `\nameref{...}`, `\vref{...}`:

```latex
\cref{fig:|
           fig:whiteness-map     Workspace label
           fig:income-gap        Workspace label
```

---

## 6. Go to Definition — Labels

Press `F12` or right-click → **Go to Definition** while your cursor is on a label key inside any `\ref` command. Moade jumps to the corresponding `\label{...}` definition, even if it is in a different file in the workspace.

**Example:**

```latex
% cursor here ↓
\autoref{tab:logistic-regression}
```

→ jumps to:

```latex
\label{tab:logistic-regression}   % in results.tex, line 47
```

---

## 7. Diagnostics

Moade's diagnostics engine runs automatically on open, on change (debounced 500 ms), and on save. All problems appear in the Problems panel (`Ctrl+Shift+M` / `Cmd+Shift+M`) and as underlines in the editor.

Disable all diagnostics with:
```json
"moade.enableDiagnostics": false
```

### 7.1 Citation Diagnostics

**Unresolved citation key** (Warning)
Triggered when a citation key does not appear in any `.bib` file in the workspace.
```latex
\parencite{feagin2010}   ← wavy underline if feagin2010 is not in any .bib
```

**Duplicate citation key in same command** (Warning)
```latex
\parencite{bonilla-silva2006, bonilla-silva2006}   ← second key flagged
```

**Style profile mismatch** (Information)
Moade checks your configured `moade.styleProfile` and flags commands that don't match:

| Profile      | Preferred command      | Flagged commands                            |
|--------------|------------------------|---------------------------------------------|
| `apa`        | `\parencite`           | Any `\footcite` variant                     |
| `chicago`    | `\footcite`            | `\parencite`, `\textcite`, `\autocite`      |
| `department` | (your configured cmd)  | Anything other than that command            |

### 7.2 Cross-Reference Diagnostics

**Unresolved reference** (Warning)
```latex
\cref{sec:missing-section}   ← flagged if no \label{sec:missing-section} exists
```

**Duplicate label** (Warning)
If the same label key is defined in more than one file, every definition in the current file is flagged.

### 7.3 Heading Normalization (Information)

Moade checks section titles against title-case rules, ignoring small connecting words (`a`, `an`, `and`, `as`, `at`, `but`, `by`, `for`, `in`, `nor`, `of`, `on`, `or`, `per`, `the`, `to`, `up`, `vs`). Titles with LaTeX commands or math are skipped.

```latex
\section{the wages of whiteness}
% → "Heading can be normalized to 'The Wages of Whiteness'."
```

A quick fix applies the correction automatically (see §8).

### 7.4 Writing Quality Diagnostics

**Hedge overuse** (Information)
If a paragraph contains more than `moade.maxHedgesPerParagraph` (default: 3) hedging words — `maybe`, `perhaps`, `possibly`, `likely`, `arguably`, `somewhat`, `appears to`, `seems to`, `might`, `could`, `may` — the whole paragraph is flagged.

```latex
% paragraph using: "perhaps", "arguably", "might", "possibly" → flagged at 4 hedges
```

**Weak transitions** (Information)
Common weak sentence openers are flagged:

- `Additionally`, `Also`, `Furthermore`, `Moreover`, `In addition`
- `It should be noted that`, `It is important to note that`

```latex
Furthermore, the data confirm...
% → "Weak transition 'Furthermore'; consider a stronger logical connector."
```

**Passive voice** (Information)
Patterns matching `is/are/was/were/be/been/being + past participle`:

```latex
The argument was rejected by the committee.
% → "Possible passive voice; consider active framing where clarity benefits."
```

**Nominalization** (Information)
"The [noun] of" patterns drawn from common verb-to-noun transforms:

```latex
the implementation of new policies
% → "Nominalization 'the implementation of' detected; consider a direct verbal form."
```

**Undefined repeated term** (Hint)
A quoted term (`"term"` or `"term"`) that appears at least twice without a nearby `@definition` marker or the word `define` / `definition` in context:

```latex
% "racial capitalism" appears 3 times with no @definition marker → hint
```

### 7.5 Annotation Marker Diagnostics

Annotation markers surface as Problems panel entries so they are easy to track:

| Marker     | Severity | Example                                |
|------------|----------|----------------------------------------|
| `@todo`    | Warning  | `% @todo: expand the methods section` |
| `@revise`  | Warning  | `% @revise: this argument is weak`    |
| `@question`| Info     | `% @question: check Bonilla-Silva`    |
| `@flag`    | Info     | `% @flag: possible IRB issue`         |

### 7.6 Argument Flow Diagnostics

**Claim without support** (Warning)
A `@claim` marker with no support marker or citation within the next 60 lines (or before the next claim) is flagged.

```latex
% @claim
Colorblind ideology legitimizes racial inequality.
% ← no @evidence, @data, @rationale, or \parencite{...} for 60 lines → warning
```

**Unsupported inference** (Information)
If a line contains `therefore`, `thus`, `hence`, or `consequently` with no support marker in the preceding 4 lines:

```latex
Therefore, structural racism persists.
% → "Inference marker found without recent support cue."
```

**Missing objection handling** (Information)
If the document contains any `@claim` marker but no dialectical response markers (`@counterargument`, `@objection`, `@reply`, `@rebuttal`, `@concession`), the first claim is flagged:

```latex
% → "Claims detected without objection/counterargument/reply markers."
```

### 7.7 Quote Diagnostics

**Long quote** (Warning)
Quote environments exceeding `moade.maxQuoteWords` (default: 80 words) are flagged.

```latex
\begin{quotation}
[... 120-word excerpt ...]   ← Warning: "Quote block contains 120 words (limit: 80)."
\end{quotation}
```

**Missing attribution after quote** (Warning)
A quote environment with no `\cite`, `\footcite`, or `\footnote` within 2 lines of its closing `\end{...}`:

```latex
\begin{quote}
"Racism is ordinary, not aberrational..."
\end{quote}
% ← no citation here or on the next 2 lines → "Quote block appears without nearby attribution/citation."
```

A quick fix inserts a citation placeholder (see §8).

**Direct quote missing page locator** (Information)
An inline direct quote (15+ characters between smart or straight quotes) that has a `\cite` but no page reference pattern (`p. N` or `[...N...]`):

```latex
"racial contract determines" \parencite{mills1997}
% → "Direct quote citation may need a page locator (e.g., [p. 10])."
```

### 7.8 Terminology Consistency

Moade builds a workspace-wide terminology index from all text files. It identifies hyphenated and spaced compound terms (e.g., `race-making` vs. `race making`) and flags departures from the dominant form in the current file.

```latex
% workspace uses "race-making" 12 times, "race making" 3 times
race making   ← "Terminology variant 'race making' differs from dominant workspace form 'race-making'."
```

Disable:
```json
"moade.enableTerminologyDiagnostics": false
```

Force a refresh of the workspace index:
`Cmd+Shift+P` → **Moade: Refresh Diagnostics**

---

## 8. Code Actions (Quick Fixes)

Two quick fixes are available. Activate via the lightbulb (`Ctrl+.` / `Cmd+.`) or right-click → **Quick Fix**.

### Insert citation placeholder

Available when a quote block is missing its attribution (diagnostic `moade.missingCitationAfterQuote`). Inserts `\parencite{TODO}` (or `\footcite{TODO}` for Chicago profile) at the end of the closing `\end{...}` line.

**Before:**
```latex
\end{quote}
```
**After:**
```latex
\end{quote} \parencite{TODO}
```

### Normalize heading

Available when a heading title doesn't follow title case (diagnostic `moade.headingNormalization`). Replaces the title in-place.

**Before:**
```latex
\section{the wages of whiteness in academic labor}
```
**After:**
```latex
\section{The Wages of Whiteness in Academic Labor}
```

---

## 9. Zotero Integration

### Setup

The extension delegates to the canonical Zotero client. Generate a key at
`https://www.zotero.org/settings/keys` (enable library read access) and place
it only in `<VS Code User config>/.env/zotero_api.key (for example ~/Library/Application Support/Code/User/.env/zotero_api.key on macOS)`.
Do not configure a Zotero key, user id, group id, or script path in VS Code
settings. Library selection is owned by the canonical client and project
registry, not by extension settings.

### Command: Search Zotero Library

`Cmd+Shift+P` → **Moade: S -> Zotero**
Or: right-click → **Moade** → **S -> Zotero**

The command runs a four-step wizard. All steps except the first can be skipped by pressing Escape (scope) or Enter on an empty value.

**Step 1 — Query input**

The input box pre-populates with your current selection or the word under the cursor. You can include author name and year directly in the query — Zotero's title-creator-year search handles them:

```
racial capitalism bonilla-silva 2018
```

**Step 2 — Search scope**

A Quick Pick offers two options (press Escape to use the default):

| Option | Zotero `qmode` | Searches |
|--------|---------------|----------|
| Title, author, year (default) | `titleCreatorYear` | Title, creator names, publication year |
| All fields including abstract | `everything` | All fields: title, abstract, tags, notes |

Use "All fields" when you remember a phrase from an abstract but not the author or title.

**Step 3 — Results Quick Pick**

Up to 30 results appear. Each item shows:
- **Label**: Author(s), year, and title (truncated to 80 characters)
- **Description**: Zotero item key
- **Detail**: First 150 characters of the abstract (or item type if no abstract)

You can type to filter results by title, key, or abstract text.

**Step 4 — Action menu**

After selecting an item, choose what to do with it:

| Action | Result |
|--------|--------|
| Insert `\parencite{KEY}` | Inserts the citation command at the cursor (command matches your style profile) |
| Render formatted citation | Prompts for a CSL style ID and opens a preview of the formatted bibliography entry |
| Export BibTeX for this item | Opens the BibTeX entry in a new editor tab |
| Show full abstract | Prints the full abstract, authors, journal, and DOI in the Output panel |

**Example — full workflow:**

```
Query:    "racial capitalism"
Scope:    Title, author, year (default)
Results:  Robinson (1983) Black Marxism   [XYZ98765]
          → abstract preview: "This work establishes the concept of racial capitalism…"
Action:   Insert \parencite{XYZ98765}
→ inserts: \parencite{XYZ98765} at cursor
```

**Example — render a Chicago citation:**

```
Query:    "bonilla-silva colorblind"
Scope:    default
Results:  Bonilla-Silva (2006) Racism without Racists   [ABC12345]
Action:   Render formatted citation
Style:    chicago-author-date
→ opens preview: Bonilla-Silva, Eduardo. 2006. Racism without Racists…
```

**Example — abstract search:**

```
Query:    "epistemic injustice testimony credibility"
Scope:    All fields including abstract
→ surfaces items whose abstracts contain these terms even if not in the title
```

### Hover: Citation Preview

When your cursor rests on a citation key inside any `\cite{...}` variant, Moade fetches the item from Zotero and shows a hover card:

```
**Racism without Racists**
*Bonilla-Silva, Eduardo*
_American Sociological Review_
(2006)
DOI: 10.1177/...
```

No key press needed — hover automatically.

### Command: Pull Zotero Notes into Document

`Cmd+Shift+P` → **Moade: Pull Zotero Item Notes into Document**

1. Enter the Zotero item key (e.g., `ABC12345`) when prompted.
2. All notes attached to that item are inserted at the cursor as `@note` blocks:

```latex
% @note:start
This is a note I wrote in Zotero about racial capitalism...
% @note:end
```

---

## 10. Inciteful Integration

No authentication or API key is required. Moade routes citation-network work
through its bundled copy of the canonical Inciteful package.

### Command: S -> Lineage

`Cmd+Shift+P` → **Moade: S -> Lineage**

1. Type a search query (author, title, concept).
2. Available results appear in a Quick Pick (the current public search service
   typically returns about 10; the interface caps the list at 30).
3. Select a paper, then choose an action:

| Action                           | Result                                                              |
|----------------------------------|---------------------------------------------------------------------|
| **Find similar papers**          | Opens a Markdown preview ranked by Inciteful's citation-network similarity metrics |
| **Find important papers**        | Opens a Markdown preview emphasizing influential papers in the seed graph |
| **Open paper in browser**        | Opens the DOI URL or the Inciteful paper page in your browser       |
| **Export BibTeX**                | Opens a new editor tab with the BibTeX entry from Inciteful         |

**Example:**

```
Search: racial state Du Bois
→ (2016) Du Bois and the Question of the Color Line [W1234567890]
   Action: Export BibTeX → opens new BibTeX tab
```

This command searches Inciteful only. It no longer silently substitutes
OpenAlex results when Inciteful is unavailable or returns no matches, so the
provider shown by the command is always unambiguous. Extension developers who
need OpenAlex metadata should use `src/openalex-client.js`; an intentional
two-provider fallback must be composed explicitly as described in
[`API_INTEGRATION.md`](API_INTEGRATION.md#migration-from-the-former-mixed-incitefulopenalex-module).

### Command: Build Literature Review Seed Network

`Cmd+Shift+P` → **Moade: Build Literature Review Seed Network**

Enter one or more paper IDs (DOI, OpenAlex, PubMed, or arXiv identifiers,
comma-separated). Moade combines similar, important, and co-cited candidates
from the shared citation graph, deduplicates them, and returns up to 30 records.
When one strategy fails but others succeed, the result includes a partial-result
notice instead of discarding the usable records.

```
Input: 10.1086/230538, W2741809807

Output (Markdown document):
# Literature Review Seed Network

2 seed papers; 1,234 papers in the seed graph

1. **Racial Formation in the United States** (1986)
   Adamic-Adar: 0.8921 | PageRank: 0.003421
2. **The New Jim Crow** (2010)
   Adamic-Adar: 0.8744 | PageRank: 0.002188
...
```

Use this to identify missing citations or frame your literature review.

---

## 11. Wikipedia and OED Search

These commands open a browser search for the selected text (or the word under the cursor). They work in any file type, not just Moade documents, and are available from the Command Palette and the right-click **Moade** context menu.

### Command: Search Wikipedia

`Cmd+Shift+P` → **Moade: Search Wikipedia**
Or: right-click selected text → **Moade** → **Moade: Search Wikipedia**

Opens `https://en.wikipedia.org/wiki/Special:Search?search=QUERY` in your default browser. Uses the current selection; falls back to the word under the cursor if nothing is selected.

**Example:**

You are writing about structural racism. Place your cursor on the phrase or select it:

```latex
\section{Structural Racism as an Analytic Frame}
% cursor on "Structural Racism"
```

Run **Moade: Search Wikipedia** → browser opens the Wikipedia full-text search for "Structural Racism".

**Tip:** This is fastest as a keybinding. Add one in `keybindings.json`:
```json
{ "key": "ctrl+shift+w", "command": "moade.searchWikipedia", "when": "editorTextFocus" }
```

---

### Command: Search OED

`Cmd+Shift+P` → **Moade: Search OED (requires subscription)**
Or: right-click selected text → **Moade** → **Moade: Search OED (requires subscription)**

Opens `https://www.oed.com/search/dictionary/?scope=Entries&q=QUERY`. Useful for tracing etymology and precise definitional boundaries when building an argument.

> **Note:** The OED requires a paid personal or institutional subscription. If you are not authenticated, the browser will redirect to the OED login page.

**Example:**

You are writing about the term "discipline" in Foucault and want to check the OED's earliest senses:

```latex
% @definition:start
"Discipline" refers to both the training of the body and the
```

Select `discipline` → run **Moade: Search OED** → OED opens on the entry for "discipline".

---

## 12. Word and Character Count

### Live status bar

A live word count appears in the bottom-right status bar whenever a supported file is open:

```
✏ 3,241w          ← whole document, no selection
✏ 87w sel         ← active selection
```

- The count strips LaTeX commands before counting. Moade strips citation commands (`\parencite`, `\textcite`), formatting commands (`\textbf`, `\emph`), environments (`\begin{quote}…\end{quote}`), and inline math (`$…$`) before computing the word tally.
- Click the status bar item to trigger the detailed count command.
- The count updates live as you type or change the selection.

### Command: Count Words and Characters

`Cmd+Shift+P` → **Moade: Count Words and Characters**
Or: right-click → **Moade** → **Moade: Count Words and Characters**
Or: click the status bar item.

Shows a notification with:

| Metric | Description |
|--------|-------------|
| Words | Prose words after stripping LaTeX commands, math, and comments |
| Sentences | Approximate sentence count (`.`, `!`, `?` terminators) |
| Characters | Total character count including whitespace |
| Non-whitespace | Character count excluding spaces, tabs, newlines |

If text is **selected**, counts apply to the selection. If nothing is selected, counts apply to the **whole document**.

**Example — checking an NIH abstract word limit (150 words):**

Select the content of your abstract, then run **Moade: Count Words and Characters**:

```
Selection — Words: 148 | Sentences: 6 | Characters: 982 | Non-whitespace: 821
```

**Example — checking a grant section for word bloat:**

Select a `\section{Significance}` block → the count tells you whether you are under the 600-word NIH page limit for that section.

**What is stripped before counting:**

| Pattern stripped | Example |
|-----------------|---------|
| LaTeX environments | `\begin{quote}...\end{quote}` |
| Display math | `$$E = mc^2$$` |
| Inline math | `$\alpha$` |
| Commands with args | `\parencite`, `\textbf`, `\emph` (with their arguments) |
| Bare commands | `\noindent`, `\newpage` |
| Comment lines | `% @claim:start` |

---

## 13. Context Menu (Right-Click)

Moade adds a **Moade** submenu to the editor right-click context menu. This keeps all Moade commands accessible without memorizing Command Palette names.

### How to open it

Right-click anywhere in an open document → scroll to **Moade** at the bottom of the context menu → hover to expand the submenu.

### Submenu contents

| Item | When visible | Action |
|------|-------------|--------|
| **Moade: S -> Wikipedia** | Text selected | Open selection in Wikipedia |
| **Moade: S -> OED** | Text selected | Open selection in OED |
| **Moade: S -> Zotero** | Editor focused | Run the enhanced Zotero search wizard |
| **Moade: S -> Lineage** | Editor focused | Run Inciteful citation-graph search |
| **Moade: # Characters and Words** | Editor focused | Show word/sentence/character count |
| **Moade: Templates** | Editor focused | Choose and insert a document template |
| **Moade: Build .pdf** | Editor focused | Build active document and open PDF |

### Example workflow — look up a concept while writing

1. While drafting, you encounter the concept "racial contract."
2. Select `racial contract` in your document.
3. Right-click → **Moade** → **S -> Wikipedia** — background context opens in browser.
4. Right-click → **Moade** → **S -> Zotero** — search your library for "racial contract mills" to find the Mills citation.
5. Select the citation key from the Quick Pick, choose **Insert** → `\parencite{mills1997}` inserted at cursor.

---

## 14. Templates

`Cmd+Shift+P` → **Moade: Insert Document Template**

A Quick Pick shows all available templates. If the document is non-empty, you are asked whether to insert at the cursor or replace the entire document.

### Available templates

| Template ID      | Label                                                        |
|------------------|--------------------------------------------------------------|
| `journal`        | Journal Article                                              |
| `conference`     | Conference Paper                                             |
| `dissertation`   | Dissertation Chapter                                         |
| `nihAims`        | NIH Specific Aims Page                                       |
| `nihStrategy`    | NIH Research Strategy (Significance / Innovation / Approach) |
| `nsfProject`     | NSF Project Description                                      |
| `litReview`      | Literature Review                                            |
| `reviewers`      | Response to Reviewers                                        |
| `annotatedBib`   | Annotated Bibliography Entry                                 |
| `irbProtocol`    | IRB Protocol Scaffold                                        |

### Example: Journal Article template output

```latex
\section{Introduction}
% @claim:start
State your core claim and contribution.
% @claim:end

\section{Literature Review}
% @evidence:start
Situate your contribution relative to existing scholarship.
% @evidence:end

\section{Methods}
% @methods:start
Describe data, sampling, and analytic strategy.
% @methods:end

\section{Results}
% @results:start
Report core findings with citation-backed interpretation.
% @results:end

\section{Discussion}
% @counterargument:start
Address the strongest alternative interpretation.
% @counterargument:end
% @reply:start
Respond with evidence and scope conditions.
% @reply:end

\section{Conclusion}
% @claim
Restate contribution, implications, and next steps.
```

### Example: NIH Specific Aims output

```latex
\section*{Specific Aims}

% @claim:start
Opening significance statement. State the problem, gap, and why it matters.
% @claim:end

\textbf{Long-Term Goal:} TODO
\textbf{Overall Objective:} TODO
\textbf{Central Hypothesis:} TODO
\textbf{Rationale:} TODO

We will test our central hypothesis via the following Specific Aims:

\textbf{Aim 1:} TODO. % @claim
TODO: Aim 1 description and expected outcomes.

\textbf{Aim 2:} TODO. % @claim
TODO: Aim 2 description and expected outcomes.

% @results:start
Expected outcomes, innovation, and impact on the field.
% @results:end
```

---

## 15. Snippets

Snippets are available in all supported languages. Trigger them by typing the prefix and pressing `Tab`.

| Prefix          | Snippet                                          | Description                                   |
|-----------------|--------------------------------------------------|-----------------------------------------------|
| `mblock`        | Marker Block                                     | A `% @marker:start / end` pair with tab-stop picker for the marker name |
| `mmark`         | Inline Marker                                    | A single `% @marker` line                     |
| `mabstract`     | Abstract Scaffold                                | `\begin{abstract}` with claim/methods/results blocks |
| `mlit`          | Literature Review Paragraph                      | Evidence block with gap-framing pattern       |
| `mobjreply`     | Objection/Reply Pair                             | `@objection:start/end` + `@reply:start/end`   |
| `mpremise`      | Premise + Warrant                                | Formal argument P1/warrant scaffold           |
| `mmethodpara`   | Methods Paragraph                                | Data + method + identification strategy       |
| `mconclusion`   | Conclusion Paragraph                             | Claim + results restatement                   |
| `mtodo`         | Todo Annotation                                  | `% @todo: ...`                                |
| `mrevise`       | Revise Annotation                                | `% @revise: ...`                              |
| `mzsearch`      | Zotero Search Trigger                            | Inline Zotero search comment                  |
| `mjournal`      | Journal Article Skeleton                         | Full section structure with markers           |
| `mconference`   | Conference Paper Skeleton                        | Problem/argument/evidence/takeaways skeleton  |
| `mchapter`      | Dissertation Chapter Skeleton                    | Full chapter with theory/data/methods/replies |
| `mnih-aims`     | NIH Specific Aims                                | NIH aims page with tab stops                  |
| `mnsf`          | NSF Project Description                          | NSF description structure with tab stops      |
| `mreviewers`    | Response to Reviewers                            | Point/response/change-made scaffold           |

### Example: `mblock`

Type `mblock` + `Tab`:
```latex
% @claim:start
|
% @claim:end
```
The first tab stop opens a menu to choose the marker type. The cursor lands in the middle on accept.

### Example: `mobjreply`

Type `mobjreply` + `Tab`:
```latex
% @objection:start
A plausible objection is that |
% @objection:end
% @reply:start
In reply, I show that |, supported by |.
% @reply:end
```

---

## 16. Build System

### Command: Build Active Document

`Cmd+Shift+P` → **Moade: Build Active Document**

If the **LaTeX Workshop** extension is installed, Moade delegates to it. Otherwise, Moade opens a terminal and runs the detected LaTeX engine:

```
lualatex -interaction=nonstopmode "/path/to/document.tex"
```

Engine detection order (from `moade.latexEngine`):
1. If set to a specific value (`pdflatex`, `xelatex`, `lualatex`), use that.
2. If `auto` (default), probe `PATH`: `lualatex` → `xelatex` → `pdflatex`.

Standard TeX bin paths are checked on macOS (`/Library/TeX/texbin/`) and Linux.

### Command: Build with Biber (Full Pass)

`Cmd+Shift+P` → **Moade: Build with Biber (Full Pass)**

Runs the standard four-step LaTeX + Biber bibliography workflow in a terminal:

```
lualatex document.tex && biber document && lualatex document.tex && lualatex document.tex
```

Use this when adding new citations or if bibliography output is stale.

### Command: Convert with Pandoc

`Cmd+Shift+P` → **Moade: Convert with Pandoc**

Converts the active file to PDF using Pandoc with `xelatex` as the PDF engine:

```
pandoc "document.tex" -o "document.pdf" --pdf-engine=xelatex
```

Useful for Markdown files or when you want Pandoc's document model instead of a full LaTeX compile.

### Command: View Active PDF

`Cmd+Shift+P` → **Moade: View Active PDF**

If LaTeX Workshop is installed, delegates to its viewer. Otherwise, opens the `.pdf` corresponding to the active file using the system default PDF viewer.

### Command: Build and View PDF

`Cmd+Shift+P` → **Moade: Build and View PDF**

Runs **Build Active Document** followed by **View Active PDF** in sequence.

---

## 17. Project Report

`Cmd+Shift+P` → **Moade: Generate Project Report**

Scans all text files in the workspace and opens a Markdown document with a complete health report. Sections:

### Bibliography Health
- Number of `.bib` files found
- Total bibliography entries
- Number of cited keys
- Unresolved citations (keys used in `\cite{...}` but not in any `.bib`)
- Duplicate keys across files
- Unused keys (in `.bib` but never cited)
- Full list of unresolved keys

### Cross-Reference Health
- Defined labels count
- Referenced labels count
- Unresolved references (used in `\ref{...}` with no matching `\label{...}`)
- Full list of unresolved keys

### Annotation Markers
Count of each annotation type across the entire project:
```
- @todo: 12
- @revise: 5
- @question: 3
- @flag: 1
- @note: 8
```

### Glossary Index
All `\newglossaryentry{...}` definitions found in the project.

### Acronym Tracker
All `\newacronym{key}{short}{long}` definitions:
```
`CRT` → CRT (Critical Race Theory)
`IRB` → IRB (Institutional Review Board)
```

### Terminology Consistency
Terms with more than one orthographic form across the project, sorted by canonical form:
```
`racemaking`: race-making (12), race making (3)
`statebuilding`: state-building (8), state building (1)
```

---

## 18. Configuration Reference

All settings live under the `moade.*` namespace. Open with `Cmd+Shift+P` → **Preferences: Open Settings (UI)** and search "Moade", or edit `settings.json` directly. Settings are grouped by prefix below.

### Diagnostics, markers, build

| Setting                                    | Type      | Default       | Description |
|--------------------------------------------|-----------|---------------|-------------|
| `moade.enableDiagnostics`                  | boolean   | `true`        | Master switch for all diagnostics |
| `moade.enableFoldingProvider`              | boolean   | `true`        | Master switch for marker/section/environment folding |
| `moade.enableParagraphFolding`             | boolean   | `true`        | Indentation-based outline folding — any line with deeper indent than its predecessor folds under the nearest shallower (parent) line |
| `moade.enableOutlineProvider`              | boolean   | `true`        | Enable outline panel with sections and markers |
| `moade.enableTerminologyDiagnostics`       | boolean   | `true`        | Flag terminology variants inconsistent with workspace dominant form |
| `moade.maxQuoteWords`                      | number    | `80`          | Word count above which quote blocks generate a warning |
| `moade.maxHedgesPerParagraph`              | number    | `3`           | Hedging terms per paragraph above which a warning fires |
| `moade.styleProfile`                       | string    | `"apa"`       | `"apa"`, `"chicago"`, or `"department"` — governs citation command diagnostics |
| `moade.departmentPreferredCitationCommand` | string    | `"parencite"` | Preferred command for `"department"` profile (without backslash) |
| `moade.latexEngine`                        | string    | `"auto"`      | `"auto"`, `"pdflatex"`, `"xelatex"`, or `"lualatex"` |
| `moade.markers`                            | string[]  | (27 defaults) | Full list of recognized marker names; replaces defaults entirely if set |
| `moade.diagnosticsExclude`                 | string[]  | `["**/MANUAL.md", "**/README.md"]` | Glob patterns for files to skip entirely during diagnostic scanning |

### Zotero

Zotero has no VS Code credential or path settings. The extension uses the
canonical client and its sole private key-file source; see §9.

### Text completion (`moade.completion.*`)

See §19 for setup details.

| Setting                            | Type    | Default                      | Description |
|------------------------------------|---------|------------------------------|-------------|
| `moade.completion.level`           | string  | (off)                        | Default mode: `off`, `sentence`, or `paragraph` |
| `moade.completion.model`           | string  | `"claude-3-haiku-20240307"`  | Claude model ID used for completion |
| `moade.completion.temperature`     | number  | `0.7`                        | Creativity (0.0–1.0) |
| `moade.completion.contextLines`    | number  | `10`                         | Lines of context before cursor sent to Claude |

### Unified Grants Search (`moade.unifiedGrants.*`)

See API_INTEGRATION.md §9 for the full unified grants feature.

| Setting                                        | Type    | Default           | Description |
|------------------------------------------------|---------|-------------------|-------------|
| `moade.unifiedGrants.enableNIH`                | boolean | `true`            | Enable NIH in unified grants search |
| `moade.unifiedGrants.enableNSF`                | boolean | `true`            | Enable NSF in unified grants search |
| `moade.unifiedGrants.enableGrantsGov`          | boolean | `true`            | Enable Grants.gov in unified grants search |
| `moade.unifiedGrants.mergeStrategy`            | string  | `"chronological"` | `"chronological"`, `"amount"`, `"grouped"`, or `"interleaved"` |
| `moade.unifiedGrants.deduplication`            | boolean | `true`            | Remove duplicate grants across sources |
| `moade.unifiedGrants.timeout`                  | number  | `30000`           | Timeout in ms for each API search |

### Other API clients

These settings override the bundled Python scripts under `scripts/` or provide API keys where needed. See API_INTEGRATION.md for per-source detail.

| Setting                            | Type    | Default       | Description |
|------------------------------------|---------|---------------|-------------|
| `moade.inciteful.scriptPath`       | string  | (bundled)     | Custom path to the `inciteful/` package directory, its `__init__.py`, or a compatibility `inciteful.py` module |
| `moade.openalex.scriptPath`        | string  | (bundled)     | Custom path to `openalex.py` |
| `moade.openalex.mailto`            | string  | `""`          | Email for OpenAlex "polite pool" |
| `moade.nih.packagePath`            | string  | (bundled)     | Custom path to the `nih/` package |
| `moade.arch.scriptPath`            | string  | (bundled)     | Custom path to `arch.py` (Internet Archive) |
| `moade.arch.accessKey`             | string  | `""`          | Internet Archive S3 access key |
| `moade.arch.secretKey`             | string  | `""`          | Internet Archive S3 secret key |
| `moade.books.scriptPath`           | string  | (bundled)     | Custom path to `google_books.py` |
| `moade.books.apiKey`               | string  | `""`          | Google Books API key (optional, raises rate limit) |
| `moade.grants.scriptPath`          | string  | (bundled)     | Custom path to `grants_gov.py` |
| `moade.grants.apiKey`              | string  | `""`          | Grants.gov API key (optional) |
| `moade.nsf.scriptPath`             | string  | (bundled)     | Custom path to `nsf_api.py` |
| `moade.nsf.rateLimit`              | number  | `1.0`         | NSF API requests-per-second limit |
| `moade.publica.scriptPath`         | string  | (bundled)     | Custom path to `publica_forensics.py` |
| `moade.publica.timeout`            | number  | `30000`       | Timeout in ms for ProPublica Forensics calls |
| `moade.publica.apiKey`             | string  | `""`          | ProPublica Forensics API key (optional) |
| `moade.dw.scriptPath`              | string  | (bundled)     | Custom path to `dw_rss.py` |
| `moade.dw.timeout`                 | number  | `30000`       | Timeout in ms for DW RSS calls |
| `moade.box.scriptPath`             | string  | (bundled)     | Custom path to `box.py` |

### Commands Reference

| Command                       | Palette title                             | Default shortcut |
|-------------------------------|-------------------------------------------|------------------|
| `moade.insertTemplate`        | Moade: Templates                          | —                |
| `moade.buildDocument`         | Moade: Build Active Document              | —                |
| `moade.buildWithBiber`        | Moade: Build with Biber (Full Pass)       | —                |
| `moade.buildWithPandoc`       | Moade: Convert with Pandoc                | —                |
| `moade.viewPdf`               | Moade: View Active PDF                    | —                |
| `moade.buildAndView`          | Moade: Build .pdf                         | —                |
| `moade.refreshDiagnostics`    | Moade: Refresh Diagnostics                | —                |
| `moade.zoteroSearchZotPy`     | Moade: S -> Zotero                        | —                |
| `moade.zoteroPullNotes`       | Moade: Pull Zotero Item Notes into Document | —              |
| `moade.incitefulSearch`       | Moade: S -> Lineage                       | —                |
| `moade.buildLitReviewSeed`    | Moade: Build Literature Review Seed Network | —             |
| `moade.searchWikipedia`       | Moade: S -> Wikipedia                     | —                |
| `moade.searchOED`             | Moade: S -> OED                           | —                |
| `moade.countText`             | Moade: # Characters and Words             | —                |
| `moade.projectReport`         | Moade: Generate Project Report            | —                |

Assign shortcuts via **Preferences: Open Keyboard Shortcuts (JSON)** — see Section 11 for examples.

### Minimal settings.json for a sociology dissertation

```json
{
  "moade.styleProfile": "chicago",
  "moade.maxQuoteWords": 100,
  "moade.maxHedgesPerParagraph": 4
}
```

### Minimal settings.json for an NIH grant

```json
{
  "moade.styleProfile": "apa",
  "moade.maxQuoteWords": 40,
  "moade.maxHedgesPerParagraph": 2
}
```

---

## 19. Text Completion

Moade includes AI-powered text completion using Claude (Anthropic API). You can complete sentences or paragraphs directly from the right-click context menu.

### Features

- **Three Modes**:
  - **Off**: No automatic completion
  - **Sentence**: Complete one sentence
  - **Paragraph**: Complete 3-5 sentences

- **Context-Aware**: Uses preceding text to generate natural continuations
- **LaTeX/Academic Writing Optimized**: Claude understands academic writing style and LaTeX syntax

### Installation

#### 1. Install Dependencies

The Anthropic SDK needs to be installed. From the Moade extension directory:

```bash
cd "/path/to/moade"
npm install @anthropic-ai/sdk
```

**Note**: If `npm` is not available in your shell, you can:
- Install it via Homebrew: `brew install node`
- Or use VS Code's integrated terminal which may have Node.js in PATH

#### 2. Get Your Anthropic API Key

1. Go to https://console.anthropic.com/settings/keys
2. Sign in or create an account (free $5 credit included)
3. Click "Create Key"
4. Give it a name (e.g., "Moade Text Completion")
5. Copy the API key (starts with `sk-ant-api03-...`)

#### 3. Add API Key to .env Folder

**Option A: Create from template**
```bash
cd "$HOME/Library/Application Support/Code/User/.env"
cp anthropic_api.key.template anthropic_api.key
# Edit anthropic_api.key and paste your key (just the key, no quotes)
```

**Option B: Create directly**
```bash
echo "sk-ant-api03-YOUR-KEY-HERE" > "$HOME/Library/Application Support/Code/User/.env/anthropic_api.key"
```

**Option C: Manual creation**
1. Navigate to: `$HOME/Library/Application Support/Code/User/.env/`
2. Create file: `anthropic_api.key`
3. Paste your API key (just the key, no quotes or extra text)
4. Save the file

#### 4. Reload VS Code

Press `Cmd+Shift+P` → "Developer: Reload Window" to reload Moade with the new completion engine.

### Usage

#### From Context Menu (Right-Click)

1. Place cursor where you want to continue writing
2. Right-click in the editor
3. Select **Moade** submenu
4. Choose:
   - **Complete Sentence** - Generate one sentence
   - **Complete Paragraph** - Generate 3-5 sentences
   - **Select Completion Level** - Change default mode (off/sentence/paragraph)

#### From Command Palette

Press `Cmd+Shift+P` and search:
- `Moade: Complete Sentence`
- `Moade: Complete Paragraph`
- `Moade: Select Completion Level`
- `Moade: Toggle Text Completion`

#### Keyboard Shortcuts (Optional)

You can add custom keybindings in VS Code settings:

```json
{
  "key": "cmd+shift+.",
  "command": "moade.completeSentence",
  "when": "editorTextFocus"
},
{
  "key": "cmd+shift+/",
  "command": "moade.completeParagraph",
  "when": "editorTextFocus"
}
```

### Pricing

Claude API uses pay-as-you-go pricing:
- **Claude 3.5 Sonnet**: ~$3 per million input tokens, ~$15 per million output tokens
- **Typical completion**: $0.01-0.05 per completion
- **New users**: $5 free credit

Example costs:
- 100 sentence completions: ~$1-2
- 100 paragraph completions: ~$3-5

### Troubleshooting

#### Error: "Anthropic API key not found"

**Fix**: Ensure `anthropic_api.key` exists in the `.env` folder and contains your key.

```bash
ls -la "$HOME/Library/Application Support/Code/User/.env/anthropic_api.key"
cat "$HOME/Library/Application Support/Code/User/.env/anthropic_api.key"
```

The file should show your API key (starting with `sk-ant-api03-`).

#### Error: "Invalid Anthropic API key"

**Fix**: Your API key may be incorrect or expired. Get a new one from https://console.anthropic.com/settings/keys

#### Error: "Rate limit exceeded"

**Fix**: Wait a moment and try again. Consider upgrading your Anthropic plan if you're doing heavy usage.

#### Error: "Cannot find module '@anthropic-ai/sdk'"

**Fix**: Install the SDK:
```bash
cd "/path/to/moade"
npm install @anthropic-ai/sdk
```

#### Completions are low quality

**Fixes**:
- Increase `moade.completion.contextLines` to provide more context (try 20-30 lines)
- Adjust `moade.completion.temperature` (lower = more focused, higher = more creative)
- Ensure you have enough preceding text for Claude to understand the style

### Examples

#### Example 1: Sentence Completion

**Input**:
```latex
The primary challenge in studying racialized labor markets is
```

**After "Complete Sentence"**:
```latex
The primary challenge in studying racialized labor markets is disentangling the effects of discrimination from other structural factors that shape employment outcomes.
```

#### Example 2: Paragraph Completion

**Input**:
```latex
Recent scholarship on workplace segregation has revealed important patterns.
```

**After "Complete Paragraph"**:
```latex
Recent scholarship on workplace segregation has revealed important patterns. Studies have shown that racial segregation in employment persists across multiple dimensions, including occupational categories, industries, and firm-level hierarchies. This segregation is often maintained through both explicit and implicit mechanisms, from biased hiring practices to informal social networks that structure job access. Moreover, these patterns tend to be self-reinforcing, as segregated workplaces can limit opportunities for intergroup contact and reduce the transfer of social capital across racial boundaries.
```

### Best Practices

1. **Provide Context**: Complete works best with 5-10 lines of preceding text
2. **Review Output**: Always review and edit completions - they're suggestions, not final text
3. **Iterative Use**: Use completions as starting points, then refine
4. **Academic Style**: Claude is trained on academic writing and maintains formal tone
5. **Cost Management**: Use sentence completion for quick additions, paragraph for larger sections

### Privacy & Security

- API keys are stored locally in the `.env` folder
- Text sent to Claude API is processed according to [Anthropic's privacy policy](https://www.anthropic.com/legal/privacy)
- For sensitive research, review Anthropic's data usage policies
- Keys are never committed to version control

### Support

- **Anthropic Documentation**: https://docs.anthropic.com/
- **Moade Issues**: Report bugs or feature requests for the extension
- **API Status**: https://status.anthropic.com/

---

*Moade v0.1.0 — for academic writing in philosophy and the social sciences.*
