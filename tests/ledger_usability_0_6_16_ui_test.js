// 0.6.16：真实浏览器验证巡检时间、全部筛选、重复核对和可恢复批量删除。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

async function main() {
  const outputDir = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/ledger-usability-0.6.16");
  fs.mkdirSync(outputDir, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(30000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    if (await page.locator("#authUsername:visible").count()) {
      const initialSetup = (await page.locator("#authSubmit").textContent()).includes("创建管理员");
      await page.fill("#authUsername", process.env.UI_USERNAME || "admin");
      if (initialSetup) {
        await page.fill("#authDisplayName", "测试管理员");
        await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
        await page.fill("#authPasswordConfirm", process.env.UI_PASSWORD || "Admin123456");
      } else {
        await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
      }
      await page.click("#authSubmit");
    }
    await page.waitForSelector("#appShell:not(.hidden)");

    const key = `重复核对-${Date.now()}`;
    await page.evaluate(async (key) => {
      for (const position of ["A点", "A点"]) {
        await api("/api/defects", {
          method: "POST",
          body: JSON.stringify({
            inspection_date: "2026-07-29", building: "FAB9", floor: "1F", position,
            system_name: "消防水", defect_level: "B", description: key,
          }),
        });
      }
    }, key);

    await page.click('[data-view="defects"]');
    await page.waitForFunction(() => state.currentView === "defects" && !state.navigationBusy);
    await page.fill("#filterKeyword", key);
    await page.locator("#filterKeyword").press("Enter");
    await page.waitForFunction(() => state.defectTotal === 2);
    const head = await page.locator("#defectTableHead").textContent();
    if (!head.includes("巡检时间")) throw new Error("缺失总表未显示巡检时间列。");
    await page.click('#defectTableHead [data-defect-sort="inspection_date"]');
    await page.waitForFunction(() => state.defectSortBy === "inspection_date");

    await page.check("#selectAllDefects");
    await page.waitForFunction(() => state.selectedDefects.size === 2);
    await page.click("#checkDuplicateSelection");
    await page.waitForSelector("#duplicateReviewDialog[open]");
    const duplicateText = await page.locator("#duplicateReviewDialog").textContent();
    if (!duplicateText.includes("巡检时间一致") || !duplicateText.includes("问题描述一致")) throw new Error(`重复核对依据不完整：${duplicateText}`);
    await page.locator("[data-duplicate-void-choice]").first().selectOption({ index: 2 });
    await page.click("#prepareDuplicateVoid");
    await page.waitForSelector("#bulkVoidDialog[open]");
    await page.fill("#bulkVoidConfirmText", "作废");
    await page.click("#confirmBulkVoid");
    await page.waitForFunction(() => !$("#bulkVoidDialog").open && state.defectTotal === 1);

    await page.click('[data-view="dashboard"]');
    await page.waitForFunction(() => state.currentView === "dashboard" && !state.navigationBusy);
    if (await page.locator(".dashboard-insight-surface").isVisible()) {
      throw new Error("无风险规则时，分析依据与建议区仍占用总览空间。");
    }
    const trendOptions = await page.locator("#trendWindow option").evaluateAll((nodes) => nodes.map((node) => node.value));
    for (const value of ["2w", "4w", "12w", "3m", "6m", "all"]) {
      if (!trendOptions.includes(value)) throw new Error(`趋势范围缺少 ${value}`);
    }
    await page.click("#dashStatusPicker > summary");
    await page.check('[data-dashboard-filter-key="status"][value="新增"]');
    await page.check('[data-dashboard-filter-all="status"]');
    const statusState = await page.evaluate(() => ({
      all: document.querySelector('[data-dashboard-filter-all="status"]').checked,
      selected: Array.from(document.querySelectorAll('[data-dashboard-filter-key="status"]:checked')).length,
    }));
    if (!statusState.all || statusState.selected !== 0) throw new Error(`状态“全部”未正确清空筛选：${JSON.stringify(statusState)}`);

    await page.screenshot({ path: path.join(outputDir, "ledger-usability-0.6.16.png"), fullPage: true });
    if (errors.length) throw new Error(errors.join("\n"));
    console.log("LEDGER_USABILITY_0_6_16_UI_OK");
  } finally {
    await browser.close();
  }
}
main().catch((error) => { console.error(error.stack || error.message); process.exitCode = 1; });
