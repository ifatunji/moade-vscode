# `zot.py` Integration with Moade

Moade bundles [`scripts/zot.py`](scripts/zot.py) and [`scripts/zotero/`](scripts/zotero/) to provide Zotero Web API search, local SQLite full-text discovery, citation translation, fuzzy passage search, quotes-and-notes reporting, and fractal literature clustering.

## See Also

- [MANUAL.md §9 — Zotero Integration](./MANUAL.md#9-zotero-integration) for end-user Zotero workflows.
- [API_INTEGRATION.md §1 — Zotero API](./API_INTEGRATION.md#1-zotero-api-zotpy) for the subprocess bridge architecture.

---

## Credential & Registry Configuration

Moade reads the Zotero API key from your OS-specific VS Code user `.env` directory (override with `MOADE_ENV_FOLDER`):

- **macOS**: `~/Library/Application Support/Code/User/.env/zotero_api.key`
- **Linux**: `~/.config/Code/User/.env/zotero_api.key`
- **Windows**: `%APPDATA%\Code\User\.env\zotero_api.key`

Place your numeric Zotero user library ID in `zotero_library.key` in the same folder. Do not store Zotero API keys in workspace `.env` files or VS Code `settings.json`.

Optional project-scoped aliases for CLI commands (`refs-export`, `lib-audit`, `lib-status`) can be declared in `zotero_projects.json` inside the same `.env` folder (or via `MOADE_ZOTERO_PROJECTS_FILE`); see [`scripts/zotero/projects.py`](scripts/zotero/projects.py) for the JSON schema.

---

## JavaScript Bridge (`src/zot-client.js`)

```javascript
const zot = require("./src/zot-client");

// Search library
const results = await zot.search("institutional credentialing", { limit: 10 });

// Fetch single item
const item = await zot.getItem("ABC12345");

// List recent items
const recent = await zot.listRecent(30);

// Check availability
const available = await zot.isAvailable();
```

---

## Python Requirements

`scripts/zot.py` uses Python 3.10+ with dependencies listed in [`requirements.vscode.txt`](requirements.vscode.txt) (`requests`, `urllib3`, `pyzotero`, `bibtexparser`, `pypdf`, `rich`, `PyYAML`). Provision them automatically with:

```bash
npm run setup:python
```

Verify local CLI health without network calls:

```bash
python3 scripts/zot.py doctor --no-network
```
