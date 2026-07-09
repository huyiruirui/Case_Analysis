// ── DOM refs ───────────────────────────────────────────────────────────────
const docTypesList      = document.querySelector('#docTypesList');
const suffixSynonymsList= document.querySelector('#suffixSynonymsList');
const suffixNormList    = document.querySelector('#suffixNormList');
const exactAliasesList  = document.querySelector('#exactAliasesList');
const containsTableBody = document.querySelector('#containsTable tbody');
const titleFilterTagsEl = document.querySelector('#titleFilterTags');
const patientFieldTagsEl= document.querySelector('#patientFieldTags');
const toastBar          = document.querySelector('#toastBar');

// ── State ──────────────────────────────────────────────────────────────────
let docTypes        = [];   // 当前文书类型列表（可变副本）
let editingIdx      = -1;   // 当前正在编辑的文书类型下标（-1 = 无）

// ── Tab 切换 ───────────────────────────────────────────────────────────────
document.querySelectorAll('.cfg-nav-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.cfg-nav-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    document.querySelectorAll('.cfg-panel').forEach(p => { p.hidden = true; });
    document.getElementById(btn.dataset.panel).hidden = false;
  });
});

// ── Toast 提示 ─────────────────────────────────────────────────────────────
function showToast(msg, isError = false) {
  toastBar.textContent = msg;
  toastBar.className = 'toast-bar ' + (isError ? 'toast-error' : 'toast-success');
  toastBar.hidden = false;
  clearTimeout(toastBar._t);
  toastBar._t = setTimeout(() => { toastBar.hidden = true; }, 3500);
}

// ══════════════════════════════════════════════════════════════════════════
//  文书类型库
// ══════════════════════════════════════════════════════════════════════════

function getCategories() {
  return [...new Set(docTypes.map(d => d.category).filter(Boolean))];
}

function renderDocTypes() {
  // 按 category 分组
  const groups = {};
  docTypes.forEach((dt, idx) => {
    const cat = dt.category || '未分类';
    (groups[cat] = groups[cat] || []).push({ dt, idx });
  });

  docTypesList.innerHTML = '';
  for (const [cat, items] of Object.entries(groups)) {
    const group = document.createElement('div');
    group.className = 'dt-group';

    const hdr = document.createElement('div');
    hdr.className = 'dt-group-header';
    hdr.textContent = cat;
    group.appendChild(hdr);

    items.forEach(({ dt, idx }) => {
      group.appendChild(editingIdx === idx ? buildEditCard(dt, idx) : buildViewCard(dt, idx));
    });
    docTypesList.appendChild(group);
  }

  // 新建时滚动到编辑卡片
  if (editingIdx >= 0 && editingIdx === docTypes.length - 1) {
    setTimeout(() => {
      docTypesList.querySelector('.dt-card.editing')
        ?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }, 50);
  }
}

function buildViewCard(dt, idx) {
  const card = document.createElement('div');
  card.className = 'dt-card';

  const info = document.createElement('div');
  info.className = 'dt-info';

  const name = document.createElement('span');
  name.className = 'dt-name';
  name.textContent = dt.name || '（未命名）';
  info.appendChild(name);

  const aliasWrap = document.createElement('div');
  aliasWrap.className = 'dt-aliases';
  (dt.aliases || []).forEach(a => {
    const tag = document.createElement('span');
    tag.className = 'alias-tag';
    tag.textContent = a;
    aliasWrap.appendChild(tag);
  });
  if (!(dt.aliases || []).length) {
    const empty = document.createElement('span');
    empty.className = 'dt-no-alias';
    empty.textContent = '暂无别名';
    aliasWrap.appendChild(empty);
  }
  info.appendChild(aliasWrap);

  const actions = document.createElement('div');
  actions.className = 'dt-actions';

  const editBtn = document.createElement('button');
  editBtn.className = 'btn-sm';
  editBtn.textContent = '编辑';
  editBtn.addEventListener('click', () => {
    if (editingIdx >= 0) { showToast('请先完成当前编辑', true); return; }
    editingIdx = idx;
    renderDocTypes();
  });

  const delBtn = document.createElement('button');
  delBtn.className = 'btn-sm btn-danger';
  delBtn.textContent = '删除';
  delBtn.addEventListener('click', () => {
    if (!window.confirm(`确定删除「${dt.name}」及其全部别名吗？`)) return;
    docTypes.splice(idx, 1);
    if (editingIdx === idx) editingIdx = -1;
    else if (editingIdx > idx) editingIdx--;
    renderDocTypes();
  });

  actions.append(editBtn, delBtn);
  card.append(info, actions);
  return card;
}

