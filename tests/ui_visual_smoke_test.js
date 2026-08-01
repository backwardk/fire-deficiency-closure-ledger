// 0.4.7 本地离线界面视觉冒烟：紫色主题、厂建阶段总览、交互反馈、主要页面和游客权限。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

async function main() {
  const baseUrl = process.env.UI_BASE_URL || "http://127.0.0.1:8765";
  const outputDir = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/ui-visual-smoke");
  const browserPath = process.env.BROWSER_PATH || "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
  fs.mkdirSync(outputDir, { recursive: true });

  const browser = await chromium.launch({ executablePath: browserPath, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
    page.setDefaultTimeout(15000);
    const errors = [];
    page.on("console", (message) => {
      if (message.type() === "error") errors.push(`console: ${message.text()}`);
    });
    page.on("pageerror", (error) => errors.push(`page: ${error.stack || error.message}`));

    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.screenshot({ path: path.join(outputDir, "01-login.png"), fullPage: true });
    const username = process.env.UI_USERNAME || "";
    const password = process.env.UI_PASSWORD || "";
    const usedAccount = Boolean(username && password);
    if (usedAccount) {
      await page.fill("#authUsername", username);
      await page.fill("#authPassword", password);
    } else {
      await page.click('[data-auth-mode="guest"]');
    }
    await page.click("#authSubmit");
    await page.waitForSelector("#appShell:not(.hidden)");

    const theme = await page.evaluate(() => {
      const body = document.body;
      const sidebar = document.querySelector(".sidebar");
      const activeNav = document.querySelector(".nav-item.active");
      const primary = document.querySelector(".button.primary");
      return {
        bodyClass: body.className,
        stylesheets: [...document.styleSheets].map((sheet) => sheet.href || ""),
        sidebarBackground: sidebar ? getComputedStyle(sidebar).backgroundImage : "",
        activeNavColor: activeNav ? getComputedStyle(activeNav).color : "",
        primaryBackground: primary ? getComputedStyle(primary).backgroundColor : "",
        brandIcons: [...document.querySelectorAll(".brand-mark img")].map((image) => ({ src: image.getAttribute("src"), loaded: image.complete && image.naturalWidth > 0 })),
        faviconCount: document.querySelectorAll('link[rel="icon"]').length,
        removedEntries: document.querySelectorAll(
          "#openCommandPalette, #commandDialog, #savedDefectView, #savedViewDialog, #statusDonut, .permission-panel, #newPackageName",
        ).length,
      };
    });
    if (!theme.bodyClass.includes("theme-purple-enterprise")) throw new Error("紫色企业主题未启用。");
    if (!theme.stylesheets.some((href) => href.endsWith("/static/theme-purple-enterprise.css"))) {
      throw new Error("紫色企业主题样式表未加载。");
    }
    if (theme.stylesheets.some((href) => href.endsWith("/static/theme-industrial.css"))) {
      throw new Error("0.4.7仍在加载旧工业主题样式表。");
    }
    if (theme.stylesheets.filter(Boolean).length !== 2) {
      throw new Error(`0.4.7应只加载结构样式和紫色主题，实际${theme.stylesheets.filter(Boolean).length}份。`);
    }
    if (!theme.sidebarBackground.includes("gradient")) throw new Error("侧栏企业紫渐变未生效。");
    if (theme.brandIcons.length !== 2 || theme.brandIcons.some((icon) => icon.src !== "/static/app-icon.svg" || !icon.loaded)) {
      throw new Error("E方案品牌图标未在登录页和侧栏完整加载。");
    }
    if (theme.faviconCount < 2) throw new Error("浏览器备用模式图标未配置完整。");
    if (theme.removedEntries !== 0) throw new Error("已收纳或删除的低频界面仍存在。");

    const dashboardSeed = await page.evaluate(async () => {
      // 允许同一隔离目录重复运行：按播种前基数验证新增量，不假设数据库为空。
      const baselineStats = await api("/api/stats?dashboard_scope=all&trend_window=auto");
      const baseline = {
        total: Number(baselineStats.total || 0),
        open: Number(baselineStats.open || 0),
        aOpen: Number(baselineStats.a_open || 0),
        overdue: Number(baselineStats.overdue || 0),
      };
      const packages = await api("/api/package-types");
      const packageId = packages.items.find((item) => item.active !== 0)?.id || "";
      const day = new Date();
      const iso = (value) => value.toISOString().slice(0, 10);
      const yesterday = new Date(day); yesterday.setDate(day.getDate() - 1);
      const soon = new Date(day); soon.setDate(day.getDate() + 3);
      const records = [
        { building: "F1", system_name: "火灾报警", defect_level: "A", due_date: iso(yesterday), description: "厂建总览A级逾期测试" },
        { building: "F1", system_name: "消火栓", defect_level: "B", due_date: iso(soon), description: "厂建总览临期测试" },
        { building: "F2", system_name: "防排烟", defect_level: "C", due_date: "", description: "厂建总览责任信息测试" },
      ];
      for (const item of records) {
        await api("/api/defects", {
          method: "POST",
          body: JSON.stringify({
            serial_no: "",
            inspection_date: iso(day),
            inspector: "界面测试",
            package_type_id: String(packageId),
            building: item.building,
            floor: "1F",
            position: "测试点位",
            system_name: item.system_name,
            defect_level: item.defect_level,
            description: item.description,
            measure: "",
            responsible_user_id: "",
            responsible_unit: "",
            due_date: item.due_date,
            completion_time: "",
          }),
        });
      }
      await loadDashboard();
      const kpiTops = [...document.querySelectorAll(".dashboard-kpis article")].map((item) => item.getBoundingClientRect().top);
      return {
        baseline,
        total: Number(state.dashboardStats?.total || 0),
        openCount: Number(state.dashboardStats?.open || 0),
        aOpenCount: Number(state.dashboardStats?.a_open || 0),
        overdueCount: Number(state.dashboardStats?.overdue || 0),
        scope: document.querySelector(".dashboard-scope > span")?.textContent.trim(),
        activeScope: document.querySelector('[data-dashboard-scope].active')?.dataset.dashboardScope || "",
        totalText: document.querySelector("#dashboardScopeMeta")?.textContent.trim(),
        open: document.querySelector("#kpiOpen")?.textContent.trim(),
        aOpen: document.querySelector("#kpiAOpen")?.textContent.trim(),
        overdue: document.querySelector("#kpiOverdue")?.textContent.trim(),
        kpiCount: document.querySelectorAll(".dashboard-kpis article").length,
        progressCount: document.querySelectorAll(".progress-metric").length,
        interactiveKpis: document.querySelectorAll(".dashboard-kpis .kpi-interactive").length,
        metricDefinitions: [...document.querySelectorAll(".metric-help")].map((item) => item.dataset.tooltip || ""),
        trendOptions: [...document.querySelectorAll("#trendWindow option")].map((option) => option.value),
        trendGranularities: [...document.querySelectorAll("#trendGranularity option")].map((option) => option.value),
        trendCanvasCount: document.querySelectorAll(".trend-echarts-canvas canvas").length,
        trendCanvasLabel: document.querySelector(".trend-echarts-canvas")?.getAttribute("aria-label") || "",
        removedDistributionBoxes: document.querySelectorAll("#buildingRiskBars, #systemRiskBars, .dashboard-risk-grid").length,
        priorityRows: document.querySelectorAll("#priorityRows [data-detail-id]").length,
        alignedKpis: kpiTops.every((top) => Math.abs(top - kpiTops[0]) < 1),
        pageOverflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
      };
    });
    if (dashboardSeed.scope !== "厂建阶段" || dashboardSeed.activeScope !== "all") {
      throw new Error(`总览业务范围错误：${dashboardSeed.scope} / ${dashboardSeed.activeScope}`);
    }
    if (dashboardSeed.total !== dashboardSeed.baseline.total + 3 || dashboardSeed.openCount !== dashboardSeed.baseline.open + 3) {
      throw new Error("厂建阶段总览数量未按播种数据刷新。");
    }
    if (dashboardSeed.aOpenCount !== dashboardSeed.baseline.aOpen + 1 || dashboardSeed.overdueCount !== dashboardSeed.baseline.overdue + 1) {
      throw new Error("A级或逾期指标未按播种数据刷新。");
    }
    if (dashboardSeed.kpiCount !== 5 || dashboardSeed.progressCount !== 3) throw new Error("总览指标结构不完整。");
    if (dashboardSeed.trendOptions.join(",") !== "auto,8w,3m,6m") throw new Error("趋势范围选项错误。");
    if (dashboardSeed.trendGranularities.join(",") !== "auto,week,month") throw new Error("趋势横轴选项错误。");

    // 真实界面验证：范围与横轴必须可组合，不能仅停留在下拉选项存在。
    await page.selectOption("#trendWindow", "3m");
    await page.selectOption("#trendGranularity", "week");
    await page.waitForFunction(() => state.dashboardStats?.trend?.granularity === "week" && state.dashboardStats?.trend?.requested_window === "3m");
    const weeklyTrend = await page.evaluate(() => ({
      count: state.dashboardStats?.trend?.items?.length || 0,
      requested: state.dashboardStats?.trend?.requested_granularity || "",
      label: document.querySelector("#trendMeta")?.textContent || "",
    }));
    if (weeklyTrend.requested !== "week" || weeklyTrend.count < 12 || !weeklyTrend.label.includes("按周")) {
      throw new Error(`近3个月按周趋势未生效：${JSON.stringify(weeklyTrend)}`);
    }
    await page.selectOption("#trendGranularity", "month");
    await page.waitForFunction(() => state.dashboardStats?.trend?.granularity === "month" && state.dashboardStats?.trend?.requested_window === "3m");
    const monthlyTrend = await page.evaluate(() => ({
      count: state.dashboardStats?.trend?.items?.length || 0,
      requested: state.dashboardStats?.trend?.requested_granularity || "",
      label: document.querySelector("#trendMeta")?.textContent || "",
      pageOverflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
    }));
    if (monthlyTrend.requested !== "month" || monthlyTrend.count !== 3 || !monthlyTrend.label.includes("按月") || monthlyTrend.pageOverflow) {
      throw new Error(`近3个月按月趋势未生效或页面溢出：${JSON.stringify(monthlyTrend)}`);
    }
    if (dashboardSeed.interactiveKpis !== 4) throw new Error("可下钻指标未应用微抬升交互标记。");
    if (dashboardSeed.metricDefinitions.length !== 3 || dashboardSeed.metricDefinitions.some((item) => !item.trim())) {
      throw new Error("闭环指标口径浮层未完整绑定。");
    }
    if (dashboardSeed.trendCanvasCount !== 1 || dashboardSeed.trendCanvasLabel !== "缺失变化折线图") {
      throw new Error("当前 ECharts 趋势折线图未正确渲染或缺少说明标签。");
    }

    await page.hover(".dashboard-kpis .kpi-interactive");
    await page.waitForTimeout(140);
    const kpiHover = await page.$eval(".dashboard-kpis .kpi-interactive", (item) => ({
      transform: getComputedStyle(item).transform,
      shadow: getComputedStyle(item).boxShadow,
    }));
    if (kpiHover.transform === "none" || kpiHover.shadow === "none") throw new Error("指标微抬升反馈未生效。");

    await page.focus("#closureHelp");
    await page.waitForTimeout(140);
    const metricTooltipOpacity = await page.$eval("#closureHelp", (item) => getComputedStyle(item, "::after").opacity);
    if (Number(metricTooltipOpacity) < 0.9) throw new Error("键盘口径浮层未显示。");

    await page.hover(".trend-echarts-canvas");
    await page.waitForTimeout(140);
    await page.screenshot({ path: path.join(outputDir, "01a-dashboard-interactions.png"), fullPage: true });

    await page.evaluate(() => navigate("defects"));
    await page.waitForTimeout(140);
    await page.waitForSelector("#defects.active #defectRows .row-action");
    await page.focus("#defectRows .row-action");
    await page.waitForTimeout(140);
    const rowAction = await page.$eval("#defectRows .row-action", (item) => ({
      opacity: getComputedStyle(item).opacity,
      label: item.textContent.trim(),
    }));
    if (rowAction.label !== "查看" || Number(rowAction.opacity) < 0.9) throw new Error("台账行操作在键盘聚焦时不可见。");
    await page.evaluate(() => navigate("dashboard"));
    await page.waitForSelector("#dashboard.active");
    if (!dashboardSeed.trendCanvasCount || dashboardSeed.priorityRows < 3) {
      throw new Error("趋势或优先处理队列未渲染。");
    }
    if (dashboardSeed.removedDistributionBoxes !== 0) throw new Error("已删除的栋号或系统分布框仍存在。");
    if (!dashboardSeed.alignedKpis || dashboardSeed.pageOverflow) throw new Error("总览存在卡片未对齐或页面横向溢出。");
    const requestedViews = (process.env.UI_VIEWS || "dashboard,defects,quick,import,reviews,exchange,admin,tools")
      .split(",").map((item) => item.trim()).filter(Boolean);
    const views = await page.evaluate((items) => items.filter((view) => canAccessView(view)), requestedViews);
    for (const [index, view] of views.entries()) {
      await page.evaluate((targetView) => navigate(targetView), view);
      await page.waitForSelector(`#${view}.active`);
      await page.screenshot({
        path: path.join(outputDir, `${String(index + 2).padStart(2, "0")}-${view}.png`),
        fullPage: true,
      });
    }

    if (usedAccount) {
      await page.click("#accountMenuButton");
    await page.click("#accountLogoutMenuItem");
      await page.waitForSelector("#authShell:not(.hidden)");
      await page.click('[data-auth-mode="guest"]');
      await page.click("#authSubmit");
      await page.waitForSelector("#appShell:not(.hidden)");
    }
    const guestAccess = await page.evaluate(() => ({
      adminVisible: !document.querySelector("#adminNav")?.classList.contains("hidden"),
      visibleNavs: [...document.querySelectorAll(".nav-item:not(.hidden)")].map((item) => item.dataset.view),
      removedEntries: document.querySelectorAll("#openCommandPalette, #commandDialog, #savedDefectView").length,
    }));
    if (guestAccess.adminVisible) throw new Error("游客看到了管理员入口。");
    if (guestAccess.visibleNavs.some((view) => !["dashboard", "defects"].includes(view))) {
      throw new Error(`游客导航越权：${guestAccess.visibleNavs.join("、")}`);
    }
    if (guestAccess.removedEntries !== 0) throw new Error("游客页面仍有已删除入口。");

    const layout = await page.evaluate(() => {
      const selectors = [".view.active", ".surface", ".table-surface > .section-head", "th", "td", ".empty-cell"];
      return Object.fromEntries(selectors.map((selector) => {
        const element = document.querySelector(selector);
        if (!element) return [selector, null];
        const style = getComputedStyle(element);
        return [selector, {
          padding: style.padding,
          margin: style.margin,
          lineHeight: style.lineHeight,
          fontSize: style.fontSize,
        }];
      }));
    });

    const result = { ok: errors.length === 0, errors, views, theme, dashboardSeed, guestAccess, layout, outputDir };
    fs.writeFileSync(path.join(outputDir, "report.json"), JSON.stringify(result, null, 2), "utf8");
    if (errors.length) throw new Error(errors.join("\n"));
    console.log(JSON.stringify(result, null, 2));
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error.stack || error.message);
  process.exitCode = 1;
});