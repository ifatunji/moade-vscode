"use strict";

// Thin forwarders to installed spelling/grammar extensions. Moade does not
// bundle a spellchecker or grammar engine; this module just exposes commands
// that delegate to the tools academic writers already install — Code Spell
// Checker for spelling and LTeX / LTeX+ for grammar. If a target extension
// isn't present we offer to install it via the Extensions view.

const vscode = require("vscode");

const CSPELL_EXT = "streetsidesoftware.code-spell-checker";
const LTEX_EXT = "valentjn.vscode-ltex";
const LTEX_PLUS_EXT = "neo-ltex.ltex";

// Default LTeX language list — used when toggling from "off" (empty array)
// back to "on" if the installed LTeX build treats `ltex.enabled` as an array
// of language IDs rather than a boolean.
const LTEX_DEFAULT_LANGUAGES = [
  "bibtex",
  "context",
  "context.tex",
  "html",
  "latex",
  "markdown",
  "org",
  "restructuredtext",
  "rsweave"
];

function hasExtension(id) {
  return !!vscode.extensions.getExtension(id);
}

function ltexExtensionId() {
  // Prefer whichever LTeX is installed; if both, prefer the maintained
  // fork. When neither is installed, fall back to the maintained fork so
  // that the offer-install prompt points users at neo-ltex.ltex (active)
  // rather than valentjn.vscode-ltex (unmaintained since 2022).
  if (hasExtension(LTEX_PLUS_EXT)) return LTEX_PLUS_EXT;
  if (hasExtension(LTEX_EXT)) return LTEX_EXT;
  return LTEX_PLUS_EXT;
}

async function offerInstall(extensionId, displayName) {
  const pick = await vscode.window.showInformationMessage(
    `${displayName} needs the "${extensionId}" extension. Install it now?`,
    "Install",
    "Open in Marketplace",
    "Cancel"
  );
  if (pick === "Install") {
    await vscode.commands.executeCommand("workbench.extensions.installExtension", extensionId);
  } else if (pick === "Open in Marketplace") {
    await vscode.commands.executeCommand("workbench.extensions.search", `@id:${extensionId}`);
  }
}

async function commandExists(commandId) {
  try {
    const all = await vscode.commands.getCommands(true);
    return all.includes(commandId);
  } catch (_) {
    return true; // fail-open: let executeCommand surface the error
  }
}

async function forwardOrOffer(extensionId, commandId, displayName, args = []) {
  if (!hasExtension(extensionId)) {
    return offerInstall(extensionId, displayName);
  }
  // The target extension may have renamed or removed the command we want
  // between versions. Check that it's actually registered before calling —
  // otherwise executeCommand throws a generic "command not found" that users
  // easily mistake for a Moade bug.
  if (!(await commandExists(commandId))) {
    await vscode.window.showWarningMessage(
      `${displayName}: the "${extensionId}" extension is installed but doesn't expose "${commandId}". ` +
      `It may have been renamed in a newer version — please check the extension's changelog.`
    );
    return;
  }
  return vscode.commands.executeCommand(commandId, ...args);
}

// ── state detection ─────────────────────────────────────────────────────────
// VS Code menu entries cannot change their titles at runtime, so the way to
// show "[YES] / NO" vs "YES / [NO]" is to register two commands and gate each
// on a context key that reflects the current enabled state.

function isCSpellEnabled() {
  // The cSpell config namespace resolves `enabled: true` as a default even
  // when the extension itself isn't installed, which would make the menu
  // bracket `[YES]` regardless of reality. Short-circuit on extension
  // presence so the submenu never claims spell-check is running when there
  // is nothing to run it.
  if (!hasExtension(CSPELL_EXT)) return false;
  return !!vscode.workspace.getConfiguration("cSpell").get("enabled", true);
}

function isLtexEnabled() {
  // Same reasoning as isCSpellEnabled — if neither LTeX nor LTeX+ is
  // installed, the `ltex.enabled` default would otherwise resolve to a
  // truthy value and show `[YES]` in the menu.
  if (!hasExtension(LTEX_EXT) && !hasExtension(LTEX_PLUS_EXT)) return false;
  const raw = vscode.workspace.getConfiguration("ltex").get("enabled");
  if (raw === undefined || raw === null) return true;          // LTeX default: on
  if (Array.isArray(raw)) return raw.length > 0;               // legacy schema
  return !!raw;                                                 // LTeX+: boolean
}