function buildEditCard(dt, idx) {
  const card = document.createElement('div');
  card.className = 'dt-card editing';

  // 别名的可变副本
  const aliases = [...(dt.aliases || [])];

  // ── 名称 ──
  const nameRow = document.createElement('div');
  nameRow.className = 'edit-row';
  const nameLabel = document.createElement('label');
  nameLabel.textContent = '文书名称';
  const nameInput = document.createElement('input');
  nameInput.type = 'text';
  nameInput.value = dt.name || '';
  nameInput.placeholder = '如：入院记录';
  nameRow.append(nameLabel, nameInput);

  // ── 分类（带 datalist 自动补全）──
  const catRow = document.createElement('div');
  catRow.className = 'edit-row';
  const catLabel = document.createElement('label');
  catLabel.textContent = '所属分类';
  const catInput = document.createElement('input');
  catInput.type = 'text';
  catInput.value = dt.category || '';
  catInput.placeholder = '如：入院文书类';
  catInput.setAttribute('list', 'cfg-category-list');
  const datalist = document.createElement('datalist');
  datalist.id = 'cfg-category-list';
  getCategories().forEach(c => {
    const opt = document.createElement('option');
    opt.value = c;
    datalist.appendChild(opt);
  });
  catRow.append(catLabel, catInput, datalist);

  // ── 别名 ──
  const aliasRow = document.createElement('div');
  aliasRow.className = 'edit-row alias-edit-row';
  const aliasLabel = document.createElement('label');
  aliasLabel.textContent = '别名列表';
  const aliasBox = document.createElement('div');
  aliasBox.className = 'alias-box';

  function refreshAliasBox() {
    aliasBox.innerHTML = '';
    aliases.forEach((a, i) => {
      const tag = document.createElement('span');
      tag.className = 'alias-tag removable';
      tag.textContent = a;
      const rm = document.createElement('button');
      rm.type = 'button';
      rm.className = 'alias-rm';
      rm.textContent = '×';
      rm.title = '移除';
      rm.addEventListener('click', () => { aliases.splice(i, 1); refreshAliasBox(); });
      tag.appendChild(rm);
      aliasBox.appendChild(tag);
    });
    const addInput = document.createElement('input');
    addInput.type = 'text';
    addInput.className = 'alias-add-input';
    addInput.placeholder = '输入别名，按 Enter 添加';
    addInput.addEventListener('keydown', e => {
      if (e.key !== 'Enter') return;
      e.preventDefault();
      const v = addInput.value.trim();
      if (v && !aliases.includes(v)) {
        aliases.push(v);
        refreshAliasBox();
        setTimeout(() => aliasBox.querySelector('.alias-add-input')?.focus(), 20);
      } else {
        addInput.value = '';
      }
    });
    aliasBox.appendChild(addInput);
  }
  refreshAliasBox();
  aliasRow.append(aliasLabel, aliasBox);

  // ── 完成 / 取消 ──
  const editActions = document.createElement('div');
  editActions.className = 'edit-actions';

  const cancelBtn = document.createElement('button');
  cancelBtn.type = 'button';
  cancelBtn.textContent = '取消';
  cancelBtn.addEventListener('click', () => {
    if (!dt.name && !dt.aliases?.length) docTypes.splice(idx, 1);
    editingIdx = -1;
    renderDocTypes();
  });

  const doneBtn = document.createElement('button');
  doneBtn.type = 'button';
  doneBtn.className = 'btn-primary';
  doneBtn.textContent = '完成';
  doneBtn.addEventListener('click', () => {
    // 若别名输入框还有内容则一并提交
    const pending = aliasBox.querySelector('.alias-add-input')?.value.trim();
    if (pending && !aliases.includes(pending)) aliases.push(pending);

    const newName = nameInput.value.trim();
    const newCat  = catInput.value.trim();
    if (!newName) { nameInput.focus(); nameInput.classList.add('input-error'); return; }
    if (!newCat)  { catInput.focus();  catInput.classList.add('input-error');  return; }
    docTypes[idx] = { name: newName, category: newCat, aliases };
    editingIdx = -1;
    renderDocTypes();
  });

  editActions.append(cancelBtn, doneBtn);
  card.append(nameRow, catRow, aliasRow, editActions);
  return card;
}

