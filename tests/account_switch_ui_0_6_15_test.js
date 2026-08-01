// 本机自动管理员：切换账号后停留登录页，并可返回默认管理员。
const { chromium } = require("playwright");
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_PATH, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    const pageErrors = [];
    page.on("pageerror", (error) => pageErrors.push(error.message));
    page.on("console", (message) => { if (message.type() === "error") pageErrors.push(message.text()); });
    page.setDefaultTimeout(30000);
    await page.goto(process.env.UI_BASE_URL, { waitUntil: "networkidle" });
    await page.fill("#authUsername", "admin");
    await page.fill("#authDisplayName", "本机管理员");
    await page.fill("#authPassword", "Admin123456");
    await page.fill("#authPasswordConfirm", "Admin123456");
    await page.click("#authSubmit");
    try {
      await page.waitForSelector("#appShell:not(.hidden)");
    } catch (error) {
      const stateText = await page.evaluate(() => JSON.stringify({
        authVisible: !document.querySelector("#authShell")?.classList.contains("hidden"),
        appVisible: !document.querySelector("#appShell")?.classList.contains("hidden"),
        authMessage: document.querySelector("#authShell")?.innerText,
      }));
      throw new Error(`首次初始化未进入系统：${stateText}；页面错误：${pageErrors.join(" | ")}；${error.message}`);
    }
    await page.click("#accountMenuButton");
    if (!(await page.locator("#accountLogoutMenuItem").isVisible())) throw new Error("自动管理员未显示切换账号入口");
    if ((await page.locator("#accountLogoutLabel").textContent()).trim() !== "切换账号") throw new Error("自动管理员入口文字不正确");
    await page.click("#accountLogoutMenuItem");
    await page.waitForSelector("#authShell:not(.hidden)");
    if (!(await page.locator("#returnAutoAdmin").isVisible())) throw new Error("切换账号后缺少返回本机管理员入口");
    await page.reload({ waitUntil: "networkidle" });
    if (!(await page.locator("#authShell:not(.hidden)").count())) throw new Error("刷新后不应绕过手工登录页");
    await page.fill("#authUsername", "admin");
    await page.fill("#authPassword", "Admin123456");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");
    if (!(await page.locator("#currentUserRole").textContent()).includes("管理员")) throw new Error("手工账号登录未进入管理员界面");
    await page.click("#accountMenuButton");
    await page.click("#accountLogoutMenuItem");
    await page.waitForSelector("#authShell:not(.hidden)");
    await page.click("#returnAutoAdmin");
    await page.waitForSelector("#appShell:not(.hidden)");
    if (!(await page.locator("#currentUserRole").textContent()).includes("管理员")) throw new Error("未返回本机管理员");
    console.log("ACCOUNT_SWITCH_UI_0_6_15_OK");
  } finally { await browser.close(); }
})().catch((error) => { console.error(error.stack || error.message); process.exit(1); });
