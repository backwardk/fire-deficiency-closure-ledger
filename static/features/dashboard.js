/* 总览模块：仅负责读取统计结果并渲染，不直接修改台账。 */
(function () {
  window.MissingSummaryDashboard = {
    create(deps) {
      const {
        $, state, escapeHtml, display, toast, runButtonAction, writeClipboardText,
        api, navigate, loadDefects
      } = deps;

function setDashboardProgress(prefix, rate, numerator, denominator) {
  const safeRate = Math.max(0, Math.min(100, Number(rate) || 0));
  $(`#${prefix}Rate`).textContent = `${safeRate}%`;
  $(`#${prefix}Progress`).style.width = `${safeRate}%`;
  $(`#${prefix}Meta`).textContent = `${numerator} / ${denominator}`;
}

function setDashboardMetricDefinition(prefix, definition) {
  const help = $(`#${prefix}Help`);
  if (!help) return;
  const text = String(definition || "暂无口径说明");
  help.dataset.tooltip = text;
  help.setAttribute("aria-label", `${help.textContent}：${text}`);
}

let trendEChart = null;
let trendResizeBound = false;

function renderTrendChart(trend) {
  const items = trend?.items || [];
  $("#trendMeta").textContent = items.length
    ? `${trend.granularity === "week" ? "按周" : "按月"} · ${trend.range_label}`
    : "暂无有效日期";
  const net = Number(trend?.net_change || 0);
  $("#trendNet").textContent = `净变化 ${net > 0 ? "+" : ""}${net}`;
  $("#trendNet").classList.toggle("risk", net > 0);
  $("#trendNet").classList.toggle("improved", net < 0);
  const host = $("#trendChart");
  trendEChart?.dispose();
  trendEChart = null;
  if (!items.length) {
    host.innerHTML = '<div class="empty-cell">暂无趋势数据</div>';
    return;
  }
  if (!window.echarts) {
    host.innerHTML = '<div class="empty-cell">趋势图组件加载失败，请重新启动软件；台账数据不受影响。</div>';
    return;
  }
  host.innerHTML = '<div class="trend-echarts-canvas" aria-label="缺失变化折线图"></div>';
  const canvas = $(".trend-echarts-canvas", host);
  trendEChart = window.echarts.init(canvas, null, { renderer: "canvas" });
  const labels = items.map((item) => item.label);
  const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
  trendEChart.setOption({
    animation: !reduceMotion,
    animationDuration: 420,
    animationEasing: "cubicOut",
    color: ["#74428a", "#328c80", "#b7862d"],
    grid: { left: 48, right: 50, top: 18, bottom: items.length > 10 ? 58 : 34, containLabel: false },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "cross", label: { backgroundColor: "#3b3143", borderRadius: 4 } },
      backgroundColor: "rgba(43, 35, 50, .96)", borderWidth: 0, padding: [10, 12],
      textStyle: { color: "#fff", fontFamily: "Microsoft YaHei, sans-serif", fontSize: 12 },
      formatter: (params) => {
        const index = params?.[0]?.dataIndex ?? 0;
        const item = items[index] || {};
        const rate = item.backlog_change_rate == null ? "—" : `${item.backlog_change_rate > 0 ? "+" : ""}${item.backlog_change_rate}%`;
        return `<strong>${escapeHtml(item.label || "")}</strong><br/>新增：${item.created || 0}<br/>结案（销项）：${item.closed || 0}<br/>期末未关闭：${item.backlog || 0}<br/><span style="color:#d9cedf">存量环比：${rate}</span>`;
      },
    },
    xAxis: { type: "category", boundaryGap: false, data: labels, axisTick: { show: false }, axisLine: { lineStyle: { color: "#d9d0df" } }, axisLabel: { color: "#776d7e", fontSize: 11, margin: 12 } },
    yAxis: [
      { type: "value", name: "新增 / 结案", minInterval: 1, nameTextStyle: { color: "#7a6d80", fontSize: 11 }, axisLabel: { color: "#7a6d80", fontSize: 11 }, splitLine: { lineStyle: { color: "#eee8f0", type: "dashed" } } },
      { type: "value", name: "期末未关闭", minInterval: 1, nameTextStyle: { color: "#9b7b38", fontSize: 11 }, axisLabel: { color: "#9b7b38", fontSize: 11 }, splitLine: { show: false } },
    ],
    dataZoom: items.length > 10 ? [{ type: "inside", start: 0, end: 100 }, { type: "slider", height: 15, bottom: 9, borderColor: "transparent", fillerColor: "rgba(116,66,138,.16)", handleStyle: { color: "#74428a" }, textStyle: { color: "#867b8d" } }] : [],
    series: [
      { name: "新增", type: "line", smooth: 0.35, data: items.map((item) => Number(item.created || 0)), symbol: "circle", symbolSize: 7, lineStyle: { width: 3 }, itemStyle: { borderWidth: 2, borderColor: "#fff" }, areaStyle: { color: "rgba(116,66,138,.10)" }, emphasis: { focus: "series", scale: true } },
      { name: "结案（销项）", type: "line", smooth: 0.35, data: items.map((item) => Number(item.closed || 0)), symbol: "circle", symbolSize: 7, lineStyle: { width: 3 }, itemStyle: { borderWidth: 2, borderColor: "#fff" }, areaStyle: { color: "rgba(50,140,128,.08)" }, emphasis: { focus: "series", scale: true } },
      { name: "期末未关闭", type: "line", yAxisIndex: 1, smooth: 0.22, data: items.map((item) => Number(item.backlog || 0)), symbol: "roundRect", symbolSize: 7, lineStyle: { width: 2.5, type: "dashed" }, itemStyle: { borderWidth: 2, borderColor: "#fff" }, emphasis: { focus: "series", scale: true } },
    ],
  }, { notMerge: true, lazyUpdate: false });
  if (!trendResizeBound) {
    window.addEventListener("resize", () => trendEChart?.resize());
    trendResizeBound = true;
  }
}

const DISTRIBUTION_COLORS = ["#74428a", "#3f8c82", "#b56856", "#5a78a9", "#b08a38", "#72835b", "#8d6b9e"];

function compactDistribution(items) {
  const primary = (items || []).filter((item) => item.label !== "其他").slice(0, 6);
  const primaryCount = primary.reduce((total, item) => total + Number(item.count || 0), 0);
  const total = (items || []).reduce((sum, item) => sum + Number(item.count || 0), 0);
  if (total > primaryCount) primary.push({ label: "其他", count: total - primaryCount, share: ((total - primaryCount) / total * 100).toFixed(1) });
  return primary;
}

function rankingItemMarkup(item, index) {
  const drill = item.filter_key && item.filter_value
    ? ` data-dashboard-drill-key="${escapeHtml(item.filter_key)}" data-dashboard-drill-value="${escapeHtml(item.filter_value)}"`
    : "";
  const action = drill ? "button" : "span";
  const color = DISTRIBUTION_COLORS[index % DISTRIBUTION_COLORS.length];
  return `<li><${action} class="dashboard-ranking-item"${drill}><span><i class="ranking-dot" style="--ranking-color:${color}"></i>${escapeHtml(item.label)}</span><small>${item.count} 条 · ${item.share}%</small></${action}></li>`;
}

function renderDashboardDistribution(donutId, listId, items, emptyText) {
  const chart = $(`#${donutId}`);
  const host = $(`#${listId}`);
  const visible = compactDistribution(items);
  if (!chart || !host) return;
  if (!visible.length) {
    chart.style.background = "#eee8f0";
    chart.setAttribute("aria-label", emptyText);
    chart.querySelector("span").textContent = "—";
    host.innerHTML = `<li class="empty-cell">${escapeHtml(emptyText)}</li>`;
    return;
  }
  let cursor = 0;
  const stops = visible.map((item, index) => {
    const share = Number(item.share || 0);
    const next = Math.min(100, cursor + share);
    const color = DISTRIBUTION_COLORS[index % DISTRIBUTION_COLORS.length];
    const stop = `${color} ${cursor}% ${next}%`;
    cursor = next;
    return stop;
  });
  chart.style.background = `conic-gradient(${stops.join(",")})`;
  const total = visible.reduce((sum, item) => sum + Number(item.count || 0), 0);
  chart.querySelector("span").textContent = total;
  chart.setAttribute("aria-label", visible.map((item) => `${item.label} ${item.count} 条，占 ${item.share}%`).join("；"));
  host.innerHTML = visible.map(rankingItemMarkup).join("");
}

function renderKeywordCloud(items, emptyText) {
  const host = $("#keywordRanking");
  if (!host) return;
  if (!items?.length) {
    host.innerHTML = `<span class="empty-cell">${escapeHtml(emptyText)}</span>`;
    return;
  }
  const max = Math.max(...items.map((item) => Number(item.count || 0)), 1);
  host.innerHTML = items.map((item) => {
    const scale = 0.82 + Math.min(0.3, Number(item.count || 0) / max * 0.3);
    return `<button type="button" class="keyword-chip" data-dashboard-drill-key="keyword" data-dashboard-drill-value="${escapeHtml(item.label)}" style="--keyword-scale:${scale}"><span>${escapeHtml(item.label)}</span><small>${item.count}</small></button>`;
  }).join("");
}

function summaryDrillMarkup(item, label = "查看相关台账") {
  if (!item?.filter_key || !item?.filter_value) return '<button type="button" class="text-button" data-go-view="defects">查看台账</button>';
  return `<button type="button" class="text-button" data-dashboard-drill-key="${escapeHtml(item.filter_key)}" data-dashboard-drill-value="${escapeHtml(item.filter_value)}">${label}</button>`;
}

function renderManagementSummary(summary) {
  const host = $("#managementSummary");
  if (!host) return;
  const focusItems = summary?.focus_items || [];
  const recommendations = summary?.recommendations || [];
  const hasActionable = Boolean(focusItems.length || recommendations.length || summary?.headline);
  $("#managementSummaryMeta").textContent = summary?.scope_label
    ? `${summary.scope_label} · 仅显示需要行动或核对的结论`
    : "仅显示可回到台账核对的结论";
  if (!hasActionable) {
    host.innerHTML = '<div class="management-summary-empty">当前范围未触发需升级核对的规则。</div>';
    return;
  }
  const focus = focusItems.map((item) => `
    <li class="management-focus management-${escapeHtml(item.severity || "medium")}">
      <strong>${escapeHtml(item.title)}</strong><span>${escapeHtml(item.detail || "")}</span>
      <div class="management-evidence">${(item.evidence || []).map((value) => `<em>${escapeHtml(value)}</em>`).join("")}${summaryDrillMarkup(item)}</div>
    </li>`).join("");
  const recommendationMarkup = recommendations.map((item, index) => `
    <li class="management-recommendation">
      <b>${String(index + 1).padStart(2, "0")}</b><div><strong>${escapeHtml(item.title)}</strong><span>${escapeHtml(item.action || "")}</span>${summaryDrillMarkup(item, "查看")}</div>
    </li>`).join("");
  host.innerHTML = `
    ${summary.headline ? `<div class="management-summary-headline"><strong>${escapeHtml(summary.headline)}</strong><span>${escapeHtml(summary.trend_note || "")}</span></div>` : ""}
    <div class="management-summary-columns">
      ${focus ? `<section><h3>重点关注</h3><ul>${focus}</ul></section>` : ""}
      ${recommendationMarkup ? `<section><h3>建议动作</h3><ol>${recommendationMarkup}</ol></section>` : ""}
    </div>`;
}


function renderEngineeringSupport(support) {
  const host = $("#engineeringSupportContent");
  const meta = $("#engineeringSupportMeta");
  if (!host) return;
  const checks = support?.checks || [];
  const cases = support?.similar_closed_cases || [];
  if (meta) meta.textContent = checks.length || cases.length ? `核查 ${checks.length} 项 · 参考 ${cases.length} 条` : "当前无需补充";
  const checkMarkup = checks.length ? checks.map((item) => `
    <li class="engineering-check engineering-${escapeHtml(item.severity || "medium")}">
      <strong>${escapeHtml(item.title)}</strong><span>${escapeHtml(item.detail || "")}</span>
      <p><b>建议核对：</b>${escapeHtml(item.action || "请工程师人工核对。")}</p>
      <div>${(item.evidence || []).map((value) => `<em>${escapeHtml(value)}</em>`).join("")}${summaryDrillMarkup(item, "查看台账")}</div>
    </li>`).join("") : '<li class="management-neutral">当前范围未发现需要补充处理的基础核查项。</li>';
  const caseMarkup = cases.length ? cases.map((item) => `
    <li class="engineering-case">
      <strong>缺失 ${defectNumber(item.source_id)} <span>参考已关闭 ${defectNumber(item.reference_id)}</span></strong>
      <p>${escapeHtml((item.evidence || []).join("；"))}</p>
      <div><button type="button" class="text-button" data-detail-id="${Number(item.source_id)}">查看当前项</button><button type="button" class="text-button" data-detail-id="${Number(item.reference_id)}">查看参考项</button></div>
    </li>`).join("") : '<li class="management-neutral">当前筛选范围未找到可解释的已关闭相似项；可切换到“全部”后再查看。</li>';
  host.innerHTML = `
    <div class="engineering-support-grid">
      <section><h3>本次核查项</h3><ul>${checkMarkup}</ul></section>
      <section><h3>已关闭相似参考</h3><ul>${caseMarkup}</ul></section>
    </div>`;
}

function buildAnalysisBrief(stats) {
  const summary = stats?.management_summary || {};
  const support = stats?.engineering_support || {};
  const lines = [
    "【消防缺失工程分析材料】",
    `范围：${summary.scope_label || stats?.scope?.label || "当前筛选范围"}`,
    `记录数：${stats?.total ?? 0}；未关闭：${stats?.open ?? 0}；待复查：${stats?.review ?? 0}；A级未关闭：${stats?.a_open ?? 0}；逾期：${stats?.overdue ?? 0}。`,
    "",
    "管理结论：",
    summary.headline || "当前暂无可归纳结论。",
    summary.trend_note || "暂无趋势判断。",
    "",
    "本地核查提示：",
    ...(support.checks || []).map((item, index) => `${index + 1}. ${item.title}。依据：${(item.evidence || []).join("；")}。建议：${item.action}`),
    "",
    "历史参考：",
    ...(support.similar_closed_cases || []).map((item) => `缺失 ${defectNumber(item.source_id)} 可参考已关闭 ${defectNumber(item.reference_id)}（${(item.evidence || []).join("；")}）。`),
    "",
    "请仅根据以上事实输出：①风险优先级；②仍需工程师现场核对的事项；③本周可执行动作。不得虚构根因、不得建议自动结案；信息不足时请明确说明。",
  ];
  return lines.filter((line, index, all) => line || index === 0 || all[index - 1] !== "").join("\n");
}

async function copyAnalysisBrief() {
  if (!state.dashboardStats) throw new Error("请先加载总览数据后再复制分析材料。");
  await writeClipboardText(buildAnalysisBrief(state.dashboardStats));
  toast("分析材料已复制，可手动粘贴到公司内网 AI 页面。", "success");
}


function renderDashboardInsights(items, mode) {
  const host = $("#dashboardInsights");
  if (!host) return;
  const surface = host.closest(".dashboard-insight-surface");
  const hasInsights = Array.isArray(items) && items.length > 0;
  surface?.classList.toggle("hidden", !hasInsights);
  if (!hasInsights) {
    host.innerHTML = "";
    return;
  }
  $("#insightMeta").textContent = mode || "本地规则分析，仅供工程师 Review 决策";
  host.innerHTML = items.map((item) => {
    const drill = item.filter_key && item.filter_value
      ? `<button type="button" class="button subtle insight-drill" data-dashboard-drill-key="${escapeHtml(item.filter_key)}" data-dashboard-drill-value="${escapeHtml(item.filter_value)}">查看相关台账</button>`
      : '<button type="button" class="button subtle insight-drill" data-go-view="defects">查看优先台账</button>';
    return `<article class="insight-card insight-${escapeHtml(item.severity || "medium")}">
      <div class="insight-card-head"><span class="insight-level">${item.severity === "high" ? "高风险" : "关注"}</span><h3>${escapeHtml(item.title)}</h3></div>
      <p>${escapeHtml(item.summary)}</p>
      <div class="insight-evidence">${(item.evidence || []).map((evidence) => `<span>${escapeHtml(evidence)}</span>`).join("")}</div>
      <div class="insight-action"><strong>建议：</strong><span>${escapeHtml(item.action || "请在本周 Review 中确认下一步。")}</span>${drill}</div>
    </article>`;
  }).join("");
}

function exportWeeklyReviewPpt() {
  const params = dashboardFilterParams();
  params.set("trend_window", $("#trendWindow")?.value || "auto");
  params.set("trend_granularity", $("#trendGranularity")?.value || "auto");
  params.set("dashboard_scope", state.dashboardScope);
  window.location.href = `/api/exports/weekly-review-ppt?${params.toString()}`;
}

const DASHBOARD_FILTER_INPUTS = {
  building: "dashBuilding",
  system_name: "dashSystem",
  keyword: "dashKeyword",
  serial_no: "dashSerialNo",
  inspector: "dashInspector",
  floor: "dashFloor",
  position: "dashPosition",
  description: "dashDescription",
  responsible_unit: "dashResponsibleUnit",
  responsible_user_id: "dashResponsible",
  contractor_name: "dashContractor",
  liaison_name: "dashLiaison",
  rectifier_name: "dashRectifier",
  suggestion: "dashSuggestion",
  measure: "dashMeasure",
  rectification_state: "dashRectificationState",
  due_from: "dashDueFrom",
  due_to: "dashDueTo",
  completion_from: "dashCompletionFrom",
  completion_to: "dashCompletionTo",
  raw_status: "dashRawStatus",
  source_file: "dashSourceFile",
};

const DASHBOARD_MULTI_TEXT_KEYS = new Set([
  "building", "system_name", "inspector", "floor", "position", "responsible_unit",
  "contractor_name", "liaison_name", "rectifier_name",
]);

function splitFilterValues(value) {
  return String(value || "").replaceAll("，", ",").split(",").map((item) => item.trim()).filter(Boolean);
}

function dashboardFilterParams() {
  const params = new URLSearchParams();
  $$('[data-dashboard-filter-key]:checked', $("#dashboardFilterForm")).forEach((input) => {
    params.append(input.dataset.dashboardFilterKey, input.value);
  });
  Object.entries(DASHBOARD_FILTER_INPUTS).forEach(([key, id]) => {
    const value = $(`#${id}`)?.value?.trim();
    if (!value) return;
    const values = DASHBOARD_MULTI_TEXT_KEYS.has(key) ? splitFilterValues(value) : [value];
    values.forEach((item) => params.append(key, item));
  });
  if (state.dashboardScope === "custom") {
    params.set("date_from", state.dashboardCustomDateFrom);
    params.set("date_to", state.dashboardCustomDateTo);
  }
  return params;
}

function dashboardFilterCount() {
  const keys = [...new Set([...dashboardFilterParams().keys()])];
  return keys.filter((key) => !(state.dashboardScope === "custom" && ["date_from", "date_to"].includes(key))).length;
}

function dashboardScopeLabel(scope = state.dashboardScope) {
  if (scope === "week") return "本周（按巡检日期）";
  if (scope === "custom") return state.dashboardCustomDateFrom && state.dashboardCustomDateTo
    ? `自定义（${state.dashboardCustomDateFrom} 至 ${state.dashboardCustomDateTo}）`
    : "自定义时间";
  return "全部记录";
}

function syncDashboardScopeControls() {
  const custom = state.dashboardScope === "custom";
  $$('[data-dashboard-scope]').forEach((button) => {
    const active = button.dataset.dashboardScope === state.dashboardScope;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  $("#dashboardCustomRange")?.classList.toggle("hidden", !custom);
  if (custom) {
    $("#dashboardCustomDateFrom").value = state.dashboardCustomDateFrom;
    $("#dashboardCustomDateTo").value = state.dashboardCustomDateTo;
  }
}

function setDashboardScope(scope, { load = true, force = false } = {}) {
  const next = ["all", "week", "custom"].includes(scope) ? scope : "all";
  if (next === "custom" && (!state.dashboardCustomDateFrom || !state.dashboardCustomDateTo)) {
    throw new Error("请先选择自定义统计的开始和结束日期。");
  }
  const changed = state.dashboardScope !== next;
  state.dashboardScope = next;
  syncDashboardScopeControls();
  // 自定义范围在同一模式内重新选择日期时也必须刷新，不能保留上一段时间的统计结果。
  if (load && (changed || force) && state.currentView === "dashboard") loadDashboard().catch((error) => toast(error.message, true));
}

function openDashboardCustomRange() {
  $("#dashboardCustomRange")?.classList.remove("hidden");
  $("#dashboardCustomDateFrom")?.focus();
}

function applyDashboardCustomRange() {
  const from = $("#dashboardCustomDateFrom")?.value || "";
  const to = $("#dashboardCustomDateTo")?.value || "";
  if (!from || !to) throw new Error("请选择自定义统计的开始和结束日期。");
  if (from > to) throw new Error("自定义结束日期不能早于开始日期。");
  state.dashboardCustomDateFrom = from;
  state.dashboardCustomDateTo = to;
  setDashboardScope("custom", { force: true });
}

function updateDashboardFilterLabels() {
  const setLabel = (key, id) => {
    const checked = $$(`[data-dashboard-filter-key="${key}"]:checked`, $("#dashboardFilterForm"));
    const label = $(`#${id}`);
    if (label) label.textContent = checked.length ? `已选 ${checked.length} 项` : "全部";
    const allControl = $(`[data-dashboard-filter-all="${key}"]`, $("#dashboardFilterForm"));
    if (allControl) allControl.checked = checked.length === 0;
  };
  setLabel("package_type_id", "dashPackageLabel");
  setLabel("theme_id", "dashThemeLabel");
  setLabel("status", "dashStatusLabel");
  setLabel("level", "dashLevelLabel");
}

function renderDashboardThemeOptions() {
  const host = $("#dashThemeOptions");
  if (!host) return;
  const selected = new Set($$('[data-dashboard-filter-key="theme_id"]:checked', host).map((item) => item.value));
  const options = (state.defectThemes || []).map((item) => `
    <label><input type="checkbox" data-dashboard-filter-key="theme_id" value="${escapeHtml(item.id)}" ${selected.has(String(item.id)) ? "checked" : ""} />${escapeHtml(item.name)}</label>
  `).join("") || '<span class="multi-filter-empty">暂无主题词库</span>';
  host.innerHTML = `<label class="multi-filter-all"><input type="checkbox" data-dashboard-filter-all="theme_id" ${selected.size ? "" : "checked"} />全部</label>${options}<button type="button" class="multi-filter-done" data-close-multi-filter>完成</button>`;
  updateDashboardFilterLabels();
}

function renderDashboardPackageOptions() {
  const host = $("#dashPackageOptions");
  if (!host) return;
  const selected = new Set($$('[data-dashboard-filter-key="package_type_id"]:checked', host).map((item) => item.value));
  const options = (state.packages || []).filter((item) => item.active !== 0).map((item) => `
    <label><input type="checkbox" data-dashboard-filter-key="package_type_id" value="${escapeHtml(item.id)}" ${selected.has(String(item.id)) ? "checked" : ""} />${escapeHtml(item.name)}</label>
  `).join("") || '<span class="multi-filter-empty">暂无包案类型</span>';
  host.innerHTML = `<label class="multi-filter-all"><input type="checkbox" data-dashboard-filter-all="package_type_id" ${selected.size ? "" : "checked"} />全部</label>${options}<button type="button" class="multi-filter-done" data-close-multi-filter>完成</button>`;
  updateDashboardFilterLabels();
}

function resetDashboardFilters() {
  $("#dashboardFilterForm")?.reset();
  $$('[data-dashboard-filter-key]', $("#dashboardFilterForm")).forEach((input) => { input.checked = false; });
  state.dashboardCustomDateFrom = "";
  state.dashboardCustomDateTo = "";
  $("#dashboardCustomDateFrom").value = "";
  $("#dashboardCustomDateTo").value = "";
  setDashboardScope("all", { load: false });
  updateDashboardFilterLabels();
}
async function loadDashboard() {
  await ensureReferenceData();
  renderDashboardPackageOptions();
  renderDashboardThemeOptions();
  const requestSeq = ++state.dashboardRequestSeq;
  const selectedWindow = $("#trendWindow")?.value || "auto";
  const selectedGranularity = $("#trendGranularity")?.value || "auto";
  const params = dashboardFilterParams();
  params.set("trend_window", selectedWindow);
  params.set("trend_granularity", selectedGranularity);
  params.set("dashboard_scope", state.dashboardScope);
  const stats = await api(`/api/stats?${params.toString()}`);
  // 用户快速切换时间范围时，只允许最后一次响应更新总览。
  if (requestSeq !== state.dashboardRequestSeq) return;
  state.dashboardStats = stats;
  const activeFilterCount = dashboardFilterCount();
  const scopeLabel = stats.scope?.label || dashboardScopeLabel();
  $("#dashboardScopeMeta").textContent = `${scopeLabel} · ${activeFilterCount ? `组合筛选 ${activeFilterCount} 项` : "未附加筛选"} · ${stats.total} 条`;
  const scopeNote = $("#dashboardScopeNote");
  const notes = [];
  if (stats.scope?.overrides_manual_date) notes.push("本周模式按巡检日期统计，已覆盖下方手工日期");
  if (stats.unverified_closed) notes.push(`${stats.unverified_closed} 条非复查关闭未计入结案率`);
  scopeNote.textContent = notes.join("；");
  scopeNote.classList.toggle("hidden", !notes.length);

  $("#kpiOpen").textContent = stats.open;
  $("#kpiAOpen").textContent = stats.a_open;
  $("#kpiReview").textContent = stats.review;
  $("#kpiClosed").textContent = stats.verified_closed;
  $("#kpiOverdue").textContent = stats.overdue;
  $("#kpiOpenRate").textContent = `逾期率 ${stats.overdue_rate}%`;
  $("#kpiRate").textContent = `结案（销项）率 ${stats.closure_rate}%`;
  $("#reviewNavCount").textContent = stats.review;

  setDashboardProgress("submission", stats.submission_rate, stats.submitted, stats.total);
  setDashboardProgress("closure", stats.closure_rate, stats.verified_closed, stats.total);
  setDashboardProgress("onTime", stats.on_time_rate, stats.on_time_submitted, stats.on_time_eligible);
  setDashboardMetricDefinition("submission", stats.definitions.submission_rate);
  setDashboardMetricDefinition("closure", stats.definitions.closure_rate);
  setDashboardMetricDefinition("onTime", stats.definitions.on_time_rate);
  renderTrendChart(stats.trend);
  renderDashboardDistribution("contractorDonut", "contractorRanking", stats.contractor_distribution, "暂无包商统计");
  renderDashboardDistribution("systemDonut", "systemRanking", stats.system_distribution, "暂无系统统计");
  renderDashboardDistribution("themeDonut", "themeRanking", stats.theme_distribution, "暂无主题统计");
  const themeQuality = stats.theme_quality || {};
  $("#themeQualityMeta").textContent = `已确认 ${themeQuality.confirmed || 0} 条 · 规则建议 ${themeQuality.suggested || 0} 条 · 未归类 ${themeQuality.unclassified || 0} 条`;
  renderKeywordCloud(stats.keywords, "暂无可统计的关键词");
  renderManagementSummary(stats.management_summary);
  renderEngineeringSupport(stats.engineering_support);
  renderDashboardInsights(stats.insights, stats.insight_mode);

  $("#priorityRows").innerHTML = stats.priority_items.length
    ? stats.priority_items.map((row) => `
      <tr>
        <td><span class="priority-tag priority-${row.rank}">${escapeHtml(row.reason)}</span></td>
        <td>${defectNumber(row.id)}</td>
        <td>${statusMarkup(row.status)}</td>
        <td>${levelMarkup(row.level)}</td>
        <td>${escapeHtml([row.building, row.floor, row.position].filter(Boolean).join(" / ") || "—")}</td>
        <td>${escapeHtml(display(row.system_name))}</td>
        <td class="cell-description"><div class="cell-description-text">${escapeHtml(display(row.description))}</div></td>
        <td>${escapeHtml(display(row.responsible_name))}</td>
        <td>${escapeHtml(display(row.due_date))}</td>
        <td><button class="text-button row-action" data-detail-id="${row.id}">查看</button></td>
      </tr>`).join("")
    : '<tr><td class="empty-cell" colspan="10">暂无优先处理项</td></tr>';
}

function resetLedgerFilters() {
  ["filterPackage", "filterStatus", "filterBuilding", "filterSystem", "filterKeyword", "filterContractor", "filterTheme"]
    .forEach((id) => { const element = $(`#${id}`); if (element) element.value = ""; });
  if ($("#filterRecordState")) $("#filterRecordState").value = "active";
  $$(".filter-chip").forEach((item) => item.classList.toggle("active", item.dataset.quickFilter === ""));
}

async function openDashboardFilter(filter) {
  resetLedgerFilters();
  $$(".filter-chip").forEach((item) => item.classList.toggle("active", item.dataset.quickFilter === filter));
  state.defectPage = 1;
  await navigate("defects");
}

async function openDashboardDrill(key, value) {
  resetLedgerFilters();
  $$(".filter-chip").forEach((item) => item.classList.toggle("active", item.dataset.quickFilter === ""));
  if (key === "system_name") $("#filterSystem").value = value;
  else if (key === "theme_id") $("#filterTheme").value = value;
  else if (key === "contractor_name") $("#filterContractor").value = value;
  else if (key === "keyword") $("#filterKeyword").value = value;
  else if (key === "status") $("#filterStatus").value = value;
  else if (key === "quick_filter") {
    $$(".filter-chip").forEach((item) => item.classList.toggle("active", item.dataset.quickFilter === value));
  } else if (key === "level" && value === "A") {
    $$(".filter-chip").forEach((item) => item.classList.toggle("active", item.dataset.quickFilter === "A"));
  }
  state.defectPage = 1;
  await navigate("defects");
}

      return {
        setDashboardProgress,
        setDashboardMetricDefinition,
        renderTrendChart,
        compactDistribution,
        rankingItemMarkup,
        renderDashboardDistribution,
        renderKeywordCloud,
        summaryDrillMarkup,
        renderManagementSummary,
        renderEngineeringSupport,
        buildAnalysisBrief,
        copyAnalysisBrief,
        renderDashboardInsights,
        exportWeeklyReviewPpt,
        splitFilterValues,
        dashboardFilterParams,
        dashboardFilterCount,
        dashboardScopeLabel,
        syncDashboardScopeControls,
        setDashboardScope,
        openDashboardCustomRange,
        applyDashboardCustomRange,
        updateDashboardFilterLabels,
        renderDashboardThemeOptions,
        renderDashboardPackageOptions,
        resetDashboardFilters,
        loadDashboard,
        resetLedgerFilters,
        openDashboardFilter,
        openDashboardDrill,
      };
    }
  };
})();
