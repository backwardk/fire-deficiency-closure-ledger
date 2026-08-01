// 0.4.6 只优化现有功能：台账筛选、导入入口、管理员标签和维护收纳。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

async function main() {
  const baseUrl = process.env.UI_BASE_URL;
  const outputDir = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/ui-optimization-0.4.6");
  const browserPath = process.env.BROWSER_PATH || "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
  fs.mkdirSync(outputDir, { recursive: true });
  const browser = await chromium.launch({ executablePath: browserPath, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(20000);
    const errors = [];
    page.on("console", (message) => { if (message.type() === "error") errors.push(`console: ${message.text()}`); });
    page.on("pageerror", (error) => errors.push(`page: ${error.message}`));

    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.fill("#authUsername", process.env.UI_USERNAME || "admin");
    await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");

    await page.click('[data-view="defects"]');
    await page.waitForSelector("#defects.active");
    const ledger = await page.evaluate(() => ({
      primaryFields: [...document.querySelectorAll(".filter-primary-row > label")].map((item) => item.querySelector(":scope > span")?.textContent.trim()),
      advancedFields: [...document.querySelectorAll("#advancedFilters label")].map((item) => item.querySelector(":scope > span")?.textContent.trim()),
      operationLabels: document.querySelectorAll(".operation-group-label").length,
      bulkTitle: document.querySelector("#bulkBar strong")?.textContent.trim(),
      gridTitle: document.querySelector("#gridEditBar strong")?.textContent.trim(),
      bodyFont: parseFloat(getComputedStyle(document.querySelector("#defectRows")).fontSize),
    }));
    if (ledger.primaryFields.join("|") !== "包案|栋号|系统|关键词") throw new Error(`常用筛选顺序异常：${ledger.primaryFields}`);
    if (!ledger.advancedFields.some((item) => item.includes("状态"))) throw new Error("更多筛选缺少状态。 ");
    if (ledger.operationLabels !== 0 || ledger.bulkTitle !== "统一修改" || ledger.gridTitle !== "逐格编辑") {
      throw new Error("台账批量操作仍有重复标签。");
    }
    await page.locator("#advancedFilters summary").click();
    if (!await page.locator("#advancedFilters[open]").count()) throw new Error("更多筛选无法展开。");
    await page.screenshot({ path: path.join(outputDir, "01-ledger-1366.png"), fullPage: true });

    await page.click('[data-view="import"]');
    await page.waitForSelector("#import.active");
    const importState = await page.evaluate(() => {
      const input = document.querySelector("#fileInput");
      const dropzone = document.querySelector("#uploadForm");
      return {
        nativeInputWidth: getComputedStyle(input).width,
        dropzoneHeight: dropzone.getBoundingClientRect().height,
        chooseLabels: document.querySelectorAll('label[for="fileInput"]').length,
        previewBeforeMapping: Boolean(document.querySelector(".import-preview-table + .import-mapping-disclosure")),
        reportInMenu: Boolean(document.querySelector("#previewPanel details.compact-menu #exportImportReport")),
      };
    });
    if (importState.nativeInputWidth !== "1px" || importState.chooseLabels !== 1) throw new Error("导入文件入口未合并。");
    if (importState.dropzoneHeight > 150) throw new Error(`导入区仍过高：${importState.dropzoneHeight}`);
    if (!importState.previewBeforeMapping || !importState.reportInMenu) throw new Error("导入预览层级未按计划调整。");
    await page.screenshot({ path: path.join(outputDir, "02-import-1366.png"), fullPage: true });

    await page.evaluate(() => navigate("admin"));
    await page.waitForSelector("#admin.active");
    if (await page.locator(".admin-overview").count()) throw new Error("重复的管理员统计卡仍存在。");
    // 0.5.8增加了默认关闭的本地AI配置页；核对明确标签，避免仅按数量产生误报。
    const adminTabs = await page.locator("#adminTabs [role=tab]").evaluateAll((tabs) => tabs.map((tab) => tab.dataset.adminTab));
    const expectedAdminTabs = ["accounts", "dictionaries", "rules", "audit", "local-ai"];
    if (JSON.stringify(adminTabs) !== JSON.stringify(expectedAdminTabs)) {
      throw new Error(`管理员标签异常：${JSON.stringify(adminTabs)}`);
    }
    if (await page.locator('[data-admin-panel]:not(.hidden)').count() !== 1) throw new Error("管理员页面同时显示多个标签内容。");
    await page.click('[data-admin-tab="dictionaries"]');
    await page.waitForSelector('[data-admin-panel="dictionaries"]:not(.hidden)');
    await page.locator('[data-admin-tab="dictionaries"]').press("ArrowRight");
    await page.waitForSelector('[data-admin-panel="rules"]:not(.hidden)');
    const selectedTab = await page.locator('[data-admin-tab][aria-selected="true"]').getAttribute("data-admin-tab");
    if (selectedTab !== "rules") throw new Error("管理员标签键盘切换失败。");
    await page.screenshot({ path: path.join(outputDir, "03-admin-1366.png"), fullPage: true });

    await page.locator('#admin [data-view="tools"]').click();
    await page.waitForSelector("#tools.active");
    await page.waitForFunction(() => document.querySelector("#diagnosticsSummary")?.textContent !== "查看全部检查项");
    const tools = await page.evaluate(() => ({
      statusCards: document.querySelectorAll(".compact-status-grid > article").length,
      commonActions: document.querySelectorAll(".compact-actions .tool-action-row").length,
      advancedOpen: document.querySelector("#advancedMaintenance").open,
      restoreInAdvanced: Boolean(document.querySelector("#advancedMaintenance #openMigrationRestore")),
      repairInAdvanced: Boolean(document.querySelector("#advancedMaintenance #repairLocalStorage")),
      diagnosticsText: document.querySelector("#diagnosticsSummary")?.textContent.trim(),
    }));
    if (tools.statusCards !== 3 || tools.commonActions !== 2) throw new Error("维护页首屏信息未精简。");
    if (tools.advancedOpen || !tools.restoreInAdvanced || !tools.repairInAdvanced) throw new Error("高级维护收纳异常。");
    if (!tools.diagnosticsText) throw new Error("诊断摘要缺失。");
    await page.screenshot({ path: path.join(outputDir, "04-tools-1366.png"), fullPage: true });

    const viewports = [
      { width: 1280, height: 720 },
      { width: 1366, height: 768 },
      { width: 1920, height: 1080 },
    ];
    const viewportResults = [];
    for (const viewport of viewports) {
      await page.setViewportSize(viewport);
      for (const view of ["defects", "import", "admin", "tools"]) {
        await page.evaluate((name) => navigate(name), view);
        await page.waitForSelector(`#${view}.active`);
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth + 1);
        if (overflow) throw new Error(`${viewport.width}×${viewport.height} 的 ${view} 页面发生横向溢出。`);
      }
      viewportResults.push({ ...viewport, ok: true });
    }
    if (errors.length) throw new Error(errors.join("\n"));
    const result = { ok: true, ledger, importState, tools, viewportResults, outputDir };
    fs.writeFileSync(path.join(outputDir, "report.json"), JSON.stringify(result, null, 2), "utf8");
    console.log(JSON.stringify(result, null, 2));
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error.stack || error.message);
  process.exit(1);
});
