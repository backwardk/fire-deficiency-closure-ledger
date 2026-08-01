// 0.5.8 真实浏览器回归：迁移包下载、上传预览、来源摘要和SHA-256显示。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

(async () => {
  const output = path.resolve(process.env.UI_OUTPUT_DIR);
  fs.mkdirSync(output, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  const errors = [];
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, acceptDownloads: true });
    page.setDefaultTimeout(25000);
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    await page.fill("#authUsername", process.env.UI_USERNAME || "reviewer");
    await page.fill("#authPassword", process.env.UI_PASSWORD || "Reviewer123");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");
    await page.click("#adminNav");
    await page.waitForSelector("#admin.active");
    await page.click('#admin [data-view="tools"]');
    await page.waitForSelector("#tools.active");
    if (await page.locator("#toolCreateBackup.hidden").count()) {
      throw new Error("管理员未看到普通备份操作");
    }

    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.click("#toolMigrationPackage"),
    ]);
    const packagePath = path.join(output, "migration-ui-test.zip");
    await download.saveAs(packagePath);
    if (!fs.existsSync(packagePath) || fs.statSync(packagePath).size < 100) {
      throw new Error("迁移包下载失败");
    }

    await page.locator("#advancedMaintenance > summary").click();
    await page.waitForSelector("#advancedMaintenance[open]");
    await page.click("#openMigrationRestore");
    await page.waitForSelector("#migrationRestoreDialog[open]");
    await page.setInputFiles("#migrationFile", packagePath);
    await page.click('#migrationPreviewForm button[type="submit"]');
    await page.waitForSelector("#migrationPreview:not(.hidden)");
    const result = await page.evaluate(() => ({
      version: document.querySelector("#migrationPreviewVersion").textContent.trim(),
      schema: document.querySelector("#migrationPreviewSchema").textContent.trim(),
      photos: document.querySelector("#migrationPreviewPhotos").textContent.trim(),
      hash: document.querySelector("#migrationPreviewHash").textContent.trim(),
      confirmationVisible: !document.querySelector("#migrationConfirmation").classList.contains("hidden"),
    }));
    if (result.version !== "0.5.8") throw new Error(`来源版本显示错误：${result.version}`);
    if (!/^\d+\s*→\s*\d+$/.test(result.schema)) throw new Error(`结构版本显示错误：${result.schema}`);
    if (!/^\d+$/.test(result.photos)) throw new Error(`照片数量显示错误：${result.photos}`);
    if (!/^[a-f0-9]{64}$/i.test(result.hash)) throw new Error(`SHA-256显示错误：${result.hash}`);
    if (!result.confirmationVisible) throw new Error("迁移确认区未显示");
    if (errors.length) throw new Error(errors.join("\n"));
    await page.screenshot({ path: path.join(output, "migration-preview-0.5.8.png"), fullPage: true });
    fs.writeFileSync(path.join(output, "report.json"), JSON.stringify({ ok: true, ...result }, null, 2), "utf8");
    console.log(JSON.stringify({ ok: true, ...result }, null, 2));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error.stack || error.message);
  process.exit(1);
});
