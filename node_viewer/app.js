const medicalFiles = document.querySelector("#medicalFiles");
const selectedFiles = document.querySelector("#selectedFiles");
const analyzeButton = document.querySelector("#analyzeButton");
const uploadStatus = document.querySelector("#uploadStatus");
const patientName = document.querySelector("#patientName");
const editPatientName = document.querySelector("#editPatientName");
const recordNumber = document.querySelector("#recordNumber");
const editRecordNumber = document.querySelector("#editRecordNumber");
const patientEditPanel = document.querySelector("#patientEditPanel");
const patientEditLabel = document.querySelector("#patientEditLabel");
const patientEditInput = document.querySelector("#patientEditInput");
const patientEditCancel = document.querySelector("#patientEditCancel");
const patientEditSave = document.querySelector("#patientEditSave");
const caseSummary = document.querySelector("#caseSummary");
const nodeList = document.querySelector("#nodeList");
const pageViewer = document.querySelector("#pageViewer");
const currentNodeName = document.querySelector("#currentNodeName");
const currentPageText = document.querySelector("#currentPageText");
const previousPage = document.querySelector("#previousPage");
const nextPage = document.querySelector("#nextPage");
const applyManualBtn = document.querySelector("#applyManualBtn");
const applyBadge = document.querySelector("#applyBadge");
const cancelButton = document.querySelector("#cancelButton");
const newCaseBtn = document.querySelector("#newCaseBtn");
const resetOverridesBtn = document.querySelector("#resetOverridesBtn");

let caseData = null;
let activeNodeId = null;
let activeNodePages = [];
let activePageIndex = 0;
let elapsedTimer = null;
let lastWallSeconds = null;
let pageObserver = null;
let currentAbortController = null;
let isAnalyzing = false;
// page_id → 已提交的目标节点名（待应用）
let pendingOverrides = {};

function escapeText(value, fallback = "") {
  const text = String(value ?? "").trim();
  return text || fallback;
}

function pageNumber(page) {
  return Number(page.page_number ?? page.page ?? 0);
}

function renderPatient() {
  const patient = caseData?.patient || {};
  const manual = patient._manual || {};

  const displayName = manual.patient_name || patient.patient_name;
  patientName.textContent = escapeText(displayName, "患者姓名待识别");
  if (manual.patient_name) {
    const mark = document.createElement("span");
    mark.className = "manual-mark";
    mark.textContent = "已手动填写";
    patientName.appendChild(mark);
  }

  const number = escapeText(manual.medical_record_number || patient.medical_record_number);
  recordNumber.textContent = number ? `病案号：${number}` : "病案号待识别";
  if (manual.medical_record_number) {
    const mark = document.createElement("span");
    mark.className = "manual-mark";
    mark.textContent = "已手动填写";
    recordNumber.appendChild(mark);
  }
}

let _editFieldKey = null;

function openPatientEditPanel(fieldKey) {
  if (!caseData) return;
  _editFieldKey = fieldKey;
  const isName = fieldKey === "patient_name";
  patientEditLabel.textContent = isName ? "修改患者姓名" : "修改病案号";
  patientEditInput.placeholder = isName ? "输入患者姓名" : "输入病案号";
  const manual = caseData.patient?._manual || {};
  patientEditInput.value = manual[fieldKey] ?? caseData.patient?.[fieldKey] ?? "";
  patientEditPanel.hidden = false;
  patientEditInput.focus();
  patientEditInput.select();
}

function closePatientEditPanel() {
  patientEditPanel.hidden = true;
  _editFieldKey = null;
}

async function commitPatientEdit() {
  if (!_editFieldKey || !caseData) return;
  const field = _editFieldKey;
  const val = patientEditInput.value.trim() || null;
  patientEditSave.disabled = true;
  try {
    const res = await fetch("/api/patient", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ field, value: val }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    caseData.patient = data.patient;
    closePatientEditPanel();
    renderPatient();
    refreshResetOverridesState();
  } catch (err) {
    alert(`保存失败：${err.message}`);
  } finally {
    patientEditSave.disabled = false;
  }
}

