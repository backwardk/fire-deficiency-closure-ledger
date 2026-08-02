const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

const state = {
  meta: null,
  authMode: "account",
  user: null,
  csrf: "",
  preview: null,
  importBaselines: [],
  currentView: "dashboard",
  defectPage: 1,
  defectPageSize: 50,
  defectTotal: 0,
  defectSortBy: "id",
  defectSortDirection: "desc",
  reviewPage: 1,
  evidenceCandidates: [],
  detail: null,
  selectedDefects: new Set(),
  selectionPage: null,
  currentDefectRows: [],
  photoIndex: 0,
  quickLastBase: null,
  quickPhotos: [],
  quickPreferencesLoaded: false,
  quickDraftTimer: null,
  quickDraftAbortController: null,
  quickSaving: false,
  quickCheckingDuplicates: false,
  pendingQuickSaveMode: "",
  migrationPreview: null,
  exchangeTaskId: null,
  exchangeItemId: null,
  reviewResultPreview: null,
  maintenanceScan: null,
  adminTab: "accounts",
  fileDragDepth: 0,
  dropBusy: false,
  pasteBusy: false,
  pendingBulkUpdate: null,
  pendingBulkVoid: null,
  dashboardRequestSeq: 0,
  dashboardStats: null,
  defectThemes: [],
  defectTerms: [],
  importTemplates: [],
  adminThemes: [],
  adminTerms: [],
  adminTemplates: [],
  // 总览范围独立管理，确保指标、趋势、建议和周度 Review 共用同一时间口径。
  dashboardScope: "all",
  dashboardCustomDateFrom: "",
  dashboardCustomDateTo: "",
  importEditRecordKey: "",
  highlightDefectIds: new Set(),
  navigationBusy: false,
};

const ROLE_LABELS = {
  admin: "管理员",
  engineer: "工程师",
  guest: "游客",
};

const IMPORT_FILE_EXTENSIONS = new Set([".xlsx", ".xlsm", ".csv", ".pptx"]);
const QUICK_PHOTO_EXTENSIONS = new Set([".jpg", ".jpeg", ".png", ".webp"]);
const CLIPBOARD_IMAGE_EXTENSIONS = new Map([["image/png", "png"], ["image/jpeg", "jpg"], ["image/webp", "webp"]]);

const VIEW_COPY = {
  dashboard: ["总览", ""],
  quick: ["快速录入", ""],
  import: ["导入中心", ""],
  defects: ["缺失台账", ""],
  reviews: ["复查与审核", "待复查处理"],
  exchange: ["离线审核交换", "低频异机审核辅助"],
  tools: ["数据与维护", "备份、迁移、诊断与恢复"],
  admin: ["系统管理", "用户、基础数据与审计"],
};

const VIEW_ROLES = {
  quick: ["admin", "engineer"],
  import: ["admin", "engineer"],
  reviews: ["admin", "engineer"],
  exchange: ["admin", "engineer"],
  tools: ["admin", "engineer"],
  admin: ["admin"],
};

function canAccessView(view) {
  const roles = VIEW_ROLES[view];
  return !roles || roles.includes(state.user?.role);
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function display(value, fallback = "—") {
  const text = String(value ?? "").trim();
  return text || fallback;
}

// 统一使用数据库主键的纯数字编号；旧版 DF- 前缀仅保留在输入兼容处理，不再展示给用户。
function defectNumber(id) {
  const numeric = Number(id);
  return Number.isInteger(numeric) && numeric > 0 ? String(numeric) : display(id);
}

function formatBytes(value) {
  const bytes = Number(value || 0);
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
}

// 全站短提示规范：成功短、提醒稍长、失败可读但不阻塞下一次操作。
const TOAST_DURATIONS = Object.freeze({ success: 3600, warning: 6000, error: 4000 });

function toast(message, type = "success") {
  const element = $("#toast");
  const kind = type === true ? "error" : (["success", "warning", "error"].includes(type) ? type : "success");
  $("#toastMessage").textContent = message;
  element.classList.remove("success", "warning", "error");
  element.classList.add(kind);
  element.dataset.toastKind = kind;
  element.setAttribute("role", kind === "error" ? "alert" : "status");
  element.setAttribute("aria-live", kind === "error" ? "assertive" : "polite");
  element.setAttribute("aria-atomic", "true");
  // 先移除动画类并触发重排，保证连续两次失败均能看到新的提示动画。
  element.classList.remove("toast-enter");
  element.classList.remove("hidden");
  void element.offsetWidth;
  element.classList.add("toast-enter");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => element.classList.add("hidden"), TOAST_DURATIONS[kind]);
}

function closeToast() {
  clearTimeout(toast.timer);
  $("#toast").classList.add("hidden");
}

/* 统一高耗时按钮的锁定和反馈，避免每个业务入口重复实现并产生双击竞态。 */
async function runButtonAction(button, options, action) {
  if (!button) return action();
  if (button.dataset.actionBusy === "1") return undefined;
  const originalHtml = button.innerHTML;
  const originallyDisabled = button.disabled;
  const busyLabel = options?.busyLabel || "正在处理";
  const successLabel = options?.successLabel || "";
  const restore = () => {
    clearTimeout(button._actionFeedbackTimer);
    button.innerHTML = originalHtml;
    button.disabled = originallyDisabled;
    button.removeAttribute("aria-busy");
    button.dataset.actionBusy = "0";
    button.classList.remove("is-busy", "is-success", "is-failure");
  };
  clearTimeout(button._actionFeedbackTimer);
  button.dataset.actionBusy = "1";
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  button.classList.remove("is-success", "is-failure");
  button.classList.add("is-busy");
  button.textContent = busyLabel;
  try {
    const result = await action();
    // 业务函数可能自行恢复按钮，这里重新锁定到统一反馈结束。
    button.disabled = true;
    button.classList.remove("is-busy");
    button.removeAttribute("aria-busy");
    if (successLabel && result !== false) {
      button.classList.add("is-success");
      button.textContent = successLabel;
      button._actionFeedbackTimer = setTimeout(restore, 650);
    } else {
      restore();
    }
    return result;
  } catch (error) {
    restore();
    button.classList.add("is-failure");
    button._actionFeedbackTimer = setTimeout(() => button.classList.remove("is-failure"), 700);
    throw error;
  }
}


async function writeClipboardText(text) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return;
    } catch {
      // WebView2或企业策略可能禁用Clipboard API，继续使用本地选择复制回退。
    }
  }
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.left = "-9999px";
  document.body.appendChild(textarea);
  textarea.select();
  const copied = document.execCommand("copy");
  textarea.remove();
  if (!copied) throw new Error("复制失败，请选择文字后手工复制。");
}

async function api(url, options = {}) {
  const method = options.method || "GET";
  const headers = new Headers(options.headers || {});
  // 用户主动切换账号后，仅对元数据请求抑制本机自动管理员，不影响联机模式。
  if (url === "/api/meta" && localStorage.getItem("missing_summary_manual_login") === "1") headers.set("X-Local-Login-Mode", "manual");
  if (!(options.body instanceof FormData) && options.body !== undefined) {
    headers.set("Content-Type", "application/json");
  }
  if (method !== "GET" && state.csrf) headers.set("X-CSRF-Token", state.csrf);
  const response = await fetch(url, { ...options, headers });
  const contentType = response.headers.get("Content-Type") || "";
  const payload = contentType.includes("application/json") ? await response.json() : null;
  if (!response.ok) {
    if (response.status === 401) showAuth(false);
    throw new Error(payload?.error || `请求失败（${response.status}）`);
  }
  return payload;
}

function setAuthMode(mode) {
  state.authMode = mode === "guest" ? "guest" : "account";
  $$('[data-auth-mode]').forEach((button) => {
    const selected = button.dataset.authMode === state.authMode;
    button.classList.toggle("active", selected);
    button.setAttribute("aria-selected", selected ? "true" : "false");
  });
  const isGuest = state.authMode === "guest";
  $("#authUsernameField").classList.toggle("hidden", isGuest);
  $("#authPasswordField").classList.toggle("hidden", isGuest);
  $("#authUsername").disabled = isGuest;
  $("#authPassword").disabled = isGuest;
  $("#authSubmit").textContent = isGuest ? "直接查看" : "登录";
  const isManualLocalLogin = localStorage.getItem("missing_summary_manual_login") === "1";
  $("#openRegistration").classList.toggle("hidden", isGuest || $("#authForm").dataset.setup === "1" || (Boolean(state.meta?.local_auto_admin) && !isManualLocalLogin));
  $("#authIntro").textContent = isGuest
    ? "游客模式仅提供总览、台账和缺失详情查看。"
    : "管理员和工程师使用本地账号登录。";
  $("#authNote").textContent = isGuest
    ? "无需账号和密码，不可修改或导出数据。"
    : "服务仅在当前电脑运行。";
}

function showAuth(setup) {
  cancelQuickDraftSave();
  closeAccountMenu();
  $("#authShell").classList.remove("hidden");
  $("#appShell").classList.add("hidden");
  $("#displayNameField").classList.toggle("hidden", !setup);
  $("#confirmPasswordField").classList.toggle("hidden", !setup);
  $("#authModeSwitch").classList.toggle("hidden", setup);
  if (setup) {
    setAuthMode("account");
    $("#authSubmit").textContent = "创建管理员并初始化";
    $("#authIntro").textContent = "首次启动：请创建唯一的本地管理员账号。";
    $("#authNote").textContent = "密码至少10位，并同时包含字母和数字。";
  } else {
    setAuthMode(state.authMode);
  }
  $("#authPassword").autocomplete = setup ? "new-password" : "current-password";
  $("#authForm").dataset.setup = setup ? "1" : "0";
  const isManualLocalLogin = localStorage.getItem("missing_summary_manual_login") === "1";
  $("#openRegistration").classList.toggle("hidden", setup || state.authMode === "guest" || (Boolean(state.meta?.local_auto_admin) && !isManualLocalLogin));
  $("#returnAutoAdmin").classList.toggle("hidden", setup || !Boolean(state.meta?.local_auto_admin));
}

async function initialize() {
  try {
    state.meta = await api("/api/meta");
    $("#appVersion").textContent = state.meta.version || "0.5.15";
    renderBuildInfo();
    if (state.meta.setup_required || !state.meta.current_user) {
      showAuth(state.meta.setup_required);
      return;
    }
    state.user = state.meta.current_user;
    state.csrf = state.meta.csrf_token;
    showApplication();
  } catch (error) {
    showAuth(false);
    toast(error.message, true);
  }
}

function buildInfoText() {
  const build = state.meta?.build || {};
  return `版本 ${state.meta?.version || "—"} · 构建 ${build.built_at || "—"} · ${build.artifact_type || "程序"} SHA-256 ${build.fingerprint || "—"}`;
}

function renderBuildInfo() {
  const text = buildInfoText();
  $("#dashboardBuildInfo")?.replaceChildren(document.createTextNode(text));
  $("#systemBuildInfo")?.replaceChildren(document.createTextNode(text));
}

function showApplication() {
  $("#authShell").classList.add("hidden");
  $("#appShell").classList.remove("hidden");
  $("#currentUserName").textContent = state.user.display_name;
  $("#currentUserRole").textContent = ROLE_LABELS[state.user.role] || state.user.role;
  $("#userAvatar").textContent = state.user.display_name.slice(0, 1);
  const role = state.user.role;
  const localAutoAdmin = Boolean(state.meta?.local_auto_admin);
  const roleLabel = ROLE_LABELS[role] || role;
  const avatarText = state.user.display_name.slice(0, 1);
  $("#accountMenuAvatar").textContent = avatarText;
  $("#accountMenuName").textContent = state.user.display_name;
  $("#accountMenuDetails").textContent = role === "guest"
    ? "游客模式 · 仅查看"
    : `${roleLabel} · ${state.user.username}`;
  $("#accountMenuButton").setAttribute("aria-label", `账户菜单：${state.user.display_name}，${roleLabel}`);
  $("#changePasswordMenuItem").classList.toggle("hidden", role === "guest");
  $("#accountLogoutMenuItem").classList.toggle("hidden", role === "guest");
  $("#accountLogoutLabel").textContent = localAutoAdmin ? "切换账号" : "退出登录";
  $("#accountLoginMenuItem").classList.toggle("hidden", role !== "guest" || localAutoAdmin);
  closeAccountMenu();
  const isAdmin = role === "admin";
  $$(".admin-only").forEach((element) => element.classList.toggle("hidden", !isAdmin));
  $$(".operator-only").forEach((element) => element.classList.toggle("hidden", !["admin", "engineer"].includes(role)));
  $$(".engineer-only").forEach((element) => element.classList.toggle("hidden", role !== "engineer"));
  $('[data-view="quick"]').classList.toggle("hidden", !canAccessView("quick"));
  $("#importNav").classList.toggle("hidden", !canAccessView("import"));
  $("#reviewNav").classList.toggle("hidden", !canAccessView("reviews"));
  $("#newDefectBtn").classList.toggle("hidden", !["admin", "engineer"].includes(role));
  $("#bulkBar").classList.toggle("hidden", !["admin", "engineer"].includes(role) || state.selectedDefects.size === 0);
  $$(".admin-tool").forEach((element) => element.classList.toggle("hidden", !isAdmin));
  navigate("dashboard");
}

function accountMenuItems() {
  return $$("[role='menuitem']:not(.hidden)", $("#accountMenu"))
    .filter((item) => !item.disabled);
}

function closeAccountMenu(restoreFocus = false) {
  const menu = $("#accountMenu");
  const button = $("#accountMenuButton");
  if (!menu || !button) return;
  menu.classList.add("hidden");
  button.setAttribute("aria-expanded", "false");
  if (restoreFocus) button.focus();
}

function openAccountMenu(focusPosition = "") {
  const menu = $("#accountMenu");
  const button = $("#accountMenuButton");
  menu.classList.remove("hidden");
  button.setAttribute("aria-expanded", "true");
  if (focusPosition) {
    requestAnimationFrame(() => {
      const items = accountMenuItems();
      (focusPosition === "last" ? items.at(-1) : items[0])?.focus();
    });
  }
}

function toggleAccountMenu() {
  if ($("#accountMenu").classList.contains("hidden")) openAccountMenu();
  else closeAccountMenu();
}

function openChangePasswordDialog() {
  if (!state.user || state.user.role === "guest") return;
  closeAccountMenu();
  $("#changePasswordForm").reset();
  $("#changePasswordDialog").showModal();
  requestAnimationFrame(() => $("#currentPassword").focus());
}

function closeChangePasswordDialog() {
  const dialog = $("#changePasswordDialog");
  if (dialog.open) dialog.close();
  $("#changePasswordForm").reset();
}

async function logoutCurrentUser() {
  closeAccountMenu();
  // 先取消延迟草稿请求，避免退出完成后使用失效会话继续写入。
  cancelQuickDraftSave();
  try {
    await api("/api/auth/logout", { method: "POST", body: JSON.stringify({}) });
  } catch (error) {
    toast(`退出会话时发生异常：${error.message}`, true);
  } finally {
    state.user = null;
    state.csrf = "";
    state.authMode = "account";
    if (state.meta?.local_auto_admin) localStorage.setItem("missing_summary_manual_login", "1");
    showAuth(false);
  }
}

function setWorkspaceBusy(isBusy, label = "正在加载") {
  const indicator = $("#workspaceBusy");
  const workspace = $("#workspaceMain");
  indicator.textContent = label;
  indicator.classList.toggle("hidden", !isBusy);
  workspace.setAttribute("aria-busy", isBusy ? "true" : "false");
  $$(".main-nav .nav-item").forEach((button) => { button.disabled = isBusy; });
}

async function navigate(view) {
  closeAccountMenu();
  if (state.navigationBusy) return;
  if (state.gridEditMode && view !== "defects" && !canLeaveGridEdit()) return;
  if (!canAccessView(view)) {
    toast("当前身份无权访问该页面。", true);
    return;
  }
  if (state.currentView === "defects" && view !== "defects") saveDefectWorkspace();
  state.navigationBusy = true;
  setWorkspaceBusy(true, `${VIEW_COPY[view]?.[0] || "页面"}正在加载`);
  state.currentView = view;
  $$(".view").forEach((element) => element.classList.toggle("active", element.id === view));
  $$(".nav-item").forEach((element) => {
    const isParentView = view === "exchange" && element.dataset.view === "reviews";
    element.classList.toggle("active", element.dataset.view === view || isParentView);
  });
  const [title, subtitle] = VIEW_COPY[view];
  $("#viewTitle").textContent = title;
  $("#viewSubtitle").textContent = subtitle;
  const quickForm = view === "quick" ? $("#quickEntryForm") : null;
  if (quickForm) quickForm.setAttribute("inert", "");
  try {
    if (view === "dashboard") await loadDashboard();
    if (view === "quick") await loadQuickEntry();
    if (view === "import") await loadImports();
    if (view === "defects") await loadDefects();
    if (view === "reviews") await loadReviews();
    if (view === "exchange") await loadReviewExchange();
    if (view === "tools") await loadSystemTools();
    if (view === "admin") await loadAdmin();
  } catch (error) {
    toast(error.message || "页面加载失败，请重试。", true);
  } finally {
    if (quickForm) quickForm.removeAttribute("inert");
    state.navigationBusy = false;
    setWorkspaceBusy(false);
  }
}

function statusMarkup(status) {
  return `<span class="status ${escapeHtml(status)}">${escapeHtml(status)}</span>`;
}

function recordStateLabel(stateValue) {
  return { active: "有效", void: "已作废", merged: "已合并" }[stateValue] || stateValue || "有效";
}

function levelMarkup(level) {
  const normalized = String(level || "").toUpperCase();
  return `<span class="level level-${escapeHtml(normalized.toLowerCase())}">${escapeHtml(normalized || "—")}</span>`;
}

const dashboardFeature = window.MissingSummaryDashboard.create({
  $, state, escapeHtml, display, toast, runButtonAction, writeClipboardText,
  api, navigate, loadDefects,
});
const {
  setDashboardProgress, setDashboardMetricDefinition, renderTrendChart,
  compactDistribution, rankingItemMarkup, renderDashboardDistribution,
  renderKeywordCloud, summaryDrillMarkup, renderManagementSummary,
  renderEngineeringSupport, buildAnalysisBrief, copyAnalysisBrief,
  renderDashboardInsights, exportWeeklyReviewPpt, splitFilterValues,
  dashboardFilterParams, dashboardFilterCount, dashboardScopeLabel,
  syncDashboardScopeControls, setDashboardScope, openDashboardCustomRange,
  applyDashboardCustomRange, updateDashboardFilterLabels,
  renderDashboardThemeOptions, renderDashboardPackageOptions,
  resetDashboardFilters, loadDashboard, resetLedgerFilters, openDashboardFilter,
  openDashboardDrill,
} = dashboardFeature;

