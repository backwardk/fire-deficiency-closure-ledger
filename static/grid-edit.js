/* 表格编辑采用“本地草稿—核对—整批提交”，不在单元格失焦时写数据库。 */
const GRID_FIELD_LABELS = {
  package_type_id: "包案类型",
  building: "栋号",
  floor: "楼层",
  position: "位置",
  system_name: "系统",
  defect_level: "缺失等级",
  responsible_user_id: "责任人",
  responsible_unit: "责任单位",
  due_date: "计划完成日期",
};

function ensureGridEditState() {
  if (typeof state.gridEditMode !== "boolean") state.gridEditMode = false;
  if (!state.gridDraft) state.gridDraft = {};
  if (!state.gridOriginalRows) state.gridOriginalRows = {};
  if (!state.gridUndoStack) state.gridUndoStack = [];
}

function gridString(value) {
  return value === null || value === undefined ? "" : String(value);
}

function gridRowVersion(row) {
  return gridString(row.updated_at || row.created_at);
}

function syncGridOriginalRows(rows) {
  ensureGridEditState();
  if (!state.gridEditMode) return;
  for (const row of rows) {
    if (!state.gridOriginalRows[row.id]) state.gridOriginalRows[row.id] = structuredClone(row);
  }
}

function gridSelectOptions(items, value, labelKey) {
  const current = gridString(value);
  return items.map((item) => {
    const optionValue = gridString(item.id);
    return `<option value="${escapeHtml(optionValue)}" ${optionValue === current ? "selected" : ""}>${escapeHtml(item[labelKey])}</option>`;
  }).join("");
}

function gridEditor(row, field, kind = "text") {
  const draft = state.gridDraft[row.id]?.fields || {};
  const value = Object.hasOwn(draft, field) ? draft[field] : row[field];
  const changed = Object.hasOwn(draft, field);
  const disabled = row.record_state !== "active" || row.normalized_status === "已关闭";
  const base = `data-grid-id="${row.id}" data-grid-field="${field}" ${disabled ? "disabled" : ""}`;
  if (field === "package_type_id") {
    const packages = (state.packages || []).filter((item) => item.active !== 0);
    return `<select class="grid-editor ${changed ? "changed" : ""}" ${base}><option value="">未指定</option>${gridSelectOptions(packages, value, "name")}</select>`;
  }
  if (field === "responsible_user_id") {
    const users = (state.users || []).filter((item) => item.active);
    return `<select class="grid-editor ${changed ? "changed" : ""}" ${base}><option value="">未分派</option>${gridSelectOptions(users, value, "display_name")}</select>`;
  }
  if (field === "defect_level") {
    return `<select class="grid-editor grid-level ${changed ? "changed" : ""}" ${base}>${["", "A", "B", "C"].map((item) => `<option value="${item}" ${gridString(value).toUpperCase() === item ? "selected" : ""}>${item || "未定"}</option>`).join("")}</select>`;
  }
  const type = kind === "date" ? "date" : "text";
  return `<input class="grid-editor ${changed ? "changed" : ""}" ${base} type="${type}" value="${escapeHtml(gridString(value))}" maxlength="200" />`;
}

function ledgerSortHeader(key, label) {
  const active = state.defectSortBy === key;
  const direction = active ? state.defectSortDirection : "none";
  const symbol = !active ? "↕" : direction === "asc" ? "↑" : "↓";
  const nextLabel = active && direction === "asc" ? "降序" : "升序";
  return `<th aria-sort="${active ? (direction === "asc" ? "ascending" : "descending") : "none"}"><button class="ledger-sort" type="button" data-defect-sort="${key}" title="按${label}${nextLabel}排序">${label}<span aria-hidden="true">${symbol}</span></button></th>`;
}

function renderDefectTableHead() {
  const head = $("#defectTableHead");
  if (!head) return;
  head.innerHTML = state.gridEditMode
    ? '<tr><th>编号</th><th>巡检时间</th><th>状态</th><th>等级</th><th>包案类型</th><th>栋号</th><th>楼层</th><th>位置</th><th>系统</th><th>问题描述（只读）</th><th>责任单位</th><th>责任人</th><th>计划完成日期</th></tr>'
    : `<tr><th><input type="checkbox" id="selectAllDefects" aria-label="全选当前页" /></th>${ledgerSortHeader("id", "编号")}${ledgerSortHeader("inspection_date", "巡检时间")}${ledgerSortHeader("status", "状态")}${ledgerSortHeader("level", "等级")}${ledgerSortHeader("package", "包案类型")}${ledgerSortHeader("location", "栋号 / 楼层")}${ledgerSortHeader("system", "系统")}${ledgerSortHeader("description", "问题描述")}${ledgerSortHeader("responsible", "责任人")}${ledgerSortHeader("due_date", "计划完成日期")}<th></th></tr>`;
}

