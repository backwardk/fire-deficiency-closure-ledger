// 高频操作：筛选现场恢复、连续选择、等级期限和详情导航。

function initializeEfficiencyState() {
  if (state.efficiencyInitialized) return;
  state.efficiencyInitialized = true;
  state.efficiencySettings = { due_days: { A: 3, B: 7, C: 14 } };
  state.efficiencyDataLoaded = false;
  state.efficiencyDataPromise = null;
  state.defectWorkspaceRestored = false;
  state.pendingDefectScroll = null;
  state.detailContextIds = [];
  state.editContextIds = [];
  state.currentReviewRows = [];
  state.selectionAnchorId = null;
  state.workspaceSaveTimer = null;
}

function operatorRole() {
  return ["admin", "engineer"].includes(state.user?.role);
}

function workspaceStorageKey() {
  return `missing-summary-workspace-${state.user?.id || state.user?.role || "guest"}`;
}

function currentFilterState() {
  return {
    package_type_id: $("#filterPackage")?.value || "",
    status: $("#filterStatus")?.value || "",
    record_state: state.user?.role === "admin" ? ($("#filterRecordState")?.value || "active") : "active",
    building: $("#filterBuilding")?.value.trim() || "",
    system_name: $("#filterSystem")?.value.trim() || "",
    keyword: $("#filterKeyword")?.value.trim() || "",
    contractor_name: $("#filterContractor")?.value.trim() || "",
    theme_id: $("#filterTheme")?.value || "",
    quick_filter: $(".filter-chip.active")?.dataset.quickFilter || "",
    sort_by: state.defectSortBy || "id",
    sort_direction: state.defectSortDirection || "desc",
    page_size: state.defectPageSize,
  };
}

function applyFilterState(filters) {
  if (!filters) return;
  const values = {
    filterPackage: filters.package_type_id || "",
    filterStatus: filters.status || "",
    filterBuilding: filters.building || "",
    filterSystem: filters.system_name || "",
    filterKeyword: filters.keyword || "",
    filterContractor: filters.contractor_name || "",
    filterTheme: filters.theme_id || "",
  };
  Object.entries(values).forEach(([id, value]) => {
    const element = $(`#${id}`);
    if (element) element.value = value;
  });
  if ($("#filterRecordState")) {
    $("#filterRecordState").value = state.user?.role === "admin" ? (filters.record_state || "active") : "active";
  }
  const quick = filters.quick_filter || "";
  $$(".filter-chip").forEach((item) => item.classList.toggle("active", item.dataset.quickFilter === quick));
  if (!$(".filter-chip.active")) $(".filter-chip[data-quick-filter='']")?.classList.add("active");
  const pageSize = Number(filters.page_size || 50);
  state.defectPageSize = [10, 20, 50, 100, 200].includes(pageSize) ? pageSize : 50;
  state.defectSortBy = filters.sort_by || "id";
  state.defectSortDirection = filters.sort_direction === "asc" ? "asc" : "desc";
}

const LEDGER_FILTER_LABELS = {
  package_type_id: "包案", status: "状态", building: "栋号", system_name: "系统",
  contractor_name: "包商", theme_id: "缺失主题", keyword: "关键词", record_state: "记录状态", quick_filter: "快捷条件",
};
const LEDGER_QUICK_LABELS = { open: "未关闭", overdue: "逾期", A: "A级", 新增: "新增", 整改中: "整改中", 待复查: "待复查" };

