// 工程师无照片例外结案真实浏览器回归。
const { chromium } = require("playwright");

async function main() {
  const browserPath = process.env.BROWSER_PATH || "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
  const browser = await chromium.launch({ executablePath: browserPath, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 900 } });
    page.setDefaultTimeout(20000);
    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    await page.fill("#authUsername", "admin");
    await page.fill("#authPassword", "Admin123456");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");
    const defectId = await page.evaluate(async () => {
      const packages = await api("/api/package-types");
      const created = await api("/api/defects", {
        method: "POST",
        body: JSON.stringify({
          package_type_id: String(packages.items[0].id), description: "无照片例外结案页面测试",
          inspection_date: "2026-07-17", building: "FAB1", floor: "1F", position: "资料核对",
          system_name: "消防报警", defect_level: "C", inspector: "测试工程师",
        }),
      });
      return created.id;
    });
    await page.evaluate((id) => openDetail(id), defectId);
    await page.waitForSelector("#detailDialog[open]");
    const button = page.locator('[data-transition="close_without_photo"]');
    if (await button.count() !== 1) throw new Error("无照片记录未显示例外结案按钮。");
    await page.selectOption("#exceptionClosureReason", "资料错误");
    await page.fill("#transitionNote", "现场确认是资料更正项，无需整改照片");
    await page.evaluate(() => { window.confirm = () => true; });
    const response = page.waitForResponse((item) => item.url().includes("/transitions") && item.request().method() === "POST");
    await button.click();
    const result = await (await response).json();
    if (result.item.normalized_status !== "已关闭" || !result.item.review_note.startsWith("无照片例外结案（资料错误）：")) {
      throw new Error(`例外结案结果异常：${JSON.stringify(result.item)}`);
    }
    await page.waitForFunction(() => {
      const summary = document.querySelector("#detailSummary")?.textContent || "";
      const timeline = document.querySelector("#detailTimeline")?.textContent || "";
      return summary.includes("已关闭")
        && summary.includes("原因分类")
        && summary.includes("资料错误")
        && summary.includes("例外结案操作人")
        && summary.includes("测试管理员（admin）")
        && summary.includes("结案依据")
        && timeline.includes("结案依据：现场确认是资料更正项，无需整改照片");
    });
    console.log("NO_PHOTO_CLOSE_IDENTITY_UI_OK");
  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error.stack || error.message); process.exit(1); });