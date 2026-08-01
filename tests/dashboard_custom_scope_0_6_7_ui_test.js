// 0.6.7：真实 Edge 验证总览全部、本周和自定义时间范围的可操作性与重新应用刷新。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

async function main() {
  const outputDir = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/dashboard-custom-0.6.7");
  fs.mkdirSync(outputDir, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(15000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    await page.fill("#authUsername", process.env.UI_USERNAME || "admin");
    await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");
    await page.evaluate(async () => {
      const packages = await api("/api/package-types");
      const packageId = packages.items.find((item) => item.active !== 0)?.id || "";
      const create = (inspection_date, description) => api("/api/defects", {
        method: "POST",
        body: JSON.stringify({
          inspection_date, inspector: "自定义范围回归", package_type_id: String(packageId),
          building: "FAB2", floor: "1F", position: "趋势点位", system_name: "喷淋系统", defect_level: "B",
          description, due_date: "2026-07-30",
        }),
      });
      await create("2026-06-08", "自定义范围第一周");
      await create("2026-06-15", "自定义范围第二周");
    });
    await page.click('[data-dashboard-scope="custom"]');
    await page.waitForSelector("#dashboardCustomRange:not(.hidden)");
    await page.fill("#dashboardCustomDateFrom", "2026-06-08");
    await page.fill("#dashboardCustomDateTo", "2026-06-08");
    await page.click("#applyDashboardCustomRange");
    await page.waitForFunction(() => state.dashboardScope === "custom" && state.dashboardStats?.scope?.date_from === "2026-06-08");
    let result = await page.evaluate(() => ({ total: state.dashboardStats.total, from: state.dashboardStats.scope.date_from, to: state.dashboardStats.scope.date_to }));
    if (result.total !== 1 || result.from !== "2026-06-08" || result.to !== "2026-06-08") throw new Error(`第一次自定义范围结果错误：${JSON.stringify(result)}`);
    await page.fill("#dashboardCustomDateFrom", "2026-06-15");
    await page.fill("#dashboardCustomDateTo", "2026-06-15");
    await page.click("#applyDashboardCustomRange");
    await page.waitForFunction(() => state.dashboardStats?.scope?.date_from === "2026-06-15");
    result = await page.evaluate(() => ({ total: state.dashboardStats.total, from: state.dashboardStats.scope.date_from, to: state.dashboardStats.scope.date_to }));
    if (result.total !== 1 || result.from !== "2026-06-15" || result.to !== "2026-06-15") throw new Error(`重复应用自定义范围未刷新：${JSON.stringify(result)}`);
    await page.click('[data-dashboard-scope="all"]');
    await page.waitForFunction(() => state.dashboardScope === "all" && state.dashboardStats?.total === 2);
    if (await page.locator("#dashboardCustomRange.hidden").count() !== 1) throw new Error("切回全部后自定义日期控件未收起。");
    await page.screenshot({ path: path.join(outputDir, "dashboard-custom-0.6.7.png"), fullPage: true });
    if (errors.length) throw new Error(errors.join("\n"));
    console.log("DASHBOARD_CUSTOM_SCOPE_UI_0_6_7_OK");
  } finally {
    await browser.close();
  }
}
main().catch((error) => { console.error(error.stack || error.message); process.exitCode = 1; });