function ledgerActiveFilters() {
  const filters = currentFilterState();
  const labels = [];
  const packageLabel = $("#filterPackage")?.selectedOptions?.[0]?.textContent?.trim() || "";
  const statusLabel = $("#filterStatus")?.value || "";
  const recordLabel = $("#filterRecordState")?.selectedOptions?.[0]?.textContent?.trim() || "";
  const values = {
    package_type_id: filters.package_type_id && packageLabel,
    status: statusLabel,
    building: filters.building,
    system_name: filters.system_name,
    contractor_name: filters.contractor_name,
    theme_id: filters.theme_id && $("#filterTheme")?.selectedOptions?.[0]?.textContent?.trim(),
    keyword: filters.keyword,
    record_state: filters.record_state !== "active" && recordLabel,
    quick_filter: filters.quick_filter && LEDGER_QUICK_LABELS[filters.quick_filter],
  };
  Object.entries(values).forEach(([key, value]) => { if (value) labels.push({ key, value }); });
  return labels;
}

function renderLedgerFilterSummary(total = state.defectTotal || 0) {
  const container = $("#ledgerFilterSummary");
  if (!container) return;
  const filters = ledgerActiveFilters();
  const summary = filters.length
    ? filters.map(({ key, value }) => `<button class="ledger-filter-chip" type="button" data-clear-ledger-filter="${key}" aria-label="移除${escapeHtml(LEDGER_FILTER_LABELS[key])}筛选">${escapeHtml(LEDGER_FILTER_LABELS[key])}：${escapeHtml(value)} <b aria-hidden="true">×</b></button>`).join("")
    : '<span class="ledger-filter-empty">当前为全部有效记录</span>';
  container.innerHTML = `<span class="ledger-filter-label">当前筛选 · ${Number(total)} 条</span>${summary}${filters.length ? '<button class="text-button" type="button" data-clear-ledger-filter="all">清除全部</button>' : ""}`;
}

async function clearLedgerFilter(key) {
  const fieldMap = {
    package_type_id: "filterPackage", status: "filterStatus", building: "filterBuilding", system_name: "filterSystem",
    contractor_name: "filterContractor", theme_id: "filterTheme", keyword: "filterKeyword", record_state: "filterRecordState",
  };
  if (key === "all") resetLedgerFilters();
  else if (key === "quick_filter") $$(".filter-chip").forEach((item) => item.classList.toggle("active", item.dataset.quickFilter === ""));
  else if (fieldMap[key]) $("#" + fieldMap[key]).value = key === "record_state" ? "active" : "";
  state.defectPage = 1;
  state.selectedDefects.clear();
  state.selectionPage = null;
  await loadDefects();
}

async function applyLedgerFilters() {
  if (state.gridEditMode && !canLeaveGridEdit()) return false;
  state.defectPage = 1;
  state.selectedDefects.clear();
  state.selectionPage = null;
  $$(".filter-chip").forEach((item) => item.classList.toggle("active", item.dataset.quickFilter === ""));
  // 应用后收起低频筛选面板，避免绝对定位面板遮挡台账主操作。
  $("#advancedFilters")?.removeAttribute("open");
  await loadDefects();
  return true;
}

function preserveDefectWorkspaceForReturn() {
  initializeEfficiencyState();
  state.pendingDefectScroll = Math.max(0, window.scrollY || 0);
  saveDefectWorkspace();
}

function restoreDefectWorkspaceOnce() {
  initializeEfficiencyState();
  if (state.defectWorkspaceRestored) return;
  state.defectWorkspaceRestored = true;
  try {
    const saved = JSON.parse(sessionStorage.getItem(workspaceStorageKey()) || "null");
    if (!saved || typeof saved !== "object") return;
    applyFilterState(saved.filters);
    state.defectPage = Math.max(1, Number(saved.page || 1));
    state.pendingDefectScroll = Math.max(0, Number(saved.scroll_y || 0));
  } catch {
    state.pendingDefectScroll = null;
  }
}

function saveDefectWorkspace(includeScroll = true) {
  initializeEfficiencyState();
  if (state.currentView !== "defects") return;
  const scrollY = includeScroll ? window.scrollY : Number(state.pendingDefectScroll || window.scrollY || 0);
  const payload = {
    filters: currentFilterState(),
    page: state.defectPage,
    scroll_y: scrollY,
  };
  try {
    sessionStorage.setItem(workspaceStorageKey(), JSON.stringify(payload));
  } catch {
    // 会话存储不可用时不影响台账操作。
  }
}