function defectQuery() {
  const params = new URLSearchParams({ page: state.defectPage, page_size: state.defectPageSize });
  const mapping = {
    package_type_id: $("#filterPackage").value,
    status: $("#filterStatus").value,
    record_state: state.user?.role === "admin" ? $("#filterRecordState").value : "",
    building: $("#filterBuilding").value.trim(),
    system_name: $("#filterSystem").value.trim(),
    contractor_name: $("#filterContractor")?.value.trim(),
    theme_id: $("#filterTheme")?.value,
    keyword: $("#filterKeyword").value.trim(),
  };
  Object.entries(mapping).forEach(([key, value]) => value && params.set(key, value));
  params.set("sort_by", state.defectSortBy || "id");
  params.set("sort_direction", state.defectSortDirection || "desc");
  const quick = $(".filter-chip.active")?.dataset.quickFilter || "";
  if (quick === "open") params.set("open", "1");
  if (quick === "overdue") params.set("overdue", "1");
  if (quick === "A") params.set("level", "A");
  if (["新增", "整改中", "待复查"].includes(quick)) params.set("status", quick);
  return params;
}

function populateSelect(select, items, placeholder, valueKey = "id", labelKey = "name") {
  const current = select.value;
  select.innerHTML = `<option value="">${escapeHtml(placeholder)}</option>` + items.map((item) =>
    `<option value="${escapeHtml(item[valueKey])}">${escapeHtml(item[labelKey])}${item.active === 0 ? "（停用）" : ""}</option>`
  ).join("");
  if ([...select.options].some((option) => option.value === current)) select.value = current;
}

function ensureCurrentSelectOption(select, value, label) {
  const normalized = String(value ?? "");
  if (!normalized || [...select.options].some((option) => option.value === normalized)) return;
  const option = document.createElement("option");
  option.value = normalized;
  option.textContent = `${label || normalized}（当前值）`;
  select.append(option);
}

async function ensureReferenceData() {
  const [packages, users, themes, terms] = await Promise.all([api("/api/package-types"), api("/api/users"), api("/api/defect-themes"), api("/api/defect-terms")]);
  state.packages = packages.items;
  state.users = users.items;
  state.defectThemes = themes.items || [];
  state.defectTerms = terms.items || [];
  const activePackages = state.packages.filter((item) => item.active !== 0);
  populateSelect($("#filterPackage"), state.packages, "全部包案");
  populateSelect($("#editPackage"), activePackages, "未指定");
  populateSelect($("#bulkPackage"), activePackages, "包案不变");
  populateSelect($("#filterTheme"), state.defectThemes, "全部主题");
  populateSelect($("#detailTheme"), state.defectThemes, "未归类");
  populateSelect($("#detailTerm"), state.defectTerms, "未归类");
  const activeUsers = state.users.filter((user) => user.active);
  populateSelect($("#editResponsible"), activeUsers, "未分派", "id", "display_name");
  populateSelect($("#bulkResponsible"), activeUsers, "责任人不变", "id", "display_name");
  if ($("#dashResponsible")) populateSelect($("#dashResponsible"), activeUsers, "全部", "id", "display_name");
  const currentStatus = $("#filterStatus").value;
  $("#filterStatus").innerHTML = '<option value="">全部状态</option>' +
    ["新增", "整改中", "待复查", "已关闭"].map((item) => `<option>${item}</option>`).join("");
  $("#filterStatus").value = currentStatus;
}

const QUICK_BASE_FIELDS = [
  ["package_type_id", "quickPackage"],
  ["building", "quickBuilding"],
  ["floor", "quickFloor"],
  ["position", "quickPosition"],
  ["system_name", "quickSystem"],
  ["defect_level", "quickLevel"],
  ["responsible_unit", "quickResponsibleUnit"],
  ["responsible_user_id", "quickResponsible"],
  ["due_date", "quickDueDate"],
];

function readQuickBase() {
  return Object.fromEntries(QUICK_BASE_FIELDS.map(([key, id]) => [key, $(`#${id}`).value]));
}

function readQuickDraft() {
  return { ...readQuickBase(), description: $("#quickDescription").value };
}

function applyQuickBase(values) {
  if (!values) return;
  QUICK_BASE_FIELDS.forEach(([key, id]) => { $(`#${id}`).value = values[key] || ""; });
}

function applyQuickDraft(values) {
  applyQuickBase(values);
  if (values && Object.hasOwn(values, "description")) $("#quickDescription").value = values.description || "";
}

function populateDatalist(id, items) {
  $(`#${id}`).innerHTML = (items || []).map((item) => `<option value="${escapeHtml(item.value)}"></option>`).join("");
}

async function loadQuickEntry() {
  await ensureReferenceData();
  await ensureEfficiencyData();
  const [dictionaries, preferences] = await Promise.all([
    api("/api/dictionaries"),
    api("/api/quick-entry/preferences"),
  ]);
  const activePackages = state.packages.filter((item) => item.active !== 0);
  const activeUsers = state.users.filter((item) => item.active);
  populateSelect($("#quickPackage"), activePackages, "请选择包案");
  populateSelect($("#quickResponsible"), activeUsers, "未分派", "id", "display_name");
  populateDatalist("quickBuildingOptions", dictionaries.items.building);
  populateDatalist("quickFloorOptions", dictionaries.items.floor);
  populateDatalist("quickSystemOptions", dictionaries.items.system);
  populateDatalist("quickResponsibleUnitOptions", dictionaries.items.responsible_unit);
  populateSelect($("#quickProblemTemplate"), dictionaries.items.problem_template, "选择后追加", "value", "value");
  state.quickLastBase = preferences.quick_recent || null;
  if (!state.quickPreferencesLoaded && preferences.quick_draft) applyQuickDraft(preferences.quick_draft);
  state.quickPreferencesLoaded = true;
  $("#copyLastQuickEntry").disabled = !state.quickLastBase;
}

function cancelQuickDraftSave() {
  clearTimeout(state.quickDraftTimer);
  state.quickDraftTimer = null;
  state.quickDraftAbortController?.abort();
  state.quickDraftAbortController = null;
}

function scheduleQuickDraft() {
  if (!state.user || !["admin", "engineer"].includes(state.user.role)) return;
  clearTimeout(state.quickDraftTimer);
  state.quickDraftTimer = setTimeout(async () => {
    state.quickDraftTimer = null;
    // 会话切换可能发生在防抖等待期间，写入前必须再次核验当前身份。
    if (!state.user || !["admin", "engineer"].includes(state.user.role)) return;
    const controller = new AbortController();
    state.quickDraftAbortController = controller;
    try {
      await api("/api/quick-entry/preferences", {
        method: "PUT",
        body: JSON.stringify({ draft: readQuickDraft() }),
        signal: controller.signal,
      });
      $("#quickEntryHint").textContent = "草稿已保存 · Ctrl+Enter 保存 · Ctrl+Shift+Enter 保存并继续";
    } catch (error) {
      if (error.name !== "AbortError") $("#quickEntryHint").textContent = `草稿保存失败：${error.message}`;
    } finally {
      if (state.quickDraftAbortController === controller) state.quickDraftAbortController = null;
    }
  }, 800);
}

function renderQuickPhotos() {
  const container = $("#quickPhotoPreviews");
  container.classList.toggle("hidden", state.quickPhotos.length === 0);
  container.innerHTML = state.quickPhotos.map((item, index) => `
    <article class="quick-photo-preview">
      <img src="${item.preview.url}" alt="缺失照片 ${index + 1} 压缩预览" />
      <div><strong>${escapeHtml(item.file.name)}</strong><small>预览 ${item.preview.width}×${item.preview.height} · ${formatBytes(item.preview.size)}；原图 ${formatBytes(item.file.size)}</small></div>
      <button class="text-button danger-text" type="button" data-remove-quick-photo="${index}">移除</button>
    </article>`).join("");
}

function clearQuickPhotos() {
  state.quickPhotos.forEach((item) => URL.revokeObjectURL(item.preview.url));
  state.quickPhotos = [];
  $("#quickPhoto").value = "";
  renderQuickPhotos();
}

async function makeCompressedPreview(file) {
  const sourceUrl = URL.createObjectURL(file);
  try {
    const image = new Image();
    image.src = sourceUrl;
    await image.decode();
    const scale = Math.min(1, 1280 / Math.max(image.naturalWidth, image.naturalHeight));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
    canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
    const context = canvas.getContext("2d");
    context.fillStyle = "#ffffff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve, reject) => {
      canvas.toBlob((value) => value ? resolve(value) : reject(new Error("无法生成图片预览。")), "image/jpeg", 0.72);
    });
    return { url: URL.createObjectURL(blob), size: blob.size, width: canvas.width, height: canvas.height };
  } finally {
    URL.revokeObjectURL(sourceUrl);
  }
}

async function addQuickPhotos(files) {
  const selected = [...files];
  if (state.quickPhotos.length + selected.length > 10) throw new Error("一次最多选择 10 张照片。");
  if (selected.some((file) => file.size > 10 * 1024 * 1024)) throw new Error("每张原图不能超过 10 MB。");
  for (const file of selected) {
    const preview = await makeCompressedPreview(file);
    state.quickPhotos.push({ file, preview });
    renderQuickPhotos();
  }
  $("#quickPhoto").value = "";
}

function clipboardPhotoFiles(clipboardData) {
  const imageItems = [...(clipboardData?.items || [])].filter((item) => item.kind === "file" && item.type.startsWith("image/"));
  if (!imageItems.length) return [];
  const unsupported = imageItems.filter((item) => !CLIPBOARD_IMAGE_EXTENSIONS.has(item.type));
  if (unsupported.length) throw new Error("剪贴板图片仅支持 PNG、JPG 和 WebP。");
  const now = new Date();
  const pad = (value) => String(value).padStart(2, "0");
  const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
  return imageItems.map((item, index) => {
    const source = item.getAsFile();
    const extension = CLIPBOARD_IMAGE_EXTENSIONS.get(item.type);
    if (!source) throw new Error("无法读取剪贴板图片。");
    return new File([source], `截图-${stamp}-${index + 1}.${extension}`, {
      type: item.type,
      lastModified: Date.now(),
    });
  });
}

async function handleClipboardPhotos(files) {
  if (state.pasteBusy) throw new Error("剪贴板图片正在处理，请稍候。");
  if (!state.user || !["admin", "engineer"].includes(state.user.role)) throw new Error("当前身份不能粘贴图片。");
  if ($('dialog[open]')) throw new Error("请先关闭当前弹窗，再粘贴截图。");
  state.pasteBusy = true;
  try {
    // 先读取剪贴板文件，再切换页面，避免部分WebView2释放临时图片句柄。
    await addQuickPhotos(files);
    if (state.currentView !== "quick") await navigate("quick");
    $("#quickDescription").focus();
    toast(`已粘贴 ${files.length} 张截图，请填写问题描述后保存。`);
  } finally {
    state.pasteBusy = false;
  }
}

function renderQuickDuplicateDialog(items, mode) {
  state.pendingQuickSaveMode = mode;
  $("#quickDuplicateList").innerHTML = items.map((item) => {
    const location = [item.building, item.floor, item.position].filter(Boolean).join(" / ") || "位置未填写";
    const matchLabel = item.match_type === "exact" ? "完全一致" : `相似度 ${item.score}%`;
    return `
      <article class="quick-duplicate-item ${item.match_type === "exact" ? "exact" : ""}">
        <div class="quick-duplicate-head">
          <strong>${defectNumber(item.id)}</strong>
          <span>${statusMarkup(item.status)}</span>
        </div>
        <p>${escapeHtml(display(item.description))}</p>
        <div class="quick-duplicate-meta"><span>${escapeHtml(location)} · ${escapeHtml(display(item.system_name))}</span><small>${escapeHtml(matchLabel)} · ${escapeHtml((item.reasons || []).join(" · "))}</small></div>
      </article>`;
  }).join("");
  if (!$("#quickDuplicateDialog").open) $("#quickDuplicateDialog").showModal();
}

async function saveQuickEntry(mode, bypassDuplicateCheck = false) {
  if (state.quickSaving || state.quickCheckingDuplicates) return false;
  const description = $("#quickDescription").value.trim();
  if (!description) throw new Error("问题描述为必填项。");
  const base = readQuickBase();
  if (!bypassDuplicateCheck) {
    state.quickCheckingDuplicates = true;
    try {
      const duplicateResult = await api("/api/quick-entry/duplicate-check", {
        method: "POST",
        body: JSON.stringify({ ...base, description }),
      });
      if (duplicateResult.items?.length) {
        renderQuickDuplicateDialog(duplicateResult.items, mode);
        return false;
      }
    } finally {
      state.quickCheckingDuplicates = false;
    }
  }
  const form = new FormData();
  Object.entries(base).forEach(([key, value]) => form.append(key, value));
  form.append("description", description);
  state.quickPhotos.forEach((item) => form.append("photos", item.file, item.file.name));
  state.quickSaving = true;
  try {
    const result = await api("/api/quick-entry", { method: "POST", body: form });
    state.quickLastBase = { ...base };
    $("#copyLastQuickEntry").disabled = false;
    toast(`${defectNumber(result.id)} 已新增${result.photo_count ? `，${result.photo_count} 张原图已存档` : ""}。`);
    clearQuickPhotos();
    if (mode === "continue") {
      $("#quickDescription").value = "";
      scheduleQuickDraft();
      $("#quickDescription").focus();
      return true;
    }
    state.highlightDefectIds.add(Number(result.id));
    await navigate("defects");
    return true;
  } finally {
    state.quickSaving = false;
  }
}

function updateBulkBar() {
  const count = state.selectedDefects.size;
  $("#bulkSelectedCount").textContent = count;
  $("#bulkBar").classList.toggle("hidden", Boolean(state.gridEditMode) || !["admin", "engineer"].includes(state.user?.role) || count === 0);
  $("#bulkSelectionHint").textContent = count ? "仅当前页；翻页、筛选或排序后会清除选择" : "分页、筛选或排序后会清除当前选择";
  $("#applyBulkUpdate").disabled = count === 0;
  $("#clearBulkSelection").disabled = count === 0;
  $("#exportReviewTask").disabled = count === 0;
  if ($("#checkDuplicateSelection")) $("#checkDuplicateSelection").disabled = count === 0 || state.user?.role !== "admin";
  if ($("#startBulkVoid")) $("#startBulkVoid").disabled = count === 0 || state.user?.role !== "admin";
  const selectable = state.currentDefectRows.filter((row) => row.record_state === "active" && row.normalized_status !== "已关闭");
  const selectAll = $("#selectAllDefects");
  if (selectAll) {
    selectAll.checked = selectable.length > 0 && selectable.every((row) => state.selectedDefects.has(row.id));
    selectAll.indeterminate = selectable.some((row) => state.selectedDefects.has(row.id)) && !selectAll.checked;
  }
}

async function loadDefects() {
  await ensureReferenceData();
  await ensureEfficiencyData();
  restoreDefectWorkspaceOnce();
  const payload = await api(`/api/defects?${defectQuery().toString()}`);
  // “全选当前页”只对本页有效；翻页、筛选或排序不会把旧页选择带入批量操作。
  if (state.selectionPage !== null && state.selectionPage !== payload.page && state.selectedDefects.size) {
    state.selectedDefects.clear();
    state.selectionAnchorId = null;
    toast("已切换列表页，已清除上一页的选择。", false);
  }
  state.selectionPage = payload.page;
  state.defectTotal = payload.total;
  state.currentDefectRows = payload.items;
  syncGridOriginalRows(payload.items);
  renderDefectTableHead();
  $("#defectTotal").textContent = payload.total;
  renderLedgerFilterSummary(payload.total);
  $("#defectRows").innerHTML = payload.items.length
    ? payload.items.map(renderDefectTableRow).join("")
    : `<tr><td class="empty-cell" colspan="${state.gridEditMode ? 13 : 12}">没有符合条件的记录</td></tr>`;
  const highlightedRows = $$("[data-defect-row-id].row-recently-updated", $("#defectRows"));
  if (highlightedRows.length) {
    setTimeout(() => highlightedRows.forEach((row) => row.classList.remove("row-recently-updated")), 1000);
    state.highlightDefectIds.clear();
  }
  const pages = Math.max(1, Math.ceil(payload.total / payload.page_size));
  $("#pageInfo").textContent = `${payload.page} / ${pages}`;
  $("#prevPage").disabled = payload.page <= 1;
  $("#nextPage").disabled = payload.page >= pages;
  updateBulkBar();
  syncGridEditUi();
  restoreDefectScrollAfterLoad();
}

function emptyDefect() {
  return {
    id: "",
    serial_no: "",
    inspection_date: "",
    inspector: "",
    package_type_id: "",
    building: "",
    floor: "",
    position: "",
    system_name: "",
    defect_level: "",
    description: "",
    measure: "",
    responsible_user_id: "",
    responsible_unit: "",
    due_date: "",
    completion_time: "",
  };
}

function fillDefectForm(item) {
  $("#editDefectId").value = item.id || "";
  $("#editSerialNo").value = item.serial_no || "";
  $("#editInspectionDate").value = item.inspection_date || "";
  $("#editInspector").value = item.inspector || "";
  $("#editPackage").value = item.package_type_id || "";
  $("#editBuilding").value = item.building || "";
  $("#editFloor").value = item.floor || "";
  $("#editPosition").value = item.position || "";
  $("#editSystem").value = item.system_name || "";
  $("#editLevel").value = item.defect_level || "";
  $("#editDescription").value = item.description || "";
  $("#editMeasure").value = item.measure || "";
  $("#editResponsible").value = item.responsible_user_id || "";
  $("#editResponsibleUnit").value = item.responsible_unit || "";
  $("#editContractor").value = item.contractor_name || "";
  $("#editLiaison").value = item.liaison_name || "";
  $("#editRectifier").value = item.rectifier_name || "";
  $("#editSuggestion").value = item.suggestion || "";
  $("#editDueDate").value = item.due_date || "";
  $("#editCompletionTime").value = item.completion_time || "";
  $("#defectDialogTitle").textContent = item.id ? `编辑编号 ${defectNumber(item.id)}` : "新建缺失";
  syncEditNavigation(item.id);
}

