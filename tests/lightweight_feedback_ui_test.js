// 0.4.9真实浏览器回归：统一按钮状态、消息提示、台账标记和减少动画。
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

async function main() {
  const baseUrl = process.env.UI_BASE_URL || "http://127.0.0.1:8765";
  const outputDir = path.resolve(process.env.UI_OUTPUT_DIR || ".exe_qa/lightweight-feedback-ui");
  const browserPath = process.env.BROWSER_PATH || "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
  fs.mkdirSync(outputDir, { recursive: true });

  const browser = await chromium.launch({ executablePath: browserPath, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    page.setDefaultTimeout(30000);
    const pageErrors = [];
    page.on("pageerror", (error) => pageErrors.push(error.message));
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.waitForSelector("#toastMessage", { state: "attached" });

    // 第一次动作未完成前再次调用，不应触发第二次业务请求。
    await page.evaluate(() => {
      const button = document.createElement("button");
      button.id = "feedbackTestButton";
      button.className = "button primary";
      button.textContent = "保存测试";
      document.body.appendChild(button);
      window.__feedbackCalls = 0;
      window.__feedbackPromise = runButtonAction(button, {
        busyLabel: "正在保存",
        successLabel: "已保存",
      }, async () => {
        window.__feedbackCalls += 1;
        await new Promise((resolve) => { window.__feedbackResolve = resolve; });
        return true;
      });
      runButtonAction(button, {
        busyLabel: "正在保存",
        successLabel: "已保存",
      }, async () => { window.__feedbackCalls += 1; });
    });
    const busy = await page.locator("#feedbackTestButton").evaluate((button) => ({
      calls: window.__feedbackCalls,
      disabled: button.disabled,
      busy: button.dataset.actionBusy,
      ariaBusy: button.getAttribute("aria-busy"),
      text: button.textContent.trim(),
      hasBusyClass: button.classList.contains("is-busy"),
    }));
    if (busy.calls !== 1 || !busy.disabled || busy.busy !== "1" || busy.ariaBusy !== "true" || busy.text !== "正在保存" || !busy.hasBusyClass) {
      throw new Error("按钮处理中状态或防重复提交失效：" + JSON.stringify(busy));
    }

    await page.evaluate(() => window.__feedbackResolve());
    await page.waitForFunction(() => document.querySelector("#feedbackTestButton")?.classList.contains("is-success"));
    if ((await page.textContent("#feedbackTestButton")).trim() !== "已保存") throw new Error("按钮未显示成功确认");
    await page.waitForTimeout(750);
    const restored = await page.locator("#feedbackTestButton").evaluate((button) => ({
      disabled: button.disabled,
      text: button.textContent.trim(),
      busy: button.dataset.actionBusy,
    }));
    if (restored.disabled || restored.text !== "保存测试" || restored.busy !== "0") {
      throw new Error("按钮成功后未恢复：" + JSON.stringify(restored));
    }

    // 警告和错误提示必须可区分，错误不会自动消失。
    await page.evaluate(() => toast("请先核对重复记录", "warning"));
    if (!await page.locator("#toast").evaluate((item) => item.classList.contains("warning"))) throw new Error("警告提示样式缺失");
    await page.evaluate(() => toast("保存失败，请检查", "error"));
    await page.waitForTimeout(3700);
    if (!await page.locator("#toast").isVisible()) throw new Error("错误提示被自动关闭");
    if (!await page.locator("#toast").evaluate((item) => item.classList.contains("error"))) throw new Error("错误提示样式缺失");
    await page.click("#toastClose");
    if (!await page.locator("#toast").evaluate((item) => item.classList.contains("hidden"))) throw new Error("提示关闭按钮失效");

    // 台账选中、最近更新和疑似重复警示均保留明确状态。
    const visual = await page.evaluate(() => {
      const row = document.createElement("tr");
      row.className = "row-selected row-recently-updated";
      const cell = document.createElement("td");
      cell.textContent = "测试记录";
      row.appendChild(cell);
      document.querySelector("#defectRows").appendChild(row);
      const selectedBackground = getComputedStyle(cell).backgroundColor;
      const recentAnimation = getComputedStyle(cell).animationName;
      const warningButton = document.querySelector("#confirmQuickDuplicate");
      return {
        selectedBackground,
        recentAnimation,
        warningClass: warningButton.classList.contains("warning"),
        dangerClass: warningButton.classList.contains("danger"),
      };
    });
    if (visual.selectedBackground === "rgba(0, 0, 0, 0)" || visual.selectedBackground === "transparent") throw new Error("台账选中行没有背景标记");
    if (visual.recentAnimation !== "row-update-confirmed") throw new Error("最近更新行没有确认反馈");
    if (!visual.warningClass || visual.dangerClass) throw new Error("疑似重复保存未使用橙色警示");

    // 系统启用减少动画后，处理中图标和更新行不得旋转或闪动。
    await page.emulateMedia({ reducedMotion: "reduce" });
    const reduced = await page.evaluate(() => {
      const button = document.querySelector("#feedbackTestButton");
      button.classList.add("is-busy");
      const rowCell = document.querySelector("#defectRows tr.row-recently-updated td");
      return {
        spinnerAnimation: getComputedStyle(button, "::before").animationName,
        rowAnimation: getComputedStyle(rowCell).animationName,
        activeTransition: getComputedStyle(button).transitionDuration,
      };
    });
    if (reduced.spinnerAnimation !== "none" || reduced.rowAnimation !== "none") {
      throw new Error("减少动画设置未关闭旋转或行反馈：" + JSON.stringify(reduced));
    }
    if (pageErrors.length) throw new Error("页面脚本错误：" + pageErrors.join("；"));

    const report = { ok: true, busy, restored, visual, reduced, pageErrors };
    fs.writeFileSync(path.join(outputDir, "report.json"), JSON.stringify(report, null, 2), "utf8");
    console.log(JSON.stringify(report, null, 2));
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});