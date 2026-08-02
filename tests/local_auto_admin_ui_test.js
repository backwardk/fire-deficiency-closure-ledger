const { chromium } = require("playwright");

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  const errors = [];
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(30000);
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    await page.waitForSelector("#appShell:not(.hidden)");
    if (!(await page.locator("#authShell").evaluate((element) => element.classList.contains("hidden")))) {
      throw new Error("本机自动管理员模式仍显示登录界面。");
    }
    if (!(await page.locator("#currentUserRole").textContent()).includes("管理员")) {
      throw new Error("启动后未自动进入管理员账号。");
    }
    const meta = await page.evaluate(async () => (await fetch("/api/meta")).json());
    if (!meta.local_auto_admin || meta.current_user?.role !== "admin" || !meta.csrf_token) {
      throw new Error(`自动管理员会话信息异常：${JSON.stringify(meta)}`);
    }
    await page.click("#accountMenuButton");
    if (await page.locator("#accountLogoutMenuItem").evaluate((element) => element.classList.contains("hidden"))) {
      throw new Error("本机自动管理员模式缺少切换账号入口。");
    }
    if ((await page.locator("#accountLogoutLabel").textContent()).trim() !== "切换账号") {
      throw new Error("本机自动管理员模式的账号切换文案不明确。");
    }
    if (!(await page.locator("#accountLoginMenuItem").evaluate((element) => element.classList.contains("hidden")))) {
      throw new Error("本机自动管理员模式仍显示账号登录入口。");
    }
    if (await page.locator("#openRegistration").isVisible()) {
      throw new Error("本机自动管理员模式仍显示注册入口。");
    }
    await page.click("#accountLogoutMenuItem");
    await page.waitForSelector("#authShell:not(.hidden)");
    await page.waitForSelector("#openRegistration:not(.hidden)");
    await page.click("#openRegistration");
    await page.waitForSelector("#registrationDialog[open]");
    await page.click("#cancelRegistration");
    if (errors.length) throw new Error(`页面错误：${errors.join(" | ")}`);
    console.log("LOCAL_AUTO_ADMIN_UI_OK");
  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error.stack || error.message); process.exit(1); });