function renderDefectTableRow(row, rowIndex = 0) {
  if (!state.gridEditMode) {
    return `<tr data-defect-row-id="${row.id}" class="${state.selectedDefects.has(row.id) ? "row-selected" : ""} ${state.highlightDefectIds.has(row.id) ? "row-recently-updated" : ""}">
      <td><input type="checkbox" data-select-defect="${row.id}" ${state.selectedDefects.has(row.id) ? "checked" : ""} ${row.record_state !== "active" || row.normalized_status === "已关闭" ? "disabled" : ""} aria-label="选择编号 ${defectNumber(row.id)}" /></td>
      <td>${defectNumber(row.id)}${row.record_state !== "active" ? `<small class="record-state ${row.record_state}">${recordStateLabel(row.record_state)}</small>` : ""}</td>
      <td>${escapeHtml(display(row.inspection_date))}</td>
      <td>${statusMarkup(row.normalized_status)}</td>
      <td>${levelMarkup(row.defect_level)}</td>
      <td>${escapeHtml(display(row.package_type_name))}</td>
      <td>${escapeHtml([row.building, row.floor].filter(Boolean).join(" / ") || "—")}</td>
      <td>${escapeHtml(display(row.system_name))}</td>
      <td class="cell-description"><div class="cell-description-text">${escapeHtml(display(row.description))}</div></td>
      <td>${escapeHtml(display(row.responsible_name))}</td>
      <td>${escapeHtml(display(row.due_date))}</td>
      <td><button class="text-button row-action" data-detail-id="${row.id}">查看</button></td>
    </tr>`;
  }
  const locked = row.record_state !== "active" || row.normalized_status === "已关闭";
  const rowChanged = Boolean(state.gridDraft[row.id] && Object.keys(state.gridDraft[row.id].fields || {}).length);
  return `<tr data-defect-row-id="${row.id}" class="grid-edit-row ${locked ? "grid-row-locked" : ""} ${rowChanged ? "grid-row-changed" : ""} ${state.highlightDefectIds.has(row.id) ? "row-recently-updated" : ""}">
    <td class="grid-id">${defectNumber(row.id)}</td>
    <td>${escapeHtml(display(row.inspection_date))}</td>
    <td>${statusMarkup(row.normalized_status)}</td>
    <td>${gridEditor(row, "defect_level")}</td>
    <td>${gridEditor(row, "package_type_id")}</td>
    <td>${gridEditor(row, "building")}</td>
    <td>${gridEditor(row, "floor")}</td>
    <td>${gridEditor(row, "position")}</td>
    <td>${gridEditor(row, "system_name")}</td>
    <td class="cell-description grid-readonly"><div class="cell-description-text">${escapeHtml(display(row.description))}</div></td>
    <td>${gridEditor(row, "responsible_unit")}</td>
    <td>${gridEditor(row, "responsible_user_id")}</td>
    <td>${gridEditor(row, "due_date", "date")}</td>
  </tr>`;
}

function gridChangedFieldCount() {
  return Object.values(state.gridDraft || {}).reduce((sum, item) => sum + Object.keys(item.fields || {}).length, 0);
}

function gridChangedRowCount() {
  return Object.values(state.gridDraft || {}).filter((item) => Object.keys(item.fields || {}).length).length;
}

function syncGridEditUi() {
  ensureGridEditState();
  $("#gridEditBar")?.classList.toggle("hidden", !state.gridEditMode);
  $("#bulkBar")?.classList.toggle("hidden", state.gridEditMode || !["admin", "engineer"].includes(state.user?.role) || state.selectedDefects.size === 0);
  $("#startGridEdit")?.classList.toggle("active", state.gridEditMode);
  $("#startGridEdit")?.setAttribute("aria-pressed", state.gridEditMode ? "true" : "false");
  const count = gridChangedFieldCount();
  if ($("#gridEditCount")) $("#gridEditCount").textContent = `${gridChangedRowCount()} 条记录 · ${count} 处修改`;
  if ($("#reviewGridChanges")) $("#reviewGridChanges").disabled = count === 0;
  if ($("#undoGridChange")) $("#undoGridChange").disabled = !state.gridUndoStack.length;
  $("#defectFilterSurface")?.toggleAttribute("inert", state.gridEditMode);
  const pages = Math.max(1, Math.ceil(Number(state.defectTotal || 0) / Number(state.defectPageSize || 50)));
  if ($("#prevPage")) $("#prevPage").disabled = state.gridEditMode || state.defectPage <= 1;
  if ($("#nextPage")) $("#nextPage").disabled = state.gridEditMode || state.defectPage >= pages;
  $("#defectTableWrap")?.classList.toggle("grid-edit-active", state.gridEditMode);
}

