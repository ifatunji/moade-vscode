#!/usr/bin/env node
"use strict";

const assert = require("assert");
const fs = require("fs");
const Module = require("module");
const os = require("os");
const path = require("path");
const { spawnSync } = require("child_process");

const EXTENSION_ROOT = path.resolve(__dirname, "..");
const VSCODE_STUB = {
  ProgressLocation: { Notification: 15 },
  workspace: {
    getConfiguration() {
      return { get: (_key, fallback) => fallback };
    },
  },
};

const originalLoad = Module._load;
Module._load = function patchedLoad(request, parent, isMain) {
  if (request === "vscode") return VSCODE_STUB;
  return originalLoad.call(this, request, parent, isMain);
};

function choosePython() {
  const candidates = [
    process.env.MOADE_PYTHON,
    path.join(os.homedir(), ".venvs", "moade-extension", "bin", "python3"),
    path.join(os.homedir(), ".venvs", "meta", "bin", "python"),
    "python3",
  ].filter(Boolean);
  for (const candidate of candidates) {
    const probe = spawnSync(candidate, ["-c", "import requests"], { encoding: "utf8" });
    if (probe.status === 0) return candidate;
  }
  throw new Error("No Python runtime with requests is available for the Inciteful mirror test");
}

function makeVscodeUi({ inputs, chooseAction = "similar" }) {
  const documents = [];
  const errors = [];
  const warnings = [];
  const infos = [];
  const token = { isCancellationRequested: false };
  let quickPickCount = 0;

  const vscodeApi = {
    ProgressLocation: { Notification: 15 },
    Uri: { parse: (value) => ({ value }) },
    env: { openExternal: async () => true },
    workspace: {
      async openTextDocument(spec) {
        documents.push(spec);
        return spec;
      },
    },
    window: {
      async showInputBox() {
        return inputs.shift();
      },
      async showQuickPick(items) {
        quickPickCount += 1;
        if (quickPickCount % 2 === 1) return items[0];
        return items.find((item) => item.value === chooseAction);
      },
      async withProgress(_options, callback) {
        return callback({}, token);
      },
      async showTextDocument() {},
      showErrorMessage(message) { errors.push(message); },
      showWarningMessage(message) { warnings.push(message); },
      showInformationMessage(message) { infos.push(message); },
    },
  };
  return { vscodeApi, documents, errors, warnings, infos, token };
}

function configuredBridge(configuredPath) {
  const { createIncitefulClient } = require("../src/inciteful-client");
  return createIncitefulClient({
    vscodeApi: {
      workspace: {
        getConfiguration() {
          return {
            get(key, fallback) {
              return key === "inciteful.scriptPath" ? configuredPath : fallback;
            },
          };
        },
      },
    },
  });
}

async function testMirrorImport() {
  process.env.MOADE_PYTHON = choosePython();
  const clientModule = require("../src/inciteful-client");
  const client = clientModule;
  const packagePath = client.getIncitefulModulePath();
  const expectedFiles = [
    "__init__.py",
    "exceptions.py",
    "export.py",
    "inciteful.py",
    "models.py",
    "sql.py",
  ];
  assert(fs.statSync(packagePath).isDirectory(), "default mirror is an Inciteful package directory");
  for (const filename of expectedFiles) {
    assert(fs.existsSync(path.join(packagePath, filename)), `mirror contains ${filename}`);
  }
  assert(
    !fs.existsSync(path.join(EXTENSION_ROOT, "scripts", "inciteful.py")),
    "retired flat Inciteful mirror was removed"
  );

  const result = await client.ping({ timeout: 10000 });
  assert.strictEqual(result.status, "ok", "real bridge ping imports the package");
  assert(
    path.resolve(result.module).startsWith(path.resolve(packagePath) + path.sep),
    `bridge imported bundled package, got ${result.module}`
  );
  assert.deepStrictEqual(
    await client.getPapers([]),
    [],
    "real no-network client lifecycle completes and closes cleanly"
  );

  const initResult = await configuredBridge(path.join(packagePath, "__init__.py")).ping();
  assert.strictEqual(path.resolve(initResult.module), path.join(packagePath, "__init__.py"));

  const directFileResult = await configuredBridge(
    path.join(packagePath, "inciteful.py")
  ).ping();
  assert.strictEqual(
    path.resolve(directFileResult.module),
    path.join(packagePath, "__init__.py"),
    "pointing scriptPath at inciteful.py resolves through its package so relative imports work"
  );

  await assert.rejects(
    configuredBridge(path.join(EXTENSION_ROOT, "scripts", "exceptions.py")).ping(),
    /Inciteful path must name/,
    "an unrelated configured Python file fails closed"
  );

  assert(
    fs.existsSync(path.join(EXTENSION_ROOT, "scripts", "shared_http.py")),
    "bundled scripts/ includes shared_http.py runtime dependency"
  );
  assert(
    fs.existsSync(path.join(EXTENSION_ROOT, "scripts", "shared_pdf", "__init__.py")),
    "bundled scripts/ includes shared_pdf/ runtime dependency"
  );
}