function renderNodes() {
  nodeList.innerHTML = "";
  caseData.nodes.forEach((node) => {
    const item = document.createElement("div");
    item.className = "node-item" + (node.node_id === activeNodeId ? " active" : "");
    item.dataset.nodeId = node.node_id;

    const dot = document.createElement("span");
    dot.className = "node-dot";
    dot.setAttribute("aria-hidden", "true");

    // 节点名：普通显示 / 编辑输入框（二选一）
    const label = document.createElement("span");
    label.className = "node-label";
    label.textContent = escapeText(node.name, "其他记录");

    const count = document.createElement("span");
    count.className = "node-count";
    count.textContent = `${Number(node.page_count || 0)}页`;

    // ✏ 编辑按钮
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "node-edit-btn";
    editBtn.title = "重命名节点";
    editBtn.textContent = "✏";
    editBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      startNodeRename(node, item, label, editBtn);
    });

    // 点击节点主体跳转（不含编辑按钮）
    item.addEventListener("click", (e) => {
      if (e.target === editBtn) return;
      focusNode(node);
    });

    item.append(dot, label, count, editBtn);

    if (node.status === "need_review") {
      const review = document.createElement("span");
      review.className = "review-mark";
      review.textContent = "待复核";
      review.title = "需要人工复核";
      item.appendChild(review);
    }

    nodeList.appendChild(item);
  });
  const totalOcrSeconds = caseData.pages.reduce((s, p) => s + (p.ocr_seconds ?? 0), 0);
  let summaryText = `${caseData.nodes.length} 个节点，共 ${caseData.pages.length} 页`;
  if (lastWallSeconds != null) summaryText += `，总耗时 ${lastWallSeconds.toFixed(1)}s`;
  if (totalOcrSeconds > 0) summaryText += `（OCR 推理 ${totalOcrSeconds.toFixed(1)}s）`;
  caseSummary.textContent = summaryText;
}

async function startNodeRename(node, item, label, editBtn) {
  // 防止重复触发
  if (item.querySelector(".node-rename-input")) return;

  const originalName = label.textContent;
  label.hidden = true;
  editBtn.hidden = true;

  const input = document.createElement("input");
  input.type = "text";
  input.className = "node-rename-input";
  input.value = originalName;
  item.insertBefore(input, label.nextSibling);
  input.focus();
  input.select();

  const cancel = () => {
    input.remove();
    label.hidden = false;
    editBtn.hidden = false;
  };

  const confirm = async () => {
    if (input.disabled) return;
    const newName = input.value.trim();
    if (!newName || newName === originalName) { cancel(); return; }
    input.disabled = true;
    try {
      const res = await fetch("/api/rename-node", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ node_id: node.node_id, new_name: newName }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "重命名失败");
      // 立即更新本地显示
      label.textContent = newName;
      node.name = newName;
      // 更新 pendingOverrides 不需要，但要更新徽标
      const oldPending = Object.keys(pendingOverrides).length;
      applyBadge.textContent = String(data.pending);
      applyBadge.hidden = data.pending === 0;
      applyManualBtn.disabled = data.pending === 0;
      if (data.pending > 0) applyManualBtn.disabled = false;
      // 在节点名后加改动标记
      if (!item.querySelector(".node-renamed-mark")) {
        const mark = document.createElement("span");
        mark.className = "node-renamed-mark";
        mark.textContent = "已改名";
        item.insertBefore(mark, item.querySelector(".node-count"));
      }
    } catch (err) {
      alert(`重命名失败：${err.message}`);
    } finally {
      input.remove();
      label.hidden = false;
      editBtn.hidden = false;
    }
  };

  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); confirm(); }
    if (e.key === "Escape") cancel();
  });
  input.addEventListener("blur", () => {
    // 短暂延迟避免与 Enter 冲突
    setTimeout(() => { if (document.activeElement !== input) confirm(); }, 100);
  });
}

function focusNode(node) {
  activeNodeId = node.node_id;
  document.querySelectorAll(".node-item").forEach((el) => {
    const active = el.dataset.nodeId === node.node_id;
    el.classList.toggle("active", active);
  });
  currentNodeName.textContent = escapeText(node.name, "其他记录");
  activeNodePages = caseData.pages
    .filter((page) => page.node_id === node.node_id)
    .sort((left, right) => pageNumber(left) - pageNumber(right));
  renderNodePages();
  goToPageIndex(0);
}