function isMoadeWritingEnabled() {
  return !!vscode.workspace.getConfiguration("moade").get("enableDiagnostics", true);
}

async function updateExtensionContextKeys() {
  // Fire all three setContext calls in parallel; they're independent RPCs.
  await Promise.all([
    vscode.commands.executeCommand("setContext", "moade.cSpellOn", isCSpellEnabled()),
    vscode.commands.executeCommand("setContext", "moade.ltexOn", isLtexEnabled()),
    vscode.commands.executeCommand("setContext", "moade.writingOn", isMoadeWritingEnabled()),
  ]);
}

function scheduleContextKeyRefresh() {
  updateExtensionContextKeys().catch((err) => {
    console.error("[Moade] failed to refresh spelling/grammar context keys:", err);
  });
}

function registerStateSync(context) {
  scheduleContextKeyRefresh();
  context.subscriptions.push(
    vscode.workspace.onDidChangeConfiguration((event) => {
      if (
        event.affectsConfiguration("cSpell.enabled") ||
        event.affectsConfiguration("ltex.enabled") ||
        event.affectsConfiguration("moade.enableDiagnostics")
      ) {
        scheduleContextKeyRefresh();
      }
    })
  );
}

// ── spelling commands ───────────────────────────────────────────────────────

async function spellAddWordCommand() {
  return forwardOrOffer(CSPELL_EXT, "cSpell.addWordToUserDictionary", "Add Word to Dictionary");
}

async function spellIgnoreWordCommand() {
  return forwardOrOffer(CSPELL_EXT, "cSpell.addIgnoreWord", "Ignore Word");
}

async function spellToggleCommand() {
  if (!hasExtension(CSPELL_EXT)) return offerInstall(CSPELL_EXT, "Toggle Spell Check");
  await vscode.commands.executeCommand("cSpell.toggleEnableSpellChecker");
  await updateExtensionContextKeys();
}

async function spellSuggestCommand() {
  return forwardOrOffer(CSPELL_EXT, "cSpell.suggestSpellingCorrections", "Suggest Spelling Corrections");
}

// ── grammar commands ────────────────────────────────────────────────────────

async function grammarCheckDocumentCommand() {
  const extId = ltexExtensionId();
  if (hasExtension(extId)) {
    return forwardOrOffer(extId, "ltex.checkCurrentDocument", "Check Grammar");
  }
  const choice = await vscode.window.showInformationMessage(
    `LTeX ("${extId}") is not installed. Run Moade's built-in on-demand grammar check instead, or install LTeX?`,
    "Run Moade Grammar Check",
    "Install LTeX",
    "Cancel"
  );
  if (choice === "Run Moade Grammar Check") {
    return vscode.commands.executeCommand("moade.grammarCheckOnDemand");
  }
  if (choice === "Install LTeX") {
    return vscode.commands.executeCommand("workbench.extensions.installExtension", extId);
  }
}

async function grammarClearDiagnosticsCommand() {
  return forwardOrOffer(ltexExtensionId(), "ltex.clearDiagnosticsInCurrentDocument", "Clear Grammar Diagnostics");
}

async function grammarToggleCommand() {
  const extId = ltexExtensionId();
  if (!hasExtension(extId)) return offerInstall(extId, "Toggle Grammar Check");
  const cfg = vscode.workspace.getConfiguration("ltex");
  const current = cfg.get("enabled");
  let next;
  if (Array.isArray(current)) {
    next = current.length > 0 ? [] : LTEX_DEFAULT_LANGUAGES;
  } else if (typeof current === "boolean") {
    next = !current;
  } else {
    next = false; // was undefined (defaulted to on); turn off
  }
  await cfg.update("enabled", next, vscode.ConfigurationTarget.Global);
  await updateExtensionContextKeys();
}

async function writingToggleCommand() {
  const cfg = vscode.workspace.getConfiguration("moade");
  const current = !!cfg.get("enableDiagnostics", true);
  await cfg.update("enableDiagnostics", !current, vscode.ConfigurationTarget.Global);
  await updateExtensionContextKeys();
}

module.exports = {
  registerStateSync,
  updateExtensionContextKeys,
  spellAddWordCommand,
  spellIgnoreWordCommand,
  spellToggleCommand,
  spellSuggestCommand,
  grammarCheckDocumentCommand,
  grammarClearDiagnosticsCommand,
  grammarToggleCommand,
  writingToggleCommand
};