function defectFormPayload() {
  return {
    serial_no: $("#editSerialNo").value,
    inspection_date: $("#editInspectionDate").value,
    inspector: $("#editInspector").value,
    package_type_id: $("#editPackage").value,
    building: $("#editBuilding").value,
    floor: $("#editFloor").value,
    position: $("#editPosition").value,
    system_name: $("#editSystem").value,
    defect_level: $("#editLevel").value,
    description: $("#editDescription").value,
    measure: $("#editMeasure").value,
    responsible_user_id: $("#editResponsible").value,
    responsible_unit: $("#editResponsibleUnit").value,
    contractor_name: $("#editContractor").value,
    liaison_name: $("#editLiaison").value,
    rectifier_name: $("#editRectifier").value,
    suggestion: $("#editSuggestion").value,
    due_date: $("#editDueDate").value,
    completion_time: $("#editCompletionTime").value,
  };
}

async function openDefectEditor(item = null, contextIds = []) {
  await ensureReferenceData();
  await ensureEfficiencyData();
  let editableItem = item;
  if (item?.id) {
    // 详情页可能来自总览缓存；编辑前按ID读取完整最新记录，避免空表单或旧值覆盖。
    const latest = await api(`/api/defects/${encodeURIComponent(item.id)}`);
    editableItem = latest.item;
    ensureCurrentSelectOption($("#editPackage"), editableItem.package_type_id, editableItem.package_type_name);
    ensureCurrentSelectOption($("#editResponsible"), editableItem.responsible_user_id, editableItem.responsible_name);
  }
  state.editContextIds = editableItem?.id
    ? (contextIds.length ? contextIds.map(Number) : [Number(editableItem.id)])
    : [];
  fillDefectForm(editableItem || emptyDefect());
  $("#defectDialog").showModal();
}

async function saveDefect(mode = "done") {
  const id = $("#editDefectId").value;
  const payload = defectFormPayload();
  if (!payload.description.trim()) throw new Error("请填写问题描述。");
  const result = await api(id ? `/api/defects/${id}` : "/api/defects", {
    method: id ? "PUT" : "POST",
    body: JSON.stringify(payload),
  });
  const savedId = Number(id || result.id || result.item?.id);
  if (savedId) state.highlightDefectIds.add(savedId);
  if (mode === "next" && id && await loadNextDefectForEdit(Number(id))) {
    toast("当前缺失已保存，已打开下一条。");
    if (state.currentView === "defects") await loadDefects();
    return;
  }
  $("#defectDialog").close();
  toast(id ? "缺失信息已更新。" : "缺失记录已创建。");
  if (state.currentView === "defects") preserveDefectWorkspaceForReturn();
  await navigate(state.currentView === "dashboard" ? "dashboard" : "defects");
}

function summaryValue(value) {
  return String(value ?? "").replace(/\s+/g, " ").trim() || "—";
}

function buildDefectSummary(item) {
  const number = `编号 ${defectNumber(item.id)}`;
  const location = [item.building, item.floor, item.position].filter(Boolean).join(" / ");
  const responsible = [item.responsible_name, item.responsible_unit].filter(Boolean).join(" / ");
  const level = item.defect_level ? `${summaryValue(item.defect_level)}级` : "未定级";
  return [
    `${number}｜${summaryValue(item.normalized_status)}｜${level}`,
    `包案：${summaryValue(item.package_type_name)}`,
    `位置：${summaryValue(location)}`,
    `系统：${summaryValue(item.system_name)}`,
    `问题：${summaryValue(item.description)}`,
    `责任：${summaryValue(responsible)}`,
    `计划完成：${summaryValue(item.due_date)}`,
  ].join("\n");
}

function detailFields(item, closureRecord = null) {
  const isPhotoException = item.normalized_status === "已关闭"
    && closureRecord?.event_type === "无照片例外结案";
  const actorAccount = closureRecord?.username
    ? `${display(closureRecord.user_name)}（${closureRecord.username}）`
    : display(closureRecord?.user_name);
  const actorRole = ROLE_LABELS[closureRecord?.user_role] || closureRecord?.user_role || "";
  const exceptionReason = isPhotoException ? String(closureRecord.note || "").trim() : "";
  const reasonCategory = isPhotoException ? closureRecord.metadata?.reason_category : "";
  return [
    ...(item.record_state !== "active" ? [["记录状态", escapeHtml(recordStateLabel(item.record_state)), true]] : []),
    ["状态", statusMarkup(item.normalized_status), true],
    ["缺失等级", levelMarkup(item.defect_level), true],
    ["包案类型", escapeHtml(display(item.package_type_name)), true],
    ["巡检日期", escapeHtml(display(item.inspection_date)), true],
    ["巡检人", escapeHtml(display(item.inspector)), true],
    ["系统", escapeHtml(display(item.system_name)), true],
    ["位置", escapeHtml([item.building, item.floor, item.position].filter(Boolean).join(" / ") || "—"), true],
    ["责任人 / 单位", escapeHtml([item.responsible_name, item.responsible_unit].filter(Boolean).join(" / ") || "—"), true],
    ...(item.contractor_name ? [["包商", escapeHtml(display(item.contractor_name)), true]] : []),
    ...(item.liaison_name ? [["对接人", escapeHtml(display(item.liaison_name)), true]] : []),
    ...(item.rectifier_name ? [["整改人", escapeHtml(display(item.rectifier_name)), true]] : []),
    ["计划完成", escapeHtml(display(item.due_date)), true],
    ["问题描述", escapeHtml(display(item.description)), false],
    ...(item.suggestion ? [["建议", escapeHtml(display(item.suggestion)), false]] : []),
    ["改善措施", escapeHtml(display(item.measure)), false],
    ...(isPhotoException ? [
      ["关闭方式", "无照片例外结案", true],
      ["原因分类", escapeHtml(display(reasonCategory)), true],
      ["例外结案操作人", escapeHtml([actorAccount, actorRole].filter(Boolean).join(" · ")), true],
      ["例外结案时间", escapeHtml(display(closureRecord.created_at)), true],
      ["结案依据", escapeHtml(display(exceptionReason)), false],
    ] : [["审核备注", escapeHtml(display(item.review_note)), false]]),
  ];
}

function renderTransitionActions(item) {
  const actions = [];
  const role = state.user.role;
  const evidence = item.rectification_evidence || {};
  const canOperate = ["admin", "engineer"].includes(role);
  let blocker = "";
  if (item.record_state !== "active") {
    $("#exceptionClosureReasonField").classList.add("hidden");
    $("#transitionActions").innerHTML = '<span class="empty-cell">非有效记录不能执行整改操作</span>';
    return;
  }
  if (canOperate && ["新增", "整改中"].includes(item.normalized_status)) {
    if (item.normalized_status === "新增") actions.push(["start", "开始整改", "subtle"]);
    if (evidence.can_submit_review) {
      actions.push(["prepare_review", "送入待复查", "primary"]);
    } else {
      blocker = '缺少有效整改照片或整改说明。可上传照片，或先点击“编辑信息”填写整改说明。';
    }
  }
  const hasRectificationPhoto = Number(evidence.valid_rectification_photo_count || 0) > 0;
  const canCloseWithoutPhoto = canOperate && ["新增", "整改中"].includes(item.normalized_status) && !hasRectificationPhoto;
  $("#exceptionClosureReasonField").classList.toggle("hidden", !canCloseWithoutPhoto);
  if (canCloseWithoutPhoto) actions.push(["close_without_photo", "无照片例外结案", "danger"]);
  let blockerAction = "";
  let blockerActionLabel = "";
  if (canOperate && item.normalized_status === "待复查") {
    // 证据失效时不展示必然被服务端拒绝的“复查通过”，必须给出当前角色真正可完成的下一步。
    if (evidence.can_submit_review) {
      actions.push(["approve", "复查通过并结案", "success"]);
    } else if (role === "admin") {
      blocker = "整改证据已缺失或无效。请补充整改照片后再复查通过。";
      blockerAction = "photo";
      blockerActionLabel = "补充整改照片";
    } else {
      blocker = "整改证据已缺失或无效。请填写驳回原因并点击“驳回整改”；记录退回整改中后可补充资料。";
      blockerAction = "note";
      blockerActionLabel = "填写驳回原因";
    }
    actions.push(["reject", "驳回整改", "danger"]);
  }
  if (role === "admin" && item.normalized_status !== "已关闭") actions.push(["force_close", "管理员强制关闭", "danger"]);
  if (role === "admin" && item.normalized_status === "已关闭") actions.push(["reopen", "重新打开", "danger"]);
  const notice = blocker ? `<div class="action-blocker"><span>${escapeHtml(blocker)}</span><button class="text-button" type="button" data-review-blocker-action="${blockerAction}">${blockerActionLabel}</button></div>` : "";
  $("#transitionActions").innerHTML = `${notice}${actions.length ? actions.map(([action, label, style]) => `<button class="button ${style} wide" data-transition="${action}">${label}</button>`).join("") : '<span class="empty-cell">当前状态没有可执行操作</span>'}`;
}

function renderGovernanceActions(item) {
  const container = $("#governanceActions");
  if (state.user.role !== "admin") { container.innerHTML = ""; return; }
  const actions = item.record_state === "active"
    ? [["void", "作废记录", "danger"], ["merge", "软合并到目标", "subtle"]]
    : item.record_state === "void" ? [["restore", "恢复记录", "primary"]] : [["unmerge", "解除合并", "primary"]];
  $("#mergeTargetId").classList.toggle("hidden", item.record_state !== "active");
  container.innerHTML = actions.map(([action, label, style]) => `<button class="button ${style} wide" data-disposition="${action}">${label}</button>`).join("");
}

async function runDisposition(action) {
  const item = state.detail.item;
  const reason = $("#governanceReason").value.trim();
  if (!reason) throw new Error("请填写数据治理原因。");
  const payload = { action, reason };
  if (action === "merge") {
    const targetId = Number($("#mergeTargetId").value.trim().replace(/^DF-/i, ""));
    if (!Number.isInteger(targetId) || targetId <= 0) throw new Error("请输入有效的合并目标ID。");
    payload.target_id = targetId;
  }
  const labels = { void: "作废", restore: "恢复", merge: "合并", unmerge: "解除合并" };
  if (!window.confirm(`确认${labels[action]}编号 ${defectNumber(item.id)}？`)) return;
  await api(`/api/defects/${item.id}/disposition`, { method: "POST", body: JSON.stringify(payload) });
  toast(`${labels[action]}操作已完成。`);
  await openDetail(item.id);
  if (state.currentView === "defects") await loadDefects();
  if (state.currentView === "dashboard") await loadDashboard();
}

function canDeleteAttachment(attachment, item) {
  if (item.normalized_status === "已关闭") return false;
  if (state.user.role === "admin") return true;
  return state.user.role === "engineer"
    && attachment.uploaded_by_user_id === state.user.id
    && ["新增", "整改中"].includes(item.normalized_status);
}

function renderPhotoDialog() {
  const photos = state.detail?.attachments || [];
  const photo = photos[state.photoIndex];
  if (!photo) return;
  $("#photoDialogTitle").textContent = photo.photo_type || "照片预览";
  $("#photoDialogMeta").textContent = [
    photo.original_name,
    photo.uploaded_by_name ? `上传人：${photo.uploaded_by_name}` : "",
    photo.created_at ? `时间：${photo.created_at}` : "",
  ].filter(Boolean).join(" · ");
  $("#photoPreviewImage").src = `/api/attachments/${photo.id}/content`;
  $("#prevPhoto").disabled = photos.length <= 1;
  $("#nextPhoto").disabled = photos.length <= 1;
}

function openPhoto(index) {
  state.photoIndex = index;
  renderPhotoDialog();
  $("#photoDialog").showModal();
}

function movePhoto(step) {
  const photos = state.detail?.attachments || [];
  if (!photos.length) return;
  state.photoIndex = (state.photoIndex + step + photos.length) % photos.length;
  renderPhotoDialog();
}

function photoCardMarkup(attachment, index, item) {
  return `
    <div class="photo-card">
      <button class="photo-open" data-photo-index="${index}" aria-label="查看照片">
        <img src="/api/attachments/${attachment.id}/thumbnail" alt="${escapeHtml(attachment.photo_type)}" loading="lazy" />
      </button>
      <div>
        <small>${escapeHtml(attachment.original_name || "")}</small>
        <small>${escapeHtml([attachment.uploaded_by_name, attachment.created_at].filter(Boolean).join(" · "))}</small>
        ${canDeleteAttachment(attachment, item) ? `<button class="text-button danger-text" data-delete-photo="${attachment.id}">删除</button>` : ""}
      </div>
    </div>`;
}

function renderPhotoGroups(attachments, item) {
  if (!attachments.length) return '<div class="empty-cell">暂无照片</div>';
  const groups = [["缺失照片", "整改前"], ["整改照片", "整改后"], ["复查照片", "历史复查资料"]];
  return `<div class="photo-comparison">${groups.map(([type, label]) => {
    const items = attachments
      .map((attachment, index) => ({ attachment, index }))
      .filter((entry) => entry.attachment.photo_type === type);
    return `<section class="photo-group"><h4>${label}<span>${items.length}</span></h4><div class="photo-grid">${items.length ? items.map((entry) => photoCardMarkup(entry.attachment, entry.index, item)).join("") : '<div class="empty-cell">无</div>'}</div></section>`;
  }).join("")}</div>`;
}

async function openDetail(id) {
  ensureDetailContext(id);
  const payload = await api(`/api/defects/${id}`);
  state.detail = payload;
  const item = payload.item;
  $("#detailTitle").textContent = `${defectNumber(item.id)}`;
  $("#detailSubtitle").textContent = `${display(item.source_file)} · ${display(item.source_sheet)} 第 ${item.source_row || "—"} 行`;
  $("#detailSummary").innerHTML = detailFields(item, payload.closure_record).map(([label, value, compact]) =>
    `<div class="detail-field ${compact ? "" : "wide"}"><span>${label}</span><strong>${value}</strong></div>`
  ).join("");
  populateSelect($("#detailTheme"), state.defectThemes || [], "未归类");
  const theme = item.theme || {};
  $("#detailTheme").value = item.defect_theme_id || (theme.source === "rule_suggestion" ? String(theme.id || "") : "");
  const themeHint = theme.source === "manual" ? "已由工程师确认。" : (theme.source === "rule_suggestion" ? `规则建议：${theme.name}（命中：${(theme.hits || []).join("、")}），请核对后确认。` : "未识别到可靠主题，可保留未归类或人工选择。");
  $("#detailThemeHint").textContent = themeHint;
  populateSelect($("#detailTerm"), state.defectTerms || [], "未归类");
  const term = item.term || {};
  $("#detailTerm").value = item.defect_term_id || (term.source === "rule_suggestion" ? String(term.id || "") : "");
  $("#detailTermHint").textContent = term.source === "manual" ? "已由工程师确认。" : (term.source === "rule_suggestion" ? `规则建议：${term.name}（命中：${(term.hits || []).join("、")}），请核对后确认。` : "未识别到可靠规范词，可保留未归类或人工选择。");
  const differences = payload.field_differences || [];
  $("#detailDifferencesSection").classList.toggle("hidden", differences.length === 0);
  $("#detailBaselineNote").textContent = payload.baseline_kind === "upgrade_snapshot"
    ? "原始资料建立于软件升级时，不代表重新解析了历史源文件。" : "仅显示创建或导入后发生变化的字段。";
  $("#detailDifferences").innerHTML = differences.map((entry) => `
    <div class="difference-row"><strong>${escapeHtml(entry.label)}</strong><span>${escapeHtml(display(entry.original))}</span><b>→</b><span>${escapeHtml(display(entry.current))}</span></div>`).join("");
  const mergedRecords = payload.merged_records || [];
  $("#detailMergedSection").classList.toggle("hidden", mergedRecords.length === 0 && !payload.merged_into);
  $("#detailMergedRecords").innerHTML = payload.merged_into
    ? `<div class="merged-record-row"><span>当前记录已合并到</span><button class="text-button" data-detail-id="${payload.merged_into.id}">${defectNumber(payload.merged_into.id)}</button></div>`
    : mergedRecords.map((entry) => `<div class="merged-record-row"><span>${escapeHtml(entry.source_file)} · ${escapeHtml(entry.source_sheet)} 第 ${entry.source_row} 行</span><button class="text-button" data-detail-id="${entry.id}">${defectNumber(entry.id)}</button></div>`).join("");
  const externalReviews = payload.external_reviews || [];
  $("#detailExternalReviewsSection").classList.toggle("hidden", externalReviews.length === 0);
  $("#detailExternalReviews").innerHTML = externalReviews.map((entry) => `
    <article class="external-review-item">
      <div><strong>${escapeHtml(entry.conclusion)}</strong><span>${escapeHtml(entry.reviewer_name)} · ${escapeHtml(entry.reviewed_at)}</span></div>
      <p>${escapeHtml(display(entry.comment, "无补充意见"))}</p>
      <small>任务 ${escapeHtml(String(entry.task_id || "").slice(0, 8))} · 导入人 ${escapeHtml(display(entry.imported_by_name))} · ${escapeHtml(entry.imported_at)}</small>
    </article>`).join("");
  $("#detailPhotos").innerHTML = renderPhotoGroups(payload.attachments, item);
  $("#detailTimeline").innerHTML = payload.events.length
    ? payload.events.map((event) => {
      const actor = event.username
        ? `${display(event.user_name, "未命名用户")}（${event.username}）`
        : display(event.user_name, "系统");
      const role = ROLE_LABELS[event.user_role] || event.user_role || "";
      const meta = [actor, role, event.created_at].filter(Boolean).join(" · ");
      const noteLabel = event.event_type === "无照片例外结案" ? "结案依据：" : "";
      return `
      <div class="timeline-item">
        <strong>${escapeHtml(event.event_type)}</strong>
        <span>${escapeHtml([event.from_status, event.to_status].filter(Boolean).join(" → "))}${event.note ? ` · ${noteLabel}${escapeHtml(event.note)}` : ""}</span>
        <small>${escapeHtml(meta)}</small>
      </div>`;
    }).join("")
    : '<div class="empty-cell">暂无流程记录</div>';
  $("#editCurrentBtn").classList.toggle("hidden", !["admin", "engineer"].includes(state.user.role) || item.record_state !== "active" || item.normalized_status === "已关闭");
  const canCopyDetail = ["admin", "engineer"].includes(state.user.role);
  $("#copySummaryBtn").classList.toggle("hidden", !canCopyDetail);
  $("#copyCurrentBtn").classList.toggle("hidden", !canCopyDetail);
  const canUploadPhoto = item.record_state === "active" && (state.user.role === "admin" || (
    state.user.role === "engineer" && ["新增", "整改中"].includes(item.normalized_status)
  ));
  $("#photoForm").classList.toggle("hidden", !canUploadPhoto);
  $("#transitionNote").value = "";
  $("#exceptionClosureReason").value = "";
  $("#governanceReason").value = "";
  $("#mergeTargetId").value = "";
  renderTransitionActions(item);
  renderGovernanceActions(item);
  syncDetailNavigation(item.id);
  if (!$("#detailDialog").open) $("#detailDialog").showModal();
}

async function deletePhoto(id) {
  if (!window.confirm("确认删除这张照片？此操作会写入审计日志。")) return;
  await api(`/api/attachments/${id}`, { method: "DELETE" });
  toast("照片已删除。");
  await openDetail(state.detail.item.id);
  if (state.currentView === "defects") await loadDefects();
}

async function runTransition(action) {
  const note = $("#transitionNote").value.trim();
  const reasonCategory = $("#exceptionClosureReason").value;
  const evidence = state.detail?.item?.rectification_evidence || {};
  if (["reject", "force_close", "reopen"].includes(action) && !note) throw new Error("此操作必须填写说明。");
  if (action === "close_without_photo") {
    if (!reasonCategory) throw new Error("请选择无照片结案原因。");
    if (note.length < 5 || note.length > 500) throw new Error("结案依据须填写5—500字。");
    if (!window.confirm(`确认按“${reasonCategory}”无照片结案？该操作和结案依据将永久记录。`)) return;
  }
  await api(`/api/defects/${state.detail.item.id}/transitions`, {
    method: "POST",
    body: JSON.stringify({ action, note, reason_category: reasonCategory }),
  });
  toast(action === "prepare_review" ? "已送入待复查。" : action === "approve" ? "已复查通过并结案。" : "流程状态已更新。");
  await openDetail(state.detail.item.id);
  if (state.currentView === "reviews") await loadReviews();
}

async function uploadPhoto() {
  const files = [...$("#photoFile").files];
  if (!files.length) throw new Error("请选择照片。");
  if (files.length > 10) throw new Error("一次最多上传10张照片。");
  if (files.some((file) => file.size > 10 * 1024 * 1024)) throw new Error("每张照片不能超过 10 MB。");
  const form = new FormData();
  files.forEach((file) => form.append("files", file, file.name));
  form.append("photo_type", $("#photoType").value);
  const result = await api(`/api/defects/${state.detail.item.id}/attachments`, { method: "POST", body: form });
  $("#photoFile").value = "";
  toast(`已上传${result.count}张照片。`);
  await openDetail(state.detail.item.id);
}

function evidenceBadge(evidence) {
  const labels = { photo: "照片证据", text: "文字证据", photo_and_text: "照片＋文字" };
  return evidence?.evidence_type && evidence.evidence_type !== "none"
    ? `<span class="evidence-badge ${escapeHtml(evidence.evidence_type)}">${escapeHtml(labels[evidence.evidence_type] || "整改证据")}</span>`
    : '<span class="evidence-badge none">待补充</span>';
}

function updateEvidenceCandidateSelection() {
  const checkboxes = $$('[data-evidence-candidate]');
  const selected = checkboxes.filter((item) => item.checked);
  const selectAll = $("#selectAllEvidenceCandidates");
  if (selectAll) {
    selectAll.checked = checkboxes.length > 0 && selected.length === checkboxes.length;
    selectAll.indeterminate = selected.length > 0 && selected.length < checkboxes.length;
  }
  $("#submitEvidenceCandidates").disabled = selected.length === 0;
  $("#submitEvidenceCandidates").textContent = selected.length ? `送入待复查（${selected.length}）` : "送入待复查";
}

function renderEvidenceCandidates(payload) {
  const items = payload.items || [];
  state.evidenceCandidates = items;
  $("#evidenceCandidateCount").textContent = payload.total || 0;
  $("#evidenceCandidateRows").innerHTML = items.length ? items.map((row) => `
    <tr><td><input type="checkbox" data-evidence-candidate="${row.id}" aria-label="选择编号 ${defectNumber(row.id)}" /></td>
      <td>${defectNumber(row.id)}</td><td>${escapeHtml([row.building, row.floor, row.position].filter(Boolean).join(" / ") || "—")}</td>
      <td class="cell-description"><div class="cell-description-text">${escapeHtml(display(row.description))}</div></td>
      <td>${evidenceBadge(row.rectification_evidence)}<small>${escapeHtml(row.rectification_evidence?.evidence_summary || "")}</small></td>
      <td><button class="text-button" data-detail-id="${row.id}">查看资料</button></td></tr>`).join("")
    : '<tr><td class="empty-cell" colspan="6">暂无可送复查的历史整改证据。补充资料后会在此显示。</td></tr>';
  updateEvidenceCandidateSelection();
}

async function loadReviews() {
  const [payload, candidatePayload] = await Promise.all([
    api(`/api/reviews?page=${state.reviewPage}&page_size=50`),
    api("/api/reviews/evidence-candidates?page=1&page_size=50"),
  ]);
  renderEvidenceCandidates(candidatePayload);
  state.currentReviewRows = payload.items;
  const pages = Math.max(1, Math.ceil(payload.total / payload.page_size));
  if (state.reviewPage > pages) { state.reviewPage = pages; return loadReviews(); }
  $("#reviewCount").textContent = payload.total;
  $("#reviewNavCount").textContent = payload.total;
  $("#reviewRows").innerHTML = payload.items.length ? payload.items.map((row) => `
      <tr><td>${defectNumber(row.id)}</td><td>${levelMarkup(row.defect_level)}</td>
        <td>${escapeHtml([row.building, row.floor, row.position].filter(Boolean).join(" / ") || "—")}</td>
        <td>${escapeHtml(display(row.system_name))}</td><td class="cell-description"><div class="cell-description-text">${escapeHtml(display(row.description))}</div></td>
        <td>${escapeHtml(display(row.responsible_name))}</td><td><button class="text-button" data-detail-id="${row.id}">查看并复查</button></td></tr>`).join("")
    : '<tr><td class="empty-cell" colspan="7">当前没有待复查记录</td></tr>';
  $("#reviewPageInfo").textContent = `${payload.page} / ${pages}`;
  $("#reviewPrevPage").disabled = payload.page <= 1;
  $("#reviewNextPage").disabled = payload.page >= pages;
}

async function submitEvidenceCandidates() {
  const ids = $$('[data-evidence-candidate]:checked').map((element) => Number(element.dataset.evidenceCandidate)).filter(Number.isInteger);
  if (!ids.length) throw new Error("请先勾选需要送复查的记录。");
  if (!window.confirm(`确认将 ${ids.length} 条历史整改证据送入待复查？提交人不能复查本人送入的记录。`)) return;
  await api("/api/reviews/evidence-candidates/submit", { method: "POST", body: JSON.stringify({ ids }) });
  toast("已送入待复查。");
  await loadReviews();
}

const importPreviewFeature = window.MissingSummaryImportPreview.create({
  $, $$, state, api, toast, escapeHtml, display, runButtonAction, populateSelect, ensureReferenceData,
});
const {
  renderPreview, loadImports, effectiveImportMode, updateImportModeFields, updateImportSelection,
  importIssueActionMarkup, renderImportIssueGroup, activateImportIssueAction,
  renderImportImages, recognitionConfidenceLabel, renderRecognitionEvidence,
  importRowFieldMarkup, openImportRowEditor, refreshImportPreviewRow,
  applyImportRowEdit, captureImportCorrectionDraft, importPhotoAssignmentMarkup,
  importRecordBySource, focusImportElement, jumpToImportRecord, previewPageRows,
  correctionPageRows, renderCorrectionPagination, renderImportPreviewPagination,
  renderMapping, collectImportMapping, saveImportCorrections, previewImport,
  fileExtension, setImportFile, resetFileDragState, showFileDragState,
  handleDroppedFiles, commitImport,
} = importPreviewFeature;
// 保留旧全局入口，兼容既有自动化回归和页面内处理动作。
window.renderPreview = renderPreview;

function activateAdminTab(tabName, moveFocus = false) {
  const allowed = new Set(["accounts", "dictionaries", "rules", "audit", "local-ai"]);
  const selected = allowed.has(tabName) ? tabName : "accounts";
  state.adminTab = selected;
  $$('[data-admin-tab]').forEach((button) => {
    const active = button.dataset.adminTab === selected;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", String(active));
    button.tabIndex = active ? 0 : -1;
    if (active && moveFocus) button.focus();
  });
  $$('[data-admin-panel]').forEach((panel) => {
    panel.classList.toggle("hidden", panel.dataset.adminPanel !== selected);
  });
}

function handleAdminTabKeydown(event) {
  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
  const tabs = $$('[data-admin-tab]');
  const currentIndex = tabs.indexOf(event.target.closest('[data-admin-tab]'));
  if (currentIndex < 0) return;
  event.preventDefault();
  let nextIndex = currentIndex;
  if (event.key === "Home") nextIndex = 0;
  else if (event.key === "End") nextIndex = tabs.length - 1;
  else if (event.key === "ArrowRight") nextIndex = (currentIndex + 1) % tabs.length;
  else nextIndex = (currentIndex - 1 + tabs.length) % tabs.length;
  activateAdminTab(tabs[nextIndex].dataset.adminTab, true);
}

function renderUserList(users) {
  $("#userList").innerHTML = users.map((user) => `
    <div class="list-row">
      <div><strong>${escapeHtml(user.display_name)} · ${escapeHtml(user.username)}</strong><small>${escapeHtml(ROLE_LABELS[user.role] || user.role)} · ${user.active ? "启用" : (user.registration_requested_at ? "待启用" : "停用")}${user.last_login_at ? ` · 最近登录 ${escapeHtml(user.last_login_at)}` : ""}</small></div>
      <div class="row-actions">${user.id !== state.user.id ? `
        <button class="button subtle" data-toggle-user="${user.id}" data-active="${user.active ? "1" : "0"}">${user.active ? "停用" : (user.registration_requested_at ? "审核并启用" : "启用")}</button>
        <button class="button danger" data-delete-user="${user.id}">删除</button>
      ` : '<span class="muted-text">当前账号</span>'}</div>
    </div>`).join("");
}

function renderPackages(items) {
  $("#packageList").innerHTML = items.map((item) => `
    <div class="list-row">
      <div class="package-edit">
        <input value="${escapeHtml(item.name)}" data-package-input="${item.id}" />
        <small>${item.active ? "启用" : "停用"}</small>
      </div>
      <div class="row-actions">
        <button class="button subtle" data-save-package="${item.id}">保存</button>
        <button class="button subtle" data-toggle-package="${item.id}" data-active="${item.active ? "1" : "0"}">${item.active ? "停用" : "启用"}</button>
        <button class="button danger" data-delete-package="${item.id}">删除</button>
      </div>
    </div>`).join("");
}

function renderDefectThemes(items) {
  const host = $("#defectThemeList");
  if (!host) return;
  host.innerHTML = items.length ? items.map((item) => `
    <div class="list-row defect-theme-row">
      <div class="package-edit"><strong>${escapeHtml(item.name)}</strong><small>${item.active ? "启用" : "停用"} · 规则词：${escapeHtml((item.keywords || []).join("、") || "—")}</small></div>
      <div class="row-actions"><button class="button subtle" type="button" data-edit-theme="${item.id}">编辑</button><button class="button subtle" type="button" data-toggle-theme="${item.id}" data-theme-active="${item.active ? "1" : "0"}">${item.active ? "停用" : "启用"}</button><button class="button danger" type="button" data-delete-theme="${item.id}">删除</button></div>
    </div>`).join("") : '<div class="empty-cell">暂无缺失主题</div>';
}

function renderDefectTerms(items) {
  const host = $("#defectTermList");
  if (!host) return;
  host.innerHTML = items.length ? items.map((item) => `
    <div class="list-row defect-theme-row">
      <div class="package-edit"><strong>${escapeHtml(item.name)}</strong><small>${escapeHtml(item.theme_name || "未归属主题")} · ${item.active ? "启用" : "停用"} · 同义词：${escapeHtml((item.aliases || []).join("、") || "—")}</small></div>
      <div class="row-actions"><button class="button subtle" type="button" data-toggle-term="${item.id}" data-term-active="${item.active ? "1" : "0"}">${item.active ? "停用" : "启用"}</button><button class="button danger" type="button" data-delete-term="${item.id}">删除</button></div>
    </div>`).join("") : '<div class="empty-cell">暂无规范缺失词</div>';
}

function renderImportTemplates(items) {
  const host = $("#importTemplateList");
  if (!host) return;
  host.innerHTML = items.length ? items.map((item) => `
    <div class="list-row defect-theme-row">
      <div class="package-edit"><strong>${escapeHtml(item.name)} V${item.version}</strong><small>${item.active ? "启用" : "停用"} · ${escapeHtml(item.file_name)} · ${item.sheet_count || 0} 个工作表</small></div>
      <div class="row-actions"><button class="button subtle" type="button" data-download-template="${item.id}">下载空白样表</button><button class="button subtle" type="button" data-toggle-template="${item.id}" data-template-active="${item.active ? "1" : "0"}">${item.active ? "停用" : "启用"}</button></div>
    </div>`).join("") : '<div class="empty-cell">暂无导入样表</div>';
}

function renderDictionaries(payload) {
  state.dictionaries = payload;
  const rows = Object.entries(payload.items).flatMap(([category, items]) =>
    items.map((item) => ({ ...item, category, categoryLabel: payload.categories[category] || category }))
  );
  $("#dictionaryList").innerHTML = rows.length ? rows.map((item) => `
    <div class="list-row">
      <div class="package-edit">
        <small>${escapeHtml(item.categoryLabel)} · ${item.active ? "启用" : "停用"}</small>
        <input value="${escapeHtml(item.value)}" data-dictionary-input="${item.id}" maxlength="200" />
      </div>
      <div class="row-actions">
        <button class="button subtle" data-save-dictionary="${item.id}" data-category="${escapeHtml(item.category)}">保存</button>
        <button class="button subtle" data-toggle-dictionary="${item.id}" data-active="${item.active ? "1" : "0"}">${item.active ? "停用" : "启用"}</button>
        <button class="button danger" data-delete-dictionary="${item.id}">删除</button>
      </div>
    </div>`).join("") : '<div class="empty-cell">暂无现场字典</div>';
}

function renderBackups(items) {
  $("#backupList").innerHTML = items.length
    ? items.map((item) => `
      <div class="list-row">
        <div><strong>${escapeHtml(item.name)}</strong><small>${formatBytes(item.size)} · ${escapeHtml(item.modified_at)}</small></div>
        <div class="row-actions"><a class="button subtle" href="/api/backups/${encodeURIComponent(item.name)}/download">下载</a><button class="button danger" data-restore-backup="${escapeHtml(item.name)}">恢复</button></div>
      </div>`).join("")
    : '<div class="empty-cell">暂无备份</div>';
}

function renderAudit(items) {
  $("#auditList").innerHTML = items.length
    ? items.map((item) => {
      const actor = item.username
        ? `${display(item.user_name, "未命名用户")}（${item.username}）`
        : display(item.user_name, "系统");
      const role = ROLE_LABELS[item.user_role] || item.user_role || "";
      return `
      <div class="audit-row">
        <span>${escapeHtml(item.created_at)}</span>
        <strong>${escapeHtml([actor, role].filter(Boolean).join(" · "))}</strong>
        <strong>${escapeHtml(item.action)} · ${escapeHtml(item.entity_type)}</strong>
        <span>${escapeHtml(item.detail || `对象 ${item.entity_id || "—"}`)}</span>
      </div>`;
    }).join("")
    : '<div class="empty-cell">暂无审计记录</div>';
}

function updateLocalAiFields() {
  const adapter = $("#localAiAdapter").value;
  const authType = $("#localAiAuthType").value;
  $("#localAiModelField").classList.toggle("hidden", adapter !== "openai_compatible");
  $("#localAiTokenEnvField").classList.toggle("hidden", authType === "none");
  $("#localAiHeaderField").classList.toggle("hidden", authType !== "api_key");
  $("#testLocalAi").disabled = $("#localAiEnabled").value !== "1";
}

function renderLocalAiSettings(settings) {
  $("#localAiEnabled").value = settings.enabled ? "1" : "0";
  $("#localAiAdapter").value = settings.adapter || "openai_compatible";
  $("#localAiEndpoint").value = settings.endpoint || "";
  $("#localAiModel").value = settings.model || "";
  $("#localAiAuthType").value = settings.auth_type || "none";
  $("#localAiTokenEnv").value = settings.token_env_var || "MISSING_SUMMARY_LOCAL_AI_TOKEN";
  $("#localAiHeader").value = settings.api_key_header || "X-API-Key";
  $("#localAiTimeout").value = settings.timeout_seconds || 10;
  $("#localAiVerifyTls").value = settings.verify_tls === false ? "0" : "1";
  const tokenState = settings.auth_type === "none" ? "无需令牌" : (settings.token_available ? "令牌环境变量已就绪" : "令牌环境变量未设置");
  $("#localAiStatus").textContent = settings.enabled ? `已启用 · ${tokenState}` : `已关闭 · ${tokenState}`;
  updateLocalAiFields();
}

function localAiFormPayload() {
  return {
    enabled: $("#localAiEnabled").value === "1",
    adapter: $("#localAiAdapter").value,
    endpoint: $("#localAiEndpoint").value.trim(),
    model: $("#localAiModel").value.trim(),
    auth_type: $("#localAiAuthType").value,
    token_env_var: $("#localAiTokenEnv").value.trim(),
    api_key_header: $("#localAiHeader").value.trim(),
    timeout_seconds: Number($("#localAiTimeout").value || 10),
    verify_tls: $("#localAiVerifyTls").value === "1",
  };
}
async function loadAdmin() {
  await ensureEfficiencyData();
  renderEfficiencyRules();
  const [users, packages, dictionaries, themes, terms, templates, audit, localAi, authentication] = await Promise.all([
    api("/api/admin/users"),
    api("/api/package-types"),
    api("/api/dictionaries?include_inactive=1"),
    api("/api/admin/defect-themes"),
    api("/api/admin/defect-terms"),
    api("/api/admin/import-templates"),
    api("/api/audit-logs?limit=100"),
    api("/api/admin/local-ai"),
    api("/api/admin/authentication"),
  ]);
  state.users = users.items;
  state.packages = packages.items;
  state.adminThemes = themes.items || [];
  state.adminTerms = terms.items || [];
  state.adminTemplates = templates.items || [];
  const dictionaryCount = Object.values(dictionaries.items || {}).reduce((total, items) => total + items.length, 0);
  $("#adminUsersBadge").textContent = users.items.length;
  $("#adminDictionariesBadge").textContent = packages.items.length + dictionaryCount + themes.items.length + terms.items.length + templates.items.length;
  $("#adminAuditBadge").textContent = audit.items.length;
  renderUserList(users.items);
  renderPackages(packages.items);
  renderDefectThemes(themes.items || []);
  renderDefectTerms(terms.items || []);
  renderImportTemplates(templates.items || []);
  populateSelect($("#defectTermTheme"), state.adminThemes.filter((item) => item.active !== 0), "选择主题");
  renderDictionaries(dictionaries);
  renderAudit(audit.items);
  renderLocalAiSettings(localAi);
  $("#enterpriseAuthStatus").textContent = authentication.label || "统一认证：未配置（后续由 IT 对接）";
  activateAdminTab(state.adminTab);
}

async function loadSystemTools() {
  const tools = await api("/api/system-tools");
  $("#toolVersion").textContent = `v${tools.version}`;
  $("#toolAuthor").textContent = `作者：${tools.author} · AI 协作：${tools.ai_collaborator}`;
  renderBuildInfo();
  $("#toolListenAddress").textContent = tools.listen_address;
  $("#toolDefectCount").textContent = `${tools.defect_count} 条`;
  $("#toolPhotoCount").textContent = `${tools.photo_count} 张照片`;
  $("#toolLatestBackup").textContent = tools.latest_backup_at || "尚无备份";
  $("#toolLatestBackupName").textContent = tools.latest_backup_name || "";
  $("#toolProgramPath").textContent = tools.program_directory;
  $("#toolProgramLocation").textContent = tools.program_location.label;
  $("#toolDataLocation").textContent = tools.data_location.label;
  $("#toolDatabasePath").textContent = tools.database_path;
  $("#toolDataPath").textContent = tools.data_directory;
  $("#toolBackupPath").textContent = tools.backup_directory;
  $("#maintenanceThumbnailCount").textContent = `${tools.thumbnail_count} 张`;
  $("#maintenanceThumbnailSize").textContent = formatBytes(tools.thumbnail_bytes);
  renderDiagnostics(tools.diagnostics);
}

function renderDiagnostics(diagnostics) {
  const labels = { ok: "正常", warning: "注意", pending: "待验证", error: "异常" };
  const checks = diagnostics.checks || [];
  const severity = { error: 0, warning: 1, pending: 2 };
  const alerts = checks
    .filter((item) => ["warning", "error", "pending"].includes(item.status))
    .sort((left, right) => (severity[left.status] ?? 9) - (severity[right.status] ?? 9));
  const healthyCount = checks.filter((item) => item.status === "ok").length;
  $("#toolHealth").classList.remove("warning", "error");
  if (diagnostics.status === "error") $("#toolHealth").classList.add("error");
  else if (diagnostics.status !== "ok") $("#toolHealth").classList.add("warning");
  $("#toolHealthLabel").textContent = diagnostics.status === "ok" ? "运行正常" : `${alerts.length} 项需处理`;
  $("#diagnosticsCheckedAt").textContent = `最近检查：${diagnostics.checked_at}`;
  $("#diagnosticsSummary").textContent = alerts.length
    ? `查看全部检查项 · ${alerts.length} 项需处理，${healthyCount} 项正常`
    : `全部 ${healthyCount} 项检查正常`;
  $("#diagnosticDisclosure").open = alerts.length > 0;
  $("#diagnosticChecks").innerHTML = checks.map((item) => `
    <article class="diagnostic-item ${escapeHtml(item.status)}">
      <i></i>
      <div><strong>${escapeHtml(item.label)}</strong><span>${escapeHtml(item.detail)}</span></div>
      <b>${escapeHtml(labels[item.status] || item.status)}</b>
    </article>`).join("");
  $("#toolAlerts").classList.toggle("hidden", alerts.length === 0);
  $("#toolAlerts").innerHTML = alerts.map((item) =>
    `<div class="${escapeHtml(item.status)}"><strong>${escapeHtml(item.label)}</strong><span>${escapeHtml(item.detail)}</span></div>`
  ).join("");
  const runtime = checks.find((item) => item.key === "runtime_state");
  $("#maintenanceRuntimeStatus").textContent = runtime?.label || "—";
  $("#maintenanceRuntimeDetail").textContent = runtime?.detail || "";
}

async function runDatabaseMaintenance() {
  const result = await api("/api/system-tools/database-maintenance", {
    method: "POST",
    body: JSON.stringify({}),
  });
  $("#maintenanceDatabaseStatus").textContent = result.ok ? "数据库正常" : "数据库异常";
  $("#maintenanceDatabaseDetail").textContent = `检查 ${result.quick_check} · ${result.duration_ms} ms · ${formatBytes(result.database_bytes)}`;
  toast("数据库检查、WAL维护和统计更新已完成。");
}

function renderMaintenanceScan(result) {
  state.maintenanceScan = result;
  const issueCount = result.missing_attachment_records
    + result.orphan_original_files
    + result.stale_thumbnails
    + result.stale_staging_files;
  $("#maintenanceIssueCount").textContent = issueCount ? `${issueCount} 项` : "未发现问题";
  const items = [
    ["附件记录缺少原图", result.missing_attachment_records],
    ["孤立原图文件", result.orphan_original_files],
    ["失效缩略图", result.stale_thumbnails],
    ["过期暂存文件", result.stale_staging_files],
  ];
  $("#maintenanceResults").innerHTML = items.map(([label, count]) => `
    <div class="${count ? "warning" : "ok"}"><span>${escapeHtml(label)}</span><strong>${count}</strong></div>
  `).join("");
  $("#maintenanceResults").classList.remove("hidden");
  $("#maintenanceActions").classList.toggle("hidden", issueCount === 0);
}

async function runFullSystemCheck() {
  // 一次刷新运行诊断并扫描附件、缩略图和暂存目录，普通使用者不必区分两套检查。
  await loadSystemTools();
  const result = await api("/api/system-tools/maintenance-scan");
  renderMaintenanceScan(result);
  toast("完整检查完成，未修改任何文件。");
}
async function repairLocalStorageNow() {
  const confirmation = window.prompt("修复前会自动备份。\n请输入“确认修复”：");
  if (confirmation !== "确认修复") return;
  const result = await api("/api/system-tools/repair-storage", {
    method: "POST",
    body: JSON.stringify({ confirmation }),
  });
  renderMaintenanceScan(result.after);
  toast(`修复完成，安全备份：${result.backup}`);
  await loadSystemTools();
}

async function openSystemDirectory(target) {
  const result = await api(`/api/system-tools/open-${target}-dir`, {
    method: "POST",
    body: JSON.stringify({}),
  });
  toast(`已打开：${result.path}`);
}

async function createToolBackup() {
  const result = await api("/api/backups", { method: "POST", body: JSON.stringify({}) });
  toast(`备份已生成：${result.name}`);
  await loadSystemTools();
}

async function createMigrationPackage() {
  const result = await api("/api/system-tools/migration-package", {
    method: "POST",
    body: JSON.stringify({}),
  });
  toast(`迁移包已生成：${result.name}`);
  window.location.href = result.download_url;
  await loadSystemTools();
}

function openMigrationRestore() {
  state.migrationPreview = null;
  $("#migrationPreviewForm").reset();
  $("#migrationPreview").classList.add("hidden");
  $("#migrationPreviewWarnings").classList.add("hidden");
  $("#migrationConfirmation").classList.add("hidden");
  $("#migrationConfirmationText").value = "";
  $$(".restore-step").forEach((element, index) => element.classList.toggle("active", index === 0));
  $("#migrationRestoreDialog").showModal();
}

async function previewMigrationPackage() {
  const file = $("#migrationFile").files[0];
  if (!file) throw new Error("请选择迁移包 ZIP。");
  const form = new FormData();
  form.append("file", file, file.name);
  const result = await api("/api/system-tools/migration-preview", { method: "POST", body: form });
  state.migrationPreview = result;
  $("#migrationPreviewName").textContent = result.file_name;
  $("#migrationPreviewTime").textContent = result.created_at || "—";
  $("#migrationPreviewDefects").textContent = result.defect_count;
  $("#migrationPreviewUsers").textContent = result.user_count;
  $("#migrationPreviewPhotos").textContent = result.photo_count;
  $("#migrationPreviewVersion").textContent = result.source_app_version || "旧版迁移包";
  $("#migrationPreviewSchema").textContent = `${result.source_schema_version} → ${result.target_schema_version}`;
  $("#migrationPreviewFiles").textContent = result.file_count;
  $("#migrationPreviewSize").textContent = formatBytes(result.file_size);
  $("#migrationPreviewHash").textContent = result.package_sha256;
  const warnings = Array.isArray(result.warnings) ? result.warnings : [];
  $("#migrationPreviewWarnings").textContent = warnings.join(" ");
  $("#migrationPreviewWarnings").classList.toggle("hidden", warnings.length === 0);
  $("#migrationPreview").classList.remove("hidden");
  $("#migrationConfirmation").classList.remove("hidden");
  $$(".restore-step").forEach((element, index) => element.classList.toggle("active", index <= 1));
}

async function restoreMigrationPackage() {
  if (!state.migrationPreview) throw new Error("请先上传并校验迁移包。");
  const confirmation = $("#migrationConfirmationText").value.trim();
  if (confirmation !== "确认恢复") throw new Error("请输入“确认恢复”。");
  $$(".restore-step").forEach((element) => element.classList.add("active"));
  const result = await api("/api/system-tools/migration-restore", {
    method: "POST",
    body: JSON.stringify({
      preview_token: state.migrationPreview.preview_token,
      confirmation,
    }),
  });
  window.alert(`恢复完成。恢复前安全备份：${result.safety_backup}\n请重新启动软件。`);
  window.location.reload();
}

async function createBackupNow() {
  const result = await api("/api/backups", { method: "POST", body: JSON.stringify({}) });
  toast(`备份已生成：${result.name}`);
  await loadAdmin();
}

async function restoreBackup(name) {
  const confirmation = window.prompt(`恢复 ${name} 将覆盖当前数据库和附件。\n请输入“恢复备份”确认：`);
  if (confirmation !== "恢复备份") return;
  const result = await api(`/api/backups/${encodeURIComponent(name)}/restore`, {
    method: "POST",
    body: JSON.stringify({ confirmation }),
  });
  window.alert(`恢复完成。恢复前安全备份：${result.safety_backup}\n软件需要重新启动。`);
  window.location.reload();
}


async function exportSelectedReviewTask() {
  if (!state.selectedDefects.size) throw new Error("请先选择需要审核的缺失记录。");
  const result = await api("/api/review-exchange/export-task", {
    method: "POST",
    body: JSON.stringify({ ids: [...state.selectedDefects] }),
  });
  window.location.href = result.download_url;
  toast(`审核任务包已生成：${result.name}`);
}

async function loadReviewExchange() {
  const payload = await api("/api/review-exchange/tasks");
  const tasks = payload.items || [];
  $("#reviewTaskCount").textContent = `${tasks.length} 个任务`;
  $("#reviewTaskRows").innerHTML = tasks.length
    ? tasks.map((task) => `
      <tr>
        <td><code>${escapeHtml(String(task.task_id || "").slice(0, 8))}</code></td>
        <td>${escapeHtml(display(task.created_by))}</td>
        <td>${Number(task.record_count || 0)}</td>
        <td>${Number(task.reviewed_count || 0)}</td>
        <td>${escapeHtml(display(task.created_at))}</td>
        <td><button class="text-button" data-review-task="${escapeHtml(task.task_id)}">打开</button></td>
      </tr>`).join("")
    : '<tr><td class="empty-cell" colspan="6">尚未导入审核任务包</td></tr>';
  if (state.exchangeTaskId && tasks.some((task) => task.task_id === state.exchangeTaskId)) {
    await openReviewTask(state.exchangeTaskId);
  } else {
    state.exchangeTaskId = null;
    $("#reviewTaskItemsPanel").classList.add("hidden");
  }
}

async function openReviewTask(taskId) {
  const payload = await api(`/api/review-exchange/tasks/${taskId}`);
  state.exchangeTaskId = taskId;
  $("#reviewTaskItemsPanel").classList.remove("hidden");
  $("#reviewTaskTitle").textContent = `任务 ${taskId.slice(0, 8)}`;
  $("#reviewTaskMeta").textContent = `${payload.items.length} 条 · 创建人 ${display(payload.meta.created_by)} · ${display(payload.meta.created_at)}`;
  $("#reviewTaskItemRows").innerHTML = payload.items.length
    ? payload.items.map((item) => `
      <tr>
        <td>${defectNumber(item.source_defect_id)}</td>
        <td>${levelMarkup(item.defect_level)}</td>
        <td>${escapeHtml([item.building, item.floor, item.position].filter(Boolean).join(" / ") || "—")}</td>
        <td>${escapeHtml(display(item.system_name))}</td>
        <td class="cell-description"><div class="cell-description-text">${escapeHtml(display(item.description))}</div></td>
        <td>${Number(item.attachment_count || 0)}</td>
        <td>${item.conclusion ? `<strong>${escapeHtml(item.conclusion)}</strong><small>${escapeHtml(display(item.reviewer_name))}</small>` : "未审核"}</td>
        <td><button class="text-button" data-review-task-item="${item.source_defect_id}" data-task-id="${taskId}">审核</button></td>
      </tr>`).join("")
    : '<tr><td class="empty-cell" colspan="8">任务中没有记录</td></tr>';
}

async function openReviewTaskItem(taskId, defectId) {
  const payload = await api(`/api/review-exchange/tasks/${taskId}/items/${defectId}`);
  const item = payload.item;
  state.exchangeTaskId = taskId;
  state.exchangeItemId = Number(defectId);
  $("#reviewTaskItemTitle").textContent = `审核编号 ${defectNumber(defectId)}`;
  $("#reviewTaskItemSubtitle").textContent = `${display(item.source_file)} · ${display(item.source_sheet)} 第 ${item.source_row || "—"} 行`;
  const summary = [
    ["状态", item.normalized_status], ["等级", item.defect_level], ["包案类型", item.package_type],
    ["位置", [item.building, item.floor, item.position].filter(Boolean).join(" / ")],
    ["系统", item.system_name], ["责任人 / 单位", [item.responsible_name, item.responsible_unit].filter(Boolean).join(" / ")],
    ["问题描述", item.description], ["改善措施", item.measure],
  ];
  $("#reviewTaskItemSummary").innerHTML = summary.map(([label, value], index) => `
    <div class="detail-field ${index >= 6 ? "wide" : ""}"><span>${label}</span><strong>${escapeHtml(display(value))}</strong></div>`).join("");
  $("#reviewTaskPhotos").innerHTML = payload.attachments.length
    ? payload.attachments.map((photo) => `
      <figure><img src="/api/review-exchange/tasks/${taskId}/attachments/${photo.id}" alt="${escapeHtml(photo.photo_type)}" loading="lazy" /><figcaption>${escapeHtml(photo.photo_type)} · ${escapeHtml(photo.original_name)}</figcaption></figure>`).join("")
    : '<div class="empty-cell">暂无照片</div>';
  $("#reviewTaskConclusion").value = item.conclusion || "";
  $("#reviewTaskComment").value = item.comment || "";
  $("#reviewTaskDate").value = item.reviewed_at || new Intl.DateTimeFormat("sv-SE").format(new Date());
  $("#reviewTaskDialog").showModal();
}

async function saveReviewTaskItem() {
  const conclusion = $("#reviewTaskConclusion").value;
  const comment = $("#reviewTaskComment").value.trim();
  if (!conclusion) throw new Error("请选择审核结论。");
  if (conclusion === "需修改" && !comment) throw new Error("结论为“需修改”时必须填写审核意见。");
  await api(`/api/review-exchange/tasks/${state.exchangeTaskId}/items/${state.exchangeItemId}`, {
    method: "PUT",
    body: JSON.stringify({ conclusion, comment, reviewed_at: $("#reviewTaskDate").value }),
  });
  $("#reviewTaskDialog").close();
  toast("审核意见已保存。");
  await openReviewTask(state.exchangeTaskId);
}

async function importReviewTaskFile(file) {
  if (!file) return;
  const form = new FormData();
  form.append("file", file, file.name);
  const result = await api("/api/review-exchange/import-task", { method: "POST", body: form });
  $("#reviewTaskFile").value = "";
  toast(result.already_exists ? "该审核任务已存在。" : `已导入 ${result.record_count} 条审核任务记录。`);
  state.exchangeTaskId = result.task_id;
  await loadReviewExchange();
}

async function previewReviewResultFile(file) {
  if (!file) return;
  const form = new FormData();
  form.append("file", file, file.name);
  const result = await api("/api/review-exchange/result-preview", { method: "POST", body: form });
  state.reviewResultPreview = result;
  $("#reviewResultFile").value = "";
  $("#reviewResultPreviewPanel").classList.remove("hidden");
  $("#reviewResultSummary").textContent = `可导入 ${result.matched_count} 条 · 已存在 ${result.unchanged_count} 条 · 冲突 ${result.conflict_count} 条`;
  $("#commitReviewResult").disabled = result.matched_count === 0;
  const labels = { matched: "可以导入", update: "更新结果", unchanged: "已导入", conflict: "版本冲突", missing: "记录不存在", inactive: "记录无效" };
  $("#reviewResultRows").innerHTML = result.items.map((item) => `
    <tr>
      <td>${defectNumber(item.source_defect_id)}</td>
      <td>${escapeHtml(item.conclusion)}</td>
      <td>${escapeHtml(item.reviewer_name)} · ${escapeHtml(item.reviewed_at)}</td>
      <td class="cell-description"><div class="cell-description-text">${escapeHtml(display(item.description))}</div></td>
      <td><strong>${escapeHtml(labels[item.match_status] || item.message)}</strong><small>${escapeHtml(item.message)}</small></td>
    </tr>`).join("");
}

async function commitReviewResult() {
  if (!state.reviewResultPreview) throw new Error("请先导入并预览审核结果包。");
  const result = await api("/api/review-exchange/result-commit", {
    method: "POST",
    body: JSON.stringify({ preview_token: state.reviewResultPreview.preview_token }),
  });
  state.reviewResultPreview = null;
  $("#reviewResultPreviewPanel").classList.add("hidden");
  toast(`审核结果已导入：新增 ${result.imported}，更新 ${result.updated}，未变 ${result.unchanged}，冲突 ${result.conflicts}。`);
  if (state.currentView === "defects") await loadDefects();
}

function exportCurrentReviewResult() {
  if (!state.exchangeTaskId) throw new Error("请先打开审核任务。");
  window.location.href = `/api/review-exchange/tasks/${state.exchangeTaskId}/result`;
}
async function exportExcel() {
  window.location.href = `/api/exports/excel?${defectQuery().toString()}`;
}

async function exportPhotos() {
  window.location.href = `/api/exports/photos?${defectQuery().toString()}`;
}

function bulkUpdatePayload() {
  const payload = { ids: [...state.selectedDefects] };
  if ($("#bulkPackage").value) payload.package_type_id = $("#bulkPackage").value;
  if ($("#bulkResponsible").value) payload.responsible_user_id = $("#bulkResponsible").value;
  if ($("#bulkResponsibleUnit").value.trim()) payload.responsible_unit = $("#bulkResponsibleUnit").value.trim();
  if ($("#bulkDueDate").value) payload.due_date = $("#bulkDueDate").value;
  if (Object.keys(payload).length === 1) throw new Error("请选择至少一个要批量修改的字段。");
  return payload;
}

function renderBulkUpdatePreview(result, payload) {
  state.pendingBulkUpdate = { ...payload, expected_versions: result.expected_versions };
  $("#bulkPreviewFields").innerHTML = result.fields.map((field) =>
    `<div><span>${escapeHtml(field.label)}</span><strong>${escapeHtml(display(field.value))}</strong></div>`
  ).join("");
  $("#bulkPreviewSelected").textContent = result.selected;
  $("#bulkPreviewEligible").textContent = result.eligible;
  $("#bulkPreviewUnchanged").textContent = result.unchanged;
  const skipped = result.skipped_closed + result.skipped_inactive + result.missing;
  $("#bulkPreviewSkipped").textContent = skipped;
  const reasons = [];
  if (result.skipped_closed) reasons.push(`已关闭 ${result.skipped_closed} 条`);
  if (result.skipped_inactive) reasons.push(`作废或合并 ${result.skipped_inactive} 条`);
  if (result.missing) reasons.push(`已不存在 ${result.missing} 条`);
  if (result.unchanged) reasons.push(`值未变化 ${result.unchanged} 条`);
  $("#bulkPreviewNotice").textContent = reasons.length ? `不会写入：${reasons.join("；")}。` : "全部选中记录可以修改。";
  $("#confirmBulkUpdate").disabled = result.eligible === 0;
  $("#bulkPreviewDialog").showModal();
}

async function applyBulkUpdate() {
  const payload = bulkUpdatePayload();
  const preview = await api("/api/defects/bulk-preview", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  renderBulkUpdatePreview(preview, payload);
}

async function commitBulkUpdate() {
  if (!state.pendingBulkUpdate) throw new Error("批量预览已失效，请重新检查。");
  const button = $("#confirmBulkUpdate");
  button.disabled = true;
  try {
    const result = await api("/api/defects/bulk-update", {
      method: "POST",
      body: JSON.stringify(state.pendingBulkUpdate),
    });
    const skipped = result.skipped_closed + result.skipped_inactive + result.missing;
    state.selectedDefects.forEach((id) => state.highlightDefectIds.add(id));
    state.selectedDefects.clear();
    $("#bulkPackage").value = "";
    $("#bulkResponsible").value = "";
    $("#bulkResponsibleUnit").value = "";
    $("#bulkDueDate").value = "";
    // 列表刷新完成后再关闭预览，避免用户在旧表格上继续勾选并形成竞态。
    await loadDefects();
    $("#bulkPreviewDialog").close();
    state.pendingBulkUpdate = null;
    toast(`统一修改完成：更新 ${result.updated} 条，未变化 ${result.unchanged} 条，跳过 ${skipped} 条。`);
  } finally {
    button.disabled = false;
  }
}

function selectedDefectIds() {
  return [...state.selectedDefects].map(Number).filter((value) => Number.isInteger(value) && value > 0);
}

function syncDuplicateVoidButton() {
  const selected = new Set($$('[data-duplicate-void-choice]').map((select) => Number(select.value)).filter(Boolean));
  $("#prepareDuplicateVoid").disabled = selected.size === 0;
  $("#prepareDuplicateVoid").textContent = selected.size ? `核对后作废 ${selected.size} 项` : "核对后作废所选项";
}

function duplicateRecordLabel(item) {
  const location = [item.building, item.floor, item.position, item.system_name].filter(Boolean).join(" / ") || "位置未填写";
  return `<strong>${defectNumber(item.id)}</strong><span>${escapeHtml(item.inspection_date || "未填巡检时间")} · ${escapeHtml(location)}</span><small>${escapeHtml(display(item.description))}</small>`;
}

function renderDuplicateReview(result) {
  const pairs = result.pairs || [];
  $("#duplicateReviewMeta").textContent = pairs.length
    ? `已从所选 ${result.selected} 条中找到 ${pairs.length} 组候选；评分只用于人工核对。`
    : `所选 ${result.selected} 条未发现符合保守规则的重复候选。`;
  $("#duplicateReviewNotice").textContent = result.truncated
    ? "候选超过 100 组，当前仅显示评分较高的前 100 组。请保留正确记录，再选择需要作废的重复项。"
    : "评分依据：巡检时间、问题描述、栋号、楼层、位置、系统和包案。请保留正确记录，再选择需要作废的重复项。";
  $("#duplicateReviewRows").innerHTML = pairs.length ? pairs.map((pair, index) => {
    const left = pair.left || {}; const right = pair.right || {};
    const options = [
      '<option value="">不作废，继续保留</option>',
      `<option value="${left.id}">作废 ${defectNumber(left.id)}</option>`,
      `<option value="${right.id}">作废 ${defectNumber(right.id)}</option>`,
    ].join("");
    return `<tr data-duplicate-pair="${index}"><td><strong>${escapeHtml(pair.confidence || "需人工确认")} · ${escapeHtml(String(pair.score || 0))} 分</strong><small>${escapeHtml((pair.factors || []).join("；") || "字段相似")}</small></td><td>${duplicateRecordLabel(left)}</td><td>${duplicateRecordLabel(right)}</td><td><select data-duplicate-void-choice>${options}</select></td></tr>`;
  }).join("") : '<tr><td class="empty-cell" colspan="4">没有需要处理的重复候选。</td></tr>';
  syncDuplicateVoidButton();
  $("#duplicateReviewDialog").showModal();
}

async function checkSelectedDuplicates() {
  const ids = selectedDefectIds();
  if (!ids.length) throw new Error("请先选择需要核对的记录。")
  const result = await api("/api/defects/duplicate-check", { method: "POST", body: JSON.stringify({ ids }) });
  renderDuplicateReview(result);
}

function syncBulkVoidConfirmation() {
  const ready = Boolean(state.pendingBulkVoid?.expected_versions) && $("#bulkVoidConfirmText").value.trim() === "作废";
  $("#confirmBulkVoid").disabled = !ready;
}

function renderBulkVoidPreview(result, payload) {
  state.pendingBulkVoid = { ...payload, expected_versions: result.expected_versions };
  $("#bulkVoidSelected").textContent = result.selected;
  $("#bulkVoidEligible").textContent = result.eligible;
  $("#bulkVoidInactive").textContent = result.already_inactive;
  $("#bulkVoidMissing").textContent = result.missing;
  const notices = [];
  if (result.already_inactive) notices.push(`已作废或合并 ${result.already_inactive} 条`);
  if (result.missing) notices.push(`记录不存在 ${result.missing} 条`);
  $("#bulkVoidNotice").textContent = result.eligible
    ? `将作废 ${result.eligible} 条有效记录。作废后默认台账不再显示；照片、审计和原始记录保留，可由管理员恢复。${notices.length ? ` 跳过：${notices.join("；")}。` : ""}`
    : `没有可作废的有效记录。${notices.join("；")}`;
  $("#bulkVoidConfirmText").value = "";
  syncBulkVoidConfirmation();
  $("#bulkVoidDialog").showModal();
}

async function prepareBulkVoid(ids = selectedDefectIds()) {
  if (!ids.length) throw new Error("请先选择需要删除的记录。")
  const result = await api("/api/defects/bulk-void-preview", { method: "POST", body: JSON.stringify({ ids }) });
  renderBulkVoidPreview(result, { ids });
}

async function commitBulkVoid() {
  if (!state.pendingBulkVoid) throw new Error("批量删除预览已失效，请重新核对。")
  if ($("#bulkVoidConfirmText").value.trim() !== "作废") throw new Error("请输入“作废”后再确认。")
  const button = $("#confirmBulkVoid");
  button.disabled = true;
  try {
    const result = await api("/api/defects/bulk-void", {
      method: "POST",
      body: JSON.stringify({ ...state.pendingBulkVoid, confirmation: "作废" }),
    });
    state.selectedDefects.clear();
    state.selectionAnchorId = null;
    state.selectionPage = null;
    state.pendingBulkVoid = null;
    $("#bulkVoidDialog").close();
    $("#duplicateReviewDialog").close();
    await loadDefects();
    toast(`已作废 ${result.voided} 条记录；可在记录状态“全部”中恢复。`);
  } finally {
    button.disabled = false;
  }
}

document.addEventListener("click", async (event) => {
  const nav = event.target.closest("[data-view]");
  const go = event.target.closest("[data-go-view]");
  const detail = event.target.closest("[data-detail-id]");
  const transition = event.target.closest("[data-transition]");
  const disposition = event.target.closest("[data-disposition]");
  const quick = event.target.closest("[data-quick-filter]");
  const clearLedgerFilterButton = event.target.closest("[data-clear-ledger-filter]");
  const dashboardDrill = event.target.closest("[data-dashboard-drill-key]");
  const savePackage = event.target.closest("[data-save-package]");
  const togglePackage = event.target.closest("[data-toggle-package]");
  const deletePackage = event.target.closest("[data-delete-package]");
  const saveDictionary = event.target.closest("[data-save-dictionary]");
  const toggleDictionary = event.target.closest("[data-toggle-dictionary]");
  const deleteDictionary = event.target.closest("[data-delete-dictionary]");
  const removeQuickPhoto = event.target.closest("[data-remove-quick-photo]");
  const toggleUser = event.target.closest("[data-toggle-user]");
  const deleteUser = event.target.closest("[data-delete-user]");
  const photoOpen = event.target.closest("[data-photo-index]");
  const deletePhotoButton = event.target.closest("[data-delete-photo]");
  const restore = event.target.closest("[data-restore-backup]");
  const reviewTask = event.target.closest("[data-review-task]");
  const reviewTaskItem = event.target.closest("[data-review-task-item]");
  const dashboardFilter = event.target.closest("[data-dashboard-filter]");


  try {
    if (nav) await navigate(nav.dataset.view);
    if (go) await navigate(go.dataset.goView);
    if (dashboardFilter) await openDashboardFilter(dashboardFilter.dataset.dashboardFilter);
    if (clearLedgerFilterButton) {
      await clearLedgerFilter(clearLedgerFilterButton.dataset.clearLedgerFilter);
      return;
    }

    if (detail) {
      prepareDetailContext(Number(detail.dataset.detailId));
      saveDefectWorkspace();
      await openDetail(Number(detail.dataset.detailId));
    }
    if (transition) {
      await runButtonAction(transition, {
        busyLabel: "正在更新",
        successLabel: "已更新",
      }, () => runTransition(transition.dataset.transition));
    }
    if (disposition) await runDisposition(disposition.dataset.disposition);
    if (dashboardDrill) {
    await openDashboardDrill(dashboardDrill.dataset.dashboardDrillKey, dashboardDrill.dataset.dashboardDrillValue);
    return;
  }
  if (quick) {
      $$(".filter-chip").forEach((item) => item.classList.toggle("active", item === quick));
      state.defectPage = 1;
      await loadDefects();
    }
    if (savePackage) {
      const id = savePackage.dataset.savePackage;
      const name = $(`[data-package-input="${id}"]`).value.trim();
      const current = state.packages.find((item) => String(item.id) === id);
      await api(`/api/package-types/${id}`, { method: "PUT", body: JSON.stringify({ name, active: current.active !== 0 }) });
      toast("包案名称已保存。");
      await loadAdmin();
    }
    if (togglePackage) {
      const id = togglePackage.dataset.togglePackage;
      const active = togglePackage.dataset.active !== "1";
      const current = state.packages.find((item) => String(item.id) === id);
      await api(`/api/package-types/${id}`, { method: "PUT", body: JSON.stringify({ name: current.name, active }) });
      toast(active ? "包案类型已启用。" : "包案类型已停用。");
      await loadAdmin();
    }
    if (deletePackage) {
      if (!window.confirm("确认删除该包案类型？如已有历史记录，系统会自动改为停用。")) return;
      const result = await api(`/api/package-types/${deletePackage.dataset.deletePackage}`, { method: "DELETE" });
      toast(result.mode === "deleted" ? "包案类型已删除。" : "包案类型已有历史记录，已改为停用。");
      await loadAdmin();
    }
    if (saveDictionary) {
      const id = saveDictionary.dataset.saveDictionary;
      const value = $(`[data-dictionary-input="${id}"]`).value.trim();
      const current = Object.values(state.dictionaries.items).flat().find((item) => String(item.id) === id);
      await api(`/api/admin/dictionaries/${id}`, {
        method: "PUT",
        body: JSON.stringify({ category: saveDictionary.dataset.category, value, active: current.active !== 0, sort_order: current.sort_order }),
      });
      toast("现场字典已保存。");
      await loadAdmin();
    }
    if (toggleDictionary) {
      const id = toggleDictionary.dataset.toggleDictionary;
      const current = Object.values(state.dictionaries.items).flat().find((item) => String(item.id) === id);
      const active = toggleDictionary.dataset.active !== "1";
      await api(`/api/admin/dictionaries/${id}`, {
        method: "PUT",
        body: JSON.stringify({ category: current.category, value: current.value, active, sort_order: current.sort_order }),
      });
      toast(active ? "字典项已启用。" : "字典项已停用。");
      await loadAdmin();
    }
    if (deleteDictionary) {
      if (!window.confirm("确认删除该现场字典项？已有台账文字不会受影响。")) return;
      await api(`/api/admin/dictionaries/${deleteDictionary.dataset.deleteDictionary}`, { method: "DELETE" });
      toast("现场字典项已删除。");
      await loadAdmin();
    }
    if (removeQuickPhoto) {
      const index = Number(removeQuickPhoto.dataset.removeQuickPhoto);
      const [removed] = state.quickPhotos.splice(index, 1);
      if (removed) URL.revokeObjectURL(removed.preview.url);
      renderQuickPhotos();
    }
    if (toggleUser) {
      const id = toggleUser.dataset.toggleUser;
      const active = toggleUser.dataset.active !== "1";
      const current = state.users.find((item) => String(item.id) === id);
      await api(`/api/admin/users/${id}`, {
        method: "PUT",
        body: JSON.stringify({ display_name: current.display_name, role: current.role, active }),
      });
      toast(active ? "用户已启用。" : "用户已停用。");
      await loadAdmin();
    }
    if (deleteUser) {
      if (!window.confirm("确认删除该用户？如已有业务记录，系统会自动改为停用。")) return;
      const result = await api(`/api/admin/users/${deleteUser.dataset.deleteUser}`, { method: "DELETE" });
      toast(result.mode === "deleted" ? "用户已删除。" : "用户已有业务记录，已改为停用。");
      await loadAdmin();
    }
    if (photoOpen) openPhoto(Number(photoOpen.dataset.photoIndex));
    if (deletePhotoButton) await deletePhoto(Number(deletePhotoButton.dataset.deletePhoto));
    if (restore) await restoreBackup(restore.dataset.restoreBackup);
    if (reviewTask) await openReviewTask(reviewTask.dataset.reviewTask);
    if (reviewTaskItem) await openReviewTaskItem(reviewTaskItem.dataset.taskId, Number(reviewTaskItem.dataset.reviewTaskItem));
  } catch (error) {
    toast(error.message, true);
  }
});

$("#adminTabs").addEventListener("click", (event) => {
  const tab = event.target.closest("[data-admin-tab]");
  if (tab) activateAdminTab(tab.dataset.adminTab);
});
$("#adminTabs").addEventListener("keydown", handleAdminTabKeydown);
$("#localAiAdapter").addEventListener("change", updateLocalAiFields);
$("#localAiAuthType").addEventListener("change", updateLocalAiFields);
$("#localAiEnabled").addEventListener("change", updateLocalAiFields);
$("#localAiForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const settings = await api("/api/admin/local-ai", { method: "PUT", body: JSON.stringify(localAiFormPayload()) });
    renderLocalAiSettings(settings);
    toast("本地AI配置已保存。");
  } catch (error) {
    toast(error.message, true);
  }
});
$("#testLocalAi").addEventListener("click", async (event) => {
  try {
    const result = await runButtonAction(event.currentTarget, { busyLabel: "正在测试", successLabel: "连接正常" }, () =>
      api("/api/admin/local-ai/test", { method: "POST", body: "{}" })
    );
    $("#localAiStatus").textContent = `连接正常 · ${result.latency_ms} ms · ${result.response_preview}`;
  } catch (error) {
    $("#localAiStatus").textContent = `连接失败 · ${error.message}`;
    toast(error.message, true);
  }
});

$$("[data-auth-mode]").forEach((button) => button.addEventListener("click", () => {
  setAuthMode(button.dataset.authMode);
  if (state.authMode === "account") $("#authUsername").focus();
}));

$("#authForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  // 新一次登录尝试开始前清除旧错误，避免用户误认为是本次的反馈。
  closeToast();
  try {
    const setup = event.currentTarget.dataset.setup === "1";
    const username = $("#authUsername").value.trim();
    const password = $("#authPassword").value;
    if (setup) {
      if (password !== $("#authPasswordConfirm").value) throw new Error("两次输入的密码不一致。");
      await api("/api/setup", {
        method: "POST",
        body: JSON.stringify({ username, display_name: $("#authDisplayName").value.trim() || username, password }),
      });
      $("#authPassword").value = "";
      if (state.meta?.local_auto_admin) {
        toast("管理员已创建。");
        await initialize();
        return;
      }
      toast("管理员已创建，请登录。");
      showAuth(false);
      return;
    }
    const result = state.authMode === "guest"
      ? await api("/api/auth/guest", { method: "POST", body: JSON.stringify({}) })
      : await api("/api/auth/login", {
          method: "POST",
          body: JSON.stringify({ username, password, login_mode: "account" }),
        });
    state.user = result.user;
    state.csrf = result.csrf_token;
    showApplication();
  } catch (error) {
    toast(error.message, true);
  }
});

$("#openRegistration").addEventListener("click", () => {
  $("#registrationForm").reset();
  $("#registrationDialog").showModal();
  $("#registrationUsername").focus();
});
$("#closeRegistration").addEventListener("click", () => $("#registrationDialog").close());
$("#cancelRegistration").addEventListener("click", () => $("#registrationDialog").close());
$("#registrationForm").addEventListener("submit", (event) => {
  event.preventDefault();
  const button = event.submitter || $("#submitRegistration");
  runButtonAction(button, { busyLabel: "正在提交", successLabel: "已提交" }, async () => {
    const username = $("#registrationUsername").value.trim();
    const displayName = $("#registrationDisplayName").value.trim();
    const password = $("#registrationPassword").value;
    if (password !== $("#registrationPasswordConfirm").value) throw new Error("两次输入的密码不一致。");
    await api("/api/auth/register", {
      method: "POST",
      body: JSON.stringify({ username, display_name: displayName, password }),
    });
    $("#registrationDialog").close();
    setAuthMode("account");
    $("#authUsername").value = username;
    $("#authPassword").value = "";
    $("#authPassword").focus();
    toast("注册申请已提交，请等待管理员启用账号。");
  }).catch((error) => toast(error.message, true));
});

$("#accountMenuButton").addEventListener("click", toggleAccountMenu);
$("#accountMenuButton").addEventListener("keydown", (event) => {
  if (["Enter", " ", "ArrowDown"].includes(event.key)) {
    event.preventDefault();
    openAccountMenu("first");
  } else if (event.key === "ArrowUp") {
    event.preventDefault();
    openAccountMenu("last");
  }
});

$("#accountMenu").addEventListener("keydown", (event) => {
  const items = accountMenuItems();
  const index = items.indexOf(document.activeElement);
  if (event.key === "Escape") {
    event.preventDefault();
    closeAccountMenu(true);
  } else if (["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) {
    event.preventDefault();
    let next = 0;
    if (event.key === "End") next = items.length - 1;
    else if (event.key === "ArrowDown") next = (index + 1 + items.length) % items.length;
    else if (event.key === "ArrowUp") next = (index - 1 + items.length) % items.length;
    items[next]?.focus();
  } else if (event.key === "Tab") {
    setTimeout(() => {
      if (!$("#accountControl").contains(document.activeElement)) closeAccountMenu();
    });
  }
});

$("#changePasswordMenuItem").addEventListener("click", openChangePasswordDialog);
$("#accountLogoutMenuItem").addEventListener("click", logoutCurrentUser);
$("#accountLoginMenuItem").addEventListener("click", logoutCurrentUser);
$("#returnAutoAdmin").addEventListener("click", async () => {
  localStorage.removeItem("missing_summary_manual_login");
  state.authMode = "account";
  await initialize();
});
$("#closeChangePassword").addEventListener("click", closeChangePasswordDialog);
$("#cancelChangePassword").addEventListener("click", closeChangePasswordDialog);

$("#changePasswordForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const currentPassword = $("#currentPassword").value;
  const newPassword = $("#newPassword").value;
  if (newPassword !== $("#confirmNewPassword").value) {
    toast("两次输入的新密码不一致。", true);
    $("#confirmNewPassword").focus();
    return;
  }
  const submit = $("#submitChangePassword");
  submit.disabled = true;
  try {
    const result = await api("/api/auth/change-password", {
      method: "POST",
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
    closeChangePasswordDialog();
    toast(`密码已修改${result.revoked_sessions ? `，其他 ${result.revoked_sessions} 个会话已退出` : ""}。`);
  } catch (error) {
    $("#currentPassword").value = "";
    $("#currentPassword").focus();
    toast(error.message, true);
  } finally {
    submit.disabled = false;
  }
});

document.addEventListener("click", (event) => {
  if (!$("#accountMenu").classList.contains("hidden") && !$("#accountControl").contains(event.target)) {
    closeAccountMenu();
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !$("#accountMenu").classList.contains("hidden")) {
    event.preventDefault();
    closeAccountMenu(true);
  }
});

$("#toastClose").addEventListener("click", closeToast);
$("#exportExcel").addEventListener("click", exportExcel);
$("#exportPhotos").addEventListener("click", exportPhotos);
$("#quickEntryForm").addEventListener("submit", (event) => {
  event.preventDefault();
  const button = event.submitter || $('#quickEntryForm [data-save-mode="done"]');
  const mode = button?.dataset.saveMode || "done";
  runButtonAction(button, {
    busyLabel: "正在检查并保存",
    successLabel: mode === "continue" ? "已保存，继续新增" : "已保存",
  }, () => saveQuickEntry(mode)).catch((error) => toast(error.message, true));
});

function closeQuickDuplicateDialog() {
  state.pendingQuickSaveMode = "";
  $("#quickDuplicateDialog").close();
  $("#quickDescription").focus();
}

$("#closeQuickDuplicate").addEventListener("click", closeQuickDuplicateDialog);
$("#cancelQuickDuplicate").addEventListener("click", closeQuickDuplicateDialog);
$("#quickDuplicateDialog").addEventListener("close", () => { state.pendingQuickSaveMode = ""; });
$("#confirmQuickDuplicate").addEventListener("click", (event) => {
  const mode = state.pendingQuickSaveMode || "done";
  runButtonAction(event.currentTarget, {
    busyLabel: "正在保存",
    successLabel: "已保存",
  }, async () => {
    const result = await saveQuickEntry(mode, true);
    if (result !== false) {
      state.pendingQuickSaveMode = "";
      $("#quickDuplicateDialog").close();
    }
    return result;
  }).catch((error) => toast(error.message, true));
});

$("#copyLastQuickEntry").addEventListener("click", () => {
  applyQuickBase(state.quickLastBase);
  scheduleQuickDraft();
  $("#quickDescription").focus();
  toast("已复制上一条基础信息。");
});
$("#quickPhoto").addEventListener("change", (event) => {
  addQuickPhotos(event.target.files).catch((error) => toast(error.message, true));
});
$("#quickProblemTemplate").addEventListener("change", (event) => {
  const template = event.target.value;
  const current = $("#quickDescription").value.trim();
  if (template && !current.includes(template)) {
    $("#quickDescription").value = current ? `${current}\n${template}` : template;
  }
  scheduleQuickDraft();
  $("#quickDescription").focus();
});
$("#quickEntryForm").addEventListener("input", scheduleQuickDraft);
$("#quickEntryForm").addEventListener("change", scheduleQuickDraft);
$("#openDataDirectory").addEventListener("click", () => openSystemDirectory("data").catch((error) => toast(error.message, true)));
$("#openBackupDirectory").addEventListener("click", () => openSystemDirectory("backup").catch((error) => toast(error.message, true)));
$("#toolCreateBackup").addEventListener("click", (event) => {
  runButtonAction(event.currentTarget, {
    busyLabel: "正在备份",
    successLabel: "备份完成",
  }, createToolBackup).catch((error) => toast(error.message, true));
});
$("#toolMigrationPackage").addEventListener("click", (event) => {
  runButtonAction(event.currentTarget, {
    busyLabel: "正在生成迁移包",
    successLabel: "迁移包已生成",
  }, createMigrationPackage).catch((error) => toast(error.message, true));
});
$("#exportITReview").addEventListener("click", () => { window.location.href = "/api/system-tools/it-review"; });
$("#exportDiagnostics").addEventListener("click", () => { window.location.href = "/api/system-tools/diagnostics-export"; });
$("#runDatabaseMaintenance").addEventListener("click", (event) => {
  runButtonAction(event.currentTarget, {
    busyLabel: "正在维护",
    successLabel: "维护完成",
  }, runDatabaseMaintenance).catch((error) => toast(error.message, true));
});
$("#runFullSystemCheck").addEventListener("click", (event) => {
  runButtonAction(event.currentTarget, {
    busyLabel: "正在检查",
    successLabel: "检查完成",
  }, runFullSystemCheck).catch((error) => toast(error.message, true));
});
$("#repairLocalStorage").addEventListener("click", (event) => {
  runButtonAction(event.currentTarget, {
    busyLabel: "正在备份并修复",
    successLabel: "修复完成",
  }, repairLocalStorageNow).catch((error) => toast(error.message, true));
});
$("#openMigrationRestore").addEventListener("click", openMigrationRestore);
$("#closeMigrationRestore").addEventListener("click", () => $("#migrationRestoreDialog").close());
$("#migrationPreviewForm").addEventListener("submit", (event) => {
  event.preventDefault();
  runButtonAction(event.submitter, {
    busyLabel: "正在校验",
    successLabel: "校验完成",
  }, previewMigrationPackage).catch((error) => toast(error.message, true));
});
$("#confirmMigrationRestore").addEventListener("click", (event) => {
  runButtonAction(event.currentTarget, {
    busyLabel: "正在备份并恢复",
    successLabel: "恢复完成",
  }, restoreMigrationPackage).catch((error) => toast(error.message, true));
});
$("#applyBulkUpdate").addEventListener("click", (event) => {
  runButtonAction(event.currentTarget, {
    busyLabel: "正在检查",
  }, applyBulkUpdate).catch((error) => toast(error.message, true));
});
$("#cancelBulkUpdate").addEventListener("click", () => { state.pendingBulkUpdate = null; $("#bulkPreviewDialog").close(); });
$("#closeBulkPreview").addEventListener("click", () => { state.pendingBulkUpdate = null; $("#bulkPreviewDialog").close(); });
$("#confirmBulkUpdate").addEventListener("click", (event) => {
  runButtonAction(event.currentTarget, {
    busyLabel: "正在保存",
    successLabel: "已统一修改",
  }, commitBulkUpdate).catch((error) => toast(error.message, true));
});
$("#checkDuplicateSelection").addEventListener("click", (event) => {
  runButtonAction(event.currentTarget, { busyLabel: "正在核对" }, checkSelectedDuplicates).catch((error) => toast(error.message, true));
});
$("#startBulkVoid").addEventListener("click", (event) => {
  runButtonAction(event.currentTarget, { busyLabel: "正在核对" }, prepareBulkVoid).catch((error) => toast(error.message, true));
});
$("#duplicateReviewRows").addEventListener("change", syncDuplicateVoidButton);
$("#prepareDuplicateVoid").addEventListener("click", (event) => {
  const ids = [...new Set($$('[data-duplicate-void-choice]').map((select) => Number(select.value)).filter(Boolean))];
  runButtonAction(event.currentTarget, { busyLabel: "正在核对" }, () => prepareBulkVoid(ids)).catch((error) => toast(error.message, true));
});
$("#closeDuplicateReview").addEventListener("click", () => $("#duplicateReviewDialog").close());
$("#cancelDuplicateReview").addEventListener("click", () => $("#duplicateReviewDialog").close());
$("#bulkVoidConfirmText").addEventListener("input", syncBulkVoidConfirmation);
$("#closeBulkVoid").addEventListener("click", () => { state.pendingBulkVoid = null; $("#bulkVoidDialog").close(); });
$("#cancelBulkVoid").addEventListener("click", () => { state.pendingBulkVoid = null; $("#bulkVoidDialog").close(); });
$("#confirmBulkVoid").addEventListener("click", (event) => {
  runButtonAction(event.currentTarget, { busyLabel: "正在作废", successLabel: "已作废" }, commitBulkVoid).catch((error) => toast(error.message, true));
});
$("#exportReviewTask").addEventListener("click", () => exportSelectedReviewTask().catch((error) => toast(error.message, true)));
$("#reviewTaskFile").addEventListener("change", (event) => {
  importReviewTaskFile(event.target.files[0]).catch((error) => toast(error.message, true));
});
$("#reviewResultFile").addEventListener("change", (event) => {
  previewReviewResultFile(event.target.files[0]).catch((error) => toast(error.message, true));
});
$("#exportReviewResult").addEventListener("click", () => {
  try { exportCurrentReviewResult(); } catch (error) { toast(error.message, true); }
});
$("#commitReviewResult").addEventListener("click", () => commitReviewResult().catch((error) => toast(error.message, true)));
$("#reviewTaskForm").addEventListener("submit", (event) => {
  event.preventDefault();
  saveReviewTaskItem().catch((error) => toast(error.message, true));
});
$("#clearBulkSelection").addEventListener("click", async () => {
  state.selectedDefects.clear();
  state.selectionAnchorId = null;
  await loadDefects();
});
$("#defectTableHead").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-defect-sort]");
  if (!button || state.gridEditMode) return;
  const key = button.dataset.defectSort;
  state.defectSortDirection = state.defectSortBy === key && state.defectSortDirection === "asc" ? "desc" : "asc";
  state.defectSortBy = key;
  state.defectPage = 1;
  state.selectedDefects.clear();
  state.selectionAnchorId = null;
  state.selectionPage = null;
  await loadDefects();
});
$("#defectTableHead").addEventListener("change", async (event) => {
  if (event.target.id !== "selectAllDefects") return;
  const checked = event.target.checked;
  state.selectionAnchorId = null;
  state.selectionPage = state.defectPage;
  state.currentDefectRows
    .filter((row) => row.record_state === "active" && row.normalized_status !== "已关闭")
    .forEach((row) => checked ? state.selectedDefects.add(row.id) : state.selectedDefects.delete(row.id));
  await loadDefects();
});
$("#defectRows").addEventListener("change", (event) => {
  const checkbox = event.target.closest("[data-select-defect]");
  if (!checkbox) return;
  const id = Number(checkbox.dataset.selectDefect);
  state.selectionPage = state.defectPage;
  if (checkbox.checked) state.selectedDefects.add(id);
  else state.selectedDefects.delete(id);
  checkbox.closest("tr")?.classList.toggle("row-selected", checkbox.checked);
  updateBulkBar();
});
$("#dashboardFilterForm").addEventListener("submit", (event) => {
  event.preventDefault();
  loadDashboard().catch((error) => toast(error.message, true));
});
$("#dashboardFilterForm").addEventListener("click", (event) => {
  const closeButton = event.target.closest("[data-close-multi-filter]");
  if (closeButton) {
    closeButton.closest("details")?.removeAttribute("open");
    return;
  }
  const summary = event.target.closest("details > summary");
  if (!summary) return;
  const current = summary.parentElement;
  $$("details[open]", $("#dashboardFilterForm")).forEach((details) => {
    if (details !== current) details.removeAttribute("open");
  });
});$("#dashboardFilterForm").addEventListener("change", (event) => {
  const allKey = event.target.dataset.dashboardFilterAll;
  if (allKey) {
    $$(`[data-dashboard-filter-key="${allKey}"]`, $("#dashboardFilterForm")).forEach((input) => { input.checked = false; });
    event.target.checked = true;
  }
  if (allKey || event.target.matches("[data-dashboard-filter-key]")) updateDashboardFilterLabels();
});
$("#resetDashboardFilters").addEventListener("click", () => {
  resetDashboardFilters();
  loadDashboard().catch((error) => toast(error.message, true));
});$("#copyAnalysisBrief").addEventListener("click", (event) => {
  runButtonAction(event.currentTarget, { busyLabel: "正在复制", successLabel: "已复制" }, copyAnalysisBrief).catch((error) => toast(error.message, true));
});$("#exportWeeklyReviewPpt").addEventListener("click", exportWeeklyReviewPpt);
$$("[data-dashboard-scope]").forEach((button) => {
  button.addEventListener("click", () => {
    if (button.dataset.dashboardScope === "custom") {
      openDashboardCustomRange();
      return;
    }
    setDashboardScope(button.dataset.dashboardScope);
  });
});
$("#applyDashboardCustomRange").addEventListener("click", () => {
  try { applyDashboardCustomRange(); } catch (error) { toast(error.message, true); }
});
["#trendWindow", "#trendGranularity"].forEach((selector) => {
  $(selector).addEventListener("change", () => {
    if (state.currentView === "dashboard") loadDashboard().catch((error) => toast(error.message, true));
  });
});
$("#applyFilters").addEventListener("click", () => applyLedgerFilters().catch((error) => toast(error.message, true)));
$("#clearFilters").addEventListener("click", async () => {
  resetLedgerFilters();
  state.defectPage = 1;
  state.selectedDefects.clear();
  state.selectionAnchorId = null;
  state.selectionPage = null;
  await loadDefects();
});
$("#filterKeyword").addEventListener("keydown", (event) => {
  if (event.key !== "Enter") return;
  event.preventDefault();
  applyLedgerFilters().catch((error) => toast(error.message, true));
});
$("#prevPage").addEventListener("click", async () => { state.defectPage = Math.max(1, state.defectPage - 1); await loadDefects(); });
$("#nextPage").addEventListener("click", async () => { state.defectPage += 1; await loadDefects(); });
$("#reviewPrevPage").addEventListener("click", async () => { state.reviewPage = Math.max(1, state.reviewPage - 1); await loadReviews(); });
$("#reviewNextPage").addEventListener("click", async () => { state.reviewPage += 1; await loadReviews(); });
$("#submitEvidenceCandidates").addEventListener("click", (event) => {
    runButtonAction(event.currentTarget, { busyLabel: "正在送复查", successLabel: "已送复查" }, submitEvidenceCandidates).catch((error) => toast(error.message, true));
  });
  $("#selectAllEvidenceCandidates").addEventListener("change", (event) => {
    $$('[data-evidence-candidate]').forEach((checkbox) => { checkbox.checked = event.target.checked; });
    updateEvidenceCandidateSelection();
  });
  $("#evidenceCandidateRows").addEventListener("change", (event) => {
    if (event.target.matches("[data-evidence-candidate]")) updateEvidenceCandidateSelection();
  });
  $("#transitionActions").addEventListener("click", (event) => {
  const blocker = event.target.closest("[data-review-blocker-action]");
  if (!blocker) return;
  const target = blocker.dataset.reviewBlockerAction === "note" ? $("#transitionNote") : $("#photoFile");
  target?.scrollIntoView({ behavior: "smooth", block: "center" });
  target?.focus();
});
$$("[data-copy-build-info]").forEach((button) => button.addEventListener("click", () => writeClipboardText(buildInfoText()).then(() => toast("版本与构建信息已复制，可发送给 IT。"), (error) => toast(error.message, true))));
// 表单弹窗的关闭按钮必须显式关闭，避免被保存提交逻辑拦截。
document.addEventListener("click", (event) => {
  const closeButton = event.target.closest("[data-dialog-close]");
  if (!closeButton) return;
  const dialog = closeButton.closest("dialog");
  if (dialog?.open) dialog.close();
});
$("#newDefectBtn").addEventListener("click", () => openDefectEditor().catch((error) => toast(error.message, true)));
$("#defectForm").addEventListener("submit", (event) => {
  event.preventDefault();
  const button = event.submitter || $("#saveDefectBtn");
  const mode = button?.dataset.saveMode || "done";
  runButtonAction(button, {
    busyLabel: "正在保存",
    successLabel: "已保存",
  }, () => saveDefect(mode)).catch((error) => toast(error.message, true));
});
$("#closeDetail").addEventListener("click", () => $("#detailDialog").close());
$("#editCurrentBtn").addEventListener("click", async () => {
  const item = state.detail.item;
  try {
    await openDefectEditor(item, state.detailContextIds);
    $("#detailDialog").close();
  } catch (error) {
    // 完整记录读取失败时保留详情窗口，不能退化为空白编辑表单。
    toast(error.message, true);
  }
});
$("#copySummaryBtn").addEventListener("click", async () => {
  if (!state.detail?.item) return;
  await writeClipboardText(buildDefectSummary(state.detail.item));
  toast("缺失摘要已复制。");
});
$("#copyCurrentBtn").addEventListener("click", async () => {
  const item = state.detail.item;
  $("#detailDialog").close();
  await navigate("quick");
  applyQuickDraft({
    package_type_id: item.package_type_id,
    building: item.building,
    floor: item.floor,
    position: item.position,
    system_name: item.system_name,
    description: item.description,
    defect_level: item.defect_level,
    responsible_unit: item.responsible_unit,
    responsible_user_id: item.responsible_user_id,
    due_date: "",
  });
  scheduleQuickDraft();
  toast("已复制历史记录，可修改后新增。");
});
$("#photoForm").addEventListener("submit", (event) => {
  event.preventDefault();
  runButtonAction(event.submitter, {
    busyLabel: "正在上传",
    successLabel: "已上传",
  }, uploadPhoto).catch((error) => toast(error.message, true));
});
$("#closePhotoDialog").addEventListener("click", () => $("#photoDialog").close());
$("#prevPhoto").addEventListener("click", () => movePhoto(-1));
$("#nextPhoto").addEventListener("click", () => movePhoto(1));