async function loadDocTypes() {
  try {
    const res = await fetch('/api/config/document-types');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    docTypes = await res.json();
    renderDocTypes();
  } catch (err) {
    showToast(`加载文书类型库失败：${err.message}`, true);
  }
}

async function saveDocTypes() {
  if (editingIdx >= 0) { showToast('请先点击「完成」保存当前编辑', true); return; }
  try {
    const res = await fetch('/api/config/document-types', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(docTypes),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    showToast('文书类型库已保存，下次识别时生效 ✓');
  } catch (err) {
    showToast(`保存失败：${err.message}`, true);
  }
}

document.querySelector('#addDocTypeBtn').addEventListener('click', () => {
  if (editingIdx >= 0) { showToast('请先完成当前编辑', true); return; }
  docTypes.push({ name: '', category: '', aliases: [] });
  editingIdx = docTypes.length - 1;
  renderDocTypes();
});
document.querySelector('#saveDocTypesBtn').addEventListener('click', saveDocTypes);

// ══════════════════════════════════════════════════════════════════════════
//  节点命名规则 — KV 列表
// ══════════════════════════════════════════════════════════════════════════

function renderKvList(container, data) {
  container.innerHTML = '';
  Object.entries(data).forEach(([k, v]) => container.appendChild(buildKvRow(k, v)));
}

function buildKvRow(key = '', value = '') {
  const row = document.createElement('div');
  row.className = 'kv-row';

  const keyIn = document.createElement('input');
  keyIn.type = 'text';
  keyIn.className = 'kv-key';
  keyIn.value = key;
  keyIn.placeholder = '原始后缀 / 名称';

  const arrow = document.createElement('span');
  arrow.className = 'kv-arrow';
  arrow.textContent = '→';

  const valIn = document.createElement('input');
  valIn.type = 'text';
  valIn.className = 'kv-val';
  valIn.value = value;
  valIn.placeholder = '目标节点名';

  const del = document.createElement('button');
  del.type = 'button';
  del.className = 'kv-del';
  del.textContent = '×';
  del.title = '删除此行';
  del.addEventListener('click', () => row.remove());

  row.append(keyIn, arrow, valIn, del);
  return row;
}

function collectKvData(container) {
  const result = {};
  container.querySelectorAll('.kv-row').forEach(row => {
    const k = row.querySelector('.kv-key').value.trim();
    const v = row.querySelector('.kv-val').value.trim();
    if (k && v) result[k] = v;
  });
  return result;
}

document.querySelectorAll('.kv-add-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    const container = document.getElementById(btn.dataset.target);
    const row = buildKvRow();
    container.appendChild(row);
    row.querySelector('.kv-key').focus();
  });
});

async function loadNodeMapping() {
  try {
    const res = await fetch('/api/config/node-mapping');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();

    renderKvList(suffixSynonymsList, data.suffix_synonyms    || {});
    renderKvList(suffixNormList,     data.suffix_normalization || {});
    renderKvList(exactAliasesList,   data.exact_aliases       || {});

    containsTableBody.innerHTML = '';
    (data.prefix_suffix_normalization || []).forEach(rule => {
      const tr  = document.createElement('tr');
      const td1 = document.createElement('td');
      td1.textContent = rule.pattern || '';
      const td2 = document.createElement('td');
      td2.textContent = rule.target || '';
      tr.append(td1, td2);
      containsTableBody.appendChild(tr);
    });
  } catch (err) {
    showToast(`加载节点命名规则失败：${err.message}`, true);
  }
}

