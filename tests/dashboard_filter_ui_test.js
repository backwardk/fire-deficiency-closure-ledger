// 总览组合筛选与台账自动序号真实浏览器回归。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

(async () => {
  const output = path.resolve(process.env.UI_OUTPUT_DIR);
  fs.mkdirSync(output, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(30000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    if (await page.locator("#authShell:not(.hidden)").count()) {
      await page.fill("#authUsername", "admin");
      await page.fill("#authPassword", "Admin123456");
      await page.click("#authSubmit");
    }
    await page.waitForSelector("#appShell:not(.hidden)");

    const created = await page.evaluate(async () => {
      const p1 = await api("/api/package-types", { method: "POST", body: JSON.stringify({ name: "消防包案" }) });
      const p2 = await api("/api/package-types", { method: "POST", body: JSON.stringify({ name: "气灭包案" }) });
      const base = { inspection_date: "2026-07-01", due_date: "2026-07-31", responsible_unit: "厂建消防" };
      const rows = [
        { ...base, serial_no: "F-01", package_type_id: String(p1.item.id), building: "FAB1", floor: "1F", position: "A区", system_name: "火灾报警", defect_level: "A", description: "探测器缺失", contractor_name: "甲包商" },
        { ...base, serial_no: "F-02", package_type_id: String(p2.item.id), building: "FAB2", floor: "2F", position: "B区", system_name: "消防水", defect_level: "B", description: "喷淋头缺失", contractor_name: "乙包商" },
        { ...base, serial_no: "F-03", package_type_id: String(p1.item.id), building: "FAB3", floor: "3F", position: "C区", system_name: "电气", defect_level: "C", description: "非筛选记录", contractor_name: "甲包商" },
      ];
      const results = [];
      for (const row of rows) results.push(await api("/api/defects", { method: "POST", body: JSON.stringify(row) }));
      await api(`/api/defects/${results[1].id}/transitions`, { method: "POST", body: JSON.stringify({ action: "start", note: "组合筛选测试" }) });
      return { packageIds: [p1.item.id, p2.item.id], ids: results.map((item) => item.id) };
    });

    await page.evaluate(() => loadDashboard());
    await page.click("#dashPackagePicker > summary");
    for (const id of created.packageIds) await page.check(`#dashPackageOptions input[value="${id}"]`);
    await page.click("#dashPackageOptions [data-close-multi-filter]");
    await page.click("#dashStatusPicker > summary");
    await page.check('#dashStatusPicker input[value="新增"]');
    await page.check('#dashStatusPicker input[value="整改中"]');
    await page.click("#dashStatusPicker [data-close-multi-filter]");
    await page.click("#dashLevelPicker > summary");
    await page.check('#dashLevelPicker input[value="A"]');
    await page.check('#dashLevelPicker input[value="B"]');
    await page.click("#dashLevelPicker [data-close-multi-filter]");
    await page.fill("#dashBuilding", "FAB1，FAB2");
    await page.fill("#dashSystem", "火灾报警,消防水");
    await page.click("#dashboardMoreFilters > summary");
    await page.fill("#dashContractor", "甲包商,乙包商");
    await page.click('#dashboardFilterForm button[type="submit"]');
    await page.waitForFunction(() => document.querySelector("#dashboardScopeMeta")?.textContent.includes("· 2 条"));
    if ((await page.textContent("#kpiOpen")).trim() !== "2") throw new Error("组合筛选后的未关闭数量不正确");
    if ((await page.locator('#dashStatusPicker input:checked').count()) !== 2) throw new Error("状态多选未保留");
    if ((await page.locator('#dashLevelPicker input:checked').count()) !== 2) throw new Error("等级多选未保留");
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    if (overflow > 2) throw new Error(`总览产生横向溢出：${overflow}px`);
    await page.screenshot({ path: path.join(output, "dashboard-multi-filter-1366.png"), fullPage: true });

    await page.click('[data-view="defects"]');
    await page.waitForSelector("#defectRows tr");
    const sequences = await page.locator("#defectRows .ledger-sequence").allTextContents();
    if (!sequences.length || sequences.some((value, index) => Number(value.trim()) !== index + 1)) {
      throw new Error(`台账自动序号错误：${JSON.stringify(sequences)}`);
    }
    if (errors.length) throw new Error(errors.join("；"));
    console.log(JSON.stringify({ ok: true, filtered: 2, sequences, overflow }, null, 2));
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error.stack || error.message); process.exit(1); });