function restoreDefectScrollAfterLoad() {
  if (state.pendingDefectScroll === null) {
    saveDefectWorkspace();
    return;
  }
  const target = state.pendingDefectScroll;
  state.pendingDefectScroll = null;
  requestAnimationFrame(() => {
    window.scrollTo({ top: target, behavior: "instant" });
    saveDefectWorkspace();
  });
}

function renderEfficiencyRules() {
  const days = state.efficiencySettings?.due_days || { A: 3, B: 7, C: 14 };
  [["A", "dueDaysA"], ["B", "dueDaysB"], ["C", "dueDaysC"]].forEach(([level, id]) => {
    if ($(`#${id}`)) $(`#${id}`).value = days[level];
  });
}

async function ensureEfficiencyData() {
  initializeEfficiencyState();
  if (!operatorRole()) {
    state.efficiencyDataLoaded = true;
    return;
  }
  if (state.efficiencyDataLoaded) return;
  if (!state.efficiencyDataPromise) {
    state.efficiencyDataPromise = api("/api/efficiency-settings").then((settings) => {
      state.efficiencySettings = settings;
      state.efficiencyDataLoaded = true;
      renderEfficiencyRules();
    }).finally(() => { state.efficiencyDataPromise = null; });
  }
  await state.efficiencyDataPromise;
}
function localDateAfter(baseValue, days) {
  const base = baseValue ? new Date(`${baseValue}T12:00:00`) : new Date();
  if (Number.isNaN(base.getTime())) return "";
  base.setDate(base.getDate() + days);
  const year = base.getFullYear();
  const month = String(base.getMonth() + 1).padStart(2, "0");
  const day = String(base.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

async function suggestDueDate(levelId, dueId, inspectionId = null) {
  await ensureEfficiencyData();
  const level = $(`#${levelId}`).value;
  const due = $(`#${dueId}`);
  if (!level || due.value) return false;
  const days = Number(state.efficiencySettings?.due_days?.[level]);
  if (!Number.isFinite(days)) return false;
  due.value = localDateAfter(inspectionId ? $(`#${inspectionId}`).value : "", days);
  due.title = `${level}级建议期限：${days}天，可人工修改`;
  toast(`已按${level}级建议设置计划完成日期，可人工修改。`);
  return true;
}

async function saveEfficiencyRules() {
  const dueDays = Object.fromEntries([["A", "dueDaysA"], ["B", "dueDaysB"], ["C", "dueDaysC"]].map(([level, id]) => [level, Number($(`#${id}`).value)]));
  const settings = await api("/api/efficiency-settings", {
    method: "PUT",
    body: JSON.stringify({ due_days: dueDays }),
  });
  state.efficiencySettings = settings;
  renderEfficiencyRules();
  toast("等级完成期限已保存，仅影响以后自动建议的日期。");
}

function prepareDetailContext(id) {
  initializeEfficiencyState();
  const rows = state.currentView === "defects"
    ? state.currentDefectRows
    : state.currentView === "reviews" ? state.currentReviewRows : [];
  const ids = rows.map((item) => Number(item.id));
  state.detailContextIds = ids.includes(Number(id)) ? ids : [Number(id)];
}

function ensureDetailContext(id) {
  initializeEfficiencyState();
  if (!state.detailContextIds.includes(Number(id))) state.detailContextIds = [Number(id)];
}

function syncDetailNavigation(id) {
  ensureDetailContext(id);
  const index = state.detailContextIds.indexOf(Number(id));
  $("#detailPosition").textContent = `${index + 1} / ${state.detailContextIds.length}`;
  $("#previousDetail").disabled = index <= 0;
  $("#nextDetail").disabled = index < 0 || index >= state.detailContextIds.length - 1;
}

async function moveDetail(offset) {
  if (!state.detail?.item) return;
  const index = state.detailContextIds.indexOf(Number(state.detail.item.id));
  const nextId = state.detailContextIds[index + offset];
  if (!nextId) return;
  await openDetail(nextId);
}

function nextEditDefectId(currentId) {
  const index = state.editContextIds.indexOf(Number(currentId));
  return index >= 0 ? state.editContextIds[index + 1] || null : null;
}

function syncEditNavigation(currentId) {
  const nextId = currentId ? nextEditDefectId(currentId) : null;
  $("#saveAndNextDefectBtn").classList.toggle("hidden", !nextId);
  $("#saveAndNextDefectBtn").disabled = !nextId;
}

async function loadNextDefectForEdit(currentId) {
  const nextId = nextEditDefectId(currentId);
  if (!nextId) return false;
  const payload = await api(`/api/defects/${nextId}`);
  fillDefectForm(payload.item);
  $("#editDescription").focus();
  return true;
}

function handleShiftSelection(event) {
  const checkbox = event.target.closest("[data-select-defect]");
  if (!checkbox) return;
  const id = Number(checkbox.dataset.selectDefect);
  if (event.shiftKey && state.selectionAnchorId !== null) {
    const ids = state.currentDefectRows
      .filter((row) => row.record_state === "active" && row.normalized_status !== "已关闭")
      .map((row) => Number(row.id));
    const start = ids.indexOf(state.selectionAnchorId);
    const end = ids.indexOf(id);
    if (start >= 0 && end >= 0) {
      const range = ids.slice(Math.min(start, end), Math.max(start, end) + 1);
      range.forEach((itemId) => checkbox.checked ? state.selectedDefects.add(itemId) : state.selectedDefects.delete(itemId));
      $$('[data-select-defect]').forEach((item) => { item.checked = state.selectedDefects.has(Number(item.dataset.selectDefect)); });
      toast(`已连续${checkbox.checked ? "选择" : "取消"} ${range.length} 条。`);
    }
  }
  state.selectionAnchorId = id;
  updateBulkBar();
}

function bindEfficiencyInteractions() {
  initializeEfficiencyState();
  $("#defectRows").addEventListener("click", handleShiftSelection);
  $("#previousDetail").addEventListener("click", () => moveDetail(-1).catch((error) => toast(error.message, true)));
  $("#nextDetail").addEventListener("click", () => moveDetail(1).catch((error) => toast(error.message, true)));
  $("#quickLevel").addEventListener("change", () => {
    suggestDueDate("quickLevel", "quickDueDate").then((changed) => { if (changed) scheduleQuickDraft(); }).catch((error) => toast(error.message, true));
  });
  $("#editLevel").addEventListener("change", () => suggestDueDate("editLevel", "editDueDate", "editInspectionDate").catch((error) => toast(error.message, true)));
  $("#efficiencyRuleForm").addEventListener("submit", (event) => {
    event.preventDefault();
    saveEfficiencyRules().catch((error) => toast(error.message, true));
  });
  window.addEventListener("scroll", () => {
    if (state.currentView !== "defects") return;
    clearTimeout(state.workspaceSaveTimer);
    state.workspaceSaveTimer = setTimeout(() => saveDefectWorkspace(), 150);
  }, { passive: true });
  document.addEventListener("keydown", (event) => {
    const target = event.target;
    const editing = target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement || target?.isContentEditable;
    if (editing || !$("#detailDialog").open || event.ctrlKey || event.altKey || event.metaKey) return;
    if (event.key.toLowerCase() === "n") {
      event.preventDefault();
      moveDetail(1).catch((error) => toast(error.message, true));
    }
    if (event.key.toLowerCase() === "p") {
      event.preventDefault();
      moveDetail(-1).catch((error) => toast(error.message, true));
    }
  });
}

window.addEventListener("DOMContentLoaded", bindEfficiencyInteractions);
