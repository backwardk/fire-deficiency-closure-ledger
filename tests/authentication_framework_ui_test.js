// 统一认证预留的真实浏览器回归：仅显示状态，不提供未配置的登录或网络入口。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

async function main() {
  const baseUrl = process.env.UI_BASE_URL || "http://127.0.0.1:18766";
  const output = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/authentication-framework/ui");
  fs.mkdirSync(output, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(15000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    // 源码回归使用手动账号；桌面版默认自动管理员，两种模式都必须可进入管理员页。
    if (!(await page.locator("#appShell").isVisible())) {
      await page.fill("#authUsername", process.env.UI_USERNAME || "admin");
      await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
      await page.click("#authSubmit");
      await page.waitForSelector("#appShell:not(.hidden)");
    }
    await page.click('[data-view="admin"]');
    await page.waitForSelector('#admin:not(.hidden) #enterpriseAuthStatus');
    const status = await page.$eval("#enterpriseAuthStatus", (element) => ({
      text: element.textContent.trim(),
      tag: element.tagName,
      controls: element.querySelectorAll("button, input, select, a").length,
    }));
    if (status.text !== "统一认证：未配置（后续由 IT 对接）" || status.tag !== "P" || status.controls !== 0) {
      throw new Error(`统一认证预留状态不符合只读要求：${JSON.stringify(status)}`);
    }
    const apiStatus = await page.evaluate(() => api("/api/admin/authentication"));
    if (apiStatus.enabled || apiStatus.network_access || apiStatus.active_provider !== "local") {
      throw new Error(`认证预留错误启用：${JSON.stringify(apiStatus)}`);
    }
    await page.screenshot({ path: path.join(output, "authentication-status.png"), fullPage: true });
    if (errors.length) throw new Error(errors.join("\n"));
    console.log("AUTHENTICATION_FRAMEWORK_UI_OK");
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error.stack || error.message);
  process.exitCode = 1;
});
