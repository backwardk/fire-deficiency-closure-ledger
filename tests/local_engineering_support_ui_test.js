// 0.6.4：真实浏览器验证工程核查折叠区与手动 AI 材料入口。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

async function main() {
  const baseUrl = process.env.UI_BASE_URL;
  const outputDir = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/local-engineering-support-ui");
  const browserPath = process.env.BROWSER_PATH;
  fs.mkdirSync(outputDir, { recursive: true });
  const browser = await chromium.launch({ executablePath: browserPath, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(15000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.fill("#authUsername", process.env.UI_USERNAME || "admin");
    await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");
    const result = await page.evaluate(async () => {
      const packages = await api("/api/package-types");
      const packageId = packages.items.find((item) => item.active !== 0)?.id || "";
      const day = new Date().toISOString().slice(0, 10);
      for (const [index, description] of [
        [1, "喷头标识缺失，支吊架设置不规范"],
        [2, "喷头标识缺失，末端试水装置标识不完整"],
        [3, "喷头标识缺失，支吊架设置不规范"],
      ]) {
        await api("/api/defects", {
          method: "POST",
          body: JSON.stringify({
            serial_no: String(index), inspection_date: day, inspector: "界面回归", package_type_id: String(packageId),
            building: "FAB2", floor: "1F", position: index === 1 ? "" : `${index}轴`, system_name: "喷淋系统",
            defect_level: index === 1 ? "A" : "B", description, measure: "", responsible_user_id: "",
            responsible_unit: "", due_date: "", completion_time: "",
          }),
        });
      }
      await loadDashboard();
      return {
        summary: document.querySelector("#engineeringSupportMeta")?.textContent.trim(),
        content: document.querySelector("#engineeringSupportContent")?.textContent.trim(),
        mode: buildAnalysisBrief(state.dashboardStats),
        overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
      };
    });
    if (!result.summary?.includes("核查")) throw new Error("工程核查数量未显示。");
    if (!result.content?.includes("补齐责任人或计划完成日期")) throw new Error("责任期限核查项未渲染。");
    if (!result.content?.includes("补充系统或位置定位信息")) throw new Error("位置核查项未渲染。");
    if (!result.mode.includes("不得虚构根因") || !result.mode.includes("不得建议自动结案")) throw new Error("复制分析材料缺少安全边界。");
    await page.click("#engineeringSupport summary");
    await page.waitForTimeout(120);
    if (!(await page.$eval("#engineeringSupport", (item) => item.open))) throw new Error("工程核查折叠区无法打开。");
    if (!(await page.$eval("#copyAnalysisBrief", (item) => !item.classList.contains("hidden")))) throw new Error("工程师未看到复制分析材料入口。");
    if (result.overflow) throw new Error("1366 宽度总览出现横向溢出。");
    await page.screenshot({ path: path.join(outputDir, "dashboard-engineering-support.png"), fullPage: true });
    if (errors.length) throw new Error(errors.join("\n"));
    console.log("LOCAL_ENGINEERING_SUPPORT_UI_0_6_4_OK");
  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error.stack || error.message); process.exitCode = 1; });
