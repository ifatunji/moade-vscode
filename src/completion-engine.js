"use strict";

/**
 * Text Completion Engine for Moade
 *
 * Provides AI-powered text completion using Claude API
 * Three modes: off, sentence, paragraph
 */

const vscode = require("vscode");
const apiKeys = require("./api-keys");
const bibliographyContext = require("./bibliography-context");

// Lazy-load the Anthropic SDK so extension activation never fails on a
// missing dependency. The VSIX build bundles @anthropic-ai/sdk via
// `npm ci --omit=dev` (scripts/build-vsix.js), but in-dev repos without a
// `node_modules/` would otherwise throw during activation because every
// module imported from extension.js runs top-level requires eagerly.
let cachedAnthropic;
function loadAnthropic() {
  if (cachedAnthropic === undefined) {
    try {
      cachedAnthropic = require("@anthropic-ai/sdk");
    } catch (err) {
      cachedAnthropic = null;
    }
  }
  if (!cachedAnthropic) {
    throw new Error(
      "Moade: @anthropic-ai/sdk is not available. Reinstall the extension VSIX or run `npm install` in the Moade source tree."
    );
  }
  return cachedAnthropic;
}

/**
 * Get the configured completion level
 * @returns {"off"|"sentence"|"paragraph"}
 */
function getCompletionLevel() {
  const config = vscode.workspace.getConfiguration("moade.completion");
  return config.get("level", "off");
}

/**
 * Set the completion level
 * @param {"off"|"sentence"|"paragraph"} level
 */
async function setCompletionLevel(level) {
  const config = vscode.workspace.getConfiguration("moade.completion");
  await config.update("level", level, vscode.ConfigurationTarget.Global);
  // Moade itself has no inline-completion provider, but the user experiences
  // distracting ghost text from third-party extensions (Gemini Code Assist,
  // Copilot, etc.) while writing prose. The "Text Completion" toggle is the
  // natural single switch users reach for, so mirror its on/off state into
  // VS Code's master `editor.inlineSuggest.enabled` switch — but only for
  // the languages Moade activates on, so code-file workflows stay intact.
  await syncInlineSuggestFromLevel(level);
  vscode.window.showInformationMessage(`Moade completion: ${level}`);
}

const WRITING_LANGUAGE_IDS = ["markdown", "latex", "markdown_latex_combined", "moade"];

async function syncInlineSuggestFromLevel(level) {
  const enabled = level !== "off";
  for (const languageId of WRITING_LANGUAGE_IDS) {
    const editorConfig = vscode.workspace.getConfiguration("editor", { languageId });
    // When enabling, remove the override so the user's global default applies.
    // When disabling, write `false` into the language-scoped block.
    const value = enabled ? undefined : false;
    try {
      await editorConfig.update("inlineSuggest.enabled", value, vscode.ConfigurationTarget.Global, true);
    } catch (err) {
      console.warn(`[Moade] failed to update editor.inlineSuggest.enabled for [${languageId}]:`, err);
    }
  }
}

/**
 * Get context text for completion
 * @param {vscode.TextEditor} editor
 * @param {vscode.Position} position
 * @param {number} contextLines - Number of lines before cursor to include
 * @returns {string}
 */
function getContext(editor, position, contextLines = 10) {
  const startLine = Math.max(0, position.line - contextLines);
  const range = new vscode.Range(startLine, 0, position.line, position.character);
  return editor.document.getText(range);
}

/**
 * Complete text using Claude API
 * @param {string} context - Text before cursor
 * @param {"sentence"|"paragraph"} level - Completion level
 * @param {Object|null} bibliography - Bibliography context (optional)
 * @returns {Promise<string>} - Completed text
 */
