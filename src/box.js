"use strict";

const vscode = require("vscode");
const boxClient = require("./box-client");

async function boxListFolderCommand() {
  const folderId = await vscode.window.showInputBox({
    prompt: "Box folder ID to list",
    value: "0",
    placeHolder: "0 for root"
  });
  if (!folderId && folderId !== "0") return;

  let items = [];
  await vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: `Listing Box folder ${folderId || "0"}...`
    },
    async () => {
      try {
        items = await boxClient.listFolder(folderId || "0", 200);
      } catch (err) {
        vscode.window.showErrorMessage(`Box list failed: ${err.message}`);
        throw err;
      }
    }
  );

  if (!items.length) {
    vscode.window.showInformationMessage("Box: Folder is empty.");
    return;
  }

  const picks = items.map((item) => ({
    label: `${item.type || "item"} • ${item.name || "(no name)"}`,
    description: `id: ${item.id || ""}`,
    detail: item.modified_at ? `modified ${item.modified_at}` : "",
    item
  }));

  const selected = await vscode.window.showQuickPick(picks, {
    placeHolder: "Select an item for actions",
    matchOnDescription: true,
    matchOnDetail: true
  });
  if (!selected) return;

  const actions = [
    { label: "$(copy) Copy ID", value: "copy-id" },
    ...(selected.item.type === "file"
      ? [{ label: "$(link-external) Create shared link", value: "share" }]
      : [])
  ];

  const action = await vscode.window.showQuickPick(actions, {
    placeHolder: "Choose an action"
  });
  if (!action) return;

  if (action.value === "copy-id") {
    await vscode.env.clipboard.writeText(selected.item.id);
    vscode.window.showInformationMessage("Box: ID copied to clipboard.");
    return;
  }

  if (action.value === "share") {
    let link;
    await vscode.window.withProgress(
      {
        location: vscode.ProgressLocation.Notification,
        title: "Creating shared link..."
      },
      async () => {
        try {
          link = await boxClient.createSharedLink(selected.item.id, "open");
        } catch (err) {
          vscode.window.showErrorMessage(`Shared link failed: ${err.message}`);
          throw err;
        }
      }
    );
    if (link && link.shared_link && link.shared_link.url) {
      await vscode.env.clipboard.writeText(link.shared_link.url);
      vscode.window.showInformationMessage("Box: Shared link copied to clipboard.");
    } else {
      vscode.window.showWarningMessage("Box: No shared link returned.");
    }
  }
}

module.exports = {
  boxListFolderCommand,
};

