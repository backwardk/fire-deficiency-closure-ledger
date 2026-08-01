// 0.3.20 统一修改回归：预览、实际变化、无变化保护和整批提交。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

async function main() {
  const output = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/bulk-update-ui");
  fs.mkdirSync(output, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1500, height: 960 } });
    page.setDefaultTimeout(25000);
    const errors = [];
    const failedResponses = [];
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("response", (response) => {
      if (response.status() >= 400) failedResponses.push(`${response.status()} ${response.request().method()} ${response.url()}`);
    });

    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    await page.fill("#authUsername", process.env.UI_USERNAME || "admin");
    await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");

    await page.click('[data-view="quick"]');
    await page.waitForSelector("#quickEntryForm:not([inert])");
    const descriptions = ["消防水泵压力表损坏（统一修改测试）", "防排烟风机标识缺失（统一修改测试）"];
    for (const description of descriptions) {
      await page.fill("#quickBuilding", "FAB-BULK");
      await page.fill("#quickDescription", description);
      await page.click('#quickEntryForm [data-save-mode="continue"]');
      await page.waitForFunction(() => document.querySelector("#quickDescription").value === "");
    }

    await page.click('[data-view="defects"]');
    await page.fill("#filterKeyword", "统一修改测试");
    await page.click("#applyFilters");
    await page.waitForFunction(() => document.querySelectorAll("#defectRows [data-select-defect]").length === 2);
    await page.locator("#defectRows [data-select-defect]").nth(0).check();
    await page.locator("#defectRows [data-select-defect]").nth(1).check();
    await page.waitForSelector("#bulkBar:not(.hidden)");
    await page.fill("#bulkResponsibleUnit", "统一责任单位");
    await page.fill("#bulkDueDate", "2026-08-01");
    await page.click("#applyBulkUpdate");
    await page.waitForSelector("#bulkPreviewDialog[open]");
    if (await page.textContent("#bulkPreviewSelected") !== "2") throw new Error("统一修改预览选择数量错误");
    if (await page.textContent("#bulkPreviewEligible") !== "2") throw new Error("统一修改预览可修改数量错误");
    if (await page.textContent("#bulkPreviewUnchanged") !== "0") throw new Error("统一修改预览无变化数量错误");
    const fields = await page.textContent("#bulkPreviewFields");
    if (!fields.includes("统一责任单位") || !fields.includes("2026-08-01")) throw new Error(`统一修改字段预览错误：${fields}`);
    await page.screenshot({ path: path.join(output, "01-bulk-preview.png"), fullPage: true });
    await page.click("#confirmBulkUpdate");
    await page.waitForSelector("#bulkPreviewDialog", { state: "hidden" });

    const records = await page.evaluate(async () => {
      const response = await fetch(`/api/defects?keyword=${encodeURIComponent("统一修改测试")}&page=1&page_size=50`);
      return (await response.json()).items;
    });
    if (records.length !== 2 || records.some((item) => item.responsible_unit !== "统一责任单位" || item.due_date !== "2026-08-01")) {
      throw new Error(`统一修改未正确保存：${JSON.stringify(records)}`);
    }

    await page.locator("#defectRows [data-select-defect]").nth(0).check();
    await page.locator("#defectRows [data-select-defect]").nth(1).check();
    await page.fill("#bulkResponsibleUnit", "统一责任单位");
    await page.fill("#bulkDueDate", "2026-08-01");
    await page.click("#applyBulkUpdate");
    await page.waitForSelector("#bulkPreviewDialog[open]");
    if (await page.textContent("#bulkPreviewEligible") !== "0") throw new Error("相同值仍被列为待修改");
    if (await page.textContent("#bulkPreviewUnchanged") !== "2") throw new Error("相同值未计入无变化记录");
    if (!await page.locator("#confirmBulkUpdate").isDisabled()) throw new Error("无实际变化时仍可提交");
    await page.click("#cancelBulkUpdate");

    if (errors.length) throw new Error(errors.join("\n"));
    if (failedResponses.length) throw new Error(failedResponses.join("\n"));
    const result = { ok: true, updated: records.length, output, errors, failedResponses };
    fs.writeFileSync(path.join(output, "report.json"), JSON.stringify(result, null, 2), "utf8");
    console.log(JSON.stringify(result, null, 2));
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error.stack || error.message);
  process.exit(1);
});