function rerenderGridRows() {
  renderDefectTableHead();
  $("#defectRows").innerHTML = state.currentDefectRows.length
    ? state.currentDefectRows.map(renderDefectTableRow).join("")
    : `<tr><td class="empty-cell" colspan="${state.gridEditMode ? 13 : 12}">没有符合条件的记录</td></tr>`;
  syncGridEditUi();
}

async function startGridEdit() {
  ensureGridEditState();
  if (!["admin", "engineer"].includes(state.user?.role)) throw new Error("当前身份不能使用表格编辑。");
  if (state.gridEditMode) return;
  state.gridEditMode = true;
  state.gridDraft = {};
  state.gridUndoStack = [];
  state.gridOriginalRows = {};
  state.selectedDefects.clear();
  syncGridOriginalRows(state.currentDefectRows);
  rerenderGridRows();
  toast("已进入表格编辑。修改只保存在当前页面草稿中。");
}

function finishGridEdit() {
  ensureGridEditState();
  state.gridEditMode = false;
  state.gridDraft = {};
  state.gridUndoStack = [];
  state.gridOriginalRows = {};
  $("#defectFilterSurface")?.removeAttribute("inert");
  rerenderGridRows();
}

function openGridLeaveDialog() {
  const changed = gridChangedFieldCount();
  $("#gridLeaveSummary").textContent = `当前页面有 ${gridChangedRowCount()} 条记录、${changed} 处未保存修改。`;
  $("#gridLeaveDialog").showModal();
}

function exitGridEdit() {
  if (!gridChangedFieldCount()) {
    finishGridEdit();
    return true;
  }
  openGridLeaveDialog();
  return false;
}

function canLeaveGridEdit() {
  ensureGridEditState();
  return !state.gridEditMode || exitGridEdit();
}

function handleGridValueChange(target) {
  ensureGridEditState();
  const id = Number(target.dataset.gridId);
  const field = target.dataset.gridField;
  const original = state.gridOriginalRows[id];
  if (!state.gridEditMode || !original || !GRID_FIELD_LABELS[field]) return;
  const nextValue = gridString(target.value).trim();
  const draft = state.gridDraft[id] || { expected_updated_at: gridRowVersion(original), fields: {} };
  const previousValue = Object.hasOwn(draft.fields, field) ? draft.fields[field] : gridString(original[field]);
  if (nextValue === gridString(previousValue)) return;
  state.gridUndoStack.push({ id, field, value: gridString(previousValue) });
  if (nextValue === gridString(original[field])) delete draft.fields[field];
  else draft.fields[field] = nextValue;
  if (Object.keys(draft.fields).length) state.gridDraft[id] = draft;
  else delete state.gridDraft[id];
  target.classList.toggle("changed", Object.hasOwn(draft.fields, field));
  target.closest("tr")?.classList.toggle("grid-row-changed", Object.keys(draft.fields).length > 0);
  syncGridEditUi();
}

function undoLastGridChange() {
  ensureGridEditState();
  const action = state.gridUndoStack.pop();
  if (!action) return;
  const original = state.gridOriginalRows[action.id];
  const draft = state.gridDraft[action.id] || { expected_updated_at: gridRowVersion(original), fields: {} };
  if (gridString(action.value) === gridString(original[action.field])) delete draft.fields[action.field];
  else draft.fields[action.field] = action.value;
  if (Object.keys(draft.fields).length) state.gridDraft[action.id] = draft;
  else delete state.gridDraft[action.id];
  rerenderGridRows();
}

function clearGridDraft() {
  if (!gridChangedFieldCount()) return;
  if (!window.confirm("确认撤销当前页面的全部未保存修改？")) return;
  state.gridDraft = {};
  state.gridUndoStack = [];
  rerenderGridRows();
}

function gridDisplayValue(field, value) {
  if (field === "package_type_id") return (state.packages || []).find((item) => gridString(item.id) === gridString(value))?.name || "未指定";
  if (field === "responsible_user_id") return (state.users || []).find((item) => gridString(item.id) === gridString(value))?.display_name || "未分派";
  return display(value);
}

