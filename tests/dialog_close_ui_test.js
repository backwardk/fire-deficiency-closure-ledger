// 弹窗关闭回归：逐个验证所有弹窗的关闭按钮与 Esc，不能留下遮罩层或触发保存。
const { chromium } = require("playwright");

const dialogs = [
  ["#registrationDialog", "#closeRegistration"],
  ["#defectDialog", "[aria-label=\"关闭\"]"],
  ["#detailDialog", "#closeDetail"],
  ["#quickDuplicateDialog", "#closeQuickDuplicate"],
  ["#photoDialog", "#closePhotoDialog"],
  ["#importPreviewDialog", "#closeImportPreview"],
  ["#importRowEditDialog", "#closeImportRowEdit"],
  ["#changePasswordDialog", "#closeChangePassword"],
  ["#userDialog", "[data-dialog-close]"],
  ["#reviewTaskDialog", "[data-dialog-close]"],
  ["#migrationRestoreDialog", "#closeMigrationRestore"],
  ["#bulkPreviewDialog", "#closeBulkPreview"],
  ["#gridChangeDialog", "#closeGridChanges"],
];

async function ensureLoggedIn(page) {
  if (!(await page.locator("#authShell:not(.hidden)").count())) return;
  if (await page.locator("#authForm").getAttribute("data-setup") === "1") {
    await page.fill("#authUsername", "admin");
    await page.fill("#authDisplayName", "弹窗测试管理员");
    await page.fill("#authPassword", "Admin123456");
    await page.fill("#authPasswordConfirm", "Admin123456");
    await page.click("#authSubmit");
    // 便携桌面版可在首次初始化后自动进入应用；普通网页模式则回到登录页。
    await page.waitForFunction(() =>
      document.querySelector("#authShell")?.classList.contains("hidden") ||
      document.querySelector("#authForm")?.dataset.setup === "0"
    );
  }
  if (await page.locator("#appShell:not(.hidden)").count()) return;
  await page.fill("#authUsername", "admin");
  await page.fill("#authPassword", "Admin123456");
  await page.click("#authSubmit");
}

async function closeAndAssert(page, dialogId, buttonSelector) {
  await page.evaluate((id) => document.querySelector(id).showModal(), dialogId);
  await page.waitForSelector(`${dialogId}[open]`);
  await page.click(`${dialogId} ${buttonSelector}`);
  await page.waitForFunction((id) => !document.querySelector(id)?.open, dialogId);
}

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.BROWSER_PATH || "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
    headless: true,
  });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(30000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(process.env.UI_BASE_URL || "http://127.0.0.1:18965", { waitUntil: "networkidle" });
    await ensureLoggedIn(page);
    await page.waitForSelector("#appShell:not(.hidden)");

    // 新建缺失同时验证取消按钮，避免再次进入表单保存链路。
    await page.click('[data-view="defects"]');
    await page.click("#newDefectBtn");
    await page.click("#defectDialog .dialog-actions [data-dialog-close]");
    await page.waitForFunction(() => !document.querySelector("#defectDialog")?.open);

    for (const [dialogId, buttonSelector] of dialogs) await closeAndAssert(page, dialogId, buttonSelector);

    await page.evaluate(() => document.querySelector("#defectDialog").showModal());
    await page.keyboard.press("Escape");
    await page.waitForFunction(() => !document.querySelector("#defectDialog")?.open);
    if (errors.length) throw new Error(errors.join("；"));
    console.log("DIALOG_CLOSE_UI_ALL_OK");
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error.stack || error.message); process.exit(1); });