async function testLifecycleCleanupDoesNotMaskResults() {
  const temporaryRoot = fs.mkdtempSync(path.join(os.tmpdir(), "moade-inciteful-bridge-"));
  const legacyModule = path.join(temporaryRoot, "inciteful.py");
  // A legacy flat module can live in a directory that is itself some other
  // Python package. Only files inside a directory literally named
  // `inciteful/` should be promoted to canonical package loading.
  fs.writeFileSync(path.join(temporaryRoot, "__init__.py"), "# unrelated package\n");
  fs.writeFileSync(
    legacyModule,
    [
      "class IncitefulClient:",
      "    def get_papers(self, *args, **kwargs):",
      "        return ['method-result']",
      "    def get_paper(self, *args, **kwargs):",
      "        raise RuntimeError('primary-method-error')",
      "    def close(self):",
      "        raise RuntimeError('cleanup-error')",
      "",
    ].join("\n")
  );
  try {
    const client = configuredBridge(legacyModule);
    const ping = await client.ping();
    assert.strictEqual(
      fs.realpathSync(ping.module),
      fs.realpathSync(legacyModule),
      "flat inciteful.py inside another package loads as the configured module"
    );
    assert.deepStrictEqual(
      await client.getPapers([]),
      ["method-result"],
      "cleanup failure does not replace a successful method result"
    );
    await assert.rejects(
      client.getPaper("W1"),
      /primary-method-error/,
      "cleanup failure does not replace the primary method error"
    );
  } finally {
    fs.rmSync(temporaryRoot, { recursive: true, force: true });
  }
}

async function testBridgeMethodMapping() {
  const calls = [];
  const fakeCallPython = async (config) => {
    calls.push(config);
    if (config.payload.method === "search_papers") {
      return [{ id: "1" }, { id: "2" }, { id: "3" }];
    }
    if (config.payload.method === "get_similar_papers") {
      return Array.from({ length: 250 }, (_item, index) => ({ id: String(index) }));
    }
    if (config.payload.method === "harvest_graph") return { records: [] };
    return [];
  };
  const fakeVscode = {
    workspace: {
      getConfiguration() {
        return { get: (_key, fallback) => fallback };
      },
    },
  };
  const { createIncitefulClient } = require("../src/inciteful-client");
  const client = createIncitefulClient({ vscodeApi: fakeVscode, callPythonImpl: fakeCallPython });

  const hits = await client.searchPapers("racial health", 2);
  assert.deepStrictEqual(hits.map((item) => item.id), ["1", "2"]);
  assert.strictEqual(calls[calls.length - 1].payload.method, "search_papers");
  assert.deepStrictEqual(calls[calls.length - 1].payload.kwargs, {});
  assert.strictEqual(calls[calls.length - 1].env.PYTHONDONTWRITEBYTECODE, "1");
  assert(calls[calls.length - 1].harness.includes("finally:"));
  assert(calls[calls.length - 1].harness.includes("close()"));

  const similar = await client.getSimilarPapers("W1", 999);
  assert.strictEqual(calls[calls.length - 1].payload.method, "get_similar_papers");
  assert.deepStrictEqual(
    calls[calls.length - 1].payload.kwargs,
    { limit: 999 },
    "bridge leaves limit validation/clamping to the canonical package"
  );
  assert.strictEqual(similar.length, 250, "adapter does not impose a second service cap");

  const defaultSimilar = await client.getSimilarPapers("W1");
  assert.deepStrictEqual(calls[calls.length - 1].payload.kwargs, {});
  assert.strictEqual(defaultSimilar.length, 20, "adapter trims the server page for the editor default");

  await client.harvestGraph(["W1", "W2"], {
    strategies: ["similar"],
    limit: 30,
    maxRecords: 10,
    includeAuthors: false,
  });
  assert.strictEqual(calls[calls.length - 1].payload.method, "harvest_graph");
  assert.deepStrictEqual(calls[calls.length - 1].payload.args, [["W1", "W2"]]);
  assert.deepStrictEqual(calls[calls.length - 1].payload.kwargs, {
    strategies: ["similar"],
    limit: 30,
    max_records: 10,
    include_authors: false,
  });
}

