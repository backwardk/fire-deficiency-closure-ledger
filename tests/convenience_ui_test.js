// 0.3.19便利操作回归：截图粘贴、文字粘贴不拦截、复制摘要和游客权限。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

const PNG_BASE64 = "iVBORw0KGgoAAAANSUhEUgAAAAwAAAAMCAIAAADZF8uwAAAAF0lEQVR4nGM85m3NQAgwEVQxqmgAggAAVG0BZIk5NvkAAAAASUVORK5CYII=";

async function imageClipboard(page) {
  return page.evaluateHandle((base64) => {
    const binary = atob(base64);
    const bytes = Uint8Array.from(binary, (char) => char.charCodeAt(0));
    const transfer = new DataTransfer();
    transfer.items.add(new File([bytes], "clipboard.png", { type: "image/png" }));
    return transfer;
  }, PNG_BASE64);
}

async function dispatchPaste(page, selector, clipboardData) {
  await page.locator(selector).evaluate((element, transfer) => {
    element.dispatchEvent(new ClipboardEvent("paste", {
      clipboardData: transfer,
      bubbles: true,
      cancelable: true,
    }));
  }, clipboardData);
}

async function pasteImage(page) {
  const clipboardData = await imageClipboard(page);
  await dispatchPaste(page, "body", clipboardData);
}

