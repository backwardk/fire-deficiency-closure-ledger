// 0.4.0 Excel导入预览真实浏览器回归：保守识别、问题分组和受控字典。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

async function main() {
  const baseUrl = process.env.UI_BASE_URL;
  const sample = path.resolve(process.env.UI_IMPORT_SAMPLE || "缺失汇总-W23.xlsx");
  const outputDir = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/import-preview-ui");
  const browserPath = process.env.BROWSER_PATH || "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
  fs.mkdirSync(outputDir, { recursive: true });
  const browser = await chromium.launch({ executablePath: browserPath, headless: true });
  try {
    const context = await browser.newContext({ acceptDownloads: true, viewport: { width: 1440, height: 1000 } });
    const page = await context.newPage();
    page.setDefaultTimeout(20000);
    const errors = [];
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    if (await page.locator("#authShell:not(.hidden)").count()) {
      await page.fill("#authUsername", process.env.UI_USERNAME || "admin");
      await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
      await page.click("#authSubmit");
    }
    await page.waitForSelector("#appShell:not(.hidden)");
    await page.click('[data-view="import"]');
    await page.setInputFiles("#fileInput", sample);
    await page.click('#uploadForm button[type="submit"]');
    await page.waitForSelector("#previewPanel:not(.hidden)");
    const photoAssignments = page.locator("[data-photo-assignment]");
    const photoAssignmentCount = await photoAssignments.count();
    for (let index = 0; index < photoAssignmentCount; index += 1) {
      await photoAssignments.nth(index).selectOption("缺失照片");
    }
    const includedSheetNames = await page.locator("[data-include-sheet]:checked").evaluateAll((inputs) => inputs.map((input) => input.closest("label")?.querySelector("strong")?.textContent || ""));
    const invalidCards = page.locator("[data-invalid-record]");
    for (let index = 0; index < await invalidCards.count(); index += 1) {
      const card = invalidCards.nth(index);
      const sheetName = (await card.locator(".import-correction-head strong").textContent() || "").split(" · ")[0];
      if (includedSheetNames.includes(sheetName)) await card.locator("[data-invalid-decision]").selectOption("ignore");
    }
    if (photoAssignmentCount || await invalidCards.count()) {
      const correctionResponse = page.waitForResponse((response) => response.url().includes("/corrections") && response.request().method() === "PUT");
      await page.click("#saveImportCorrections");
      await correctionResponse;
      await page.waitForSelector("#commitImport:not([disabled])");
    }
    const result = {
      sheets: await page.locator("[data-include-sheet]").count(),
      selectedSheets: await page.locator("[data-include-sheet]:checked").count(),
      issueGroups: await page.locator(".issue-group").count(),
      collapsedIssueGroups: await page.locator("details.issue-group:not([open])").count(),
      mappingSheets: await page.locator(".mapping-sheet").count(),
      newPackageEntry: await page.locator("#newPackageName").count(),
      recentBatchesCollapsed: await page.locator("details.disclosure-surface:not([open])").count(),
      previewRows: await page.locator("#previewRows tr").count(),
      thumbnails: await page.locator(".import-preview-images img").count(),
      correctionControls: photoAssignmentCount + await invalidCards.count(),
      commitEnabled: await page.locator("#commitImport").isEnabled(),
    };
    if (result.previewRows !== 2) throw new Error(`样表预览应为2条，实际${result.previewRows}条`);
    if (!result.sheets || !result.selectedSheets || !result.issueGroups || !result.mappingSheets || !result.commitEnabled) {
      throw new Error(`导入预览控件不完整：${JSON.stringify(result)}`);
    }
    if (result.newPackageEntry !== 0) throw new Error("导入页仍允许绕过管理员临时新建包案类型。");
    if (!result.recentBatchesCollapsed) throw new Error("低频导入记录未默认收起。");
    if (result.thumbnails) {
      await page.locator("[data-import-preview-url]").first().click();
      await page.waitForSelector("#importPreviewDialog[open]");
      await page.waitForFunction(() => document.querySelector("#importPreviewImage")?.naturalWidth > 0);
      await page.click("#closeImportPreview");
    }
    let stableChecks = null;
    if (process.env.UI_TEST_STABLE === "1") {
      // 浏览器安全策略可能在上传后释放文件句柄，重新选择原文件后再解析。
      await page.setInputFiles("#fileInput", sample);
      await page.click("#previewPanel details > summary");
      const reparseResponse = page.waitForResponse((response) => response.url().includes("/api/imports/preview") && response.request().method() === "POST");
      await page.click("#applyMappingPreview");
      await reparseResponse;
      const reparseCheckedSheets = page.locator("[data-include-sheet]:checked");
      for (let index = (await reparseCheckedSheets.count()) - 1; index >= 0; index -= 1) {
        const checkbox = reparseCheckedSheets.nth(index);
        const sheetName = await checkbox.locator("xpath=ancestor::label[1]").locator("strong").textContent();
        if (!includedSheetNames.includes(sheetName || "")) await checkbox.uncheck();
      }
      const reparseAssignments = page.locator("[data-photo-assignment]");
      for (let index = 0; index < await reparseAssignments.count(); index += 1) await reparseAssignments.nth(index).selectOption("缺失照片");
      if (await reparseAssignments.count()) {
        const correctionResponse = page.waitForResponse((response) => response.url().includes("/corrections") && response.request().method() === "PUT");
        await page.click("#saveImportCorrections");
        await correctionResponse;
      }
      await page.waitForSelector("#commitImport:not([disabled])");
      const downloadPromise = page.waitForEvent("download");
      await page.click("#exportImportReport");
      const reportDownload = await downloadPromise;
      const reportName = reportDownload.suggestedFilename();
      if (!reportName.endsWith(".xlsx")) throw new Error(`检查报告格式错误：${reportName}`);
      await page.click("#commitImport");
      await page.waitForFunction(() => document.querySelector("#previewPanel")?.classList.contains("hidden"));
      await page.setInputFiles("#fileInput", sample);
      await page.click('#uploadForm button[type="submit"]');
      await page.waitForSelector("#previewPanel:not(.hidden)");
      await page.waitForSelector("#mappingSuggestion:not(.hidden)");
      stableChecks = { reportName, mappingSuggestion: true };
    }
    if (errors.length) throw new Error(errors.join("\n"));
    await page.screenshot({ path: path.join(outputDir, "excel-preview.png"), fullPage: true });
    console.log(JSON.stringify({ ok: true, ...result, stableChecks }, null, 2));
  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