async function saveNodeMapping() {
  try {
    const payload = {
      suffix_synonyms:    collectKvData(suffixSynonymsList),
      suffix_normalization: collectKvData(suffixNormList),
      exact_aliases:      collectKvData(exactAliasesList),
    };
    const res = await fetch('/api/config/node-mapping', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    showToast('节点命名规则已保存，下次识别时生效 ✓');
  } catch (err) {
    showToast(`保存失败：${err.message}`, true);
  }
}

document.querySelector('#saveNodeMappingBtn').addEventListener('click', saveNodeMapping);

// ══════════════════════════════════════════════════════════════════════════
//  标题过滤词黑名单 — 词条标签列表
// ══════════════════════════════════════════════════════════════════════════

let titleFilterKeywords  = [];
let patientFieldKeywords = [];

// 通用词条标签编辑器：items 是可变数组的引用，增删操作直接修改原数组
function buildTagEditor(container, items) {
  container.innerHTML = '';
  const box = document.createElement('div');
  box.className = 'alias-box';

  function refresh() {
    box.innerHTML = '';
    items.forEach((word, i) => {
      const tag = document.createElement('span');
      tag.className = 'alias-tag removable';
      tag.textContent = word;
      const rm = document.createElement('button');
      rm.type = 'button';
      rm.className = 'alias-rm';
      rm.textContent = '×';
      rm.title = '移除';
      rm.addEventListener('click', () => { items.splice(i, 1); refresh(); });
      tag.appendChild(rm);
      box.appendChild(tag);
    });
    const addInput = document.createElement('input');
    addInput.type = 'text';
    addInput.className = 'alias-add-input';
    addInput.placeholder = '输入词条，按 Enter 添加';
    addInput.addEventListener('keydown', e => {
      if (e.key !== 'Enter') return;
      e.preventDefault();
      const v = addInput.value.trim();
      if (v && !items.includes(v)) {
        items.push(v);
        refresh();
        setTimeout(() => box.querySelector('.alias-add-input')?.focus(), 20);
      } else {
        addInput.value = '';
      }
    });
    box.appendChild(addInput);
  }
  refresh();
  container.appendChild(box);
}

async function loadTitleFilters() {
  try {
    const res = await fetch('/api/config/title-filters');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    titleFilterKeywords  = data.title_filter_keywords  || [];
    patientFieldKeywords = data.patient_field_keywords || [];
    buildTagEditor(titleFilterTagsEl, titleFilterKeywords);
    buildTagEditor(patientFieldTagsEl, patientFieldKeywords);
  } catch (err) {
    showToast(`加载标题过滤词黑名单失败：${err.message}`, true);
  }
}

async function saveTitleFilters() {
  try {
    // 输入框里未按 Enter 确认的文字一并提交
    const pendingTitle = titleFilterTagsEl.querySelector('.alias-add-input')?.value.trim();
    if (pendingTitle && !titleFilterKeywords.includes(pendingTitle)) titleFilterKeywords.push(pendingTitle);
    const pendingPatient = patientFieldTagsEl.querySelector('.alias-add-input')?.value.trim();
    if (pendingPatient && !patientFieldKeywords.includes(pendingPatient)) patientFieldKeywords.push(pendingPatient);

    const res = await fetch('/api/config/title-filters', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title_filter_keywords:  titleFilterKeywords,
        patient_field_keywords: patientFieldKeywords,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    showToast('标题过滤词黑名单已保存，下次识别时生效 ✓');
    buildTagEditor(titleFilterTagsEl, titleFilterKeywords);
    buildTagEditor(patientFieldTagsEl, patientFieldKeywords);
  } catch (err) {
    showToast(`保存失败：${err.message}`, true);
  }
}

document.querySelector('#saveTitleFiltersBtn').addEventListener('click', saveTitleFilters);

// ── 初始化 ─────────────────────────────────────────────────────────────────
loadDocTypes();
loadNodeMapping();
loadTitleFilters();
