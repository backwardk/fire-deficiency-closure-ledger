// 0.4.7 账户菜单回归：鼠标、键盘、修改密码、退出和游客切换。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

async function main() {
  const baseUrl = process.env.UI_BASE_URL || "http://127.0.0.1:8765";
  const output = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/account-menu");
  const browserPath = process.env.BROWSER_PATH;
  const username = process.env.UI_USERNAME || "admin";
  const oldPassword = process.env.UI_PASSWORD || "Admin123456";
  const newPassword = "Admin654321";
  fs.mkdirSync(output, { recursive: true });

  const browser = await chromium.launch({ executablePath: browserPath, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    page.setDefaultTimeout(15000);
    const errors = [];
    let expectedBadRequest = false;
    page.on("console", (message) => {
      if (message.type() !== "error") return;
      if (expectedBadRequest && message.text().includes("400")) return;
      errors.push(`console: ${message.text()}`);
    });
    page.on("pageerror", (error) => errors.push(`page: ${error.message}`));

    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.fill("#authUsername", username);
    await page.fill("#authPassword", oldPassword);
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");

    const trigger = await page.$eval("#accountMenuButton", (item) => ({
      tag: item.tagName,
      hasPopup: item.getAttribute("aria-haspopup"),
      expanded: item.getAttribute("aria-expanded"),
      label: item.getAttribute("aria-label"),
    }));
    if (trigger.tag !== "BUTTON" || trigger.hasPopup !== "menu" || trigger.expanded !== "false") {
      throw new Error("账户区没有使用标准菜单按钮语义。");
    }

    await page.hover("#accountMenuButton");
    await page.waitForTimeout(140);
    const hoverBackground = await page.$eval("#accountMenuButton", (item) => getComputedStyle(item).backgroundColor);
    if (["rgba(0, 0, 0, 0)", "transparent"].includes(hoverBackground)) throw new Error("账户按钮悬停反馈未生效。");

    await page.click("#accountMenuButton");
    await page.waitForSelector("#accountMenu:not(.hidden)");
    const account = await page.evaluate(() => ({
      expanded: document.querySelector("#accountMenuButton").getAttribute("aria-expanded"),
      name: document.querySelector("#accountMenuName").textContent.trim(),
      details: document.querySelector("#accountMenuDetails").textContent.trim(),
      changeVisible: !document.querySelector("#changePasswordMenuItem").classList.contains("hidden"),
      logoutVisible: !document.querySelector("#accountLogoutMenuItem").classList.contains("hidden"),
    }));
    if (account.expanded !== "true" || !account.name || !account.details.includes(username) || !account.changeVisible || !account.logoutVisible) {
      throw new Error("账号菜单内容或身份显示不完整。");
    }
    await page.screenshot({ path: path.join(output, "01-account-menu.png"), fullPage: true });

    await page.keyboard.press("Escape");
    if (await page.isVisible("#accountMenu")) throw new Error("Esc未关闭账户菜单。");
    await page.focus("#accountMenuButton");
    await page.keyboard.press("Enter");
    await page.waitForTimeout(80);
    const focusedItem = await page.evaluate(() => document.activeElement?.id || "");
    if (focusedItem !== "changePasswordMenuItem") throw new Error(`键盘打开后焦点错误：${focusedItem}`);

    await page.click("#changePasswordMenuItem");
    await page.waitForSelector("#changePasswordDialog[open]");
    await page.fill("#currentPassword", "Wrong123456");
    await page.fill("#newPassword", newPassword);
    await page.fill("#confirmNewPassword", newPassword);
    expectedBadRequest = true;
    await page.click("#submitChangePassword");
    await page.waitForFunction(() => document.querySelector("#toast")?.textContent.includes("当前密码不正确"));
    expectedBadRequest = false;
    if (!(await page.isVisible("#changePasswordDialog"))) throw new Error("当前密码错误时弹窗不应关闭。");

    await page.fill("#currentPassword", oldPassword);
    await page.click("#submitChangePassword");
    await page.waitForFunction(() => !document.querySelector("#changePasswordDialog").open);
    await page.waitForFunction(() => document.querySelector("#toast")?.textContent.includes("密码已修改"));

    const audit = await page.evaluate(async () => api("/api/audit-logs"));
    if (!audit.items.some((item) => item.action === "change_password")) throw new Error("修改密码未写入审计日志。");

    await page.click("#accountMenuButton");
    await page.click("#accountLogoutMenuItem");
    await page.waitForSelector("#authShell:not(.hidden)");
    await page.fill("#authUsername", username);
    await page.fill("#authPassword", newPassword);
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");

    // 用例结束前恢复原密码，避免污染后续浏览器回归和人工测试账号。
    await page.evaluate(async ({ currentPassword, restoredPassword }) => {
      await api("/api/auth/change-password", {
        method: "POST",
        body: JSON.stringify({ current_password: currentPassword, new_password: restoredPassword }),
      });
    }, { currentPassword: newPassword, restoredPassword: oldPassword });

    await page.click("#accountMenuButton");
    await page.click("#accountLogoutMenuItem");
    await page.waitForSelector("#authShell:not(.hidden)");
    await page.click('[data-auth-mode="guest"]');
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");
    await page.click("#accountMenuButton");
    const guest = await page.evaluate(() => ({
      details: document.querySelector("#accountMenuDetails").textContent.trim(),
      loginVisible: !document.querySelector("#accountLoginMenuItem").classList.contains("hidden"),
      changeHidden: document.querySelector("#changePasswordMenuItem").classList.contains("hidden"),
      logoutHidden: document.querySelector("#accountLogoutMenuItem").classList.contains("hidden"),
    }));
    if (!guest.details.includes("仅查看") || !guest.loginVisible || !guest.changeHidden || !guest.logoutHidden) {
      throw new Error("游客账户菜单权限显示错误。");
    }
    await page.screenshot({ path: path.join(output, "02-guest-account-menu.png"), fullPage: true });
    await page.click("#accountLoginMenuItem");
    await page.waitForSelector("#authShell:not(.hidden)");
    const accountModeSelected = await page.getAttribute('[data-auth-mode="account"]', "aria-selected");
    if (accountModeSelected !== "true") throw new Error("游客切换账号后没有返回账号登录模式。");

    if (errors.length) throw new Error(errors.join("\n"));
    console.log(JSON.stringify({ ok: true, account, guest, hoverBackground, focusedItem, output }, null, 2));
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error.stack || error.message);
  process.exitCode = 1;
});