async function testSearchUiAdapter() {
  const ui = makeVscodeUi({ inputs: ["racial health"], chooseAction: "similar" });
  const calls = [];
  const client = {
    async searchPapers(query, limit, options) {
      calls.push({ method: "search", query, limit, options });
      return [{
        id: "W123",
        doi: "10.1000/example",
        title: "Racialized Health",
        published_year: 2025,
        author: "A. Scholar",
      }];
    },
    async getSimilarPapers(id, limit, options) {
      calls.push({ method: "similar", id, limit, options });
      return [{
        paper_id: "W456",
        title: "A Citation-Network Neighbor",
        published_year: 2024,
        authors: "B. Researcher",
        adamic_adar: 0.125,
        page_rank: 0.000042,
        cocite: 3,
      }];
    },
  };
  const { createIncitefulCommands, searchPick } = require("../src/inciteful");
  const structuredPick = searchPick({
    id: "W999",
    title: "Structured Authors",
    author: "[{'name': 'raw serialized fallback'}]",
    authors: [{ name: "Ada Scholar" }, { name: "W. E. B. Du Bois" }],
  });
  assert(
    structuredPick.label.startsWith("Ada Scholar, W. E. B. Du Bois"),
    "UI prefers canonical structured authors over the legacy serialized author field"
  );
  const commands = createIncitefulCommands({ client, vscodeApi: ui.vscodeApi });
  await commands.incitefulSearchCommand();

  assert.deepStrictEqual(calls.map((call) => call.method), ["search", "similar"]);
  assert.strictEqual(calls[0].query, "racial health");
  assert.strictEqual(calls[0].options.cancellationToken, ui.token);
  assert.strictEqual(calls[1].id, "W123");
  assert.strictEqual(ui.errors.length, 0);
  assert.strictEqual(ui.documents.length, 1);
  const markdown = ui.documents[0].content;
  assert(markdown.includes("A Citation-Network Neighbor"));
  assert(markdown.includes("Adamic-Adar: 0.1250"));
  assert(markdown.includes("PageRank: 0.000042"));
  assert(!markdown.includes("undefined"));
}