$("#importMode").addEventListener("change", () => {
  updateImportModeFields();
  state.preview = null;
  $("#previewPanel").classList.add("hidden");
});
$("#markForContractor").addEventListener("change", () => {
  updateImportModeFields();
  state.preview = null;
  $("#previewPanel").classList.add("hidden");
});
$("#importBaseline").addEventListener("change", () => {
  const baseline = state.importBaselines.find((row) => String(row.id) === $("#importBaseline").value);
  if (baseline?.contractor_name) $("#importContractor").value = baseline.contractor_name;
});$("#fileInput").addEventListener("change", (event) => {
  $("#fileName").textContent = event.target.files[0]?.name || "未选择文件";
});
$("#uploadForm").addEventListener("submit", (event) => {
  event.preventDefault();
  const file = $("#fileInput").files[0];
  if (!file) return toast("请选择表格文件。", true);
  runButtonAction(event.submitter, {
    busyLabel: "正在解析",
    successLabel: "解析完成",
  }, () => previewImport(file)).catch((error) => toast(error.message, true));
});
document.addEventListener("dragenter", (event) => {
  if (!event.dataTransfer?.types?.includes("Files")) return;
  event.preventDefault();
  state.fileDragDepth += 1;
  showFileDragState(event.target);
});
document.addEventListener("dragover", (event) => {
  if (!event.dataTransfer?.types?.includes("Files")) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = "copy";
  showFileDragState(event.target);
});
document.addEventListener("dragleave", (event) => {
  if (!event.dataTransfer?.types?.includes("Files")) return;
  state.fileDragDepth = Math.max(0, state.fileDragDepth - 1);
  if (state.fileDragDepth === 0 || event.relatedTarget === null) resetFileDragState();
});
document.addEventListener("drop", (event) => {
  if (!event.dataTransfer?.types?.includes("Files")) return;
  event.preventDefault();
  const files = event.dataTransfer.files;
  resetFileDragState();
  handleDroppedFiles(files).catch((error) => toast(error.message, true));
});
window.addEventListener("blur", resetFileDragState);

document.addEventListener("paste", (event) => {
  let files;
  try {
    files = clipboardPhotoFiles(event.clipboardData);
  } catch (error) {
    event.preventDefault();
    toast(error.message, true);
    return;
  }
  if (!files.length) return;
  event.preventDefault();
  handleClipboardPhotos(files).catch((error) => toast(error.message, true));
});
$("#issueList").addEventListener("click", (event) => {
  const button = event.target.closest("[data-import-issue-action]");
  if (button) activateImportIssueAction(button.dataset.importIssueAction, { sheet: button.dataset.importIssueSheet, row: button.dataset.importIssueRow });
});
$("#importPreviewPagination").addEventListener("click", (event) => {
  const button = event.target.closest("[data-import-preview-page]");
  if (!button || button.disabled || !state.preview) return;
  captureImportCorrectionDraft();
  state.preview.preview_page = Number(button.dataset.importPreviewPage || 1);
  renderPreview(state.preview, { keepEdits: true });
  $("#previewRows").closest(".table-wrap")?.scrollIntoView({ behavior: "smooth", block: "start" });
});$("#importCorrectionPagination").addEventListener("click", (event) => {
  const button = event.target.closest("[data-import-correction-page]");
  if (!button || button.disabled || !state.preview) return;
  captureImportCorrectionDraft();
  state.preview.correction_page = Number(button.dataset.importCorrectionPage || 1);
  renderPreview(state.preview, { keepEdits: true });
  $("#importCorrectionPanel")?.scrollIntoView({ behavior: "smooth", block: "start" });
});
$("#sheetList").addEventListener("change", (event) => {
  if (event.target.matches("[data-include-sheet]")) updateImportSelection();
});
$("#mappingGrid").addEventListener("change", (event) => {
  if (!event.target.matches("[data-map-field]") || !state.preview) return;
  state.preview.mapping_dirty = true;
  updateImportSelection();
});
$("#importCorrectionPanel").addEventListener("input", () => {
  if (!state.preview) return;
  state.preview.corrections_dirty = true;
  updateImportSelection();
});
$("#importCorrectionPanel").addEventListener("change", () => {
  if (!state.preview) return;
  state.preview.corrections_dirty = true;
  updateImportSelection();
});
$("#savePptLayoutProfile").addEventListener("change", () => updateImportSelection());
$("#previewRows").addEventListener("change", (event) => {
  if (!event.target.matches("[data-photo-assignment]") || !state.preview) return;
  state.preview.corrections_dirty = true;
  updateImportSelection();
});
$("#saveImportCorrections").addEventListener("click", () => saveImportCorrections().catch((error) => toast(error.message, true)));
$("#savePreviewEdits").addEventListener("click", () => saveImportCorrections().catch((error) => toast(error.message, true)));
$("#importRowEditForm").addEventListener("submit", (event) => {
  event.preventDefault();
  try { applyImportRowEdit(); } catch (error) { toast(error.message, true); }
});
$("#closeImportRowEdit").addEventListener("click", () => $("#importRowEditDialog").close());
$("#cancelImportRowEdit").addEventListener("click", () => $("#importRowEditDialog").close());
$("#applySuggestedMapping").addEventListener("click", () => {
  const suggestions = state.preview?.suggested_mapping || {};
  Object.entries(suggestions).forEach(([sheetName, mapping]) => {
    const sheetIndex = state.preview.sheets.findIndex((sheet) => sheet.sheet === sheetName);
    if (sheetIndex < 0) return;
    Object.entries(mapping).forEach(([field, column]) => {
      const select = $(`[data-map-sheet-index="${sheetIndex}"][data-map-field="${field}"]`);
      if (select) select.value = String(column);
    });
  });
  state.preview.mapping_dirty = true;
  updateImportSelection();
  toast("已套用上次映射，请检查后点击“应用映射并重新预览”。");
});
$("#applyMappingPreview").addEventListener("click", (event) => {
  const file = $("#fileInput").files[0];
  if (!file) return toast("原文件已不可用，请重新选择文件。", true);
  runButtonAction(event.currentTarget, {
    busyLabel: "正在重新解析",
    successLabel: "解析完成",
  }, () => previewImport(file, collectImportMapping())).catch((error) => toast(error.message, true));
});
$("#previewRows").addEventListener("click", (event) => {
  const editButton = event.target.closest("[data-edit-import-row]");
  if (editButton) {
    try { openImportRowEditor(editButton.dataset.editImportRow); } catch (error) { toast(error.message, true); }
    return;
  }
  const button = event.target.closest("[data-import-preview-url]");
  if (!button) return;
  $("#importPreviewImage").src = button.dataset.importPreviewUrl;
  $("#importPreviewMeta").textContent = button.dataset.importPreviewMeta || "";
  $("#importPreviewDialog").showModal();
});
$("#closeImportPreview").addEventListener("click", () => $("#importPreviewDialog").close());
$("#exportImportReport").addEventListener("click", () => {
  if (!state.preview?.preview_token) return toast("请先解析导入文件。", true);
  window.location.href = `/api/imports/${state.preview.preview_token}/report`;
});
$("#commitImport").addEventListener("click", (event) => {
  runButtonAction(event.currentTarget, {
    busyLabel: "正在写入台账",
    successLabel: "导入完成",
  }, commitImport).catch((error) => toast(error.message, true));
});

$("#newUserBtn").addEventListener("click", () => $("#userDialog").showModal());
$("#userForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("/api/admin/users", {
      method: "POST",
      body: JSON.stringify({
        username: $("#newUsername").value.trim(),
        display_name: $("#newDisplayName").value.trim(),
        role: $("#newUserRole").value,
        password: $("#newUserPassword").value,
      }),
    });
    $("#userDialog").close();
    event.currentTarget.reset();
    toast("用户已创建。");
    await loadAdmin();
  } catch (error) {
    toast(error.message, true);
  }
});
$("#packageForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("/api/package-types", { method: "POST", body: JSON.stringify({ name: $("#packageName").value.trim() }) });
    event.currentTarget.reset();
    toast("包案类型已添加。");
    await loadAdmin();
  } catch (error) {
    toast(error.message, true);
  }
});
$("#defectThemeForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const themeId = event.currentTarget.dataset.themeId;
  const payload = {
    name: $("#defectThemeName").value.trim(),
    keywords: $("#defectThemeKeywords").value.trim(),
    sort_order: Number($("#defectThemeSort").value || 0),
    active: true,
  };
  try {
    if (themeId) {
      const current = state.adminThemes.find((item) => Number(item.id) === Number(themeId));
      payload.active = current?.active !== 0;
      await api(`/api/admin/defect-themes/${encodeURIComponent(themeId)}`, { method: "PUT", body: JSON.stringify(payload) });
      toast("缺失主题已更新。");
    } else {
      await api("/api/admin/defect-themes", { method: "POST", body: JSON.stringify(payload) });
      toast("缺失主题已添加。");
    }
    delete event.currentTarget.dataset.themeId;
    event.currentTarget.reset();
    $("#defectThemeSort").value = "0";
    await loadAdmin();
  } catch (error) {
    toast(error.message, true);
  }
});
$("#defectThemeList").addEventListener("click", async (event) => {
  const edit = event.target.closest("[data-edit-theme]");
  const toggle = event.target.closest("[data-toggle-theme]");
  const remove = event.target.closest("[data-delete-theme]");
  try {
    if (edit) {
      const item = state.adminThemes.find((theme) => Number(theme.id) === Number(edit.dataset.editTheme));
      if (!item) throw new Error("主题已更新，请刷新后再试。");
      const form = $("#defectThemeForm");
      form.dataset.themeId = String(item.id);
      $("#defectThemeName").value = item.name || "";
      $("#defectThemeKeywords").value = (item.keywords || []).join("，");
      $("#defectThemeSort").value = item.sort_order || 0;
      $("#defectThemeName").focus();
      toast("已载入主题，可修改后保存。", "warning");
    } else if (toggle) {
      const item = state.adminThemes.find((theme) => Number(theme.id) === Number(toggle.dataset.toggleTheme));
      if (!item) throw new Error("主题已更新，请刷新后再试。");
      await api(`/api/admin/defect-themes/${encodeURIComponent(item.id)}`, { method: "PUT", body: JSON.stringify({ name: item.name, keywords: item.keywords, sort_order: item.sort_order, active: item.active === 0 }) });
      toast(item.active ? "主题已停用。" : "主题已启用。");
      await loadAdmin();
    } else if (remove) {
      const item = state.adminThemes.find((theme) => Number(theme.id) === Number(remove.dataset.deleteTheme));
      if (!item) throw new Error("主题已更新，请刷新后再试。");
      if (!window.confirm(`确认删除“${item.name}”？已确认使用的主题不能删除。`)) return;
      await api(`/api/admin/defect-themes/${encodeURIComponent(item.id)}`, { method: "DELETE" });
      toast("缺失主题已删除。");
      await loadAdmin();
    }
  } catch (error) {
    toast(error.message, true);
  }
});
$("#defectTermForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("/api/admin/defect-terms", { method: "POST", body: JSON.stringify({ theme_id: $("#defectTermTheme").value, name: $("#defectTermName").value.trim(), aliases: $("#defectTermAliases").value.trim(), active: true }) });
    event.currentTarget.reset();
    toast("规范缺失词已添加，需要由工程师逐项确认后才写入台账。");
    await loadAdmin();
    await ensureReferenceData();
  } catch (error) { toast(error.message, true); }
});
$("#defectTermList").addEventListener("click", async (event) => {
  const toggle = event.target.closest("[data-toggle-term]");
  const remove = event.target.closest("[data-delete-term]");
  try {
    const id = Number((toggle || remove)?.dataset.toggleTerm || (toggle || remove)?.dataset.deleteTerm);
    const item = state.adminTerms.find((term) => Number(term.id) === id);
    if (!item) return;
    if (toggle) {
      await api(`/api/admin/defect-terms/${id}`, { method: "PUT", body: JSON.stringify({ theme_id: item.theme_id, name: item.name, aliases: item.aliases || [], sort_order: item.sort_order || 0, active: item.active === 0 }) });
      toast(item.active ? "规范缺失词已停用。" : "规范缺失词已启用。");
    } else if (remove) {
      if (!window.confirm(`确认删除“${item.name}”？已确认使用的规范词不能删除。`)) return;
      await api(`/api/admin/defect-terms/${id}`, { method: "DELETE" });
      toast("规范缺失词已删除。");
    }
    await loadAdmin();
    await ensureReferenceData();
  } catch (error) { toast(error.message, true); }
});
$("#importTemplateForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const file = $("#importTemplateFile").files[0];
    if (!file) throw new Error("请选择空白 XLSX 样表。");
    const form = new FormData();
    form.append("name", $("#importTemplateName").value.trim());
    form.append("file", file);
    const result = await api("/api/admin/import-templates", { method: "POST", body: form });
    event.currentTarget.reset();
    toast(`样表已保存为 V${result.version}；旧版本继续保留用于识别历史回传表。`);
    await loadAdmin();
  } catch (error) { toast(error.message, true); }
});
$("#importTemplateList").addEventListener("click", async (event) => {
  const download = event.target.closest("[data-download-template]");
  const toggle = event.target.closest("[data-toggle-template]");
  try {
    if (download) {
      window.location.assign(`/api/import-templates/${encodeURIComponent(download.dataset.downloadTemplate)}/download`);
      return;
    }
    if (!toggle) return;
    const item = state.adminTemplates.find((template) => Number(template.id) === Number(toggle.dataset.toggleTemplate));
    if (!item) throw new Error("样表已更新，请刷新后再试。\n");
    await api(`/api/admin/import-templates/${encodeURIComponent(item.id)}`, { method: "PUT", body: JSON.stringify({ active: item.active === 0 }) });
    toast(item.active ? "样表已停用；历史版本文件仍保留。" : "样表已启用。");
    await loadAdmin();
  } catch (error) { toast(error.message, true); }
});
$("#confirmDetailTerm").addEventListener("click", async (event) => {
  if (!state.detail?.item?.id) return;
  try {
    await runButtonAction(event.currentTarget, { busyLabel: "正在确认", successLabel: "规范词已确认" }, async () => {
      await api(`/api/defects/${encodeURIComponent(state.detail.item.id)}/term`, { method: "POST", body: JSON.stringify({ term_id: $("#detailTerm").value }) });
      await openDetail(state.detail.item.id);
      if (state.currentView === "defects") await loadDefects();
      if (state.currentView === "dashboard") await loadDashboard();
    });
  } catch (error) { toast(error.message, true); }
});

$("#savePreviewAsTemplate").addEventListener("click", async (event) => {
  if (!state.preview?.preview_token) return;
  const name = window.prompt("样表名称（相同名称会自动创建新版本）", String(state.preview.file_name || "").replace(/\.xlsx$/i, ""));
  if (name === null) return;
  try {
    await runButtonAction(event.currentTarget, { busyLabel: "正在保存", successLabel: "样表已保存" }, async () => {
      const result = await api(`/api/imports/${encodeURIComponent(state.preview.preview_token)}/save-template`, { method: "POST", body: JSON.stringify({ name: name.trim() }) });
      toast(`空白样表已保存为 V${result.version}，可在下次导入时选择。`);
      await loadImports();
    });
  } catch (error) { toast(error.message, true); }
});

$("#confirmDetailTheme").addEventListener("click", async (event) => {
  if (!state.detail?.item?.id) return;
  try {
    await runButtonAction(event.currentTarget, { busyLabel: "正在确认", successLabel: "主题已确认" }, async () => {
      await api(`/api/defects/${encodeURIComponent(state.detail.item.id)}/theme`, { method: "POST", body: JSON.stringify({ theme_id: $("#detailTheme").value }) });
      await openDetail(state.detail.item.id);
      if (state.currentView === "defects") await loadDefects();
      if (state.currentView === "dashboard") await loadDashboard();
    });
  } catch (error) {
    toast(error.message, true);
  }
});

$("#dictionaryForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("/api/admin/dictionaries", {
      method: "POST",
      body: JSON.stringify({
        category: $("#dictionaryCategory").value,
        value: $("#dictionaryValue").value.trim(),
        sort_order: Number($("#dictionarySort").value || 0),
      }),
    });
    $("#dictionaryValue").value = "";
    toast("现场字典项已添加。");
    await loadAdmin();
  } catch (error) {
    toast(error.message, true);
  }
});

document.addEventListener("keydown", (event) => {
  if (event.altKey && event.key.toLowerCase() === "q") {
    event.preventDefault();
    navigate("quick");
    return;
  }
  if (!event.ctrlKey || event.key !== "Enter") return;
  if ($("#defectDialog").open) {
    event.preventDefault();
    const mode = event.shiftKey ? "next" : "done";
    const button = $('#defectForm [data-save-mode="' + mode + '"]') || $("#saveDefectBtn");
    runButtonAction(button, {
      busyLabel: "正在保存",
      successLabel: "已保存",
    }, () => saveDefect(mode)).catch((error) => toast(error.message, true));
    return;
  }
  if (state.currentView !== "quick") return;
  event.preventDefault();
  const mode = event.shiftKey ? "continue" : "done";
  const button = $('#quickEntryForm [data-save-mode="' + mode + '"]');
  runButtonAction(button, {
    busyLabel: "正在检查并保存",
    successLabel: mode === "continue" ? "已保存，继续新增" : "已保存",
  }, () => saveQuickEntry(mode)).catch((error) => toast(error.message, true));
});


initialize();