function observeNodePages() {
  if (pageObserver) pageObserver.disconnect();
  pageObserver = new IntersectionObserver(
    (entries) => {
      const mostVisible = entries
        .filter((entry) => entry.isIntersecting)
        .sort((left, right) => right.intersectionRatio - left.intersectionRatio)[0];
      if (!mostVisible) return;
      const index = Number(mostVisible.target.dataset.pageIndex);
      if (!Number.isNaN(index) && index !== activePageIndex) {
        activePageIndex = index;
        updatePageNav();
      }
    },
    { root: pageViewer, threshold: [0.1, 0.5] },
  );
  pageViewer.querySelectorAll(".medical-page").forEach((el) => pageObserver.observe(el));
}

function renderNodePages() {
  if (pageObserver) pageObserver.disconnect();
  pageViewer.innerHTML = "";
  pageViewer.scrollTop = 0;

  if (!activeNodePages.length) {
    pageViewer.innerHTML = `<div class="empty-state"><strong>该节点暂无页面</strong></div>`;
    updatePageNav();
    return;
  }

  activeNodePages.forEach((page, index) => {
    const section = document.createElement("section");
    section.className = "medical-page";
    section.id = `page-${page.page_id}`;
    section.dataset.pageId = page.page_id;
    section.dataset.pageIndex = String(index);

    const header = document.createElement("header");
    header.className = "page-label";
    const label = document.createElement("div");
    const pageTitle = document.createElement("strong");
    pageTitle.textContent = `第 ${pageNumber(page)} 页`;
    const rawTitle = document.createElement("span");
    rawTitle.textContent = escapeText(page.raw_title || page.recognized_name, "");
    label.append(pageTitle, rawTitle);
    header.appendChild(label);

    // 手动改动标记
    if (pendingOverrides[page.page_id]) {
      const mark = document.createElement("span");
      mark.className = "manual-assign-mark";
      mark.textContent = `✏ → ${pendingOverrides[page.page_id]}`;
      header.appendChild(mark);
    } else if (page.need_review) {
      const status = document.createElement("span");
      status.className = "page-status";
      status.textContent = "待复核";
      header.appendChild(status);
    }

    // 归属改动按钮（始终显示）
    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "assign-toggle" + (pendingOverrides[page.page_id] ? " pending" : "");
    toggleBtn.textContent = "改动归属";
    header.appendChild(toggleBtn);

    // 归属面板（默认隐藏）
    const assignPanel = buildAssignPanel(page, section);
    assignPanel.hidden = true;
    toggleBtn.addEventListener("click", () => {
      assignPanel.hidden = !assignPanel.hidden;
    });

    const imageShell = document.createElement("div");
    imageShell.className = "page-image-shell";
    const image = document.createElement("img");
    image.src = `/api/pages/${encodeURIComponent(page.page_id)}?case=${encodeURIComponent(caseData.case_id || "")}`;
    image.alt = `病历第 ${pageNumber(page)} 页`;
    image.loading = index < 2 ? "eager" : "lazy";
    image.addEventListener("error", () => {
      imageShell.classList.add("image-error");
      imageShell.textContent = `第 ${pageNumber(page)} 页图片加载失败`;
    });
    imageShell.appendChild(image);

    // OCR 信息栏
    const ocrInfo = document.createElement("div");
    ocrInfo.className = "page-ocr-info";

    const conf = page.confidence ?? null;
    const confSpan = document.createElement("span");
    confSpan.className = "ocr-info-item";
    if (conf !== null) {
      const confClass = conf >= 0.85 ? "conf-high" : conf >= 0.6 ? "conf-mid" : "conf-low";
      confSpan.innerHTML = `置信度：<strong class="${confClass}">${(conf * 100).toFixed(1)}%</strong>`;
    } else {
      confSpan.innerHTML = `置信度：<strong class="conf-unknown">—</strong>`;
    }
    ocrInfo.appendChild(confSpan);

    const modelLabels = {
      v6_tiny: "快速模型",
      v5_mobile_fallback: "精准模型(回退)",
      v6_tiny_fallback_miss: "快速模型(回退无改善)",
    };
    if (page.ocr_model) {
      const modelSpan = document.createElement("span");
      modelSpan.className = "ocr-info-item";
      const isFallback = page.ocr_model !== "v6_tiny";
      modelSpan.innerHTML = `模型：<span class="${isFallback ? "model-fallback" : ""}">${modelLabels[page.ocr_model] || page.ocr_model}</span>`;
      ocrInfo.appendChild(modelSpan);
    }

    if (page.ocr_seconds != null) {
      const timeSpan = document.createElement("span");
      timeSpan.className = "ocr-info-item";
      timeSpan.innerHTML = `推理耗时：<span>${page.ocr_seconds.toFixed(3)}s</span>`;
      ocrInfo.appendChild(timeSpan);
    }

    if (page.rotation_applied && page.rotation_applied !== 0) {
      const rotSpan = document.createElement("span");
      rotSpan.className = "ocr-info-item ocr-info-rotation";
      rotSpan.innerHTML = `已旋转 ${page.rotation_applied}°`;
      ocrInfo.appendChild(rotSpan);
    }

    section.append(header, assignPanel, imageShell, ocrInfo);
    pageViewer.appendChild(section);
  });
  observeNodePages();
}

