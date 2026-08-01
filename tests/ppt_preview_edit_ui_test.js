// PPT 导入预览逐项修改真实浏览器回归。
const { chromium } = require("playwright");
const path = require("path");

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(30000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    if (await page.locator("#authShell:not(.hidden)").count()) {
      await page.fill("#authUsername", "admin");
      await page.fill("#authPassword", "Admin123456");
      await page.click("#authSubmit");
    }
    await page.waitForSelector("#appShell:not(.hidden)");
    await page.click('[data-view="import"]');
    await page.setInputFiles("#fileInput", path.resolve("tests/fixtures/ppt/PPT逐项修改测试.pptx"));
    await page.click('#uploadForm button[type="submit"]');
    await page.waitForSelector('#previewRows [data-edit-import-row]');
    await page.click('#previewRows [data-edit-import-row]');
    await page.waitForSelector("#importRowEditDialog[open]");
    const changes = {
      serial_no: "PPT-UI-001",
      inspection_date: "2026-07-22",
      inspector: "蒋工",
      building: "FAB5",
      floor: "3F",
      position: "消防泵房",
      system_name: "消防水",
      description: "PPT预览人工修正问题",
      defect_level: "A",
      responsible_unit: "运营消防",
      contractor_name: "修正包商",
      liaison_name: "修正对接人",
      rectifier_name: "修正整改人",
      suggestion: "修正建议",
      due_date: "2026-07-30",
      measure: "修正措施",
      completion_time: "2026-07-25",
      raw_status: "整改完成",
    };
    for (const [field, value] of Object.entries(changes)) {
      const locator = `[data-import-row-field="${field}"]`;
      if (field === "defect_level") await page.locator(locator).selectOption(value);
      else await page.locator(locator).fill(value);
    }
    await page.click('#importRowEditForm button[type="submit"]');
    await page.waitForFunction(() => !document.querySelector("#importRowEditDialog").open);
    const rowValues = await page.locator("#previewRows tr").first().locator("td").allTextContents();
    if (!rowValues.join("|").includes("PPT预览人工修正问题")) throw new Error(`问题描述未更新到预览：${rowValues}`);
    if (!rowValues.join("|").includes("FAB5 / 3F")) throw new Error(`位置未更新到预览：${rowValues}`);
    await page.click("#savePreviewEdits");
    await page.waitForFunction(() => state.preview && !state.preview.corrections_dirty);
    const saved = await page.evaluate(() => {
      const row = state.preview.preview_rows[0];
      return { values: row.values, buttonHidden: document.querySelector("#savePreviewEdits").classList.contains("hidden") };
    });
    for (const [field, value] of Object.entries(changes)) {
      if (saved.values[field] !== value) throw new Error(`${field}预览保存失败：${saved.values[field]}`);
    }
    if (!saved.buttonHidden) throw new Error("保存后仍显示未保存按钮");
    if (errors.length) throw new Error(errors.join("；"));
    console.log("PPT_PREVIEW_EDIT_UI_OK");
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error.stack || error.message); process.exit(1); });