async function completeWithClaude(context, level, bibliography = null) {
  const apiKey = apiKeys.getAnthropicApiKey();

  if (!apiKey) {
    const keyPath = `${apiKeys.getEnvFolderPath()}/anthropic_api.key`;
    throw new Error(
      "Anthropic API key not found. Please add it to:\n" +
      `${keyPath}\n\n` +
      "Get your API key at: https://console.anthropic.com/settings/keys"
    );
  }

  const config = vscode.workspace.getConfiguration("moade.completion");
  const model = config.get("model", "claude-haiku-4-5");
  const temperature = config.get("temperature", 0.7);

  const Anthropic = loadAnthropic();
  const client = new Anthropic({ apiKey });

  // Define prompts based on completion level
  const prompts = {
    sentence: {
      system: "You are a helpful writing assistant for academic writing. Complete the user's sentence naturally and concisely. Return ONLY the completion text (not the full sentence), without any explanation or additional commentary.",
      maxTokens: 150
    },
    paragraph: {
      system: "You are a helpful writing assistant for academic writing. Continue the user's paragraph naturally with 3-5 additional sentences. Return ONLY the continuation text, without any explanation or additional commentary. Match the writing style and tone of the original text.",
      maxTokens: 600
    }
  };

  const promptConfig = prompts[level];

  // Enhance system prompt with bibliography if available
  let systemPrompt = promptConfig.system;
  if (bibliography && bibliography.summary) {
    systemPrompt = bibliographyContext.getCitationAwarePrompt(systemPrompt, bibliography);
  }

  try {
    const message = await client.messages.create({
      model,
      max_tokens: promptConfig.maxTokens,
      temperature,
      system: systemPrompt,
      messages: [{
        role: "user",
        content: `Continue this text:\n\n${context}`
      }]
    });

    if (!message || !Array.isArray(message.content)) {
      throw new Error("Unexpected response shape from Claude API");
    }

    const textBlock = message.content.find(
      (block) => block && block.type === "text" && typeof block.text === "string"
    );
    if (!textBlock) {
      throw new Error("No text content in Claude API response");
    }

    return textBlock.text.trim();

  } catch (error) {
    if (error.status === 401) {
      throw new Error(`Invalid Anthropic API key. Please check your key in ${apiKeys.getEnvFolderPath()}/anthropic_api.key`);
    } else if (error.status === 429) {
      throw new Error("Rate limit exceeded. Please wait a moment and try again.");
    } else {
      throw new Error(`Claude API error: ${error.message}`);
    }
  }
}

/**
 * Complete text at current cursor position
 * @param {vscode.TextEditor} editor
 * @param {"sentence"|"paragraph"} [overrideLevel] - Override configured level
 */
async function completeText(editor, overrideLevel = null) {
  const level = overrideLevel || getCompletionLevel();

  if (level === "off") {
    vscode.window.showInformationMessage("Text completion is off. Enable it from the context menu.");
    return;
  }

  try {
    const position = editor.selection.active;
    const config = vscode.workspace.getConfiguration("moade.completion");
    const contextLines = config.get("contextLines", 10);

    const researchMode = bibliographyContext.isResearchModeEnabled();
    const progressTitle = researchMode ? `Completing ${level} (Research Mode)...` : `Completing ${level}...`;

    await vscode.window.withProgress({
      location: vscode.ProgressLocation.Notification,
      title: progressTitle,
      cancellable: false
    }, async (progress) => {
      const context = getContext(editor, position, contextLines);

      if (!context.trim()) {
        vscode.window.showWarningMessage("No context found. Start typing first.");
        return;
      }

      let bibliography = null;
      if (researchMode) {
        progress.report({ message: "Fetching bibliography..." });
        try {
          bibliography = await bibliographyContext.getBibliographyForEditor(editor);
          if (bibliography) {
            progress.report({ message: `Using ${bibliography.count} references...` });
          }
        } catch (error) {
          console.warn("[Moade] Could not fetch bibliography:", error);
        }
      }

      const completion = await completeWithClaude(context, level, bibliography);

      await editor.edit(editBuilder => {
        editBuilder.insert(position, completion);
      });

      const wordCount = completion.split(/\s+/).length;
      const modeIndicator = researchMode ? " [Research]" : "";
      vscode.window.showInformationMessage(
        `✓ Completed ${level} (${wordCount} words)${modeIndicator}`
      );
    });
  } catch (error) {
    vscode.window.showErrorMessage(`Completion failed: ${error.message}`);
    console.error("[Moade] Completion error:", error);
  }
}

/**
 * Toggle completion level through cycle: off → sentence → paragraph → off
 */
async function toggleCompletionLevel() {
  const current = getCompletionLevel();
  const cycle = {
    "off": "sentence",
    "sentence": "paragraph",
    "paragraph": "off"
  };

  const next = cycle[current];
  await setCompletionLevel(next);
}