function goToPageIndex(index) {
  if (!activeNodePages.length) {
    activePageIndex = 0;
    updatePageNav();
    return;
  }
  activePageIndex = Math.max(0, Math.min(index, activeNodePages.length - 1));
  updatePageNav();
  if (activePageIndex === 0) {
    pageViewer.scrollTop = 0;
    return;
  }
  const page = activeNodePages[activePageIndex];
  document
    .querySelector(`#page-${CSS.escape(page.page_id)}`)
    ?.scrollIntoView({ behavior: "smooth", block: "start" });
}

function updatePageNav() {
  if (!activeNodePages.length) {
    currentPageText.textContent = "";
    previousPage.disabled = true;
    nextPage.disabled = true;
    return;
  }
  currentPageText.textContent = `第 ${activePageIndex + 1} / ${activeNodePages.length} 页`;
  previousPage.disabled = activePageIndex === 0;
  nextPage.disabled = activePageIndex === activeNodePages.length - 1;
}

function updateApplyBtn() {
  const count = Object.keys(pendingOverrides).length;
  applyManualBtn.disabled = count === 0;
  applyBadge.hidden = count === 0;
  applyBadge.textContent = String(count);
}

function buildAssignPanel(page, section) {
  const panel = document.createElement("div");
  panel.className = "assign-panel";

  const label = document.createElement("label");
  label.textContent = "重新归属到：";

  const select = document.createElement("select");
  select.className = "assign-select";

  // 当前节点作为默认选项
  const currentOpt = document.createElement("option");
  currentOpt.value = "";
  currentOpt.textContent = `（当前：${escapeText(page.node_name, "未归属")}）`;
  select.appendChild(currentOpt);

  // 所有已有节点
  (caseData?.nodes || []).forEach((node) => {
    const opt = document.createElement("option");
    opt.value = node.name;
    opt.textContent = node.name;
    select.appendChild(opt);
  });

  // 新建节点选项
  const newOpt = document.createElement("option");
  newOpt.value = "__new__";
  newOpt.textContent = "── 新建节点 ──";
  select.appendChild(newOpt);

  // 自定义输入框（仅选"新建节点"时显示）
  const customInput = document.createElement("input");
  customInput.type = "text";
  customInput.className = "assign-custom";
  customInput.placeholder = "输入新节点名称";
  customInput.hidden = true;

  select.addEventListener("change", () => {
    customInput.hidden = select.value !== "__new__";
    if (!customInput.hidden) customInput.focus();
  });

  const actions = document.createElement("div");
  actions.className = "assign-actions";

  // 撤销此页的待应用改动，并还原页头标记
  async function clearPageOverride() {
    if (!pendingOverrides[page.page_id]) return;
    try {
      const res = await fetch("/api/manual-assign", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ page_id: page.page_id, node_name: page.node_name }),
      });
      const data = await res.json();
      if (!res.ok || !data.was_cleared) return;
      delete pendingOverrides[page.page_id];
      const header = section.querySelector(".page-label");
      const mark = header.querySelector(".manual-assign-mark");
      const toggle = header.querySelector(".assign-toggle");
      if (mark) {
        if (page.need_review) {
          mark.className = "page-status";
          mark.textContent = "待复核";
        } else {
          mark.remove();
        }
      }
      if (toggle) toggle.classList.remove("pending");
      updateApplyBtn();
    } catch (_) {}
  }

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.textContent = "取消";
  cancelBtn.addEventListener("click", async () => {
    panel.hidden = true;
    select.value = "";
    customInput.hidden = true;
    // 若此页有待改动，取消 = 撤销该改动
    await clearPageOverride();
  });

  const confirmBtn = document.createElement("button");
  confirmBtn.type = "button";
  confirmBtn.className = "primary";
  confirmBtn.textContent = "确认改动";
  confirmBtn.addEventListener("click", async () => {
    let targetName = select.value === "__new__"
      ? customInput.value.trim()
      : select.value.trim();
    if (!targetName) {
      // 选了"（当前：XXXX）"占位项：若有待改动则视为撤销，否则直接关闭
      if (pendingOverrides[page.page_id]) {
        targetName = page.node_name;
      } else {
        panel.hidden = true;
        return;
      }
    }
    // 若选回原节点且当前无待应用改动，直接关闭面板
    if (targetName === page.node_name && !pendingOverrides[page.page_id]) {
      panel.hidden = true;
      return;
    }
    confirmBtn.disabled = true;
    try {
      const res = await fetch("/api/manual-assign", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ page_id: page.page_id, node_name: targetName }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "请求失败");

      panel.hidden = true;
      const header = section.querySelector(".page-label");
      const mark = header.querySelector(".manual-assign-mark");
      const toggle = header.querySelector(".assign-toggle");
      const status = header.querySelector(".page-status");

      if (data.was_cleared) {
        // 目标节点与当前归属相同，视为撤销待改动（页面保持原节点）
        delete pendingOverrides[page.page_id];
        if (mark) {
          if (page.need_review) {
            mark.className = "page-status";
            mark.textContent = "待复核";
          } else {
            mark.remove();
          }
        }
        if (toggle) toggle.classList.remove("pending");
        // 给用户一个明确的反馈，避免"改名没效果"的困惑
        const hint = document.createElement("span");
        hint.className = "page-status";
        hint.textContent = `已还原：${targetName}`;
        hint.style.cssText = "color:#2468b4;font-size:11px;margin-left:4px;";
        const hdr = section.querySelector(".page-label");
        if (hdr) {
          hdr.appendChild(hint);
          setTimeout(() => hint.remove(), 3000);
        }
      } else {
        // 正常设置改动：更新页头标记
        pendingOverrides[page.page_id] = targetName;
        if (mark) mark.textContent = `✏ → ${targetName}`;
        else if (status) {
          status.className = "manual-assign-mark";
          status.textContent = `✏ → ${targetName}`;
        } else {
          const newMark = document.createElement("span");
          newMark.className = "manual-assign-mark";
          newMark.textContent = `✏ → ${targetName}`;
          header.insertBefore(newMark, toggle);
        }
        if (toggle) toggle.classList.add("pending");
      }
      updateApplyBtn();
    } catch (err) {
      alert(`改动失败：${err.message}`);
    } finally {
      confirmBtn.disabled = false;
    }
  });

  actions.append(cancelBtn, confirmBtn);
  panel.append(label, select, customInput, actions);
  return panel;
}

