"use strict";

const fs = require("fs");
const vscode = require("vscode");
const { getConfig } = require("./config");

function resolveLatexEngine() {
  const config = getConfig();
  const configured = config.get("latexEngine", "auto");
  if (configured !== "auto") return configured;
  // Probe PATH for available engines in preference order
  const candidates = ["lualatex", "xelatex", "pdflatex"];
  const isWindows = process.platform === "win32";
  const testCmd = isWindows ? "where" : "which";
  for (const engine of candidates) {
    try {
      require("child_process").execSync(`${testCmd} ${engine}`, {
        stdio: "ignore",
        windowsHide: true
      });
      return engine;
    } catch (_) {
      // Engine not found in PATH, continue to next candidate
    }
  }
  // Fallback to pdflatex (will fail if not installed, but that's expected)
  return "pdflatex";
}

function resolveLatexBin(engine) {
  // Try common TeX bin paths on macOS and Linux
  const candidates = [
    `/Library/TeX/texbin/${engine}`,
    `/usr/local/texlive/bin/${engine}`,
    `/usr/bin/${engine}`,
    engine
  ];
  for (const candidate of candidates) {
    if (candidate === engine) return engine; // fall through to PATH
    try {
      if (fs.existsSync(candidate)) return candidate;
    } catch (_) {}
  }
  return engine;
}

async function buildDocumentCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showInformationMessage("Open a LaTeX document to build.");
    return;
  }
  // Try LaTeX Workshop first
  try {
    await vscode.commands.executeCommand("latex-workshop.build");
    return;
  } catch (_) {
    // LaTeX Workshop not available, fall back to direct build
  }

  const engine = resolveLatexEngine();
  const bin = resolveLatexBin(engine);
  const filePath = editor.document.fileName.replace(/"/g, '\\"');
  const terminal = vscode.window.createTerminal("Moade Build");
  terminal.show(true);
  terminal.sendText(`"${bin}" -interaction=nonstopmode "${filePath}"`);
}

async function buildWithBiberCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showInformationMessage("Open a LaTeX document to build.");
    return;
  }
  const engine = resolveLatexEngine();
  const bin = resolveLatexBin(engine);
  const filePath = editor.document.fileName.replace(/"/g, '\\"');
  const basePath = filePath.replace(/\.[^.]+$/, "");
  const terminal = vscode.window.createTerminal("Moade Build (Biber)");
  terminal.show(true);
  // Standard two-pass LaTeX + biber workflow
  terminal.sendText(
    `"${bin}" -interaction=nonstopmode "${filePath}" && ` +
    `biber "${basePath}" && ` +
    `"${bin}" -interaction=nonstopmode "${filePath}" && ` +
    `"${bin}" -interaction=nonstopmode "${filePath}"`
  );
}

async function buildWithPandocCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showInformationMessage("Open a document to convert with Pandoc.");
    return;
  }
  const filePath = editor.document.fileName;
  const pdfPath = filePath.replace(/\.[^.]+$/, ".pdf");
  const terminal = vscode.window.createTerminal("Moade Pandoc");
  terminal.show(true);
  terminal.sendText(`pandoc "${filePath}" -o "${pdfPath}" --pdf-engine=xelatex`);
}

async function viewPdfCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showInformationMessage("Open a LaTeX document to view its PDF.");
    return;
  }
  try {
    await vscode.commands.executeCommand("latex-workshop.view");
    return;
  } catch (_) {
    // LaTeX Workshop not available, fall back to system PDF viewer
  }
  const filePath = editor.document.fileName;
  const pdfPath = filePath.replace(/\.[^.]+$/, ".pdf");
  if (!fs.existsSync(pdfPath)) {
    vscode.window.showWarningMessage(`PDF not found: ${pdfPath}`);
    return;
  }
  await vscode.env.openExternal(vscode.Uri.file(pdfPath));
}

async function buildAndViewCommand() {
  await buildDocumentCommand();
  await viewPdfCommand();
}

module.exports = {
  buildDocumentCommand,
  buildWithBiberCommand,
  buildWithPandocCommand,
  viewPdfCommand,
  buildAndViewCommand
};