async function main() {
  const baseUrl = process.env.UI_BASE_URL || "http://127.0.0.1:8765";
  const outputDir = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/convenience-ui");
  const browserPath = process.env.BROWSER_PATH || "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
  fs.mkdirSync(outputDir, { recursive: true });

  const browser = await chromium.launch({ executablePath: browserPath, headless: true });
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 960 } });
    await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: baseUrl });
    const page = await context.newPage();
    page.setDefaultTimeout(30000);
    const errors = [];
    const failedResponses = [];
    page.on("console", (message) => { if (message.type() === "error") errors.push(`console: ${message.text()}`); });
    page.on("pageerror", (error) => errors.push(`page: ${error.message}`));
    page.on("response", (response) => {
      if (response.status() >= 400) {
        failedResponses.push(`${response.status()} ${response.request().method()} ${response.url()}`);
      }
    });

    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.fill("#authUsername", process.env.UI_USERNAME || "admin");
    await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");

    // 从总览粘贴截图后进入快速录入，但不自动生成问题描述或保存记录。
    await pasteImage(page);
    await page.waitForSelector("#quick.active");
    // 快速录入加载期间表单为inert；等待字典和草稿完成，避免自动化绕过浏览器交互锁。
    await page.waitForSelector("#quickEntryForm:not([inert])");
    await page.waitForSelector("#quickPhotoPreviews .quick-photo-preview");
    if ((await page.inputValue("#quickDescription")).trim()) throw new Error("截图粘贴不应自动填写问题描述");
    const pastedName = await page.locator("#quickPhotoPreviews .quick-photo-preview strong").textContent();
    if (!/^截图-\d{14}-1\.png$/.test(pastedName || "")) throw new Error(`截图文件名不规范：${pastedName}`);
    const localDate = await page.evaluate(() => {
      const now = new Date();
      return `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, "0")}${String(now.getDate()).padStart(2, "0")}`;
    });
    if (!pastedName.includes(`截图-${localDate}`)) throw new Error(`截图未使用本机日期：${pastedName} / ${localDate}`);

    // 普通文字粘贴不应触发图片流程或页面跳转。
    const textClipboard = await page.evaluateHandle(() => {
      const transfer = new DataTransfer();
      transfer.setData("text/plain", "普通问题文字");
      return transfer;
    });
    await dispatchPaste(page, "#quickDescription", textClipboard);
    if (await page.locator("#quickPhotoPreviews .quick-photo-preview").count() !== 1) throw new Error("文字粘贴改变了图片草稿");
    if (!await page.locator("#quick").evaluate((element) => element.classList.contains("active"))) throw new Error("文字粘贴错误切换页面");

    // 保存一条测试缺失，再从详情复制标准摘要。
    await page.fill("#quickBuilding", "FAB1");
    await page.fill("#quickFloor", "2F");
    await page.fill("#quickPosition", "消防泵房");
    await page.fill("#quickSystem", "消防报警");
    await page.fill("#quickDescription", "手报按钮标识缺失");
    await page.fill("#quickResponsibleUnit", "消防维保单位");
    await page.fill("#quickDueDate", "2026-07-31");
    await page.click('#quickEntryForm [data-save-mode="done"]');
    await page.waitForSelector("#defects.active");
    await page.waitForSelector("#defectRows [data-detail-id]");
    await page.locator("#defectRows [data-detail-id]").first().click();
    await page.waitForSelector("#detailDialog[open]");
    if ((await page.locator("#copyCurrentBtn").textContent()).trim() !== "以此为模板新增") throw new Error("模板新增按钮文字未更新");
    await page.click("#copySummaryBtn");
    const summary = await page.evaluate(() => navigator.clipboard.readText());
    for (const expected of ["编号 1", "位置：FAB1 / 2F / 消防泵房", "系统：消防报警", "问题：手报按钮标识缺失", "责任：消防维保单位", "计划完成：2026-07-31"]) {
      if (!summary.includes(expected)) throw new Error(`复制摘要缺少：${expected}\n${summary}`);
    }

    // 再次保存相同内容时先提示，取消不写库，明确确认后才新增。
    await page.click("#closeDetail");
    await page.click('[data-view="quick"]');
    await page.waitForSelector("#quick.active");
    await page.fill("#quickDescription", "手报按钮标识缺失");
    await page.click('#quickEntryForm [data-save-mode="done"]');
    await page.waitForSelector("#quickDuplicateDialog[open]");
    if (await page.locator("#quickDuplicateList .quick-duplicate-item").count() !== 1) throw new Error("完全重复候选数量错误");
    if (!(await page.locator("#quickDuplicateList").textContent()).includes("编号 1")) throw new Error("重复候选未显示原记录编号");
    if (!(await page.locator("#quickDuplicateList").textContent()).includes("完全一致")) throw new Error("完全重复未明确标识");
    await page.click("#cancelQuickDuplicate");
    if ((await page.inputValue("#quickDescription")).trim() !== "手报按钮标识缺失") throw new Error("返回修改时丢失问题描述");
    await page.click('#quickEntryForm [data-save-mode="done"]');
    await page.waitForSelector("#quickDuplicateDialog[open]");
    await page.click("#confirmQuickDuplicate");
    await page.waitForSelector("#defects.active");
    await page.waitForFunction(() => document.querySelector("#defectTotal")?.textContent === "2");

    // 游客不能复制摘要、粘贴截图或调用重复检查。
    await page.click("#accountMenuButton");
    await page.click("#accountLogoutMenuItem");
    await page.waitForSelector("#authShell:not(.hidden)");
    await page.click('[data-auth-mode="guest"]');
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");
    await page.waitForSelector("#priorityRows [data-detail-id]");
    await page.locator("#priorityRows [data-detail-id]").first().click();
    await page.waitForSelector("#detailDialog[open]");
    if (!await page.locator("#copySummaryBtn").evaluate((element) => element.classList.contains("hidden"))) throw new Error("游客看到复制摘要入口");
    await page.click("#closeDetail");
    await pasteImage(page);
    await page.waitForSelector("#toast.error");
    if (!(await page.locator("#toast").textContent()).includes("当前身份不能粘贴图片")) throw new Error("游客截图粘贴未被拒绝");

    // 浏览器控制台与响应事件可能稍晚到达，留出短暂窗口再统一断言。
    await page.waitForTimeout(700);
    if (errors.length || failedResponses.length) {
      throw new Error([...errors, ...failedResponses.map((item) => `response: ${item}`)].join("\n"));
    }
    const result = { ok: true, pastedName, summary, errors: [...errors], failedResponses: [...failedResponses] };
    fs.writeFileSync(path.join(outputDir, "report.json"), JSON.stringify(result, null, 2), "utf8");
    await page.screenshot({ path: path.join(outputDir, "convenience-final.png"), fullPage: true });
    console.log(JSON.stringify(result, null, 2));
  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });

