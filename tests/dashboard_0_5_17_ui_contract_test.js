// 0.5.17：无需浏览器运行时即可验证本版关键入口和文案契约。
const fs = require("fs");
const path = require("path");

const root = path.resolve(__dirname, "..");
const html = fs.readFileSync(path.join(root, "static", "index.html"), "utf8");
const appJs = [
  path.join(root, "static", "app.js"),
  path.join(root, "static", "features", "dashboard.js"),
].map((file) => fs.readFileSync(file, "utf8")).join("\n");
const gridJs = fs.readFileSync(path.join(root, "static", "grid-edit.js"), "utf8");
const appPy = [
  path.join(root, "app.py"),
  path.join(root, "missing_summary", "dashboard_analysis.py"),
  path.join(root, "missing_summary", "ledger_query.py"),
].map((file) => fs.readFileSync(file, "utf8")).join("\n");
const themeCss = fs.readFileSync(path.join(root, "static", "theme-purple-enterprise.css"), "utf8");

function expect(token, source, label) {
  if (!source.includes(token)) throw new Error(`缺少 ${label}：${token}`);
}

expect('id="selectAllEvidenceCandidates"', html, "历史整改证据全选入口");
expect('id="contractorRanking"', html, "包商占比区域");
expect('id="systemRanking"', html, "系统占比区域");
expect('id="keywordRanking"', html, "关键词区域");
expect('id="dashboardInsights"', html, "智能分析建议区域");
expect('id="managementSummary"', html, "管理摘要区域");
expect('id="engineeringSupportContent"', html, "工程核查折叠区域");
expect('id="copyAnalysisBrief"', html, "复制分析材料入口");
expect('管理摘要', html, "管理摘要标题");
expect('data-dashboard-scope="all"', html, "总览全部范围入口");
expect('data-dashboard-scope="week"', html, "总览本周范围入口");
expect('data-dashboard-scope="custom"', html, "总览自定义范围入口");
expect('id="dashboardCustomDateFrom"', html, "自定义开始日期");
expect('id="dashboardCustomDateTo"', html, "自定义结束日期");
expect('id="applyDashboardCustomRange"', html, "应用自定义范围入口");
expect('id="trendGranularity"', html, "趋势横轴单位入口");
expect('trend_granularity', appJs, "趋势横轴请求参数");
expect('id="exportWeeklyReviewPpt"', html, "周度Review PPT导出入口");
expect('结案（销项）', html, "统一结案文案");
if (html.includes('<option>复查照片</option>')) throw new Error("新上传入口仍包含复查照片。");
expect('function defectNumber(id)', appJs, "纯数字编号格式化函数");
expect('data-defect-sort', gridJs, "台账表头排序入口");
expect('sort_by', appJs, "台账排序请求参数");
expect('def defect_sort_clause', appPy, "服务端排序白名单");
expect('normalize_dashboard_keyword_text', appPy, "U型卡关键词规范化");
expect('function updateEvidenceCandidateSelection()', appJs, "历史整改证据选择状态");
expect('复查通过并结案', appJs, "直接复查结案按钮");
expect('function renderDashboardDistribution(', appJs, "环形占比渲染");
expect('/static/vendor/echarts.common.min.js', html, "本地ECharts资源");
expect('window.echarts.init', appJs, "ECharts趋势初始化");
expect('dataZoom', appJs, "长周期趋势缩放");
expect('yAxisIndex: 1', appJs, "未关闭存量右轴");
expect('function renderKeywordCloud(', appJs, "关键词词块渲染");
expect('function renderDashboardInsights(', appJs, "智能建议渲染");
expect('function renderManagementSummary(', appJs, "管理摘要渲染");
expect('function renderEngineeringSupport(', appJs, "工程核查渲染");
expect('function buildAnalysisBrief(', appJs, "内网AI手工材料函数");
expect('engineering_support', appJs, "工程核查接口字段");
expect('management_summary', appJs, "管理摘要接口字段");
expect('function setDashboardScope(', appJs, "总览范围切换交互");
expect('function applyDashboardCustomRange()', appJs, "应用自定义范围逻辑");
expect('dashboardCustomDateFrom', appJs, "自定义范围状态");
expect('dashboard_scope', appJs, "总览范围请求参数");
expect('function exportWeeklyReviewPpt(', appJs, "周度Review导出交互");
expect('id="contractorDonut"', html, "包商环形图容器");
expect('id="systemDonut"', html, "系统环形图容器");
expect('backlog_change_rate', appJs, "存量环比渲染");
expect('contractor_name: $("#filterContractor")?.value.trim()', appJs, "包商下钻参数");
if (appJs.includes('文字证据无照片时，请填写5—500字复查依据。')) throw new Error("审核通过仍错误要求文字依据。");
if (gridJs.includes('<th>序号</th><th>编号</th>')) throw new Error("台账仍同时展示临时序号和系统编号。");
expect('def dashboard_keywords(', appPy, "本地关键词统计");
expect('def build_local_insights(', appPy, "本地规则引擎");
expect('def build_management_summary(', appPy, "管理摘要规则引擎");
expect('CategoryChartData', appPy, "周报原生图表");
expect('def apply_dashboard_scope(', appPy, "总览范围服务端口径");
expect('weekly_contractor_open_concentrated', appPy, "本周集中风险规则");
expect('def make_weekly_review_ppt(', appPy, "周度Review PPT导出");
expect('/api/exports/weekly-review-ppt', appPy, "周度Review导出接口");
expect('"contractor_distribution"', appPy, "包商统计接口字段");
expect('"system_distribution"', appPy, "系统统计接口字段");
expect('input[type="checkbox"]', themeCss, "统一选择控件样式");
expect(':indeterminate', themeCss, "半选控件样式");
console.log("DASHBOARD_UI_CONTRACT_0_5_17_OK");
