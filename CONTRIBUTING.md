# Contributing to Moade

Thank you for your interest in contributing to Moade! This document provides guidelines and instructions for contributing to the project.

## Table of Contents

- [Code of Conduct](#code-of-conduct)
- [Getting Started](#getting-started)
- [Development Setup](#development-setup)
- [Project Structure](#project-structure)
- [Making Changes](#making-changes)
- [Testing](#testing)
- [Testing API clients](#testing-api-clients)
- [New Source Onboarding Checklist](#new-source-onboarding-checklist)
- [Submitting Changes](#submitting-changes)
- [Style Guidelines](#style-guidelines)
- [Building and Packaging](#building-and-packaging)
- [API Troubleshooting](#api-troubleshooting)

---

## Code of Conduct

This project follows a simple code of conduct:
- Be respectful and constructive
- Welcome newcomers and help them learn
- Focus on what's best for the community and academic writing

## Getting Started

### Prerequisites

- **VS Code**: Version 1.85.0 or higher
- **Node.js**: Version 16+ (if using npm packages)
- **Git**: For version control

### Finding Issues to Work On

- Check the issues page in your Moade repository.
- Look for issues labeled `good first issue` or `help wanted`
- Feel free to ask questions on any issue

---

## Development Setup

### 1. Clone the Repository

```bash
git clone https://github.com/ifatunji/moade-vscode.git
cd moade/_code/extension
```

### 2. Open in VS Code

```bash
code .
```

### 3. Launch Extension Development Host

Press `F5` or:
1. Open the Run and Debug panel (`Cmd+Shift+D` / `Ctrl+Shift+D`)
2. Select "Run Extension"
3. Click the green play button

This opens a new VS Code window (Extension Development Host) where you can test your changes.

### 4. Make Changes and Test

1. Edit files in the main VS Code window
2. In the Extension Development Host window:
   - Press `Cmd+R` / `Ctrl+R` to reload and see changes
   - Or close and relaunch with `F5`

### 5. Use Developer Tools

In the Extension Development Host window:
- `Cmd+Shift+P` → `Developer: Inspect Editor Tokens and Scopes` - Check syntax highlighting
- `Cmd+Shift+P` → `Developer: Toggle Developer Tools` - View console logs
- Check the "Output" panel (View → Output) and select "Moade" for extension logs

---

## Project Structure

```
moade/
├── extension.js              # Main extension entry point
├── package.json              # Extension manifest
├── language-configuration.json  # Language behaviors (brackets, comments)
│
├── src/                      # Source code
│   ├── config.js            # Configuration and constants
│   ├── markers.js           # Marker parsing, folding, outline
│   ├── diagnostics.js       # Diagnostic engine
│   ├── completions.js       # Completion providers
│   ├── templates.js         # Document templates
│   ├── build.js             # LaTeX build system
│   ├── zotero.js            # Zotero integration
│   ├── inciteful.js         # Inciteful command UI and presentation
│   ├── inciteful-client.js  # Thin bridge to the canonical Python package
│   ├── search.js            # Search and word count
│   └── cache.js             # Workspace caching
│
├── scripts/                  # Generated Python clients + build helpers
│   └── inciteful/            # Complete mirror of the canonical runtime package
│
├── syntaxes/                 # TextMate grammars
│   ├── moade.tmLanguage.json           # Main syntax grammar
│   └── moade-injection.tmLanguage.json # Injection for other languages
│
├── snippets/                 # Code snippets
│   └── moade.code-snippets  # Snippet definitions
│
├── MANUAL.md                 # User manual
├── README.md                 # Project overview
├── CHANGELOG.md              # Version history
├── LICENSE                   # MIT License
└── CONTRIBUTING.md           # This file
```

---

## Making Changes

### Types of Contributions

#### 1. **Bug Fixes**
- Fix incorrect syntax highlighting
- Resolve diagnostic false positives
- Fix command errors

#### 2. **New Features**
- Add new diagnostic rules
- Implement new commands
- Add support for new file types
- Extend marker system

#### 3. **Documentation**
- Improve README
- Add examples to MANUAL.md
- Write tutorial content

#### 4. **Grammar Improvements**
- Add syntax patterns to `moade.tmLanguage.json`
- Improve regex performance
- Fix pattern priority issues

### Development Workflow

1. **Create a branch**:
   ```bash
   git checkout -b feature/your-feature-name
   # or
   git checkout -b fix/issue-description
   ```

2. **Make your changes**:
   - Edit relevant files
   - Test in Extension Development Host
   - Add/update documentation

3. **Test thoroughly**:
   - Test with `.tex`, `.md`, `.moade` files
   - Check outline panel
   - Verify folding works
   - Test diagnostics
   - Ensure no regressions

4. **Commit your changes**:
   ```bash
   git add .
   git commit -m "feat: add new diagnostic for X"
   # or
   git commit -m "fix: resolve issue with Y"
   ```

5. **Push to your fork**:
   ```bash
   git push origin feature/your-feature-name
   ```

6. **Open a Pull Request**

---

## Testing

### Manual Testing Checklist

When making changes, verify:

#### Syntax Highlighting
- [ ] Headers (LaTeX and Markdown) highlight correctly
- [ ] Markers (@claim, @evidence, etc.) display with correct colors
- [ ] Citations and references highlight
- [ ] Bold, italic, code blocks work
- [ ] No regressions in existing files

#### Language Features
- [ ] Outline panel shows sections and markers
- [ ] Folding works for sections, markers, code blocks
- [ ] Completions work for citations, references, markers
- [ ] Go to definition works for references
- [ ] Diagnostics run without errors

#### Commands
- [ ] All commands execute without errors
- [ ] Build commands work (if LaTeX available)
- [ ] Template insertion works
- [ ] Search commands work (if API keys configured)

### Test Files

Create test files in the project root (these are gitignored):
- `test-markdown-basic.mmd` - Test Markdown features
- `test-moade-integration.moade` - Test Moade markers + Markdown
- `test-latex.tex` - Test LaTeX features
- `test-hybrid.mtex` - Test mixed LaTeX/Markdown

### Debugging

Add console.log statements in extension code:
```javascript
console.log("[moade] Debug info:", variable);
```

View in Extension Development Host:
- `Cmd+Shift+P` → `Developer: Toggle Developer Tools`
- Check the Console tab

---

## Testing API clients

Moade's Python API clients (Zotero, Inciteful, OpenAlex, NIH, NSF, Grants.gov, etc. — see API_INTEGRATION.md) can be smoke-tested individually from the command line.

Test each client from the extension directory:

```bash
cd /path/to/moade/_code/extension

# Test Inciteful
node -e "
const inc = require('./src/inciteful-client');
inc.isAvailable().then(ok => console.log('Inciteful:', ok));
"

# Test OpenAlex
node -e "
const oa = require('./src/openalex-client');
oa.isAvailable().then(ok => console.log('OpenAlex:', ok));
"

# Test NIH
node -e "
const nih = require('./src/nih-client');
nih.isAvailable().then(ok => console.log('NIH:', ok));
"

# Test ProPublica Forensics
node -e "
const publica = require('./src/publica-client');
publica.isAvailable().then(ok => console.log('ProPublica:', ok));
"

# Test DW RSS
node -e "
const dw = require('./src/dw-client');
dw.isAvailable().then(ok => console.log('DW RSS:', ok));
"
```

### Debugging API clients

Enable verbose output by logging in the `exec*Code` functions:

```javascript
// In exec*Code, before spawn
console.log('[client-name] Executing code:', code);
```

### Updating Python APIs

Bundled Python clients live directly under `scripts/`. After editing a Python module or package under `scripts/`, run the offline test suite to verify imports and behavior:

```bash
npm test
```

### zot.py testing

```bash
cd /path/to/moade
node -e "
const zot = require('./src/zot-client');
zot.isAvailable().then(available => {
  console.log('zot.py available:', available);
});
"
```

Enable verbose logging in zot-client.js:

```javascript
// In execZotCommand, log the command
console.log('[zot-client] Executing:', args);
```

---

## New Source Onboarding Checklist

1. Add the Python client module or package under `scripts/<source>/` (with typed exceptions and offline unit tests).
2. Add any new third-party Python dependencies to `requirements.vscode.txt` and `requirements.txt`.
3. Add `src/<source>-client.js` (subprocess + JSON bridge).
4. Add `src/<source>.js` (VS Code commands and Quick Pick / Output presentation).
5. Register commands in `extension.js` and add contributions in `package.json`.
6. Add `src/api-keys.js` resolution if an API key is used.
7. Document the integration in `API_INTEGRATION.md` and add regression tests in `dev-tests/`.

---

## Submitting Changes

### Pull Request Process

1. **Ensure your PR**:
   - Fixes a specific issue or adds a clear feature
   - Includes updated documentation if needed
   - Has been tested thoroughly
   - Follows the style guidelines

2. **PR Title Format**:
   - `feat: add new diagnostic for passive voice`
   - `fix: resolve marker folding bug`
   - `docs: update installation instructions`
   - `refactor: improve regex performance`

3. **PR Description Should Include**:
   - What changed and why
   - Related issue numbers (e.g., "Fixes #123")
   - Testing performed
   - Screenshots (if UI changes)

4. **Review Process**:
   - Maintainers will review your PR
   - Address any requested changes
   - Once approved, it will be merged

---

## Style Guidelines

### JavaScript

- Use modern JavaScript (ES6+)
- Prefer `const` over `let`, avoid `var`
- Use descriptive variable names
- Add comments for complex logic
- Use async/await for asynchronous code

**Example:**
```javascript
async function getZoteroCitations(query) {
  const config = getConfig();
  const apiKey = config.get("zotero.apiKey");

  if (!apiKey) {
    vscode.window.showErrorMessage("Zotero API key not configured");
    return [];
  }

  // Fetch citations from API
  const results = await fetchZoteroAPI(query, apiKey);
  return results;
}
```

### TextMate Grammar

- Follow TextMate scope naming conventions
- Order patterns by priority (most specific first)
- Add comments explaining complex regex
- Test with `Developer: Inspect Editor Tokens and Scopes`

**Example:**
```json
{
  "name": "markup.bold.markdown",
  "match": "(\\*\\*|__)(?=\\S)(.+?)(?<=\\S)\\1",
  "captures": {
    "1": { "name": "punctuation.definition.bold.markdown" },
    "2": { "name": "markup.bold.markdown" }
  }
}
```

### Documentation

- Use clear, concise language
- Provide examples for new features
- Update MANUAL.md for user-facing changes
- Update CHANGELOG.md for all changes

---

## Building and Packaging

### Creating a .vsix Package

1. **Install vsce** (VS Code Extension Manager):
   ```bash
   npm install -g @vscode/vsce
   ```

2. **Package the extension**:
   ```bash
   vsce package
   ```

   This creates `moade-0.1.0.vsix` in the current directory.

3. **Install locally to test**:
   ```bash
   code --install-extension moade-0.1.0.vsix
   ```

4. **Share with colleagues**:
   - Upload `.vsix` to GitHub releases
   - Send directly via email/Slack
   - Colleagues install with `code --install-extension moade-x.x.x.vsix`

### Publishing to Marketplace (Future)

When ready to publish publicly:

1. Create a publisher account at https://marketplace.visualstudio.com/
2. Update `publisher` field in `package.json`
3. Run: `vsce publish`

---

## API Troubleshooting

Common issues when working with the bundled Python API integrations (see `API_INTEGRATION.md`).

### Python or dependencies missing

**Error**: `spawn python3 ENOENT` or `ModuleNotFoundError`

**Solutions**:
1. Verify Python 3.10+ is installed: `python3 --version`
2. Provision the managed virtual environment: `npm run setup:python`
3. Verify bundled scripts exist under `scripts/`

### Timeout or JSON parsing errors

**Solutions**:
1. Verify module import directly: `PYTHONPATH=scripts python3 -c "import inciteful"`
2. Ensure Python helpers write only valid JSON to `stdout` (send debug logs to `stderr`).

### Zotero API key configuration

Place your Zotero API key in your OS-specific VS Code user `.env` directory:

- **macOS**: `~/Library/Application Support/Code/User/.env/zotero_api.key`
- **Linux**: `~/.config/Code/User/.env/zotero_api.key`
- **Windows**: `%APPDATA%\Code\User\.env\zotero_api.key`

Diagnose discovery without printing secrets:

```bash
python3 scripts/zot.py doctor --no-network
```

---

## Questions?

- **General questions**: Open a discussion in your repository
- **Bug reports**: Open an issue in your repository
- **Feature requests**: Open an issue with label `enhancement`

---

**Thank you for contributing to Moade!**