async function applyManual() {
  const prevNodeName = caseData?.nodes?.find((n) => n.node_id === activeNodeId)?.name;
  applyManualBtn.disabled = true;
  try {
    const res = await fetch("/api/apply-manual", { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "应用失败");
    pendingOverrides = {};
    updateApplyBtn();
    renderCase(data);
    // 尝试回到之前的节点
    if (prevNodeName) {
      const target = data.nodes?.find((n) => n.name === prevNodeName);
      if (target) focusNode(target);
    }
  } catch (err) {
    alert(`应用失败：${err.message}`);
    updateApplyBtn();
  }
}

function renderCase(data) {
  caseData = data;
  renderPatient();
  renderNodes();
  updateApplyBtn();
  newCaseBtn.disabled = false;
  refreshResetOverridesState();
  if (caseData.nodes.length > 0) {
    focusNode(caseData.nodes[0]);
  } else {
    pageViewer.innerHTML = `<div class="empty-state"><strong>未识别到任何节点</strong></div>`;
    currentNodeName.textContent = "病历预览";
    currentPageText.textContent = "";
    previousPage.disabled = true;
    nextPage.disabled = true;
  }
}

// 查数据库确认这份案例是否真的存过可清除的改动，据此设置"清除改动"按钮是否可点，
// 避免数据库里其实什么都没存过时按钮一直可点、点了却提示"暂无已保存的改动"的误导
async function refreshResetOverridesState() {
  try {
    const res = await fetch("/api/has-overrides", { cache: "no-store" });
    const data = await res.json();
    resetOverridesBtn.disabled = !data.has_overrides;
  } catch (_) {
    resetOverridesBtn.disabled = true;
  }
}

async function resetOverrides() {
  if (!caseData) return;
  if (!window.confirm("确定清除此PDF的已保存人工改动吗？\n\n当前页面不变，下次重新识别同一份文件时将显示原始OCR结果。")) return;
  resetOverridesBtn.disabled = true;
  try {
    const res = await fetch("/api/reset-overrides", { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    if (data.deleted) {
      uploadStatus.textContent = "已清除保存的改动，重新识别此文件时将显示原始OCR结果";
      uploadStatus.classList.remove("error", "success");
    } else {
      uploadStatus.textContent = "此文件暂无已保存的改动";
      uploadStatus.classList.remove("error", "success");
    }
  } catch (err) {
    alert(`操作失败：${err.message}`);
  } finally {
    refreshResetOverridesState();
  }
}

async function resetCase() {
  if (!caseData) return;
  if (!window.confirm("确定清除当前病历并开始新的检测吗？\n\n（已应用的节点改动已保存，下次识别同一份PDF时会自动恢复）")) return;
  newCaseBtn.disabled = true;
  try {
    const res = await fetch("/api/reset", { method: "POST" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    renderEmpty();
  } catch (err) {
    alert(`重置失败：${err.message}`);
    newCaseBtn.disabled = false;
  }
}

function renderEmpty() {
  if (pageObserver) pageObserver.disconnect();
  caseData = null;
  activeNodeId = null;
  activeNodePages = [];
  activePageIndex = 0;
  pendingOverrides = {};
  updateApplyBtn();
  newCaseBtn.disabled = true;
  resetOverridesBtn.disabled = true;
  patientName.textContent = "患者姓名待识别";
  recordNumber.textContent = "病案号待识别";
  closePatientEditPanel();
  caseSummary.textContent = "请先上传 PDF 或图片";
  nodeList.innerHTML = "";
  currentNodeName.textContent = "病历预览";
  currentPageText.textContent = "";
  previousPage.disabled = true;
  nextPage.disabled = true;
  pageViewer.innerHTML = `
    <div class="empty-state">
      <strong>等待病历文件</strong>
      <span>从左侧上传 PDF 或图片后，将在这里生成病历页面和节点。</span>
    </div>
  `;
}

function validateFiles(files) {
  if (!files.length) return "请选择 PDF 或图片文件";
  const pdfFiles = files.filter((file) => file.name.toLowerCase().endsWith(".pdf"));
  if (pdfFiles.length > 1) return "每次只能上传一个 PDF 文件";
  if (pdfFiles.length === 1 && files.length > 1) {
    return "PDF 不能与图片同时上传，请分开处理";
  }
  return "";
}

function updateSelectedFiles() {
  const files = [...medicalFiles.files];
  if (files.length) renderEmpty();
  const validationError = validateFiles(files);
  analyzeButton.disabled = Boolean(validationError) || files.length === 0;
  selectedFiles.textContent = files.length
    ? files.map((file) => file.name).join("、")
    : "尚未选择文件";
  uploadStatus.textContent = files.length ? validationError : "";
  uploadStatus.classList.toggle("error", Boolean(validationError));
}

function beginElapsedStatus() {
  const startedAt = Date.now();
  uploadStatus.classList.remove("error", "success");
  const update = () => {
    const seconds = Math.floor((Date.now() - startedAt) / 1000);
    uploadStatus.textContent = `正在进行 OCR 和节点生成，已等待 ${seconds} 秒，请勿关闭页面...`;
  };
  update();
  elapsedTimer = window.setInterval(update, 1000);
}

function endElapsedStatus() {
  window.clearInterval(elapsedTimer);
  elapsedTimer = null;
}

// 直接上传的图片（尤其手机拍照）分辨率往往远超 OCR 实际需要的水平，上传前在
// 浏览器端先缩小，能同时减少上传流量和服务器解码耗时（2026-07-07 实测：66 张
// 3968×5611 的真实病历图片，原图358MB耗时105~114s，浏览器端缩小到1600px宽+转
// JPEG 后降到30MB、耗时68.74s，识别结果完全一致）。
const FRONTEND_RESIZE_MAX_WIDTH = 1600;
const FRONTEND_RESIZE_QUALITY = 0.9;

// 把过大的图片在上传前缩小；任何一步失败（浏览器不支持、解码失败等）都直接
// 返回原始文件，绝不阻断或影响正常上传流程——这是比"提速"更高的优先级。
async function resizeImageForUpload(file) {
  try {
    if (!file.type || !file.type.startsWith("image/")) return file;
    // imageOrientation: "from-image" 让手机照片自带的 EXIF 旋转信息被正确应用到
    // 像素上，避免缩放后画面方向跟原图不一致
    const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
    const { width, height } = bitmap;
    if (!width || width <= FRONTEND_RESIZE_MAX_WIDTH) {
      bitmap.close?.();
      return file;
    }
    const scale = FRONTEND_RESIZE_MAX_WIDTH / width;
    const targetWidth = FRONTEND_RESIZE_MAX_WIDTH;
    const targetHeight = Math.max(1, Math.round(height * scale));
    const canvas = document.createElement("canvas");
    canvas.width = targetWidth;
    canvas.height = targetHeight;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(bitmap, 0, 0, targetWidth, targetHeight);
    bitmap.close?.();
    const blob = await new Promise((resolve) =>
      canvas.toBlob(resolve, "image/jpeg", FRONTEND_RESIZE_QUALITY)
    );
    if (!blob) return file;
    const newName = file.name.replace(/\.[^./\\]+$/, "") + ".jpg";
    return new File([blob], newName, { type: "image/jpeg" });
  } catch (err) {
    console.warn("图片预缩放失败，改为直接上传原图：", err);
    return file;
  }
}

async function analyzeSelectedFiles() {
  const files = [...medicalFiles.files];
  const validationError = validateFiles(files);
  if (validationError) {
    uploadStatus.textContent = validationError;
    uploadStatus.classList.add("error");
    return;
  }

  // PDF 不经过缩放（PDF 渲染分辨率本身受 pdf_scale 控制，且 validateFiles 已保证
  // PDF 不会和图片混在一起上传），只有直接上传的图片才尝试预缩放。
  const isPdfUpload = files.some((file) => file.name.toLowerCase().endsWith(".pdf"));
  // 必须逐张顺序处理（for 循环 + await），不能用 Promise.all 并发——
  // createImageBitmap 解码出的位图未压缩，一张 4000×5000 左右的照片解码后就有
  // 将近 80~90MB，Promise.all 会让所有图片同时开始解码，几十张图叠加起来会在
  // 极短时间内占用数 GB 内存，导致浏览器/系统卡死甚至崩溃（2026-07-07 实测
  // 复现）。逐张处理时，同一时刻内存里最多只有一张图片的解码结果。
  let uploadFiles = files;
  if (!isPdfUpload) {
    uploadFiles = [];
    for (let i = 0; i < files.length; i++) {
      uploadStatus.textContent = `正在处理图片 ${i + 1}/${files.length}...`;
      uploadFiles.push(await resizeImageForUpload(files[i]));
    }
  }

  const formData = new FormData();
  uploadFiles.forEach((file) => formData.append("files", file, file.name));
  currentAbortController = new AbortController();
  isAnalyzing = true;
  analyzeButton.disabled = true;
  cancelButton.hidden = false;
  cancelButton.disabled = false;
  const analyzeStartedAt = Date.now();
  beginElapsedStatus();
  try {
    const response = await fetch("/api/analyze", {
      method: "POST",
      body: formData,
      signal: currentAbortController.signal,
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    lastWallSeconds = (Date.now() - analyzeStartedAt) / 1000;
    renderCase(data);
    uploadStatus.textContent = `识别完成：${data.pages.length} 页，生成 ${data.nodes.length} 个节点`;
    uploadStatus.classList.add("success");
  } catch (error) {
    if (error.name === "AbortError") {
      medicalFiles.value = "";
      updateSelectedFiles();
      uploadStatus.textContent = "识别已取消，请重新选择文件";
      uploadStatus.classList.remove("error", "success");
    } else if (error.message && error.message.includes("正在运行")) {
      uploadStatus.textContent = "上次识别尚未完全停止，请稍候片刻再试";
      uploadStatus.classList.add("error");
    } else {
      uploadStatus.textContent = escapeText(error.message, "识别失败");
      uploadStatus.classList.add("error");
    }
  } finally {
    endElapsedStatus();
    isAnalyzing = false;
    currentAbortController = null;
    analyzeButton.disabled = Boolean(validateFiles([...medicalFiles.files])) || medicalFiles.files.length === 0;
    cancelButton.hidden = true;
  }
}

async function cancelAnalysis() {
  if (!isAnalyzing) return;
  cancelButton.disabled = true;
  uploadStatus.textContent = "正在取消，等待当前页完成...";
  uploadStatus.classList.remove("error", "success");
  try {
    await fetch("/api/cancel", { method: "POST" });
  } catch (_) {}
  currentAbortController?.abort();
}

async function loadExistingCase() {
  try {
    const response = await fetch("/api/case", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    if (data.case_id && data.pages?.length) renderCase(data);
    else renderEmpty();
  } catch (error) {
    renderEmpty();
    uploadStatus.textContent = `服务连接失败：${escapeText(error.message)}`;
    uploadStatus.classList.add("error");
  }
}

medicalFiles.addEventListener("change", () => {
  updateSelectedFiles();
  if (isAnalyzing) cancelAnalysis();
});
analyzeButton.addEventListener("click", analyzeSelectedFiles);
cancelButton.addEventListener("click", cancelAnalysis);
previousPage.addEventListener("click", () => goToPageIndex(activePageIndex - 1));
nextPage.addEventListener("click", () => goToPageIndex(activePageIndex + 1));
editPatientName.addEventListener("click", () => openPatientEditPanel("patient_name"));
editRecordNumber.addEventListener("click", () => openPatientEditPanel("medical_record_number"));
patientEditCancel.addEventListener("click", closePatientEditPanel);
patientEditSave.addEventListener("click", commitPatientEdit);
patientEditInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") commitPatientEdit();
  if (e.key === "Escape") closePatientEditPanel();
});
applyManualBtn.addEventListener("click", applyManual);
newCaseBtn.addEventListener("click", resetCase);
resetOverridesBtn.addEventListener("click", resetOverrides);

loadExistingCase();

// 热重载：比对服务器启动ID，检测到重启后自动刷新页面
// knownId 存入 localStorage，浏览器关闭重开或标签切回均可检测差异
(function startHotReload() {
  const STORAGE_KEY = "case_analysis_server_id";

  async function checkServerId() {
    try {
      const res = await fetch("/api/server-id", { cache: "no-store" });
      if (!res.ok) return;
      const { id } = await res.json();
      const knownId = localStorage.getItem(STORAGE_KEY);
      if (!knownId) {
        localStorage.setItem(STORAGE_KEY, id);
        return;
      }
      if (id !== knownId) {
        localStorage.setItem(STORAGE_KEY, id);
        location.reload();
      }
    } catch (_) { /* 服务器离线时静默忽略 */ }
  }

  // 轮询（后台标签降频时兜底）
  setInterval(checkServerId, 2000);
  // 标签切到前台时立即检测，解决"bat重开后旧标签未刷新"问题
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") checkServerId();
  });
})();
