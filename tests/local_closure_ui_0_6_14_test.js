// 0.6.14：首次初始化后的本机闭环。验证工程师界面可送复查并审核通过结案。
const { chromium } = require("playwright");

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(30000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    // 桌面版会自动进入管理员；源码和关闭免登录配置时仍覆盖初始化/账号登录入口。
    if (!(await page.locator("#appShell:not(.hidden)").count())) {
      await page.waitForSelector("#authShell:not(.hidden)");
      await page.fill("#authUsername", "admin");
      if (await page.locator("#authDisplayName").isVisible()) {
        await page.fill("#authDisplayName", "本机管理员");
        await page.fill("#authPasswordConfirm", "Admin123456");
      }
      await page.fill("#authPassword", "Admin123456");
      await page.click("#authSubmit");
      await page.waitForSelector("#appShell:not(.hidden)");
    }
    const defectId = await page.evaluate(async () => {
      const packages = await api("/api/package-types");
      const created = await api("/api/defects", { method: "POST", body: JSON.stringify({
        inspection_date: "2026-07-30", inspector: "本机结案测试", package_type_id: String(packages.items[0].id),
        building: "FAB1", floor: "1F", position: "测试点位", system_name: "喷淋系统", defect_level: "B",
        description: "本机复查通过结案测试", measure: "已补充支吊架并完成现场核对", raw_status: "已完成"
      }) });
      return created.id;
    });
    await page.evaluate((id) => openDetail(id), defectId);
    await page.waitForSelector("#detailDialog[open]");
    const prepare = page.locator('[data-transition="prepare_review"]');
    if (!(await prepare.count())) throw new Error("有有效整改说明时未提供送入待复查按钮");
    await prepare.click();
    await page.waitForFunction(() => state.detail?.item?.normalized_status === "待复查");
    const approve = page.locator('[data-transition="approve"]');
    if (!(await approve.count())) throw new Error("待复查记录未提供复查通过并结案按钮");
    await approve.click();
    await page.waitForFunction(() => state.detail?.item?.normalized_status === "已关闭");
    const detail = await page.evaluate((id) => api(`/api/defects/${id}`), defectId);
    if (detail.item.normalized_status !== "已关闭" || !detail.item.reviewer_name) throw new Error("复查通过后未关闭或未记录审核人");
    if (!detail.events.some((item) => item.to_status === "已关闭" && item.event_type === "approve")) throw new Error("复查通过结案事件未写入时间线");
    if (errors.length) throw new Error(errors.join("；"));
    console.log("LOCAL_CLOSURE_UI_0_6_14_OK");
  } finally { await browser.close(); }
})().catch((error) => { console.error(error.stack || error.message); process.exit(1); });
