// 0.6.5：真实浏览器验证单机复查通过结案与服务端表头排序。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

async function main() {
  const outputDir = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/review-sort-0.6.5");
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
      const create = async (level, description) => api("/api/defects", {
        method: "POST",
        body: JSON.stringify({
          serial_no: "", inspection_date: "2026-07-29", inspector: "界面回归", package_type_id: String(packageId),
          building: "FAB2", floor: "1F", position: "复查点位", system_name: "喷淋系统", defect_level: level,
          description, measure: "已比对现场照片并完成整改", responsible_user_id: "", responsible_unit: "", due_date: "2026-07-30", completion_time: "",
        }),
      });
      const target = await create("B", "复查通过结案界面测试");
      await create("C", "排序等级 C 测试");
      await create("A", "排序等级 A 测试");
      await api(`/api/defects/${target.id}/transitions`, { method: "POST", body: JSON.stringify({ action: "prepare_review", note: "" }) });
      return target.id;
    });
    await page.evaluate(() => navigate("reviews"));
    await page.waitForSelector("#reviewRows [data-detail-id]");
    const reviewButton = page.locator("#reviewRows [data-detail-id]").first();
    if ((await reviewButton.textContent()).trim() !== "查看并复查") throw new Error("待复查列表未显示清晰复查入口。");
    await reviewButton.click();
    await page.waitForSelector("#detailDialog[open]");
    const approve = page.locator('#transitionActions [data-transition="approve"]');
    if ((await approve.textContent()).trim() !== "复查通过并结案") throw new Error("详情未显示复查通过结案按钮。");
    await approve.click();
    await page.waitForTimeout(160);
    const closed = await page.evaluate(() => state.detail?.item?.normalized_status);
    if (closed !== "已关闭") throw new Error(`复查通过后状态未关闭：${closed}`);
    await page.click("#closeDetail");
    await page.evaluate(() => navigate("defects"));
    await page.waitForSelector('#defectTableHead [data-defect-sort="level"]');
    await page.click('#defectTableHead [data-defect-sort="level"]');
    await page.waitForTimeout(160);
    const sortState = await page.evaluate(() => ({ key: state.defectSortBy, direction: state.defectSortDirection, levels: state.currentDefectRows.map((item) => item.defect_level) }));
    if (sortState.key !== "level" || sortState.direction !== "asc") throw new Error("表头首次点击未切换为等级升序。");
    if (sortState.levels.join(",") !== "A,B,C") throw new Error(`等级排序结果错误：${sortState.levels.join(",")}`);
    await page.screenshot({ path: path.join(outputDir, "review-sort-0.6.5.png"), fullPage: true });
    if (errors.length) throw new Error(errors.join("\n"));
    console.log("REVIEW_SORT_UI_0_6_5_OK");
  } finally {
    await browser.close();
  }
}
main().catch((error) => { console.error(error.stack || error.message); process.exitCode = 1; });
