// 0.6.9：真实 Edge 回归台账筛选摘要、当前页选择与逐格编辑离开保护。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

async function main() {
  const outputDir = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/ledger-efficiency-0.6.9");
  fs.mkdirSync(outputDir, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(20000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    // 源码测试使用本地账号；桌面候选包允许按配置自动进入管理员。
    if (await page.locator("#authUsername:visible").count()) {
      await page.fill("#authUsername", process.env.UI_USERNAME || "admin");
      await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
      await page.click("#authSubmit");
    }
    await page.waitForSelector("#appShell:not(.hidden)");

    const testKey = `台账效率回归-${Date.now()}`;
    await page.evaluate(async (testKey) => {
      const packages = await api("/api/package-types");
      const packageId = packages.items.find((item) => item.active !== 0)?.id || "";
      for (let index = 1; index <= 12; index += 1) {
        await api("/api/defects", {
          method: "POST",
          body: JSON.stringify({
            inspection_date: "2026-07-30", inspector: "台账效率回归", package_type_id: String(packageId),
            building: "FAB9", floor: "1F", position: `台账点位${index}`, system_name: "火灾报警", defect_level: "B",
            contractor_name: `${testKey}-包商`, description: `${testKey}-问题 ${index}`, due_date: "2026-08-06",
          }),
        });
      }
    }, testKey);
    await page.click('[data-view="defects"]');
    await page.waitForFunction(() => state.currentView === "defects" && !state.navigationBusy && Boolean($("#defectRows tr")));
    await page.evaluate(async () => { state.defectPageSize = 10; await loadDefects(); });

    await page.locator("#advancedFilters > summary").click();
    await page.fill("#filterContractor", `${testKey}-包商`);
    await page.fill("#filterKeyword", testKey);
    await page.locator("#filterKeyword").press("Enter");
    await page.waitForFunction(() => state.defectTotal === 12);
    const summary = await page.locator("#ledgerFilterSummary").textContent();
    if (!summary.includes(`包商：${testKey}-包商`) || !summary.includes(`关键词：${testKey}`)) {
      throw new Error(`筛选摘要未完整显示：${summary}`);
    }

    await page.locator('#defectTableHead [data-defect-sort="description"]').click();
    await page.waitForFunction(() => state.defectSortBy === "description");
    await page.waitForFunction(() => JSON.parse(sessionStorage.getItem(workspaceStorageKey()) || "{}").filters?.sort_by === "description");
    const workspace = await page.evaluate(() => JSON.parse(sessionStorage.getItem(workspaceStorageKey())));
    if (workspace.filters.contractor_name !== `${testKey}-包商` || workspace.filters.sort_by !== "description") {
      throw new Error(`筛选或排序未写入工作区：${JSON.stringify(workspace)}`);
    }

    await page.check("#selectAllDefects");
    await page.waitForFunction(() => state.selectedDefects.size === 10);
    await page.click("#nextPage");
    await page.waitForFunction(() => state.defectPage === 2 && state.selectedDefects.size === 0);
    if (await page.locator("#bulkBar:not(.hidden)").count()) throw new Error("翻页后批量栏仍保留旧页选择。");

    await page.click("#prevPage");
    await page.waitForFunction(() => state.defectPage === 1);
    await page.click("#startGridEdit");
    await page.waitForSelector("#gridEditBar:not(.hidden)");
    const editor = page.locator('[data-grid-field="building"]').first();
    await editor.fill("FAB9-修改");
    await page.click("#exitGridEdit");
    await page.waitForSelector("#gridLeaveDialog[open]");
    const leaveText = await page.locator("#gridLeaveDialog").textContent();
    for (const label of ["检查并保存", "放弃修改并退出"]) {
      if (!leaveText.includes(label)) throw new Error(`逐格编辑离开选项缺失：${label}`);
    }
    await page.click("#stayGridEdit");
    if (await page.locator("#gridEditBar.hidden").count()) throw new Error("继续编辑后错误退出逐格编辑。 ");
    await page.click("#exitGridEdit");
    await page.click("#discardGridEdit");
    await page.waitForFunction(() => $("#gridEditBar").classList.contains("hidden"));

    // 详情编辑保存后必须回到同一筛选、排序和页码，而不是回到空白台账。
    await page.locator("#defectRows [data-detail-id]").first().click();
    await page.waitForSelector("#detailDialog[open]");
    await page.click("#editCurrentBtn");
    await page.waitForSelector("#defectDialog[open]");
    await page.fill("#editMeasure", `${testKey}-已核对`);
    await page.click("#saveDefectBtn");
    await page.waitForFunction(() => !$("#defectDialog").open && state.currentView === "defects" && state.defectPage === 1);
    const afterSave = await page.evaluate(() => ({
      contractor: $("#filterContractor").value,
      keyword: $("#filterKeyword").value,
      sortBy: state.defectSortBy,
      sortDirection: state.defectSortDirection,
    }));
    if (afterSave.contractor !== `${testKey}-包商` || afterSave.keyword !== testKey || afterSave.sortBy !== "description") {
      throw new Error(`详情保存后未回到原台账上下文：${JSON.stringify(afterSave)}`);
    }

    await page.screenshot({ path: path.join(outputDir, "ledger-efficiency-0.6.9.png"), fullPage: true });
    if (errors.length) throw new Error(errors.join("\n"));
    console.log("LEDGER_EFFICIENCY_0_6_9_UI_OK");
  } finally { await browser.close(); }
}
main().catch((error) => { console.error(error.stack || error.message); process.exitCode = 1; });
