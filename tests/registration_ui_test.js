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
    // 桌面版默认自动管理员；验证注册时先显式切换到手动登录页。
    if (await page.locator("#appShell").isVisible()) {
      await page.click("#accountMenuButton");
      await page.click("#accountLogoutMenuItem");
      await page.waitForSelector("#authShell:not(.hidden)");
    }
    await page.waitForSelector("#openRegistration:not(.hidden)");
    await page.click("#openRegistration");
    await page.waitForSelector("#registrationDialog[open]");
    const registrationUsername = `registration_${Date.now()}`;
    await page.fill("#registrationUsername", registrationUsername);
    await page.fill("#registrationDisplayName", "注册工程师");
    await page.fill("#registrationPassword", "Register12345");
    await page.fill("#registrationPasswordConfirm", "Register12345");
    const registerResponse = page.waitForResponse((response) => response.url().endsWith("/api/auth/register") && response.request().method() === "POST");
    await page.click("#submitRegistration");
    const registration = await (await registerResponse).json();
    if (registration.status !== "pending") throw new Error(`注册结果异常：${JSON.stringify(registration)}`);
    await page.waitForSelector("#registrationDialog", { state: "hidden" });
    if (await page.inputValue("#authUsername") !== registrationUsername) throw new Error("注册后未回填登录用户名。");


    // 未登录访问 /api/auth/me 会返回预期的401，进入业务流程前清空该浏览器噪声。
    errors.length = 0;

    // 待启用账号不得提前登录。
    await page.fill("#authPassword", "Register12345");
    const deniedResponse = page.waitForResponse((response) => response.url().endsWith("/api/auth/login") && response.request().method() === "POST");
    await page.click("#authSubmit");
    if ((await deniedResponse).status() !== 401) throw new Error("待启用账号提前获得了登录权限。");
    await page.waitForSelector("#toast.error:not(.hidden)");
    await page.waitForFunction(() => document.querySelector("#toast")?.classList.contains("hidden"), null, { timeout: 5500 });
    const retryResponse = page.waitForResponse((response) => response.url().endsWith("/api/auth/login") && response.request().method() === "POST");
    await page.click("#authSubmit");
    if ((await retryResponse).status() !== 401) throw new Error("重复失败登录未返回预期状态。");
    await page.waitForSelector("#toast.error.toast-enter:not(.hidden)");
    // 预期的401会被浏览器记录为资源加载错误，不应污染后续页面错误检查。
    errors.length = 0;

    await page.fill("#authUsername", process.env.UI_USERNAME || "admin");
    await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");
    await page.click("#adminNav");
    await page.waitForSelector("#admin.active");
    const pendingRow = page.locator("#userList .list-row").filter({ hasText: registrationUsername });
    await pendingRow.waitFor();
    if (!(await pendingRow.textContent()).includes("待启用")) throw new Error("管理员账号列表未标记待启用申请。");
    const enableButton = pendingRow.locator('[data-toggle-user]');
    if ((await enableButton.textContent()).trim() !== "审核并启用") throw new Error("待启用账号操作名称不明确。");
    const enableResponse = page.waitForResponse((response) => /\/api\/admin\/users\/\d+$/.test(response.url()) && response.request().method() === "PUT");
    await enableButton.click();
    if (!(await enableResponse).ok()) throw new Error("管理员启用注册账号失败。");

    await page.click("#accountMenuButton");
    await page.click("#accountLogoutMenuItem");
    await page.waitForSelector("#authShell:not(.hidden)");
    await page.fill("#authUsername", registrationUsername);
    // 未登录访问 /api/auth/me 会返回预期的401，进入业务流程前清空该浏览器噪声。
    errors.length = 0;

    // 待启用账号不得提前登录。
    await page.fill("#authPassword", "Register12345");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");
    if (!(await page.locator("#currentUserRole").textContent()).includes("工程师")) throw new Error("启用后未按工程师身份登录。");
    if (errors.length) throw new Error(`页面错误：${errors.join(" | ")}`);
    console.log("REGISTRATION_PENDING_APPROVAL_UI_OK");
  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error.stack || error.message); process.exit(1); });