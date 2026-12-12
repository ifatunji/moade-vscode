"use strict";

// Host bridge to the bundled Zotero VS Code adapter in scripts/zotero/adapters/vscode.js.
const path = require("path");
const vscode = require("vscode");
const config = require("./config");
const zotClient = require("./zot-client");

const bundledAdapter = path.resolve(__dirname, "..", "scripts", "zotero", "adapters", "vscode.js");
const { createVscodeZoteroAdapter } = require(bundledAdapter);

module.exports = createVscodeZoteroAdapter({ vscode, zotClient, config });
