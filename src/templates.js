"use strict";

const vscode = require("vscode");

const TEMPLATE_LIBRARY = {
  journal: {
    label: "Journal Article",
    body: [
      "\\section{Introduction}",
      "% @claim:start",
      "State your core claim and contribution.",
      "% @claim:end",
      "",
      "\\section{Literature Review}",
      "% @evidence:start",
      "Situate your contribution relative to existing scholarship.",
      "% @evidence:end",
      "",
      "\\section{Methods}",
      "% @methods:start",
      "Describe data, sampling, and analytic strategy.",
      "% @methods:end",
      "",
      "\\section{Results}",
      "% @results:start",
      "Report core findings with citation-backed interpretation.",
      "% @results:end",
      "",
      "\\section{Discussion}",
      "% @counterargument:start",
      "Address the strongest alternative interpretation.",
      "% @counterargument:end",
      "% @reply:start",
      "Respond with evidence and scope conditions.",
      "% @reply:end",
      "",
      "\\section{Conclusion}",
      "% @claim",
      "Restate contribution, implications, and next steps.",
      ""
    ].join("\n")
  },
  conference: {
    label: "Conference Paper",
    body: [
      "\\section{Problem Framing}",
      "% @claim:start",
      "Frame the research question and urgency.",
      "% @claim:end",
      "",
      "\\section{Argument and Evidence}",
      "% @argument:start",
      "Lay out the argument in concise steps.",
      "% @argument:end",
      "% @evidence:start",
      "Add key evidence for each step.",
      "% @evidence:end",
      "",
      "\\section{Methods and Data}",
      "% @methods:start",
      "Summarize design and data in presentation-ready form.",
      "% @methods:end",
      "",
      "\\section{Takeaways}",
      "% @results:start",
      "Present findings and discuss implications for the audience.",
      "% @results:end",
      ""
    ].join("\n")
  },
  dissertation: {
    label: "Dissertation Chapter",
    body: [
      "\\chapter{Chapter Title}",
      "",
      "\\section{Chapter Overview}",
      "% @claim:start",
      "State chapter contribution and linkage to dissertation arc.",
      "% @claim:end",
      "",
      "\\section{Theoretical Framework}",
      "% @definition:start",
      "Define key concepts and conceptual boundaries.",
      "% @definition:end",
      "",
      "\\section{Data and Methods}",
      "% @data:start",
      "Describe sources, construction, and quality checks.",
      "% @data:end",
      "% @methods:start",
      "Describe analytic strategy and decision logic.",
      "% @methods:end",
      "",
      "\\section{Findings}",
      "% @results:start",
      "Organize findings around the chapter's central claims.",
      "% @results:end",
      "",
      "\\section{Objections and Replies}",
      "% @objection:start",
      "Raise major objections or scope limitations.",
      "% @objection:end",
      "% @reply:start",
      "Respond clearly with evidence and interpretation.",
      "% @reply:end",
      "",
      "\\section{Conclusion}",
      "Summarize chapter contribution and transition to next chapter.",
      ""
    ].join("\n")
  },
  nihAims: {
    label: "NIH Specific Aims Page",
    body: [
      "\\section*{Specific Aims}",
      "",
      "% @claim:start",
      "Opening significance statement. State the problem, gap, and why it matters.",
      "% @claim:end",
      "",
      "\\textbf{Long-Term Goal:} TODO",
      "",
      "\\textbf{Overall Objective:} TODO",
      "",
      "\\textbf{Central Hypothesis:} TODO",
      "",
      "\\textbf{Rationale:} TODO",
      "",
      "We will test our central hypothesis and accomplish our objective via the following Specific Aims:",
      "",
      "\\textbf{Aim 1:} TODO. % @claim",
      "TODO: Aim 1 description and expected outcomes.",
      "",
      "\\textbf{Aim 2:} TODO. % @claim",
      "TODO: Aim 2 description and expected outcomes.",
      "",
      "\\textbf{Aim 3 (optional):} TODO.",
      "TODO: Aim 3 description.",
      "",
      "% @results:start",
      "Expected outcomes, innovation, and impact on the field.",
      "% @results:end",
      ""
    ].join("\n")
  },
  nihStrategy: {
    label: "NIH Research Strategy (Significance / Innovation / Approach)",
    body: [
      "\\section{Significance}",
      "% @claim:start",
      "Explain the importance of the problem and critical barriers to progress.",
      "% @claim:end",
      "% @evidence:start",
      "Describe relevant literature and how this work will change practice or knowledge.",
      "% @evidence:end",
      "",
      "\\section{Innovation}",
      "% @claim:start",
      "Explain how this application challenges existing paradigms and offers novel approaches.",
      "% @claim:end",
      "",
      "\\section{Approach}",
      "% @methods:start",
      "\\subsection{Aim 1: TODO}",
      "Rationale: TODO",
      "Experimental Design: TODO",
      "Potential Challenges and Mitigation: TODO",
      "% @methods:end",
      "",
      "% @methods:start",
      "\\subsection{Aim 2: TODO}",
      "Rationale: TODO",
      "Experimental Design: TODO",
      "Potential Challenges and Mitigation: TODO",
      "% @methods:end",
      "",
      "\\subsection{Timeline}",
      "TODO: Table or narrative of milestones.",
      ""
    ].join("\n")
  },
  nsfProject: {
    label: "NSF Project Description",
    body: [
      "\\section{Introduction and Motivation}",
      "% @claim:start",
      "State the research problem, questions, and significance.",
      "% @claim:end",
      "",
      "\\section{Background and Related Work}",
      "% @evidence:start",
      "Situate the work in existing scholarship and identify the gap.",
      "% @evidence:end",
      "",
      "\\section{Research Plan}",
      "\\subsection{Aim 1: TODO}",
      "% @methods:start",
      "Describe methods, data, and approach.",
      "% @methods:end",
      "",
      "\\subsection{Aim 2: TODO}",
      "% @methods:start",
      "Describe methods, data, and approach.",
      "% @methods:end",
      "",
      "\\section{Expected Outcomes and Timeline}",
      "% @results:start",
      "Deliverables, milestones, and intellectual merit.",
      "% @results:end",
      "",
      "\\section{Broader Impacts}",
      "Describe educational, societal, and disciplinary impacts.",
      ""
    ].join("\n")
  },
  litReview: {
    label: "Literature Review",
    body: [
      "\\section{Introduction}",
      "% @claim:start",
      "State the scope and organizing question of this review.",
      "% @claim:end",
      "",
      "\\section{Theme 1: TODO}",
      "% @evidence:start",
      "Summarize key works and their consensus claims.",
      "% @evidence:end",
      "% @objection:start",
      "Note key debates, gaps, or contested claims within this theme.",
      "% @objection:end",
      "",
      "\\section{Theme 2: TODO}",
      "% @evidence:start",
      "Summarize key works.",
      "% @evidence:end",
      "",
      "\\section{Synthesis and Gaps}",
      "% @claim:start",
      "What does the literature establish? What remains unknown?",
      "% @claim:end",
      "",
      "\\section{Conclusion}",
      "Implications for future research.",
      ""
    ].join("\n")
  },
  reviewers: {
    label: "Response to Reviewers",
    body: [
      "\\section*{Response to Reviewers}",
      "",
      "We thank the reviewers for their thorough and constructive feedback.",
      "Below we address each point in turn.",
      "",
      "\\subsection*{Reviewer 1}",
      "",
      "\\textbf{Point 1:} TODO: Reviewer point verbatim or paraphrase.",
      "",
      "\\textbf{Response:} TODO: Our response.",
      "",
      "\\textbf{Change made:} TODO: What changed in the manuscript.",
      "",
      "\\subsection*{Reviewer 2}",
      "",
      "\\textbf{Point 1:} TODO: Reviewer point.",
      "",
      "\\textbf{Response:} TODO: Our response.",
      "",
      "\\textbf{Change made:} TODO: Change made.",
      ""
    ].join("\n")
  },
  annotatedBib: {
    label: "Annotated Bibliography Entry",
    body: [
      "\\subsection*{TODO: Author(s) (Year). \\textit{Title}. \\textit{Journal/Publisher}.}",
      "",
      "% @evidence:start",
      "\\textbf{Summary:} TODO: 2--3 sentence summary of the argument and main findings.",
      "% @evidence:end",
      "",
      "% @objection:start",
      "\\textbf{Critique:} TODO: Limitations, methodological concerns, or contested claims.",
      "% @objection:end",
      "",
      "\\textbf{Relevance:} TODO: How this work connects to your project.",
      "",
      "\\textbf{Citation key:} \\texttt{TODO}",
      ""
    ].join("\n")
  },
  irbProtocol: {
    label: "IRB Protocol Scaffold",
    body: [
      "\\section{Project Title}",
      "TODO",
      "",
      "\\section{Principal Investigator}",
      "TODO: Name, institution, contact.",
      "",
      "\\section{Project Summary}",
      "% @claim:start",
      "State the research objectives in plain language.",
      "% @claim:end",
      "",
      "\\section{Background and Significance}",
      "% @evidence:start",
      "Summarize prior work and rationale for the study.",
      "% @evidence:end",
      "",
      "\\section{Research Design and Methods}",
      "% @methods:start",
      "Describe participant selection, recruitment, procedures, and data collection.",
      "% @methods:end",
      "",
      "\\section{Risk Assessment}",
      "Describe potential risks and mitigations for participants.",
      "",
      "\\section{Confidentiality and Data Security}",
      "Describe how data will be stored, de-identified, and protected.",
      "",
      "\\section{Informed Consent Procedures}",
      "Describe consent process and attach consent form if applicable.",
      ""
    ].join("\n")
  }
};

