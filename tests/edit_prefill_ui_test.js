// 编辑回填回归：从总览进入详情后，必须按ID读取完整记录并保留原值。
const { chromium } = require("playwright");

async function main() {
  const baseUrl = process.env.UI_BASE_URL || "http://127.0.0.1:18965";
  const browserPath = process.env.BROWSER_PATH || "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
  const browser = await chromium.launch({ executablePath: browserPath, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(30000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    if (await page.locator("#authShell:not(.hidden)").count()) {
      if (await page.locator("#authForm").getAttribute("data-setup") === "1") {
        await page.fill("#authUsername", "admin");
        await page.fill("#authDisplayName", "编辑测试管理员");
        await page.fill("#authPassword", "Admin123456");
        await page.fill("#authPasswordConfirm", "Admin123456");
        await page.click("#authSubmit");
        await page.waitForFunction(() => document.querySelector("#authForm")?.dataset.setup === "0");
      }
      await page.fill("#authUsername", "admin");
      await page.fill("#authPassword", "Admin123456");
      await page.click("#authSubmit");
    }
    await page.waitForSelector("#appShell:not(.hidden)");
    const created = await page.evaluate(async () => {
      const packages = await api("/api/package-types");
      const users = await api("/api/users");
      const packageId = packages.items.find((item) => item.active !== 0)?.id || "";
      const responsible = users.items.find((item) => item.active)?.id || "";
      return api("/api/defects", {
        method: "POST",
        body: JSON.stringify({
          serial_no: "UI-EDIT-001",
          inspection_date: "2026-07-01",
          inspector: "原巡检人",
          package_type_id: String(packageId),
          building: "FAB-EDIT",
          floor: "2F",
          position: "A轴测试点",
          system_name: "消防报警",
          defect_level: "A",
          description: "编辑表单原问题描述",
          measure: "原改善措施",
          responsible_user_id: String(responsible),
          responsible_unit: "原责任单位",
          contractor_name: "原包商",
          liaison_name: "原对接人",
          rectifier_name: "原整改人",
          suggestion: "原整改建议",
          due_date: "2026-07-10",
          completion_time: "",
        }),
      });
    });
    await page.evaluate(() => loadDashboard());
    await page.locator(`[data-detail-id="${created.id}"]`).first().click();
    await page.waitForSelector("#detailDialog[open]");
    // 模拟总览缓存对象字段不完整；编辑器必须重新请求详情，而不是沿用空对象。
    await page.evaluate(() => {
      for (const key of ["serial_no", "inspection_date", "inspector", "building", "floor", "position", "system_name", "description", "measure", "responsible_unit", "contractor_name", "liaison_name", "rectifier_name", "suggestion", "due_date"]) {
        state.detail.item[key] = "";
      }
    });
    await page.click("#editCurrentBtn");
    await page.waitForSelector("#defectDialog[open]");
    const expected = {
      editSerialNo: "UI-EDIT-001",
      editInspectionDate: "2026-07-01",
      editInspector: "原巡检人",
      editBuilding: "FAB-EDIT",
      editFloor: "2F",
      editPosition: "A轴测试点",
      editSystem: "消防报警",
      editLevel: "A",
      editDescription: "编辑表单原问题描述",
      editMeasure: "原改善措施",
      editResponsibleUnit: "原责任单位",
      editContractor: "原包商",
      editLiaison: "原对接人",
      editRectifier: "原整改人",
      editSuggestion: "原整改建议",
      editDueDate: "2026-07-10",
    };
    for (const [id, value] of Object.entries(expected)) {
      const actual = await page.inputValue(`#${id}`);
      if (actual !== value) throw new Error(`${id}未回填：期望${value}，实际${actual}`);
    }
    if (!(await page.inputValue("#editPackage"))) throw new Error("包案类型未回填");
    if (!(await page.inputValue("#editResponsible"))) throw new Error("责任人未回填");
    if (errors.length) throw new Error(errors.join("；"));
    console.log("EDIT_PREFILL_UI_OK");
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error.stack || error.message);
  process.exit(1);
});