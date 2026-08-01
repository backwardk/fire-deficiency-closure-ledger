// 0.4.0 做减法回归：低频能力收纳、受控入口、紫色企业主题和游客隔离。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

async function main() {
  const baseUrl = process.env.UI_BASE_URL;
  const outputDir = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/ui-simplification-0.4.0");
  const browserPath = process.env.BROWSER_PATH || "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
  fs.mkdirSync(outputDir, { recursive: true });

  const browser = await chromium.launch({ executablePath: browserPath, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 } });
    page.setDefaultTimeout(20000);
    const errors = [];
    page.on("console", (message) => { if (message.type() === "error") errors.push(`console: ${message.text()}`); });
    page.on("pageerror", (error) => errors.push(`page: ${error.message}`));

    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.fill("#authUsername", process.env.UI_USERNAME || "admin");
    await page.fill("#authPassword", process.env.UI_PASSWORD || "Admin123456");
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");

    const adminNavCount = await page.locator(".main-nav .nav-item:not(.hidden)").count();
    if (adminNavCount !== 6) throw new Error(`管理员主导航应为6项，实际${adminNavCount}项。`);
    const removedSelector = [
      "#openCommandPalette", "#commandDialog", "#savedDefectView", "#savedViewDialog",
      "#statusDonut", ".permission-panel", "#newPackageName", "#exchangeNav",
    ].join(", ");
    if (await page.locator(removedSelector).count()) throw new Error("已删除或收纳的重复入口仍在主界面。");

    await page.click('[data-view="import"]');
    await page.waitForSelector("#import.active");
    if (!await page.locator("#import details.disclosure-surface:not([open])").count()) {
      throw new Error("导入记录未默认收起。");
    }

    await page.click('[data-view="reviews"]');
    await page.waitForSelector("#reviews.active");
    const reviewMenu = page.locator("#reviews details.compact-menu");
    if (!await reviewMenu.count()) throw new Error("复查页缺少低频功能菜单。");
    await reviewMenu.locator("summary").click();
    await reviewMenu.locator('[data-view="exchange"]').click();
    await page.waitForSelector("#exchange.active");

    await page.evaluate(() => navigate("admin"));
    await page.waitForSelector("#admin.active");
    await page.locator('#admin [data-view="tools"]').click();
    await page.waitForSelector("#tools.active");
    if (!await page.locator("#runFullSystemCheck").count()) throw new Error("完整检查入口缺失。");

    const purpleState = await page.evaluate(() => ({
      body: document.body.className,
      primary: getComputedStyle(document.querySelector(".button.primary")).backgroundColor,
      sidebar: getComputedStyle(document.querySelector(".sidebar")).backgroundImage,
    }));
    if (!purpleState.body.includes("theme-purple-enterprise") || !purpleState.sidebar.includes("gradient")) {
      throw new Error("紫色企业主题未完整启用。");
    }
    await page.screenshot({ path: path.join(outputDir, "01-admin-tools.png"), fullPage: true });

    await page.click("#accountMenuButton");
    await page.click("#accountLogoutMenuItem");
    await page.waitForSelector("#authShell:not(.hidden)");
    await page.click('[data-auth-mode="guest"]');
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");
    const guestNavs = await page.locator(".main-nav .nav-item:not(.hidden)").evaluateAll(
      (items) => items.map((item) => item.dataset.view),
    );
    if (guestNavs.join(",") !== "dashboard,defects") throw new Error(`游客导航异常：${guestNavs.join("、")}`);
    if (errors.length) throw new Error(errors.join("\n"));

    const result = { ok: true, adminNavCount, guestNavs, purpleState, outputDir };
    fs.writeFileSync(path.join(outputDir, "report.json"), JSON.stringify(result, null, 2), "utf8");
    console.log(JSON.stringify(result, null, 2));
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error.stack || error.message);
  process.exit(1);
});