/**
 * Binary on/off toggle for text completion. When turning off, the current
 * level is stashed in `moade.completion.lastLevel` so that the next on-toggle
 * restores the user's previous choice instead of always falling back to
 * 'sentence'.
 */
async function toggleTextCompletion() {
  const config = vscode.workspace.getConfiguration("moade.completion");
  const current = config.get("level", "off");
  if (current === "off") {
    const last = config.get("lastLevel", "sentence");
    const restored = last === "paragraph" ? "paragraph" : "sentence";
    await setCompletionLevel(restored);
  } else {
    await config.update("lastLevel", current, vscode.ConfigurationTarget.Global);
    await setCompletionLevel("off");
  }
}

/**
 * Binary level toggle: flip between sentence and paragraph. No-op when
 * completion is currently off — the on/off toggle handles that case.
 */
async function toggleCompletionType() {
  const current = getCompletionLevel();
  if (current === "off") return;
  const next = current === "sentence" ? "paragraph" : "sentence";
  await setCompletionLevel(next);
}

/**
 * Show quick pick menu to select completion level
 */
async function selectCompletionLevel() {
  const current = getCompletionLevel();

  const items = [
    {
      label: "$(circle-slash) Off",
      description: current === "off" ? "• Current" : "",
      value: "off"
    },
    {
      label: "$(edit) Sentence",
      description: current === "sentence" ? "• Current" : "Complete one sentence",
      value: "sentence"
    },
    {
      label: "$(whole-word) Paragraph",
      description: current === "paragraph" ? "• Current" : "Complete 3-5 sentences",
      value: "paragraph"
    }
  ];

  const selected = await vscode.window.showQuickPick(items, {
    placeHolder: "Select text completion level"
  });

  if (selected) {
    await setCompletionLevel(selected.value);
  }
}

/**
 * Check if Claude API is available
 * @returns {Promise<boolean>}
 */
async function isAvailable() {
  const apiKey = apiKeys.getAnthropicApiKey();
  return !!apiKey;
}

/**
 * Toggle research mode
 * @returns {Promise<void>}
 */
async function toggleResearchMode() {
  await bibliographyContext.toggleResearchMode();
}

/**
 * Refresh bibliography for current editor
 * @param {vscode.TextEditor} editor
 * @returns {Promise<void>}
 */
async function refreshBibliography(editor) {
  if (!editor) {
    vscode.window.showErrorMessage("No active editor");
    return;
  }

  try {
    await vscode.window.withProgress({
      location: vscode.ProgressLocation.Notification,
      title: "Refreshing bibliography...",
      cancellable: false
    }, async () => {
      bibliographyContext.clearCache();

      const bibliography = await bibliographyContext.getBibliographyForEditor(editor, true);

      if (bibliography) {
        vscode.window.showInformationMessage(
          `✓ Bibliography refreshed: ${bibliography.count} items from "${bibliography.collectionName}"`
        );
      } else {
        vscode.window.showWarningMessage(
          "No Zotero collection found for this file. Check your collection mapping."
        );
      }
    });
  } catch (error) {
    vscode.window.showErrorMessage(`Failed to refresh bibliography: ${error.message}`);
    console.error("[Moade] Bibliography refresh error:", error);
  }
}

async function completeSentenceCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showInformationMessage(
      "Moade: open a document and place the cursor where you want the sentence completed."
    );
    return;
  }
  await completeText(editor, "sentence");
}

async function completeParagraphCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showInformationMessage(
      "Moade: open a document and place the cursor where you want the paragraph completed."
    );
    return;
  }
  await completeText(editor, "paragraph");
}

async function refreshBibliographyCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showInformationMessage("Moade: open a document to refresh its bibliography context.");
    return;
  }
  await refreshBibliography(editor);
}

module.exports = {
  getCompletionLevel,
  setCompletionLevel,
  completeText,
  completeSentenceCommand,
  completeParagraphCommand,
  toggleCompletionLevel,
  toggleTextCompletion,
  toggleCompletionType,
  selectCompletionLevel,
  toggleResearchMode,
  refreshBibliography,
  refreshBibliographyCommand,
  isAvailable
};