async function insertTemplateCommand() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showInformationMessage("Open a target document before inserting a Moade template.");
    return;
  }
  const picks = Object.entries(TEMPLATE_LIBRARY).map(([id, t]) => ({ label: t.label, description: id, id }));
  const selected = await vscode.window.showQuickPick(picks, { placeHolder: "Choose a Moade template" });
  if (!selected) return;
  const template = TEMPLATE_LIBRARY[selected.id];
  if (!template) return;

  const documentIsEmpty = !editor.document.getText().trim();
  let mode = "insert";
  if (!documentIsEmpty) {
    const modePick = await vscode.window.showQuickPick(
      [{ label: "Insert at cursor", value: "insert" }, { label: "Replace entire document", value: "replace" }],
      { placeHolder: "Template insertion mode" }
    );
    if (!modePick) return;
    mode = modePick.value;
  }
  await editor.edit((editBuilder) => {
    if (mode === "replace") {
      const lastLine = editor.document.lineCount - 1;
      const lastChar = editor.document.lineAt(lastLine).text.length;
      editBuilder.replace(new vscode.Range(new vscode.Position(0, 0), new vscode.Position(lastLine, lastChar)), template.body);
      return;
    }
    editBuilder.insert(editor.selection.active, template.body);
  });
}

module.exports = { TEMPLATE_LIBRARY, insertTemplateCommand };
