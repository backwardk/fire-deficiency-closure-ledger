// 0.5.8 包商表格往返真实浏览器回归：用户界面不暴露“基线”术语。
const { chromium } = require("playwright");
const path = require("path");

async function main() {
  const baseUrl = process.env.UI_BASE_URL;
  const fixtureRoot = path.resolve(process.env.ROUNDTRIP_FIXTURE_ROOT || ".exe_qa/contractor-roundtrip-test");
  const browserPath = process.env.BROWSER_PATH || "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
  const browser = await chromium.launch({ executablePath: browserPath, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
    page.setDefaultTimeout(30000);
    const errors = [];
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.fill("#authUsername", process.env.UI_USERNAME || "admin");
    await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");
    await page.click('[data-view="import"]');
    await page.waitForSelector("#import.active");

    const modeOptions = await page.locator("#importMode option").allTextContents();
    if (!modeOptions.some((text) => text.includes("导入和汇总缺失")) || !modeOptions.some((text) => text.includes("导入包商整改表"))) {
      throw new Error("导入入口没有按实际工作流程显示。");
    }
    if ((await page.locator("#import").innerText()).includes("基线")) throw new Error("导入页面仍暴露技术术语“基线”。");
    await page.screenshot({ path: path.join(process.env.UI_OUTPUT_DIR, "import-simple-flow-0.5.8.png"), fullPage: true });

    await page.selectOption("#importMode", "initial");
    await page.check("#markForContractor");
    await page.fill("#importContractor", "测试包商");
    await page.setInputFiles("#fileInput", path.join(fixtureRoot, "测试包商-下发基线.xlsx"));
    const baselinePreview = page.waitForResponse((response) => response.url().includes("/api/imports/preview") && response.request().method() === "POST");
    await page.click('#uploadForm button[type="submit"]');
    await baselinePreview;
    await page.waitForSelector("#previewPanel:not(.hidden)");
    const baselineCommit = page.waitForResponse((response) => response.url().endsWith("/api/imports/commit") && response.request().method() === "POST");
    await page.click("#commitImport");
    const baselineResponse = await baselineCommit;
    const baselineResult = await baselineResponse.json();
    const baselineRows = Number(baselineResult.inserted || 0) + Number(baselineResult.baseline_linked || 0);
    if (baselineResult.import_mode !== "baseline" || baselineRows !== 2) throw new Error(`发给包商的原表登记异常：${JSON.stringify(baselineResult)}`);

    // 提交接口响应早于页面完成批次列表刷新，等待选项出现可避免测试与真实网络速度竞争。
    await page.waitForFunction(() => [...document.querySelectorAll("#importBaseline option")].some((option) => option.value));
    await page.selectOption("#importMode", "return");
    await page.waitForSelector("#baselineField:not(.hidden)");
    const baselineValues = await page.locator("#importBaseline option").evaluateAll((options) => options.map((option) => option.value).filter(Boolean));
    if (!baselineValues.length) throw new Error("没有找到当初发给包商的原表。");
    await page.selectOption("#importBaseline", baselineValues[0]);
    await page.setInputFiles("#fileInput", path.join(fixtureRoot, "测试包商-整改回传.xlsx"));
    const returnPreview = page.waitForResponse((response) => response.url().includes("/api/imports/preview") && response.request().method() === "POST");
    await page.click('#uploadForm button[type="submit"]');
    await returnPreview;
    await page.waitForSelector("#roundtripPreview:not(.hidden)");
    const result = await page.evaluate(() => ({
      rows: document.querySelectorAll("#previewRows tr").length,
      ready: document.querySelectorAll("#previewRows .completeness-ready_review").length,
      incomplete: document.querySelectorAll("#previewRows .completeness-incomplete").length,
      textOnly: document.querySelector("#previewRows")?.textContent.includes("不计照片"),
      newDefault: [...document.querySelectorAll('[data-roundtrip-decision]')].some((select) => select.value === "ignore" && select.closest("tr")?.textContent.includes("回传表新增，原表中没有")),
      exceptionCandidate: document.querySelector("#roundtripPreview")?.textContent.includes("例外候选 1")
        && document.querySelector("#previewRows")?.textContent.includes("建议人工核对：无照片例外结案（资料错误）"),
    }));
    if (result.rows !== 3 || result.ready !== 2 || result.incomplete !== 1 || !result.textOnly || !result.newDefault || !result.exceptionCandidate) {
      throw new Error(`包商整改表预览异常：${JSON.stringify(result)}`);
    }
    const returnCommit = page.waitForResponse((response) => response.url().endsWith("/api/imports/commit") && response.request().method() === "POST");
    await page.click("#commitImport");
    const returnResult = await (await returnCommit).json();
    if (returnResult.applied !== 2 || returnResult.ignored !== 1 || returnResult.ready_review !== 2) {
      throw new Error(`包商整改表提交异常：${JSON.stringify(returnResult)}`);
    }
    await page.click('[data-view="reviews"]');
    await page.waitForSelector("#reviews.active");
    if (await page.locator("#reviewRows tr").count() < 1) throw new Error("具备复查条件的回传记录未进入复查中心。");
    if (errors.length) throw new Error(`页面错误：${errors.join(" | ")}`);
    console.log("CONTRACTOR_ROUNDTRIP_UI_0_5_15_OK", JSON.stringify(result));
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error.stack || error.message);
  process.exit(1);
});