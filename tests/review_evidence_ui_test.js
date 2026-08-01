// 0.5.17：复查中心必须提供直接处理入口，阻断状态不能成为死路。
const { chromium } = require("playwright");

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 900 } });
    page.setDefaultTimeout(30000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    if (!(await page.locator("#appShell:not(.hidden)").count())) {
      await page.fill("#authUsername", "admin");
      await page.fill("#authPassword", "Admin123456");
      await page.click("#authSubmit");
      await page.waitForSelector("#appShell:not(.hidden)");
    }
    const ids = await page.evaluate(async () => {
      const packages = await api("/api/package-types");
      const base = { package_type_id: String(packages.items[0].id), building: "FAB1", floor: "1F", position: "测试位置", system_name: "消防报警", defect_level: "B" };
      const ready = await api("/api/defects", { method: "POST", body: JSON.stringify({ ...base, description: "文字证据候选", measure: "已调整并完成现场复核", raw_status: "已完成" }) });
      const blocked = await api("/api/defects", { method: "POST", body: JSON.stringify({ ...base, description: "待补充资料缺失" }) });
      return { ready: ready.id, blocked: blocked.id };
    });
    await page.click('[data-view="reviews"]');
    await page.waitForSelector("#reviews.active");
    await page.waitForFunction(() => document.querySelector("#evidenceCandidateRows")?.textContent.includes("文字证据候选"));
    if (!(await page.locator(`[data-evidence-candidate="${ids.ready}"]`).count())) throw new Error("历史文字证据未提供可勾选入口。");
    if (!(await page.locator("#selectAllEvidenceCandidates").count())) throw new Error("历史整改证据缺少全选当前页入口。");
    if (!(await page.locator("#submitEvidenceCandidates").isDisabled())) throw new Error("未勾选记录时不应允许批量送复查。");
    await page.locator("#selectAllEvidenceCandidates").check();
    if (await page.locator("#submitEvidenceCandidates").isDisabled()) throw new Error("全选历史证据后“送入待复查”仍不可用。");
    await page.evaluate((id) => openDetail(id), ids.blocked);
    await page.waitForSelector("#detailDialog[open]");
    if (await page.locator('[data-transition="prepare_review"]').count()) throw new Error("无证据记录不应显示送复查按钮。");
    const action = page.locator('[data-review-blocker-action="photo"]');
    if (!(await action.count())) throw new Error("无证据阻断未提供“补充资料”直接入口。");
    await action.click();
    const focused = await page.evaluate(() => document.activeElement?.id);
    if (focused !== "photoFile") throw new Error(`补充资料入口未聚焦上传控件：${focused}`);
    const buildInfo = await page.locator("#dashboardBuildInfo").textContent();
    if (!buildInfo.includes("0.5.17") || !buildInfo.includes("SHA-256")) throw new Error("首页未显示版本与构建指纹。");
    if (errors.length) throw new Error(errors.join("；"));
    console.log("REVIEW_EVIDENCE_UI_0_5_17_OK");
  } finally { await browser.close(); }
})().catch((error) => { console.error(error.stack || error.message); process.exit(1); });
