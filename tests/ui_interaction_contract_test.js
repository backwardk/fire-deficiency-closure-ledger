// 静态交互契约：防止弹窗关闭、加载反馈和阻断入口在重构中被遗漏。
const fs = require("fs");
const path = require("path");

const root = path.resolve(__dirname, "..");
const html = fs.readFileSync(path.join(root, "static", "index.html"), "utf8");
const js = [
  path.join(root, "static", "app.js"),
  path.join(root, "static", "features", "dashboard.js"),
  path.join(root, "static", "features", "import-preview.js"),
].map((file) => fs.readFileSync(file, "utf8")).join("\n");
const expectedDialogs = [
  "registrationDialog", "defectDialog", "detailDialog", "quickDuplicateDialog", "photoDialog",
  "importPreviewDialog", "importRowEditDialog", "changePasswordDialog", "userDialog", "reviewTaskDialog",
  "migrationRestoreDialog", "bulkPreviewDialog", "gridLeaveDialog", "gridChangeDialog",
];
for (const id of expectedDialogs) {
  const start = html.indexOf(`<dialog id="${id}"`);
  if (start < 0) throw new Error(`缺少弹窗：${id}`);
  const end = html.indexOf("</dialog>", start);
  const fragment = html.slice(start, end);
  if (!/aria-label="关闭"|data-dialog-close|id="close[A-Z]/.test(fragment)) {
    throw new Error(`弹窗缺少关闭入口：${id}`);
  }
}
for (const token of ["workspaceBusy", "setWorkspaceBusy", "navigationBusy", "data-review-blocker-action", "runButtonAction", "TOAST_DURATIONS", "toast-enter", "enterpriseAuthStatus", "/api/admin/authentication"]) {
  if (!html.includes(token) && !js.includes(token)) throw new Error(`缺少交互契约：${token}`);
}
console.log("UI_INTERACTION_CONTRACT_OK");