// 独立识别入口真实浏览器回归：验证文档、图片、混合文件和游客权限。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

const PNG_BASE64 = "iVBORw0KGgoAAAANSUhEUgAAAAwAAAAMCAIAAADZF8uwAAAAF0lEQVR4nGM85m3NQAgwEVQxqmgAggAAVG0BZIk5NvkAAAAASUVORK5CYII=";

async function makeTransfer(page, files) {
  return page.evaluateHandle((items) => {
    const transfer = new DataTransfer();
    for (const item of items) {
      const binary = atob(item.base64);
      const bytes = Uint8Array.from(binary, (char) => char.charCodeAt(0));
      transfer.items.add(new File([bytes], item.name, { type: item.type }));
    }
    return transfer;
  }, files);
}

async function dropFiles(page, files, checkOverlay = false) {
  const transfer = await makeTransfer(page, files);
  if (files.some((file) => file.type.startsWith("image/"))) {
    const imageCheck = await page.evaluate(async (dataTransfer) => {
      const file = [...dataTransfer.files].find((item) => item.type.startsWith("image/"));
      const url = URL.createObjectURL(file);
      try {
        const image = new Image();
        image.src = url;
        await image.decode();
        return { size: file.size, type: file.type, width: image.naturalWidth, height: image.naturalHeight };
      } finally {
        URL.revokeObjectURL(url);
      }
    }, transfer);
    if (!imageCheck.width) throw new Error(`测试图片无效：${JSON.stringify(imageCheck)}`);
  }
  if (checkOverlay) {
    await page.dispatchEvent("body", "dragenter", { dataTransfer: transfer });
    await page.waitForSelector("#fileDropOverlay:not(.hidden)");
  }
  await page.dispatchEvent("body", "drop", { dataTransfer: transfer });
  // 异步解析仍需读取 File；页面关闭时由浏览器统一释放测试句柄。
}

async function main() {
  const baseUrl = process.env.UI_BASE_URL || "http://127.0.0.1:8765";
  const sample = path.resolve(process.env.UI_IMPORT_SAMPLE || "缺失汇总-W23.xlsx");
  const outputDir = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/drag-drop-recognition-ui");
  const browserPath = process.env.BROWSER_PATH || "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
  fs.mkdirSync(outputDir, { recursive: true });

  const documentFile = {
    name: path.basename(sample),
    type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    base64: fs.readFileSync(sample).toString("base64"),
  };
  const imageFile = { name: "现场照片.png", type: "image/png", base64: PNG_BASE64 };

  const browser = await chromium.launch({ executablePath: browserPath, headless: true });
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 960 } });
    const page = await context.newPage();
    page.setDefaultTimeout(30000);
    const errors = [];
    page.on("console", (message) => { if (message.type() === "error") errors.push(`console: ${message.text()}`); });
    page.on("pageerror", (error) => errors.push(`page: ${error.message}`));

    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.fill("#authUsername", process.env.UI_USERNAME || "admin");
    await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");

    // 文档拖入后仅生成预览，不触发提交。
    await dropFiles(page, [documentFile], true);
    await page.waitForSelector("#import.active");
    await page.waitForSelector("#previewPanel:not(.hidden)");
    const previewRows = await page.locator("#previewRows tr").count();
    if (previewRows !== 2) throw new Error(`拖入样表后应预览2条，实际${previewRows}条`);
    const importBatchesBefore = await page.locator("#importBatchList .list-row").count();

    // 图片拖入后进入快速录入，只加入预览且不保存记录。
    await dropFiles(page, [imageFile], true);
    await page.waitForSelector("#quick.active");
    await page.waitForTimeout(1200);
    const quickDropState = await page.evaluate(() => ({
      activeView: document.querySelector(".view.active")?.id || "",
      photoCount: document.querySelectorAll("#quickPhotoPreviews .quick-photo-preview").length,
      toast: document.querySelector("#toast")?.textContent || "",
      toastError: document.querySelector("#toast")?.classList.contains("error") || false,
    }));
    if (quickDropState.photoCount !== 1) throw new Error(`图片拖入未生成预览：${JSON.stringify(quickDropState)}`);
    if ((await page.inputValue("#quickDescription")).trim()) throw new Error("图片拖入不应自动编造问题描述");
    const photoCount = quickDropState.photoCount;

    // 混合拖入必须拒绝，且不能覆盖当前图片草稿。
    await dropFiles(page, [documentFile, imageFile]);
    await page.waitForSelector("#toast.error");
    if (!(await page.locator("#toast").textContent()).includes("请分开拖入")) throw new Error("混合文件未给出明确提示");
    if (await page.locator("#quickPhotoPreviews .quick-photo-preview").count() !== 1) throw new Error("拒绝混合文件时破坏了现有草稿");

    // 游客登录后仍拦截拖入，不能看到导入页面。
    await page.click("#accountMenuButton");
    await page.click("#accountLogoutMenuItem");
    await page.waitForSelector("#authShell:not(.hidden)");
    await page.click('[data-auth-mode="guest"]');
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");
    await dropFiles(page, [documentFile]);
    await page.waitForSelector("#toast.error");
    if (!(await page.locator("#toast").textContent()).includes("当前身份不能导入文件")) throw new Error("游客拖入未被权限拦截");
    if (await page.locator('#navList [data-view="import"]:not(.hidden)').count()) throw new Error("游客看到导入入口");

    if (errors.length) throw new Error(errors.join("\n"));
    await page.screenshot({ path: path.join(outputDir, "drag-drop-final.png"), fullPage: true });
    const result = { ok: true, previewRows, photoCount, importBatchesBefore, errors };
    fs.writeFileSync(path.join(outputDir, "report.json"), JSON.stringify(result, null, 2), "utf8");
    console.log(JSON.stringify(result, null, 2));
  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
