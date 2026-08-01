// 0.4.0 真实浏览器回归：期限建议、自动筛选恢复、连续选择和连续编辑。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

function localDateAfter(days) {
  const date = new Date();
  date.setDate(date.getDate() + days);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

async function main() {
  const baseUrl = process.env.UI_BASE_URL;
  const outputDir = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/efficiency-ui");
  const browserPath = process.env.BROWSER_PATH || "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
  fs.mkdirSync(outputDir, { recursive: true });
  const browser = await chromium.launch({ executablePath: browserPath, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 } });
    page.setDefaultTimeout(20000);
    const errors = [];
    page.on("console", (message) => { if (message.type() === "error") errors.push(`console: ${message.text()}`); });
    page.on("pageerror", (error) => errors.push(`page: ${error.stack || error.message}`));
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.fill("#authUsername", process.env.UI_USERNAME || "admin");
    await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");

    await page.click('[data-view="quick"]');
    await page.waitForSelector("#quickEntryForm:not([inert])");
    await page.selectOption("#quickLevel", "A");
    await page.waitForTimeout(1500);
    const suggestedDate = await page.inputValue("#quickDueDate");
    if (!suggestedDate) {
      const toastText = await page.textContent("#toast");
      throw new Error(`A级期限未生成；提示：${toastText || "无"}；页面异常：${errors.join(" | ") || "无"}`);
    }
    if (suggestedDate !== localDateAfter(3)) throw new Error(`A级期限建议错误：${suggestedDate}`);
    for (let index = 1; index <= 3; index += 1) {
      const descriptions = ["手报按钮损坏（0.4.0效率测试）", "防火门闭门器脱落（0.4.0效率测试）", "喷淋末端无标识（0.4.0效率测试）"];
      await page.fill("#quickDescription", descriptions[index - 1]);
      await page.click('#quickEntryForm [data-save-mode="continue"]');
      await page.waitForFunction(() => document.querySelector("#quickDescription").value === "");
    }

    await page.click('[data-view="defects"]');
    await page.fill("#filterKeyword", "0.4.0效率测试");
    await page.click("#applyFilters");
    await page.waitForFunction(() => document.querySelectorAll("#defectRows tr").length === 3);
    if (await page.locator("#savedDefectView, #savedViewDialog, #openCommandPalette, #commandDialog").count()) {
      throw new Error("0.4.0 已收纳的低频入口仍出现在页面中。");
    }
    const checkboxes = page.locator("#defectRows [data-select-defect]");
    await checkboxes.nth(0).click();
    await checkboxes.nth(2).click({ modifiers: ["Shift"] });
    if (await page.textContent("#bulkSelectedCount") !== "3") throw new Error("Shift连续选择未选中3条记录。");
    await page.screenshot({ path: path.join(outputDir, "01-auto-filter-shift-selection.png"), fullPage: true });

    await page.locator("#defectRows [data-detail-id]").first().click();
    await page.waitForSelector("#detailDialog[open]");
    if (await page.textContent("#detailPosition") !== "1 / 3") throw new Error("详情上下文数量错误。");
    const firstTitle = await page.textContent("#detailTitle");
    await page.click("#nextDetail");
    await page.waitForFunction((title) => document.querySelector("#detailTitle").textContent !== title, firstTitle);
    if (await page.textContent("#detailPosition") !== "2 / 3") throw new Error("详情下一条导航错误。");
    await page.click("#editCurrentBtn");
    await page.waitForSelector("#defectDialog[open]");
    if (await page.locator("#saveAndNextDefectBtn").isHidden()) throw new Error("保存并下一条按钮未显示。");
    await page.fill("#editPosition", "连续编辑位置");
    const editTitle = await page.textContent("#defectDialogTitle");
    await page.click("#saveAndNextDefectBtn");
    await page.waitForFunction((title) => document.querySelector("#defectDialogTitle").textContent !== title, editTitle);
    await page.screenshot({ path: path.join(outputDir, "02-save-and-next.png"), fullPage: true });
    await page.locator('#defectDialog .dialog-actions button[value="cancel"]').click();

    await page.reload({ waitUntil: "networkidle" });
    await page.waitForSelector("#appShell:not(.hidden)");
    await page.click('[data-view="defects"]');
    await page.waitForFunction(() => document.querySelector("#filterKeyword").value === "0.4.0效率测试");
    await page.waitForFunction(() => document.querySelectorAll("#defectRows tr").length === 3);
    if (errors.length) throw new Error(errors.join("\n"));
    const result = { ok: true, suggestedDate, autoFilterRestored: true, outputDir };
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