function openGridChangeReview() {
  ensureGridEditState();
  const entries = [];
  for (const [idText, draft] of Object.entries(state.gridDraft)) {
    const id = Number(idText);
    const original = state.gridOriginalRows[id];
    for (const [field, value] of Object.entries(draft.fields)) {
      entries.push({ id, field, oldValue: original[field], newValue: value });
    }
  }
  if (!entries.length) throw new Error("当前没有需要保存的修改。");
  $("#gridChangeError").classList.add("hidden");
  $("#gridChangeError").textContent = "";
  $("#gridChangeSummary").textContent = `${gridChangedRowCount()} 条记录，共 ${entries.length} 处修改。确认后将一次性写入。`;
  $("#gridChangeRows").innerHTML = entries.map((entry) => `<tr>
    <td>${defectNumber(entry.id)}</td>
    <td>${escapeHtml(GRID_FIELD_LABELS[entry.field])}</td>
    <td>${escapeHtml(gridDisplayValue(entry.field, entry.oldValue))}</td>
    <td>${escapeHtml(gridDisplayValue(entry.field, entry.newValue))}</td>
  </tr>`).join("");
  $("#gridChangeDialog").showModal();
}

async function commitGridChanges() {
  ensureGridEditState();
  const changes = Object.entries(state.gridDraft).map(([id, draft]) => ({
    id: Number(id),
    expected_updated_at: draft.expected_updated_at,
    fields: draft.fields,
  }));
  if (!changes.length) throw new Error("当前没有需要保存的修改。");
  const changedIds = changes.map((item) => item.id);
  const button = $("#confirmGridChanges");
  button.disabled = true;
  try {
    const result = await api("/api/defects/grid-update", {
      method: "POST",
      body: JSON.stringify({ changes }),
    });
    $("#gridChangeDialog").close();
    changedIds.forEach((id) => state.highlightDefectIds.add(id));
    state.gridEditMode = false;
    state.gridDraft = {};
    state.gridUndoStack = [];
    state.gridOriginalRows = {};
    $("#defectFilterSurface")?.removeAttribute("inert");
    await loadDefects();
    toast(`表格修改已保存：${result.updated} 条记录。`);
  } finally {
    button.disabled = false;
  }
}

function bindGridEditInteractions() {
  ensureGridEditState();
  $("#startGridEdit")?.addEventListener("click", () => startGridEdit().catch((error) => toast(error.message, true)));
  $("#exitGridEdit")?.addEventListener("click", exitGridEdit);
  $("#stayGridEdit")?.addEventListener("click", () => $("#gridLeaveDialog")?.close());
  $("#discardGridEdit")?.addEventListener("click", () => {
    $("#gridLeaveDialog")?.close();
    finishGridEdit();
    toast("已放弃当前页未保存修改。", false);
  });
  $("#saveGridEditBeforeLeave")?.addEventListener("click", () => {
    $("#gridLeaveDialog")?.close();
    try { openGridChangeReview(); } catch (error) { toast(error.message, true); }
  });
  $("#clearGridDraft")?.addEventListener("click", clearGridDraft);
  $("#undoGridChange")?.addEventListener("click", undoLastGridChange);
  $("#reviewGridChanges")?.addEventListener("click", () => {
    try { openGridChangeReview(); } catch (error) { toast(error.message, true); }
  });
  $("#cancelGridChanges")?.addEventListener("click", () => $("#gridChangeDialog").close());
  $("#closeGridChanges")?.addEventListener("click", () => $("#gridChangeDialog").close());
  $("#confirmGridChanges")?.addEventListener("click", (event) => {
    runButtonAction(event.currentTarget, {
      busyLabel: "正在保存",
      successLabel: "已保存",
    }, commitGridChanges).catch((error) => {
      const errorBox = $("#gridChangeError");
      errorBox.textContent = error.message;
      errorBox.classList.remove("hidden");
      toast("保存失败，草稿仍保留。请按提示处理。", true);
    });
  });
  $("#defectRows")?.addEventListener("change", (event) => {
    const editor = event.target.closest("[data-grid-field]");
    if (editor) handleGridValueChange(editor);
  });
  window.addEventListener("beforeunload", (event) => {
    if (!state.gridEditMode || !gridChangedFieldCount()) return;
    event.preventDefault();
    event.returnValue = "";
  });
  document.addEventListener("keydown", (event) => {
    if (!state.gridEditMode || !(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "z") return;
    if ($("#gridChangeDialog")?.open) return;
    event.preventDefault();
    undoLastGridChange();
  });
}

window.addEventListener("DOMContentLoaded", bindGridEditInteractions);
