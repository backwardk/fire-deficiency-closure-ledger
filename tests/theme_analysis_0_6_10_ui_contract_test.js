const fs = require("fs");
const assert = require("assert");
const html = fs.readFileSync("static/index.html", "utf8");
const app = ["app.js", "dashboard.js", "import-preview.js"].map((name) => fs.readFileSync(`static/${name === "app.js" ? name : `features/${name}`}`, "utf8")).join("\n");
const css = fs.readFileSync("static/styles.css", "utf8");
const server = fs.readFileSync("app.py", "utf8");

["dashThemePicker", "themeDonut", "filterTheme", "detailTheme", "defectThemeForm", "defectThemeList"].forEach((id) => {
  assert(html.includes(`id=\"${id}\"`), `缺少主题界面入口：${id}`);
});
assert(app.includes("/api/defect-themes"), "前端未读取主题列表");
assert(app.includes("/theme`"), "前端未提交主题确认");
assert(app.includes("theme_distribution"), "总览未渲染主题统计");
assert(server.includes("def suggest_defect_theme"), "服务端缺少主题规则建议");
assert(server.includes("/api/admin/defect-themes"), "服务端缺少主题管理接口");
assert(!html.includes("theme-industrial"), "页面仍依赖旧工业主题类");
assert(!css.includes(".theme-industrial"), "样式仍依赖旧工业主题类");
console.log("THEME_ANALYSIS_0_6_10_UI_CONTRACT_OK");
