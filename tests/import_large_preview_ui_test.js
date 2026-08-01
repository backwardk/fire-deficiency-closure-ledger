// 大表导入预览：验证分页与异常处理入口，不写入业务台账。
const { chromium } = require("playwright");

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(30000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    if (await page.locator("#authShell:not(.hidden)").count()) {
      const initialSetup = (await page.locator("#authSubmit").textContent()).includes("创建管理员");
      await page.fill("#authUsername", "admin");
      if (initialSetup) {
        await page.fill("#authDisplayName", "测试管理员");
        await page.fill("#authPassword", "Admin123456");
        await page.fill("#authPasswordConfirm", "Admin123456");
      } else {
        await page.fill("#authPassword", "Admin123456");
      }
      await page.click("#authSubmit");
    }
    await page.waitForSelector("#appShell:not(.hidden)");
    await page.click('[data-view="import"]');
    await page.setInputFiles("#fileInput", "缺失汇总-W23.xlsx");
    await page.click('#uploadForm button[type="submit"]');
    await page.waitForSelector("#previewPanel:not(.hidden)");
    const result = await page.evaluate(() => {
      const base = state.preview.preview_rows[0];
      const rows = Array.from({ length: 501 }, (_, index) => ({
        ...base,
        record_key: `large-preview-${index + 1}`,
        row: index + 1,
        values: { ...base.values, serial_no: String(index + 1), description: `大表分页验证记录 ${index + 1}` },
        images: [],
      }));
      const invalidRows = Array.from({ length: 121 }, (_, index) => ({
        record_key: `large-invalid-${index + 1}`,
        sheet: base.sheet,
        row: 502 + index,
        values: { ...base.values, description: "" },
        images: [],
        decision: "",
      }));
      renderPreview({ ...state.preview, total_rows: 501, preview_rows: rows, invalid_rows: invalidRows, issue_groups: [{ sheet: base.sheet, issue_type: "REQUIRED_FIELD", severity: "error", action: "补充问题描述后纳入，或明确选择本次忽略。", count: invalidRows.length, items: invalidRows.map((item) => ({ row: item.row, message: "缺少必填字段“问题描述”" })) }] });
      return {
        rows: document.querySelectorAll("#previewRows tr").length,
        pagerHidden: document.querySelector("#importPreviewPagination").classList.contains("hidden"),
        correctionRows: document.querySelectorAll("#importCorrectionList [data-invalid-record]").length,
        correctionPagerHidden: document.querySelector("#importCorrectionPagination").classList.contains("hidden"),
        action: Boolean(document.querySelector('[data-import-issue-row="622"][data-import-issue-action="correction"]')),
      };
    });
    if (result.rows !== 100 || result.pagerHidden || result.correctionRows !== 50 || result.correctionPagerHidden || !result.action) throw new Error(`分页首屏或异常入口异常：${JSON.stringify(result)}`);
    await page.click('[data-import-preview-page="2"]');
    await page.waitForFunction(() => document.querySelector("#previewRows tr td")?.textContent.includes("101"));
    const pageTwo = await page.locator("#previewRows tr").count();
    if (pageTwo !== 100) throw new Error(`第2页应显示100条，实际${pageTwo}`);
    await page.click('[data-import-issue-row="622"][data-import-issue-action="correction"]');
    await page.waitForFunction(() => state.preview.correction_page === 3 && document.querySelector('[data-invalid-record="large-invalid-121"]'));
    const correction = page.locator('[data-invalid-record="large-invalid-121"] [data-correction-field="description"]');
    await correction.fill("分页草稿保持验证");
    await page.click('[data-import-correction-page="2"]');
    await page.click('[data-import-correction-page="3"]');
    if (await correction.inputValue() !== "分页草稿保持验证") throw new Error("异常处理翻页后草稿被重置");
    if (await page.locator("#importCorrectionPanel.hidden").count()) throw new Error("异常处理入口未打开");
    if (errors.length) throw new Error(errors.join("；"));
    console.log("IMPORT_LARGE_PREVIEW_UI_OK");
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error.stack || error.message); process.exit(1); });