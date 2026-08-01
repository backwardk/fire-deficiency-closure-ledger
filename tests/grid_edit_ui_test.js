// 0.3.12 真实浏览器回归：表格草稿、撤销、核对和事务保存。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

(async () => {
  const output = path.resolve(process.env.UI_OUTPUT_DIR);
  fs.mkdirSync(output, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  const errors = [];
  try {
    const page = await browser.newPage({ viewport: { width: 1600, height: 960 } });
    page.setDefaultTimeout(20000);
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    await page.fill("#authUsername", "admin");
    await page.fill("#authPassword", "Admin123456");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");
    await page.click('[data-view="quick"]');
    await page.waitForSelector("#quickEntryForm:not([inert])");
    for (let index = 1; index <= 2; index += 1) {
      await page.fill("#quickBuilding", "GRID-OLD");
      await page.fill("#quickSystem", "消防报警");
      const descriptions = ["手报按钮无法复位（表格浏览器测试）", "防火门闭门器脱落（表格浏览器测试）"];
      await page.fill("#quickDescription", descriptions[index - 1]);
      await page.click('#quickEntryForm [data-save-mode="continue"]');
      await page.waitForFunction(() => document.querySelector("#quickDescription").value === "");
    }
    await page.click('[data-view="defects"]');
    await page.fill("#filterKeyword", "表格浏览器测试");
    await page.click("#applyFilters");
    await page.waitForFunction(() => document.querySelectorAll("#defectRows tr").length === 2);
    await page.click("#startGridEdit");
    await page.waitForSelector("#gridEditBar:not(.hidden)");
    if (!(await page.textContent("#defectTableHead")).includes("问题描述（只读）")) throw new Error("编辑表头未显示");
    const building = page.locator('[data-grid-field="building"]').first();
    const system = page.locator('[data-grid-field="system_name"]').nth(1);
    await building.fill("GRID-NEW"); await building.press("Tab");
    await system.fill("气体灭火"); await system.press("Tab");
    await page.waitForFunction(() => document.querySelector("#gridEditCount").textContent.includes("2 处修改"));
    if (await page.locator("#defectRows .grid-row-changed").count() !== 2) throw new Error("逐格修改未标记到对应记录");
    await page.keyboard.press("Control+Z");
    await page.waitForFunction(() => document.querySelector("#gridEditCount").textContent.includes("1 处修改"));
    await system.fill("气体灭火"); await system.press("Tab");
    await page.screenshot({ path: path.join(output, "01-draft.png"), fullPage: true });
    await page.click("#reviewGridChanges");
    await page.waitForSelector("#gridChangeDialog[open]");
    if (await page.locator("#gridChangeRows tr").count() !== 2) throw new Error("核对清单数量错误");
    await page.screenshot({ path: path.join(output, "02-review.png"), fullPage: true });
    await page.click("#confirmGridChanges");
    await page.waitForFunction(() => document.querySelector("#gridEditBar").classList.contains("hidden"));
    const records = await page.evaluate(async () => (await (await fetch(`/api/defects?keyword=${encodeURIComponent("表格浏览器测试")}&page=1&page_size=50`)).json()).items);
    if (!records.some((item) => item.building === "GRID-NEW")) throw new Error("栋号未保存");
    if (!records.some((item) => item.system_name === "气体灭火")) throw new Error("系统未保存");
    if (errors.length) throw new Error(errors.join("\n"));
    const report = { ok: true, records: records.length, output };
    fs.writeFileSync(path.join(output, "report.json"), JSON.stringify(report, null, 2), "utf8");
    console.log(JSON.stringify(report, null, 2));
  } finally { await browser.close(); }
})().catch((error) => { console.error(error.stack || error.message); process.exit(1); });
