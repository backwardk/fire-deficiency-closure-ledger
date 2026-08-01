// 0.6.6：真实 Edge 验证待复查证据失效时，本机管理员仍有可执行的补充路径。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

async function main() {
  const outputDir = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/local-workflow-0.6.6");
  fs.mkdirSync(outputDir, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(15000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    await page.fill("#authUsername", process.env.UI_USERNAME || "admin");
    await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");
    const targetId = await page.evaluate(async () => {
      const packages = await api("/api/package-types");
      const packageId = packages.items.find((item) => item.active !== 0)?.id || "";
      const created = await api("/api/defects", {
        method: "POST",
        body: JSON.stringify({
          inspection_date: "2026-07-29", inspector: "本机流程回归", package_type_id: String(packageId),
          building: "FAB2", floor: "1F", position: "证据失效点位", system_name: "喷淋系统", defect_level: "B",
          description: "待复查证据失效界面测试", measure: "已填写整改说明", due_date: "2026-07-30",
        }),
      });
      await api(`/api/defects/${created.id}/transitions`, { method: "POST", body: JSON.stringify({ action: "prepare_review", note: "" }) });
      const detail = await api(`/api/defects/${created.id}`);
      await api(`/api/defects/${created.id}`, { method: "PUT", body: JSON.stringify({ ...detail.item, measure: "" }) });
      return created.id;
    });
    await page.evaluate(async (id) => openDetail(id), targetId);
    await page.waitForSelector("#detailDialog[open]");
    if (await page.locator('#transitionActions [data-transition="approve"]').count()) throw new Error("证据失效时仍显示不可执行的复查通过按钮。");
    if (!await page.locator('#transitionActions [data-transition="reject"]').count()) throw new Error("证据失效时缺少驳回整改入口。");
    const next = page.locator('#transitionActions [data-review-blocker-action="photo"]');
    if ((await next.textContent()).trim() !== "补充整改照片") throw new Error("管理员证据失效时缺少明确补充照片入口。");
    if (await page.locator("#photoForm.hidden").count()) throw new Error("管理员证据失效时照片上传区不应隐藏。");
    await next.click();
    const focused = await page.evaluate(() => document.activeElement?.id);
    if (focused !== "photoFile") throw new Error(`补充照片按钮未定位到上传控件：${focused}`);
    await page.screenshot({ path: path.join(outputDir, "local-workflow-0.6.6.png"), fullPage: true });
    if (errors.length) throw new Error(errors.join("\n"));
    console.log("LOCAL_WORKFLOW_UI_0_6_6_OK");
  } finally {
    await browser.close();
  }
}
main().catch((error) => { console.error(error.stack || error.message); process.exitCode = 1; });
