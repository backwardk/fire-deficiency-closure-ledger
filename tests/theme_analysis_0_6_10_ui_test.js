// 0.6.10：真实 Edge 验证主题建议、人工确认、总览统计与台账下钻。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

async function main() {
  const outputDir = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/theme-analysis-0.6.10");
  fs.mkdirSync(outputDir, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(20000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    if (await page.locator("#authUsername:visible").count()) {
      await page.fill("#authUsername", process.env.UI_USERNAME || "admin");
      await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
      await page.click("#authSubmit");
    }
    await page.waitForSelector("#appShell:not(.hidden)");
    const key = `主题回归-${Date.now()}`;
    const created = await page.evaluate(async (key) => {
      const packages = await api("/api/package-types");
      return api("/api/defects", { method: "POST", body: JSON.stringify({
        inspection_date: "2026-07-30", inspector: "主题回归", package_type_id: String(packages.items[0]?.id || ""),
        building: "FAB9", floor: "1F", position: "泵房", system_name: "消防给水", defect_level: "B",
        description: `${key} 消防泵房内稳压泵未设置明显标识`, due_date: "2026-08-06",
      }) });
    }, key);
    await page.click('[data-view="defects"]');
    await page.waitForFunction(() => state.currentView === "defects" && !state.navigationBusy);
    await page.fill("#filterKeyword", key);
    await page.locator("#filterKeyword").press("Enter");
    await page.waitForFunction(() => state.defectTotal === 1);
    await page.locator("#defectRows [data-detail-id]").click();
    await page.waitForSelector("#detailDialog[open]");
    const hint = await page.locator("#detailThemeHint").textContent();
    if (!hint.includes("消防给水与泵房") || !hint.includes("规则建议")) throw new Error(`主题建议未显示：${hint}`);
    if (!(await page.locator("#detailTheme").inputValue())) throw new Error("规则建议未预选供工程师确认。");
    await page.click("#confirmDetailTheme");
    await page.waitForFunction(() => document.querySelector("#detailThemeHint")?.textContent?.includes("已由工程师确认"));
    const detail = await page.evaluate((id) => api(`/api/defects/${id}`), created.id);
    if (detail.item.theme_source !== "manual") throw new Error(`主题未写入人工确认：${detail.item.theme_source}`);
    await page.click("#closeDetail");
    await page.click('[data-view="dashboard"]');
    await page.waitForFunction(() => state.currentView === "dashboard" && (state.dashboardStats?.theme_distribution || []).some((item) => item.label === "消防给水与泵房"));
    const themeText = await page.locator("#themeRanking").textContent();
    if (!themeText.includes("消防给水与泵房")) throw new Error(`总览主题统计未显示：${themeText}`);
    await page.screenshot({ path: path.join(outputDir, "theme-analysis-0.6.10.png"), fullPage: true });
    if (errors.length) throw new Error(errors.join("\n"));
    console.log("THEME_ANALYSIS_0_6_10_UI_OK");
  } finally { await browser.close(); }
}
main().catch((error) => { console.error(error.stack || error.message); process.exitCode = 1; });
