/* 导入预览模块：只负责本地预览、人工修正与提交前草稿。 */
(function () {
  window.MissingSummaryImportPreview = {
    create(deps) {
      const { $, $$, state, api, toast, escapeHtml, display, runButtonAction, populateSelect, ensureReferenceData } = deps;

async function loadImports() {
  const [payload, baselinePayload, templatePayload] = await Promise.all([
    api("/api/batches"),
    api("/api/imports/baselines"),
    api("/api/import-templates"),
  ]);
  state.importBaselines = baselinePayload.items || [];
  state.importTemplates = templatePayload.items || [];
  populateSelect($("#importTemplate"), state.importTemplates, "自动识别（未选样表）");
  $("#batchRows").innerHTML = payload.items.length
    ? payload.items.map((row) => {
      const mode = row.import_mode === "baseline" ? "已发给包商的原表" : row.import_mode === "return" ? "包商整改表" : "缺失汇总";
      const contractor = row.contractor_name ? ` · ${escapeHtml(row.contractor_name)}` : "";
      return `<tr><td>${row.id}</td><td>${escapeHtml(row.file_name)}<small class="batch-kind">${mode}${contractor}</small></td><td>${escapeHtml(display(row.package_type_name))}</td>
      <td>${escapeHtml(display(row.imported_by_name, "历史数据"))}</td><td>${row.success_rows}</td><td>${row.issue_rows}</td><td>${escapeHtml(row.imported_at)}</td></tr>`;
    }).join("")
    : '<tr><td class="empty-cell" colspan="7">暂无导入批次</td></tr>';
  const selected = $("#importBaseline").value;
  $("#importBaseline").innerHTML = '<option value="">请选择当初发给包商的原表</option>' + state.importBaselines.map((row) =>
    `<option value="${row.id}">#${row.id} · ${escapeHtml(row.contractor_name || "未填写包商")} · ${escapeHtml(row.file_name)} · ${row.success_rows}条</option>`
  ).join("");
  if (state.importBaselines.some((row) => String(row.id) === selected)) $("#importBaseline").value = selected;
  updateImportModeFields();
}

function effectiveImportMode() {
  const visibleMode = $("#importMode").value;
  return visibleMode === "initial" && $("#markForContractor").checked ? "baseline" : visibleMode;
}

function updateImportModeFields() {
  const visibleMode = $("#importMode").value;
  const mode = effectiveImportMode();
  const sendingToContractor = mode === "baseline";
  $("#sendContractorField").classList.toggle("hidden", visibleMode !== "initial");
  $("#contractorField").classList.toggle("hidden", !sendingToContractor);
  $("#baselineField").classList.toggle("hidden", visibleMode !== "return");
  $("#importContractor").required = sendingToContractor;
  $("#importBaseline").required = visibleMode === "return";
  $("#fileInput").accept = mode === "initial" ? ".xlsx,.xlsm,.csv,.pptx" : ".xlsx,.xlsm,.csv";
}
const IMPORT_CONFIDENCE_LABELS = {
  certain: "自动识别",
  manual: "人工确认",
  suspected: "需要确认",
  none: "无法识别",
  not_applicable: "无需映射",
};

const IMPORT_ISSUE_SEVERITY_LABELS = {
  error: "必须处理",
  warning: "建议确认",
  info: "提示",
};

const IMPORT_ISSUE_LABELS = {
  HEADER_NOT_FOUND: "未识别表头",
  MAPPING_REVIEW_REQUIRED: "字段映射",
  REQUIRED_FIELD: "必填字段",
  PHOTO_UNREADABLE: "照片读取",
  PHOTO_INVALID: "损坏或超限图片",
  PHOTO_MISSING: "图片缺失",
  PHOTO_ASSIGNMENT_REVIEW: "照片归属",
  PHOTO_ROW_INFERRED: "跨行照片",
  PHOTO_ROW_UNMATCHED: "未匹配照片",
  DATE_PARSE: "日期格式",
  DATE_INFERRED_YEAR: "日期推断",
  PPT_PAGE_MERGED: "PPT合并",
  PPT_CONTEXT_CONFLICT: "PPT字段冲突",
  PPT_CONTEXT_INHERITED: "PPT信息继承",
};

function updateImportSelection() {
  const selected = $$("[data-include-sheet]:checked").length;
  const exactDuplicate = Boolean(state.preview?.exact_duplicate) && state.preview?.import_mode !== "baseline";
  const mappingDirty = Boolean(state.preview?.mapping_dirty);
  const correctionDirty = Boolean(state.preview?.corrections_dirty);
  const profileDirty = Boolean($("#savePptLayoutProfile")?.checked);
  const unresolved = Number(state.preview?.unresolved_count || 0);
  $("#commitImport").disabled = exactDuplicate || selected === 0 || mappingDirty || correctionDirty || unresolved > 0;
  $("#savePreviewEdits")?.classList.toggle("hidden", (!correctionDirty || !Object.keys(state.preview?.row_corrections || {}).length) && !profileDirty);
  $("#commitImport").textContent = mappingDirty ? "请先重新解析映射"
    : correctionDirty ? "请先保存异常处理"
      : unresolved > 0 ? `还有 ${unresolved} 项异常未处理`
        : (selected ? `确认入库（${selected}个工作表）` : "请先选择工作表");
}

function importIssueActionMarkup(group, issue = null) {
  const issueType = String(group?.issue_type || "");
  const source = issue ? ` data-import-issue-sheet="${escapeHtml(issue.sheet || group.sheet || "")}" data-import-issue-row="${escapeHtml(issue.row || "")}"` : "";
  const button = (action, label) => `<button class="text-button" type="button" data-import-issue-action="${action}"${source}>${label}</button>`;
  if (issueType === "REQUIRED_FIELD") return button("correction", "定位处理");
  if (["HEADER_NOT_FOUND", "MAPPING_REVIEW_REQUIRED"].includes(issueType)) return button("mapping", "打开字段映射");
  if (["PHOTO_ASSIGNMENT_REVIEW", "PHOTO_ROW_INFERRED", "PHOTO_ROW_UNMATCHED"].includes(issueType)) return button("photo", "定位照片");
  if (["PHOTO_MISSING", "PHOTO_INVALID"].includes(issueType)) return button("reimport", "重新选择文件");
  return "";
}

function renderImportIssueGroup(group) {
  const severity = group.severity || "info";
  const heading = '<strong>' + escapeHtml(group.sheet) + '</strong><span>' + escapeHtml(IMPORT_ISSUE_LABELS[group.issue_type] || group.issue_type) + '</span><em>' + escapeHtml(IMPORT_ISSUE_SEVERITY_LABELS[severity] || "提示") + '</em><b>' + group.count + '</b>';
  const first = group.items?.[0] || null;
  const groupAction = group.action ? '<div class="issue-action"><span>处理</span>' + escapeHtml(group.action) + (group.count === 1 ? importIssueActionMarkup(group, first) : "") + '</div>' : "";
  const items = (group.items || []).map((issue) => {
    const action = importIssueActionMarkup(group, { ...issue, sheet: group.sheet });
    return '<div class="issue-item">' + (issue.row ? '第 ' + issue.row + ' 行：' : "") + escapeHtml(issue.message) + action + '</div>';
  }).join("");
  const content = groupAction + items;
  if (severity === "error") return '<section class="issue-group error"><div class="issue-group-head">' + heading + '</div>' + content + '</section>';
  return '<details class="issue-group ' + escapeHtml(severity) + '"><summary class="issue-group-head">' + heading + '</summary>' + content + '</details>';
}

function activateImportIssueAction(action, context = {}) {
  if (action === "mapping") {
    const disclosure = $(".import-mapping-disclosure");
    disclosure.open = true;
    disclosure.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  const sourceRecord = importRecordBySource(context.sheet, context.row);
  if (action === "correction") {
    const panel = $("#importCorrectionPanel");
    if (panel.classList.contains("hidden")) return toast("该问题需要重新解析或在预览行中修改。", true);
    if (sourceRecord?.record_key && jumpToImportRecord(sourceRecord.record_key, "[data-invalid-record]")) return;
    panel.scrollIntoView({ behavior: "smooth", block: "start" });
    panel.querySelector("[data-invalid-record], [data-photo-assignment]")?.focus();
    return;
  }
  if (action === "photo") {
    if (!sourceRecord?.record_key) return toast("未能定位图片对应记录，请在预览中手工确认。", true);
    if (!jumpToImportRecord(sourceRecord.record_key, "[data-photo-assignment]")) toast("当前没有需要确认归属的图片。", true);
    return;
  }
  if (action === "reimport") {
    $("#fileInput").focus();
    toast("请重新选择修正后的源文件，再点击“解析并预览”。");
  }
}
function renderImportImages(images) {
  if (!images?.length) return "—";
  return `<div class="import-preview-images">${images.map((image) => image.valid
    ? `<span class="import-preview-image-item"><button type="button" data-import-preview-url="${escapeHtml(image.url)}" data-import-preview-meta="${escapeHtml(`${image.photo_type}${image.ambiguous ? " · 待确认" : ""}`)}" title="${escapeHtml(image.source_ref)}"><img src="${escapeHtml(image.url)}" alt="${escapeHtml(image.photo_type)}" loading="lazy" />${image.ambiguous ? '<i>?</i>' : ""}</button>${image.ambiguous ? `${importPhotoAssignmentMarkup(image)}` : ""}</span>`
    : `<span class="import-image-error" title="${escapeHtml(image.error || "图片不可读取")}">不可读</span>`).join("")}</div>`;
}

function recognitionConfidenceLabel(value) {
  const confidence = Number(value || 0);
  if (confidence >= 0.9) return "确定";
  if (confidence >= 0.85) return "建议确认";
  return "低置信";
}

function renderRecognitionEvidence(row) {
  const fields = row.recognition?.fields || {};
  const entries = Object.entries(fields).filter(([, item]) => item?.value || item?.candidates?.length);
  if (!entries.length) return "";
  const content = entries.map(([key, item]) => {
    const field = (state.preview?.fields || []).find((candidate) => candidate.key === key);
    const candidates = (item.candidates || []).filter((candidate) => candidate.value && candidate.value !== item.value);
    const needsReview = Number(item.confidence || 0) < 0.85 || candidates.some((candidate) => Number(candidate.confidence || 0) >= 0.85);
    const candidateText = candidates.length ? `；候选：${candidates.map((candidate) => `${candidate.value}（${candidate.source}）`).join(" / ")}` : "";
    return `<li class="${needsReview ? "needs-review" : ""}"><strong>${escapeHtml(field?.label || key)}</strong><span>${escapeHtml(item.value || "未自动填入")}</span><small>${escapeHtml(item.source || "") } · ${recognitionConfidenceLabel(item.confidence)}${item.evidence ? ` · ${escapeHtml(item.evidence)}` : ""}${escapeHtml(candidateText)}</small></li>`;
  }).join("");
  return `<details class="ppt-recognition-disclosure"><summary>识别依据</summary><ul>${content}</ul></details>`;
}function renderRoundtripPreview(payload) {
  const rows = payload.roundtrip_rows || [];
  const matchLabels = {
    baseline_exact: "与原表完全匹配",
    baseline_similar: "与原表疑似匹配",
    global_exact: "台账完全匹配",
    global_similar: "台账疑似匹配",
    new: "回传表新增，原表中没有",
  };
  const completenessLabels = {
    ready_review: "具备复查条件",
    incomplete: "资料不完整",
    unrectified: "未整改",
  };
  const counts = rows.reduce((result, row) => {
    result[row.completeness.completeness] = (result[row.completeness.completeness] || 0) + 1;
    if (row.match_type === "new") result.newRows += 1;
    if (row.completeness.exception_closure_candidate) result.exceptionCandidates += 1;
    return result;
  }, { ready_review: 0, incomplete: 0, unrectified: 0, newRows: 0, exceptionCandidates: 0 });
  $("#roundtripPreview").classList.remove("hidden");
  $("#roundtripPreview").innerHTML = `<div class="roundtrip-summary"><strong>回传比对</strong><span class="ready">可复查 ${counts.ready_review}</span><span>资料不完整 ${counts.incomplete}</span><span>未整改 ${counts.unrectified}</span><span>例外候选 ${counts.exceptionCandidates}</span><span>回传表新增 ${counts.newRows}</span></div><p>真实整改照片或有效整改文字均可送复查；例外候选必须由工程师人工确认，绝不自动结案。</p>`;
  $("#previewHead").innerHTML = `<tr><th>来源</th><th>问题描述</th><th>前后匹配</th><th>整改照片 / 列中文字</th><th>措施 / 状态</th><th>完整性</th><th>处理</th></tr>`;
  $("#previewRows").innerHTML = rows.map((row) => {
    const completeness = row.completeness || {};
    const matchedId = Number(row.matched_defect_id || 0);
    const candidates = [];
    if (matchedId) candidates.push({ defect_id: matchedId, description: row.matched_description || "" });
    (row.candidates || []).forEach((candidate) => {
      if (!candidates.some((item) => Number(item.defect_id) === Number(candidate.defect_id))) candidates.push(candidate);
    });
    const actionOptions = [
      `<option value="ignore" ${row.default_action === "ignore" ? "selected" : ""}>忽略（其他部门/不纳入）</option>`,
      ...candidates.map((candidate) => `<option value="update:${candidate.defect_id}" ${row.default_action === "update" && Number(candidate.defect_id) === matchedId ? "selected" : ""}>更新 ${defectNumber(candidate.defect_id)}</option>`),
      `<option value="accept_new">接纳为运营缺失</option>`,
    ].join("");
    const photoText = String(completeness.rectification_photo_text || "").trim();
    const exceptionCandidate = completeness.exception_closure_candidate
      ? `<small class="roundtrip-warning">建议人工核对：无照片例外结案（${escapeHtml(completeness.suggested_reason_category)}）</small>` : "";
    const sourceChange = row.source_changes?.length
      ? `<small class="roundtrip-warning">原始信息有 ${row.source_changes.length} 项变化，仅提示、不覆盖</small>` : "";
    return `<tr class="roundtrip-row ${escapeHtml(completeness.completeness || "")}">
      <td>${escapeHtml(row.sheet)} · ${row.row}</td>
      <td class="cell-description"><div class="cell-description-text">${escapeHtml(display(row.values?.description))}</div></td>
      <td><strong>${escapeHtml(matchLabels[row.match_type] || row.match_type)}</strong>${matchedId ? `<small>${defectNumber(matchedId)} · ${escapeHtml(row.matched_status || "")}</small>` : ""}${sourceChange}</td>
      <td>${renderImportImages(row.images)}${photoText ? `<small class="photo-text-note">列中文字：${escapeHtml(photoText)}${completeness.photo_text_only ? "（不计照片）" : ""}</small>` : ""}${exceptionCandidate}</td>
      <td><span>${escapeHtml(display(row.values?.measure, "未填写"))}</span><small>${escapeHtml(display(row.values?.raw_status, "无状态"))}</small></td>
      <td><strong class="completeness-${escapeHtml(completeness.completeness || "")}">${escapeHtml(completenessLabels[completeness.completeness] || "待判断")}</strong>${completeness.evidence_type && completeness.evidence_type !== "none" ? `<small>证据：${escapeHtml(completeness.evidence_summary || "")}</small>` : ""}${completeness.missing_fields?.length ? `<small>需处理：${escapeHtml(completeness.missing_fields.join("、"))}</small>` : ""}</td>
      <td><select data-roundtrip-decision="${escapeHtml(row.record_key)}">${actionOptions}</select></td>
    </tr>`;
  }).join("");
}
const IMPORT_ROW_EDIT_FIELDS = [
  ["serial_no", "原表序号", "input"],
  ["inspection_date", "巡检日期", "input"],
  ["inspector", "巡检人", "input"],
  ["building", "栋号", "input"],
  ["floor", "楼层", "input"],
  ["position", "轴位 / 位置描述", "textarea"],
  ["system_name", "系统", "input"],
  ["description", "问题描述 *", "textarea"],
  ["defect_level", "缺失等级", "level"],
  ["responsible_unit", "责任单位", "input"],
  ["contractor_name", "包商", "input"],
  ["liaison_name", "对接人", "input"],
  ["rectifier_name", "整改人", "input"],
  ["responsible_user_name", "责任人", "input"],
  ["suggestion", "建议", "textarea"],
  ["due_date", "计划完成日期", "input"],
  ["measure", "改善措施", "textarea"],
  ["completion_time", "整改完成时间", "input"],
  ["raw_status", "来源状态", "input"],
];

function importRowFieldMarkup(key, label, kind, value) {
  const common = `data-import-row-field="${key}"`;
  if (kind === "textarea") return `<label class="span-2"><span>${label}</span><textarea ${common}>${escapeHtml(value || "")}</textarea></label>`;
  if (kind === "level") return `<label><span>${label}</span><select ${common}>${["", "A", "B", "C"].map((item) => `<option value="${item}" ${String(value || "").toUpperCase() === item ? "selected" : ""}>${item || "未定级"}</option>`).join("")}</select></label>`;
  return `<label><span>${label}</span><input ${common} value="${escapeHtml(value || "")}" /></label>`;
}

function openImportRowEditor(recordKey) {
  const row = state.preview?.preview_rows?.find((item) => item.record_key === recordKey);
  if (!row) throw new Error("导入预览记录不存在，请重新解析文件。");
  const values = { ...(row.values || {}), ...(state.preview.row_corrections?.[recordKey] || {}) };
  state.importEditRecordKey = recordKey;
  $("#importRowEditTitle").textContent = `修改 ${row.sheet} · 第 ${row.row} 项`;
  $("#importRowEditFields").innerHTML = IMPORT_ROW_EDIT_FIELDS
    .map(([key, label, kind]) => importRowFieldMarkup(key, label, kind, values[key]))
    .join("");
  $("#importRowEditDialog").showModal();
}

function refreshImportPreviewRow(recordKey) {
  const row = state.preview?.preview_rows?.find((item) => item.record_key === recordKey);
  const tableRow = $(`[data-preview-record-key="${recordKey}"]`);
  if (!row || !tableRow) return;
  const set = (field, value) => {
    const cell = tableRow.querySelector(`[data-preview-value="${field}"]`);
    if (cell) cell.textContent = value || "—";
  };
  set("serial_no", row.values?.serial_no);
  set("inspection_date", row.values?.inspection_date);
  set("location", [row.values?.building, row.values?.floor].filter(Boolean).join(" / "));
  set("system_name", row.values?.system_name);
  set("description", row.values?.description);
  const statusCell = tableRow.querySelector('[data-preview-value="normalized_status"]');
  if (statusCell) statusCell.innerHTML = statusMarkup(row.normalized_status);
}

function applyImportRowEdit() {
  const recordKey = state.importEditRecordKey;
  const row = state.preview?.preview_rows?.find((item) => item.record_key === recordKey);
  if (!row) throw new Error("导入预览记录已失效，请重新解析文件。");
  const values = {};
  $$('[data-import-row-field]', $("#importRowEditFields")).forEach((input) => { values[input.dataset.importRowField] = input.value.trim(); });
  if (!values.description) throw new Error("问题描述为必填项。");
  state.preview.row_corrections ||= {};
  state.preview.row_corrections[recordKey] = values;
  row.values = { ...(row.values || {}), ...values };
  state.preview.corrections_dirty = true;
  refreshImportPreviewRow(recordKey);
  updateImportSelection();
  $("#importRowEditDialog").close();
}
function captureImportCorrectionDraft() {
  if (!state.preview) return;
  const draft = state.preview.correction_draft ||= { decisions: {}, corrections: {}, photo_assignments: {} };
  $$('[data-invalid-decision]').forEach((select) => { draft.decisions[select.dataset.invalidDecision] = select.value; });
  $$('[data-correction-key][data-correction-field]').forEach((input) => {
    const key = input.dataset.correctionKey;
    draft.corrections[key] ||= {};
    draft.corrections[key][input.dataset.correctionField] = input.value;
  });
  $$('[data-photo-assignment]').forEach((select) => { draft.photo_assignments[select.dataset.photoAssignment] = select.value; });
}

function importPhotoAssignmentMarkup(image) {
  const selected = state.preview?.correction_draft?.photo_assignments?.[String(image.id)] || "";
  return `<select data-photo-assignment="${escapeHtml(image.id)}"><option value="">确认归属</option><option value="缺失照片" ${selected === "缺失照片" ? "selected" : ""}>缺失照片</option><option value="整改照片" ${selected === "整改照片" ? "selected" : ""}>整改照片</option></select>`;
}

function importRecordBySource(sheet, row) {
  const sourceRow = String(row || "");
  return (state.preview?.preview_rows || []).find((item) => String(item.sheet) === String(sheet) && String(item.row) === sourceRow)
    || (state.preview?.invalid_rows || []).find((item) => String(item.sheet) === String(sheet) && String(item.row) === sourceRow)
    || null;
}

function focusImportElement(element) {
  if (!element) return;
  element.scrollIntoView({ behavior: "smooth", block: "center" });
  element.focus?.();
}

function jumpToImportRecord(recordKey, selector = "") {
  if (!state.preview) return false;
  captureImportCorrectionDraft();
  const previewIndex = (state.preview.preview_rows || []).findIndex((item) => item.record_key === recordKey);
  const correctionIndex = (state.preview.invalid_rows || []).findIndex((item) => item.record_key === recordKey);
  if (previewIndex >= 0) {
    const pageSize = Math.max(25, Number(state.preview.preview_page_size || 100));
    state.preview.preview_page = Math.floor(previewIndex / pageSize) + 1;
  }
  if (correctionIndex >= 0) {
    const pageSize = Math.max(25, Number(state.preview.correction_page_size || 50));
    state.preview.correction_page = Math.floor(correctionIndex / pageSize) + 1;
  }
  if (previewIndex < 0 && correctionIndex < 0) return false;
  renderPreview(state.preview, { keepEdits: true });
  requestAnimationFrame(() => {
    let target = null;
    if (selector) target = $$(selector).find((item) => item.closest("[data-preview-record-key]")?.dataset.previewRecordKey === recordKey || item.closest("[data-invalid-record]")?.dataset.invalidRecord === recordKey);
    target ||= $$('[data-invalid-record]').find((item) => item.dataset.invalidRecord === recordKey);
    target ||= $$('[data-preview-record-key]').find((item) => item.dataset.previewRecordKey === recordKey);
    focusImportElement(target);
  });
  return true;
}

function previewPageRows(payload) {
  const rows = payload.preview_rows || [];
  const pageSize = Math.max(25, Number(payload.preview_page_size || 100));
  const pageCount = Math.max(1, Math.ceil(rows.length / pageSize));
  const page = Math.min(pageCount, Math.max(1, Number(payload.preview_page || 1)));
  payload.preview_page = page;
  payload.preview_page_size = pageSize;
  return rows.slice((page - 1) * pageSize, page * pageSize);
}

function correctionPageRows(payload) {
  const rows = payload.invalid_rows || [];
  const pageSize = Math.max(25, Number(payload.correction_page_size || 50));
  const pageCount = Math.max(1, Math.ceil(rows.length / pageSize));
  const page = Math.min(pageCount, Math.max(1, Number(payload.correction_page || 1)));
  payload.correction_page = page;
  payload.correction_page_size = pageSize;
  return rows.slice((page - 1) * pageSize, page * pageSize);
}

function renderCorrectionPagination(payload) {
  const nav = $("#importCorrectionPagination");
  const rows = payload.invalid_rows || [];
  const pageSize = Number(payload.correction_page_size || 50);
  const pageCount = Math.ceil(rows.length / pageSize);
  nav.classList.toggle("hidden", pageCount <= 1);
  if (pageCount <= 1) {
    nav.innerHTML = "";
    return;
  }
  const page = Number(payload.correction_page || 1);
  const first = (page - 1) * pageSize + 1;
  const last = Math.min(rows.length, page * pageSize);
  nav.innerHTML = `<span>异常 ${first}—${last} / ${rows.length} 条</span><div><button class="button subtle" type="button" data-import-correction-page="${page - 1}" ${page <= 1 ? "disabled" : ""}>上一页</button><strong>${page} / ${pageCount}</strong><button class="button subtle" type="button" data-import-correction-page="${page + 1}" ${page >= pageCount ? "disabled" : ""}>下一页</button></div>`;
}

function renderImportPreviewPagination(payload) {
  const nav = $("#importPreviewPagination");
  const rows = payload.preview_rows || [];
  const pageSize = Number(payload.preview_page_size || 100);
  const pageCount = Math.ceil(rows.length / pageSize);
  nav.classList.toggle("hidden", pageCount <= 1 || payload.import_mode === "return");
  if (pageCount <= 1 || payload.import_mode === "return") {
    nav.innerHTML = "";
    return;
  }
  const page = Number(payload.preview_page || 1);
  const first = (page - 1) * pageSize + 1;
  const last = Math.min(rows.length, page * pageSize);
  nav.innerHTML = `<span>显示 ${first}—${last} / ${rows.length} 条</span><div><button class="button subtle" type="button" data-import-preview-page="${page - 1}" ${page <= 1 ? "disabled" : ""}>上一页</button><strong>${page} / ${pageCount}</strong><button class="button subtle" type="button" data-import-preview-page="${page + 1}" ${page >= pageCount ? "disabled" : ""}>下一页</button></div>`;
}function renderPreview(payload, options = {}) {
  if (options.keepEdits) captureImportCorrectionDraft();
  state.preview = payload;
  if (!options.keepEdits) {
    state.preview.mapping_dirty = false;
    state.preview.corrections_dirty = false;
    state.preview.row_corrections = {};
    state.preview.correction_draft = { decisions: {}, corrections: {}, photo_assignments: {} };
    state.preview.preview_page = 1;
    state.preview.correction_page = 1;
  }
  $("#previewPanel").classList.remove("hidden");
  const isBlankXlsx = fileExtension({ name: payload.file_name }) === ".xlsx" && Number(payload.total_rows || 0) === 0 && Number(payload.invalid_rows?.length || 0) === 0;
  $("#savePreviewAsTemplate").classList.toggle("hidden", !(state.user?.role === "admin" && isBlankXlsx));
  const includedCount = (payload.included_sheets || []).length;
  const templateState = payload.selected_template
    ? ` · 样表：${payload.selected_template.name} V${payload.selected_template.version}${payload.template_mapping_matched ? "（已匹配）" : "（未匹配，已回退）"}`
    : "";
  $("#previewMeta").textContent = `${payload.file_name} · ${payload.total_rows} 条有效记录 · ${includedCount}/${payload.sheets.length} 个来源纳入 · ${payload.issue_count} 项提示${templateState}`;
  populateSelect($("#previewPackage"), payload.package_types, "请选择包案");
  if (payload.guessed_package_type) $("#previewPackage").value = payload.guessed_package_type.id;
  const pptRows = (payload.preview_rows || []).filter((row) => row.recognition?.layout_signature);
  const pptPanel = $("#pptProfilePanel");
  pptPanel.classList.toggle("hidden", pptRows.length === 0);
  $("#savePptLayoutProfile").checked = false;
  if (pptRows.length) {
    const matched = Number(payload.ppt_profile_match_count || 0);
    $("#pptProfileTitle").textContent = matched ? "PPT 版式建议已匹配" : "PPT 版式建议";
    $("#pptProfileText").textContent = matched
      ? `发现 ${matched} 页与本机已确认版式一致，已作为识别建议；本次仍请逐页核对后入库。`
      : "识别依据来自 PPT 原生文字、表格和位置关系。确认无误后可保存本机版式建议，之后仍会先预览再导入。";
  }
  const included = new Set(payload.included_sheets || []);
  const notice = $("#duplicateNotice");
  if (payload.exact_duplicate && payload.import_mode === "baseline") {
    notice.className = "notice";
    notice.textContent = `这份表已经导入过台账；确认后只记录为发给包商的原表，不会重复新增缺失。`;
  } else if (payload.exact_duplicate) {
    notice.className = "notice danger";
    notice.textContent = `完全相同的文件已在批次 ${payload.exact_duplicate.id} 导入，本次禁止入库。`;  } else if (payload.duplicate_count && payload.import_mode !== "return") {
    notice.className = "notice";
    notice.textContent = `发现 ${payload.duplicate_count} 条疑似重复记录，默认跳过；可在预览表中勾选“仍然导入”。`;
  } else {
    notice.className = "notice hidden";
  }
  $("#sheetList").innerHTML = payload.sheets.map((sheet, index) => {
    const confidence = sheet.mapping_confidence || "none";
    const conflicts = sheet.mapping_conflicts?.length || 0;
    const recognized = (sheet.recognized_fields || []).filter((item) => ["inspection_date", "inspector", "building", "floor", "system_name"].includes(item.key));
    const recognitionText = recognized.map((item) => `${item.label}=${item.value}（${item.source}）`).join(" · ");
    return `
      <label class="sheet-item sheet-select ${confidence === "suspected" || confidence === "none" ? "needs-review" : ""}">
        <input type="checkbox" data-include-sheet="${index}" ${included.has(sheet.sheet) ? "checked" : ""} />
        <span class="sheet-main"><strong>${escapeHtml(sheet.sheet)}</strong><small>${sheet.source_title ? `标题：${escapeHtml(sheet.source_title)}` : `表头第 ${sheet.header_row || "—"} 行`}${sheet.hidden ? " · 隐藏工作表" : ""}</small>${recognitionText ? `<small class="recognition-source" title="${escapeHtml(recognitionText)}">识别：${escapeHtml(recognitionText)}</small>` : ""}</span>
        <span class="mapping-confidence ${escapeHtml(confidence)}">${escapeHtml(IMPORT_CONFIDENCE_LABELS[confidence] || confidence)}</span>
        <span>有效 ${sheet.data_rows} 条</span><span>图片 ${sheet.image_count}</span>
        ${conflicts ? `<span class="mapping-conflict">${conflicts}个字段冲突</span>` : ""}
      </label>`;
  }).join("");
  const groups = payload.issue_groups || [];
  $("#issueList").innerHTML = groups.length ? groups.map(renderImportIssueGroup).join("") : "";
  const invalidRows = payload.invalid_rows || [];
  const pagedInvalidRows = correctionPageRows(payload);
  const correctionDraft = state.preview.correction_draft || { decisions: {}, corrections: {}, photo_assignments: {} };
  const correctionFields = [
    ["description", "问题描述"], ["inspection_date", "巡检日期"], ["inspector", "巡检人"],
    ["building", "栋号"], ["floor", "楼层"], ["position", "位置"],
    ["system_name", "系统"], ["defect_level", "等级"], ["responsible_unit", "责任单位"], ["due_date", "计划完成日期"],
  ];
  $("#importCorrectionPanel").classList.toggle("hidden", invalidRows.length === 0 && !(payload.preview_rows || []).some((row) => (row.images || []).some((image) => image.ambiguous)));
  $("#importCorrectionList").innerHTML = pagedInvalidRows.map((row) => {
    const values = { ...(row.values || {}), ...(correctionDraft.corrections?.[row.record_key] || {}) };
    const decision = correctionDraft.decisions?.[row.record_key] ?? row.decision ?? "";
    return `
    <article class="import-correction-card" data-invalid-record="${row.record_key}">
      <div class="import-correction-head"><strong>${escapeHtml(row.sheet)} · 第 ${row.row} 行</strong>
        <select data-invalid-decision="${row.record_key}"><option value="">请选择处理方式</option><option value="include" ${decision === "include" ? "selected" : ""}>修正并纳入</option><option value="ignore" ${decision === "ignore" ? "selected" : ""}>本次忽略</option></select></div>
      <div class="import-correction-fields">${correctionFields.map(([key, label]) => `<label><span>${label}</span>${key === "description" || key === "position" ? `<textarea data-correction-key="${row.record_key}" data-correction-field="${key}">${escapeHtml(values[key] || "")}</textarea>` : `<input data-correction-key="${row.record_key}" data-correction-field="${key}" value="${escapeHtml(values[key] || "")}" />`}</label>`).join("")}</div>
      ${(row.images || []).some((image) => image.ambiguous) ? `<div class="import-correction-photos">${row.images.filter((image) => image.ambiguous).map((image) => `<label><span>${escapeHtml(image.source_ref || "图片")}</span>${importPhotoAssignmentMarkup(image)}</label>`).join("")}</div>` : ""}
    </article>`;
  }).join("");
  renderCorrectionPagination(payload);
  renderMapping(payload);
  const suggestedCount = Object.keys(payload.suggested_mapping || {}).length;
  $("#mappingSuggestion").classList.toggle("hidden", suggestedCount === 0);
  $("#mappingSuggestionText").textContent = suggestedCount ? `发现 ${suggestedCount} 个相同表头结构的上次人工映射，可选择套用。` : "";
  document.querySelector('#roundtripPreview').classList.add('hidden');
  document.querySelector('#roundtripPreview').innerHTML = '';
  if (payload.import_mode === 'return') {
    renderRoundtripPreview(payload);
  } else {
  const fields = ["来源", "原表序号", "日期", "栋号 / 楼层", "系统", "问题描述", "照片", "状态", "重复处理", "操作"];
  $("#previewHead").innerHTML = `<tr>${fields.map((field) => `<th>${field}</th>`).join("")}</tr>`;
  $("#previewRows").innerHTML = previewPageRows(payload).map((row) => `
    <tr data-preview-record-key="${escapeHtml(row.record_key)}">
      <td>${escapeHtml(row.sheet)} · ${row.row}</td>
      <td data-preview-value="serial_no">${escapeHtml(display(row.values.serial_no))}</td>
      <td data-preview-value="inspection_date">${escapeHtml(display(row.values.inspection_date))}</td>
      <td data-preview-value="location">${escapeHtml([row.values.building, row.values.floor].filter(Boolean).join(" / ") || "—")}</td>
      <td data-preview-value="system_name">${escapeHtml(display(row.values.system_name))}</td>
      <td class="cell-description" data-preview-value="description"><div class="cell-description-text">${escapeHtml(display(row.values.description))}</div></td>
      <td>${row.images?.length ? `<div class="import-preview-images">${row.images.map((image) => image.valid
        ? `<span class="import-preview-image-item"><button type="button" data-import-preview-url="${escapeHtml(image.url)}" data-import-preview-meta="${escapeHtml(`${image.photo_type}${image.ambiguous ? " · 待确认" : ""}`)}" title="${escapeHtml(image.source_ref)}"><img src="${escapeHtml(image.url)}" alt="${escapeHtml(image.photo_type)}" loading="lazy" />${image.ambiguous ? '<i>?</i>' : ""}</button>${image.ambiguous ? `${importPhotoAssignmentMarkup(image)}` : ""}</span>`
        : `<span class="import-image-error" title="${escapeHtml(image.error || "图片不可读取")}">不可读</span>`).join("")}</div>` : "—"}</td>
      <td data-preview-value="normalized_status">${statusMarkup(row.normalized_status)}</td>
      <td>${row.duplicate_id ? `<select class="duplicate-choice" data-fingerprint="${row.fingerprint}"><option value="skip">跳过（已有 #${row.duplicate_id}）</option><option value="import">作为新记录</option><option value="merge:${row.duplicate_id}">软合并到 #${row.duplicate_id}</option></select>` : "新记录"}</td>
      <td><button class="text-button" type="button" data-edit-import-row="${escapeHtml(row.record_key)}">修改</button>${renderRecognitionEvidence(row)}</td>
    </tr>`).join("");
  }
  renderImportPreviewPagination(payload);
  updateImportSelection();
}

function renderMapping(payload) {
  const sheets = payload.sheets.filter((sheet) => sheet.headers?.length);
  if (!sheets.length) {
    $("#mappingGrid").innerHTML = '<div class="mapping-empty">当前文件无需表格字段映射。</div>';
    return;
  }
  $("#mappingGrid").innerHTML = sheets.map((sheet) => {
    const sheetIndex = payload.sheets.indexOf(sheet);
    const fields = payload.fields.map((field) => {
      const selectedColumn = sheet.mapping?.[field.key] || "";
      const suggestions = (sheet.mapping_candidates || []).flatMap((column) =>
        (column.candidates || []).filter((candidate) => candidate.key === field.key).map((candidate) => ({ ...candidate, column: column.column, header: column.header }))
      ).sort((a, b) => b.score - a.score);
      const suggestion = suggestions[0];
      const options = sheet.headers.map((header, index) =>
        `<option value="${index + 1}" ${Number(selectedColumn) === index + 1 ? "selected" : ""}>${index + 1}. ${escapeHtml(header || "空列")}</option>`
      ).join("");
      return `<label class="mapping-field ${!selectedColumn && suggestion ? "suspected" : ""}"><span>${escapeHtml(field.label)}</span><select data-map-sheet-index="${sheetIndex}" data-map-field="${field.key}"><option value="">不导入</option>${options}</select>${!selectedColumn && suggestion ? `<small>疑似：第${suggestion.column}列“${escapeHtml(suggestion.header)}”</small>` : ""}</label>`;
    }).join("");
    return `<section class="mapping-sheet"><div class="mapping-sheet-head"><strong>${escapeHtml(sheet.sheet)}</strong><span>${escapeHtml(IMPORT_CONFIDENCE_LABELS[sheet.mapping_confidence] || sheet.mapping_confidence)}</span></div><div class="mapping-sheet-grid">${fields}</div></section>`;
  }).join("");
}

function collectImportMapping() {
  const mapping = {};
  $$("[data-map-sheet-index][data-map-field]").forEach((select) => {
    if (!select.value) return;
    const sheet = state.preview?.sheets?.[Number(select.dataset.mapSheetIndex)]?.sheet;
    if (!sheet) return;
    mapping[sheet] ||= {};
    mapping[sheet][select.dataset.mapField] = Number(select.value);
  });
  return mapping;
}

async function saveImportCorrections() {
  if (!state.preview) return;
  captureImportCorrectionDraft();
  const draft = state.preview.correction_draft || { decisions: {}, corrections: {}, photo_assignments: {} };
  const decisions = Object.fromEntries(Object.entries(draft.decisions || {}).filter(([, value]) => value));
  const corrections = { ...JSON.parse(JSON.stringify(state.preview.row_corrections || {})), ...JSON.parse(JSON.stringify(draft.corrections || {})) };
  const photoAssignments = Object.fromEntries(Object.entries(draft.photo_assignments || {}).filter(([, value]) => value));
  const result = await api(`/api/imports/${state.preview.preview_token}/corrections`, {
    method: "PUT",
    body: JSON.stringify({
      preview_revision: state.preview.preview_revision,
      included_sheets: $$('[data-include-sheet]:checked').map((input) => state.preview.sheets[Number(input.dataset.includeSheet)].sheet),
      decisions, corrections, photo_assignments: photoAssignments,
      save_ppt_layout_profile: Boolean($("#savePptLayoutProfile")?.checked),
    }),
  });
  state.preview.preview_revision = result.preview_revision;
  state.preview.unresolved_count = result.unresolved_count;
  if (result.invalid_rows) state.preview.invalid_rows = result.invalid_rows;
  (result.corrected_rows || []).forEach((corrected) => {
    const row = state.preview.preview_rows?.find((item) => item.record_key === corrected.record_key);
    if (!row) return;
    row.values = corrected.values;
    row.normalized_status = corrected.normalized_status;
    refreshImportPreviewRow(corrected.record_key);
  });
  if (state.preview.import_mode === "return" && result.roundtrip_rows) {
    state.preview.roundtrip_rows = result.roundtrip_rows;
    renderRoundtripPreview(state.preview);
  }
  state.preview.corrections_dirty = false;
  if (result.saved_ppt_layout_profiles) $("#savePptLayoutProfile").checked = false;
  toast(result.unresolved_count ? `已保存，还有 ${result.unresolved_count} 项未处理。` : (result.saved_ppt_layout_profiles ? "预览修改和 PPT 版式建议已保存，可以入库。" : "预览修改已保存，可以入库。"));
  updateImportSelection();
}

async function previewImport(file, mappingOverride = null) {
  const mode = effectiveImportMode();
  const contractor = $("#importContractor").value.trim();
  const baselineId = $("#importBaseline").value;
  if (mode === "baseline" && !contractor) throw new Error("请填写这份表要发给哪个包商。");
  if (mode === "return" && !baselineId) throw new Error("请先选择当初发给包商的原表。");
  if (mode !== "initial" && fileExtension(file) === ".pptx") throw new Error("发给包商和包商回传的文件请使用 Excel 或 CSV。");
  const form = new FormData();
  form.append("file", file);
  form.append("import_mode", mode);
  form.append("contractor_name", contractor);
  const templateId = $("#importTemplate").value;
  if (templateId) form.append("template_id", templateId);
  if (baselineId) form.append("baseline_batch_id", baselineId);
  if (mappingOverride && Object.keys(mappingOverride).length) form.append("mapping_override", JSON.stringify(mappingOverride));
  const payload = await api("/api/imports/preview", { method: "POST", body: form });
  renderPreview(payload);
  toast(mappingOverride ? "字段映射已应用，请重新确认记录和照片。" : "文件解析完成，请确认后入库。");
}
function fileExtension(file) {
  const name = String(file?.name || "").toLowerCase();
  const dot = name.lastIndexOf(".");
  return dot >= 0 ? name.slice(dot) : "";
}

function setImportFile(file) {
  const transfer = new DataTransfer();
  transfer.items.add(file);
  $("#fileInput").files = transfer.files;
  $("#fileName").textContent = file.name;
}

function resetFileDragState() {
  state.fileDragDepth = 0;
  $("#fileDropOverlay").classList.add("hidden");
  $("#fileDropOverlay").setAttribute("aria-hidden", "true");
  $("#uploadForm").classList.remove("dragging");
  $(".quick-photo-picker").classList.remove("dragging");
}

function showFileDragState(target) {
  if (!state.user || !["admin", "engineer"].includes(state.user.role)) return;
  $("#fileDropOverlay").classList.remove("hidden");
  $("#fileDropOverlay").setAttribute("aria-hidden", "false");
  $("#uploadForm").classList.toggle("dragging", Boolean(target?.closest?.("#uploadForm")));
  $(".quick-photo-picker").classList.toggle("dragging", Boolean(target?.closest?.(".quick-photo-picker")));
}

async function handleDroppedFiles(fileList) {
  if (state.dropBusy) throw new Error("已有文件正在处理，请稍候。");
  if (!state.user || !["admin", "engineer"].includes(state.user.role)) {
    throw new Error("当前身份不能导入文件。");
  }
  const files = [...fileList];
  if (!files.length) throw new Error("没有读取到可处理的文件。");
  const documents = files.filter((file) => IMPORT_FILE_EXTENSIONS.has(fileExtension(file)));
  const photos = files.filter((file) => QUICK_PHOTO_EXTENSIONS.has(fileExtension(file)));
  const unsupported = files.filter((file) => !documents.includes(file) && !photos.includes(file));
  if (unsupported.length) {
    throw new Error("不支持的文件：" + unsupported.map((file) => file.name).join("、"));
  }
  if (documents.length && photos.length) {
    throw new Error("表格/PPT与照片请分开拖入。");
  }
  if (documents.length > 1) {
    throw new Error("一次只能拖入一个 Excel、CSV 或 PPT 文件。");
  }

  state.dropBusy = true;
  try {
    if (documents.length === 1) {
      const file = documents[0];
      if (state.currentView !== "import") await navigate("import");
      setImportFile(file);
      $("#fileName").textContent = file.name + " · 正在解析";
      toast("正在解析文件，请稍候。");
      try {
        await previewImport(file);
      } finally {
        $("#fileName").textContent = file.name;
      }
      return;
    }
    if (photos.length) {
      if (state.currentView !== "quick") await navigate("quick");
      await addQuickPhotos(photos);
      $("#quickDescription").focus();
      toast("已加入 " + photos.length + " 张照片，请填写问题描述后保存。");
    }
  } finally {
    state.dropBusy = false;
  }
}

async function commitImport() {
  if (!state.preview || (state.preview.exact_duplicate && state.preview.import_mode !== "baseline")) return;
  const includedSheets = $$('[data-include-sheet]:checked').map((input) => state.preview.sheets[Number(input.dataset.includeSheet)].sheet);
  if (!includedSheets.length) throw new Error("请至少选择一个需要导入的工作表。");
  const mapping = collectImportMapping();
  const duplicateDecisions = {};
  $$(".duplicate-choice").forEach((select) => {
    duplicateDecisions[select.dataset.fingerprint] = select.value;
  });
  const roundtripDecisions = {};
  $$('[data-roundtrip-decision]').forEach((select) => {
    const [action, id] = select.value.split(":");
    roundtripDecisions[select.dataset.roundtripDecision] = {
      action,
      defect_id: id ? Number(id) : null,
    };
  });
  const payload = {
    preview_token: state.preview.preview_token,
    preview_revision: state.preview.preview_revision,
    import_mode: state.preview.import_mode || "initial",
    package_type_id: $("#previewPackage").value,
    mapping_override: mapping,
    included_sheets: includedSheets,
    duplicate_decisions: duplicateDecisions,
    roundtrip_decisions: roundtripDecisions,
  };
  const result = await api("/api/imports/commit", { method: "POST", body: JSON.stringify(payload) });
  if (result.import_mode === "return") {
    toast(`回传已登记：更新 ${result.applied} 条，接纳新增 ${result.accepted_new} 条，忽略 ${result.ignored} 条；可复查 ${result.ready_review} 条。`);
  } else if (result.import_mode === "baseline") {
    toast(`已记录发给包商的原表：新增 ${result.inserted} 条，关联已有台账 ${result.baseline_linked || 0} 条。`);
  } else {
    toast(`导入完成：新增 ${result.inserted} 条，软合并 ${result.merged_duplicates || 0} 条，跳过重复 ${result.skipped_duplicates} 条。`);
  }
  state.preview = null;
  $("#previewPanel").classList.add("hidden");
  $("#uploadForm").reset();
  $("#fileName").textContent = "未选择文件";
  updateImportModeFields();
  await loadImports();
}

      return {
        renderPreview,
        loadImports,
        effectiveImportMode,
        updateImportModeFields,
        updateImportSelection,
        importIssueActionMarkup,
        renderImportIssueGroup,
        activateImportIssueAction,
        renderImportImages,
        recognitionConfidenceLabel,
        renderRecognitionEvidence,
        importRowFieldMarkup,
        openImportRowEditor,
        refreshImportPreviewRow,
        applyImportRowEdit,
        captureImportCorrectionDraft,
        importPhotoAssignmentMarkup,
        importRecordBySource,
        focusImportElement,
        jumpToImportRecord,
        previewPageRows,
        correctionPageRows,
        renderCorrectionPagination,
        renderImportPreviewPagination,
        renderMapping,
        collectImportMapping,
        saveImportCorrections,
        previewImport,
        fileExtension,
        setImportFile,
        resetFileDragState,
        showFileDragState,
        handleDroppedFiles,
        commitImport,
      };
    }
  };
})();