async function testSeedNetworkUiAdapter() {
  const ui = makeVscodeUi({ inputs: ["W1, W2, W1"] });
  let harvestArgs;
  const client = {
    async harvestGraph(ids, options) {
      harvestArgs = { ids, options };
      return {
        records: [{
          paper_id: "W3",
          title: "Network Paper",
          published_year: 2023,
          adamic_adar: 0.5,
          page_rank: 0.01,
          cocite: 8,
          strategies: ["similar", "important"],
        }],
        diagnostics: { stats: { paper_count: 1000 } },
        errors: [{ stage: "cocite", error: "partial test notice" }],
      };
    },
  };
  const { createIncitefulCommands } = require("../src/inciteful");
  const commands = createIncitefulCommands({ client, vscodeApi: ui.vscodeApi });
  await commands.buildLitReviewSeedCommand();

  assert.deepStrictEqual(harvestArgs.ids, ["W1", "W2"]);
  assert.deepStrictEqual(harvestArgs.options.strategies, ["similar", "important", "cocite"]);
  assert.strictEqual(harvestArgs.options.maxRecords, 30);
  assert.strictEqual(harvestArgs.options.includeAuthors, false);
  assert.strictEqual(harvestArgs.options.cancellationToken, ui.token);
  assert.strictEqual(ui.errors.length, 0);
  const markdown = ui.documents[0].content;
  assert(markdown.includes("Literature Review Seed Network"));
  assert(markdown.includes("1,000 papers in the seed graph"));
  assert(markdown.includes("Network views: similar, important"));
  assert(markdown.includes("Partial-result notices"));
}

function testNoSecondServiceImplementation() {
  const source = fs.readFileSync(path.join(EXTENSION_ROOT, "src", "inciteful.js"), "utf8");
  assert(!source.includes('require("https")'), "UI adapter contains no native HTTP client");
  assert(!source.includes("api.inciteful.xyz"), "UI adapter contains no Inciteful service endpoint");
  assert(!/SELECT\s+\*|ORDER\s+BY|FROM\s+papers/i.test(source), "UI adapter contains no graph SQL");
  assert(!source.includes(".similarity"), "UI adapter contains no retired similarity field");
  assert(!source.includes(".pagerank"), "UI adapter contains no retired pagerank field");
  assert(!source.includes("display_name"), "UI adapter consumes canonical author/title fields only");
  assert(!source.includes("authorships"), "UI adapter contains no OpenAlex response adapter");
  assert(!source.includes("publication_year"), "UI adapter consumes canonical published_year");
}

function testPublicApiBoundary() {
  const inciteful = require("../src/inciteful");
  const expectedExports = [
    "DEFAULT_RESULT_LIMIT",
    "browserUrl",
    "buildLitReviewSeedCommand",
    "connectPapers",
    "createIncitefulClient",
    "createIncitefulCommands",
    "exportBibtex",
    "exportRis",
    "findConnector",
    "getCocitePapers",
    "getImportantPapers",
    "getIncitefulModulePath",
    "getIncitefulScriptPath",
    "getPaper",
    "getPapers",
    "getRecentPapers",
    "getSimilarPapers",
    "graphStats",
    "harvestGraph",
    "incitefulSearchCommand",
    "isAvailable",
    "ping",
    "queryGraph",
    "queryMultiGraph",
    "renderPaperRows",
    "searchInGraph",
    "searchPapers",
    "searchPick",
  ].sort();
  assert.deepStrictEqual(
    Object.keys(inciteful).sort(),
    expectedExports,
    "Inciteful's public JS surface is explicit; API changes require a migration update"
  );

  const removedOpenAlexExports = [
    "openAlexTitleSearch",
    "openAlexSearch",
    "openAlexAutocomplete",
    "openAlexGetWork",
    "openAlexGetWorks",
    "searchPapersCombined",
  ];
  for (const name of removedOpenAlexExports) {
    assert(!(name in inciteful), `${name} must not return to the Inciteful boundary`);
  }

  const openalex = require("../src/openalex-client");
  for (const replacement of ["titleSearch", "search", "autocomplete", "getWork", "getWorks"]) {
    assert.strictEqual(
      typeof openalex[replacement],
      "function",
      `OpenAlex migration target ${replacement} remains available`
    );
  }
}

async function run() {
  console.log("[test] Starting Inciteful package/adapter tests...");
  await testMirrorImport();
  await testLifecycleCleanupDoesNotMaskResults();
  await testBridgeMethodMapping();
  await testSearchUiAdapter();
  await testSeedNetworkUiAdapter();
  testNoSecondServiceImplementation();
  testPublicApiBoundary();
  console.log("[test] PASS: canonical mirror import and thin JS adapters verified");
}

run().catch((error) => {
  console.error("[test] FAIL:", error && error.stack ? error.stack : error);
  process.exit(1);
});
