// 0.3.13 真实浏览器回归：1366布局、导入问题分级、长文本和表格固定列。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

(async () => {
  const output = path.resolve(process.env.UI_OUTPUT_DIR);
  fs.mkdirSync(output, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  const errors = [];
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(25000);
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    if (await page.locator("#authShell:not(.hidden)").count()) {
      await page.fill("#authUsername", "admin");
      await page.fill("#authPassword", "Admin123456");
      await page.click("#authSubmit");
    }
    await page.waitForSelector("#appShell:not(.hidden)");

    await page.click('[data-view="import"]');
    await page.setInputFiles("#fileInput", path.resolve("tests/fixtures/excel/多照片-多工作表.xlsx"));
    await page.click('#uploadForm button[type="submit"]');
    await page.waitForSelector("#previewPanel:not(.hidden)");
    await page.waitForSelector("#issueList .issue-group");
    const groupCount = await page.locator("#issueList .issue-group").count();
    const actionCount = await page.locator("#issueList .issue-action").count();
    if (!groupCount || actionCount !== groupCount) throw new Error(`导入处理建议数量错误：${actionCount}/${groupCount}`);
    if (!await page.locator("#issueList .issue-group.error, #issueList .issue-group.warning").count()) throw new Error("导入问题未显示严重程度");
    await page.screenshot({ path: path.join(output, "01-import-guidance-1366.png"), fullPage: true });

    await page.click('[data-view="quick"]');
    await page.waitForSelector("#quickEntryForm:not([inert])");
    await page.fill("#quickBuilding", "FAB-LONG");
    await page.fill("#quickSystem", "消防报警");
    await page.fill("#quickDescription", "长文本显示测试：" + "现场问题描述需要完整保存在详情与导出中。".repeat(35));
    await page.click('#quickEntryForm [data-save-mode="continue"]');
    await page.waitForFunction(() => document.querySelector("#quickDescription").value === "");
    await page.click('[data-view="defects"]');
    await page.fill("#filterBuilding", "FAB-LONG");
    await page.click("#applyFilters");
    await page.waitForFunction(() => document.querySelectorAll("#defectRows tr").length === 1);
    const rowHeight = await page.locator("#defectRows tr").evaluate((row) => row.getBoundingClientRect().height);
    if (rowHeight > 100) throw new Error(`长文本仍撑高台账行：${rowHeight}px`);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    if (overflow > 2) throw new Error(`页面产生横向溢出：${overflow}px`);
    await page.screenshot({ path: path.join(output, "02-long-text-ledger-1366.png"), fullPage: true });

    await page.click("#startGridEdit");
    await page.waitForSelector("#gridEditBar:not(.hidden)");
    const sticky = await page.evaluate(() => {
      const wrap = document.querySelector("#defectTableWrap");
      wrap.scrollLeft = 520;
      const left = wrap.getBoundingClientRect().left;
      const cells = document.querySelectorAll("#defectRows tr:first-child td");
      return { wrapLeft: left, sequenceLeft: cells[0].getBoundingClientRect().left, idLeft: cells[1].getBoundingClientRect().left, statusLeft: cells[2].getBoundingClientRect().left };
    });
    if (Math.abs(sticky.sequenceLeft - sticky.wrapLeft) > 3) throw new Error(`序号列未固定：${JSON.stringify(sticky)}`);
    if (sticky.idLeft < sticky.sequenceLeft + 48) throw new Error(`编号列未固定：${JSON.stringify(sticky)}`);
    if (sticky.statusLeft < sticky.idLeft + 96) throw new Error(`状态列未固定：${JSON.stringify(sticky)}`);
    await page.screenshot({ path: path.join(output, "03-grid-sticky-1366.png"), fullPage: true });
    if (errors.length) throw new Error(errors.join("\n"));
    const report = { ok: true, groupCount, rowHeight, overflow, sticky, output };
    fs.writeFileSync(path.join(output, "report.json"), JSON.stringify(report, null, 2), "utf8");
    console.log(JSON.stringify(report, null, 2));
  } finally { await browser.close(); }
})().catch((error) => { console.error(error.stack || error.message); process.exit(1); });