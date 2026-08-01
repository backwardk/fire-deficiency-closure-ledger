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
    await page.waitForSelector("#authShell:not(.hidden)");
    if (!(await page.locator("#authSubmit").textContent()).includes("创建管理员")) {
      throw new Error("首次启动未显示管理员初始化入口。");
    }
    if (await page.locator("#openRegistration").isVisible()) throw new Error("首次初始化时不应显示注册入口。");
    if (await page.locator("#returnAutoAdmin").isVisible()) throw new Error("首次初始化前不应显示返回本机管理员入口。");
    await page.fill("#authUsername", "admin");
    await page.fill("#authDisplayName", "本机管理员");
    await page.fill("#authPassword", "Admin123456");
    await page.fill("#authPasswordConfirm", "Admin123456");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");
    if (!(await page.locator("#currentUserRole").textContent()).includes("管理员")) {
      throw new Error("创建管理员后未自动进入管理员界面。");
    }
    const meta = await page.evaluate(async () => (await fetch("/api/meta")).json());
    if (meta.setup_required || !meta.local_auto_admin || meta.current_user?.role !== "admin") {
      throw new Error(`首次初始化后的状态异常：${JSON.stringify(meta)}`);
    }
    if (!(await page.locator("#accountLogoutMenuItem").count())) throw new Error("缺少账号切换入口。");
    if (errors.length) throw new Error(`页面错误：${errors.join(" | ")}`);
    console.log("LOCAL_AUTO_ADMIN_FIRST_START_UI_OK");
  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error.stack || error.message); process.exit(1); });