// NoteAI 前端逻辑

const API = "/api";

// 状态
let currentDomain = "work"; // 默认工作
let currentTagId = "";
let currentSearch = "";
let suggestNoteId = null;
let selectedSuggestTags = [];
let editingNoteId = null;
let pollTimer = null;
let awaitingClassifyNoteId = null;

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.remove("show"), 1800);
}

function clearTagNavActive() {
  document.querySelectorAll(".tag-item").forEach((b) => b.classList.remove("active"));
}

function resetListFilters() {
  currentTagId = "";
  currentSearch = "";
  document.getElementById("search-input").value = "";
  clearTagNavActive();
}

async function refreshView() {
  await Promise.all([loadNotes(), loadTags()]);
}

function selectDomain(domain) {
  currentDomain = domain;
  resetListFilters();
  document.querySelectorAll(".domain-flag").forEach((el) => {
    const active = el.dataset.domain === domain;
    el.classList.toggle("active", active);
    el.setAttribute("aria-selected", active ? "true" : "false");
  });
  refreshView();
  if (!document.getElementById("modal-tags").classList.contains("hidden")) {
    openTagManager();
  }
}

function selectNav(tagId) {
  currentTagId = tagId;
  currentSearch = "";
  document.getElementById("search-input").value = "";
  clearTagNavActive();
  const btn = document.querySelector(`.tag-item[data-tag-id="${tagId}"]`);
  if (btn) btn.classList.add("active");
  loadNotes();
}

function domainLabel(domain) {
  const map = { work: "工作", life: "生活", other: "其他" };
  return map[domain] || "工作";
}

const DOMAIN_CYCLE = ["work", "life", "other"];

function nextDomain(domain) {
  const i = DOMAIN_CYCLE.indexOf(domain);
  return DOMAIN_CYCLE[(i + 1) % DOMAIN_CYCLE.length];
}

// --- API 封装 ---

async function api(path, options = {}) {
  const resp = await fetch(API + path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    const detail = err.detail;
    const msg = Array.isArray(detail)
      ? detail.map((d) => d.msg || String(d)).join("; ")
      : detail || `请求失败: ${resp.status}`;
    throw new Error(msg);
  }
  if (resp.status === 204) return null;
  return resp.json();
}

// --- 渲染 ---

function formatDateLabel(dateStr) {
  const d = new Date(dateStr.replace(" ", "T"));
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const yesterday = new Date(today);
  yesterday.setDate(yesterday.getDate() - 1);
  const noteDay = new Date(d);
  noteDay.setHours(0, 0, 0, 0);

  if (noteDay.getTime() === today.getTime()) return "今天";
  if (noteDay.getTime() === yesterday.getTime()) return "昨天";
  return d.toLocaleDateString("zh-CN", { year: "numeric", month: "long", day: "numeric" });
}

function formatTime(dateStr) {
  const d = new Date(dateStr.replace(" ", "T"));
  return d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
}

function groupByDate(notes) {
  const groups = {};
  for (const note of notes) {
    const label = formatDateLabel(note.created_at);
    if (!groups[label]) groups[label] = [];
    groups[label].push(note);
  }
  return groups;
}

function statusLabel(status) {
  const map = {
    inbox: "待 AI 分析",
    pending: "等待分析",
    classifying: "AI 分析中...",
    suggested: "待确认分类",
    confirmed: "",
    failed: "分析失败",
  };
  return map[status] || "";
}

function escapeRegex(str) {
  return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function highlightText(text, query) {
  const escaped = escapeHtml(text || "");
  if (!query || !query.trim()) return escaped;

  const tokens = query.match(/[\w\u4e00-\u9fff]+/gu) || [];
  if (!tokens.length) return escaped;

  let result = escaped;
  for (const token of tokens) {
    if (token.length < 1) continue;
    const re = new RegExp(escapeRegex(token), "gi");
    result = result.replace(re, (m) => `<mark>${m}</mark>`);
  }
  return result;
}

function matchLabel(matchIn) {
  const map = { summary: "摘要匹配", content: "正文匹配", tag: "标签匹配" };
  return map[matchIn] || "";
}

function renderNoteCard(note) {
  const isSearching = !!currentSearch.trim();
  const hl = (text) => (isSearching ? highlightText(text, currentSearch) : escapeHtml(text || ""));

  const tagsHtml = note.tags
    .map((t) => `<span class="tag-chip">${hl(t.name)}</span>`)
    .join("");

  const status = statusLabel(note.classify_status);
  const statusHtml = status
    ? `<span class="status-badge ${note.classify_status === "failed" ? "failed" : ""}">${status}</span>`
    : "";

  const matchBadge = note.search_match
    ? `<span class="search-match-badge">${matchLabel(note.search_match)}</span>`
    : "";

  const showConfirm =
    note.classify_status === "suggested";

  const showAiClassify =
    note.classify_status === "inbox" || note.classify_status === "failed";

  const isAnalyzing =
    note.classify_status === "pending" || note.classify_status === "classifying";

  const needsClassify = showConfirm || showAiClassify;
  const cardClass = needsClassify ? "note-card needs-classify" : "note-card";

  const suggestedPreview = showConfirm && note.suggested_tags?.length
    ? `<div class="suggest-preview">
        <span class="suggest-preview-label">AI 建议标签</span>
        ${note.suggested_tags.map((t) => `<span class="tag-chip tag-chip-preview">${escapeHtml(t)}</span>`).join("")}
      </div>`
    : "";

  const hasSummary = note.summary && note.summary.trim();
  const summaryHtml = hasSummary
    ? `<div class="note-summary" data-id="${note.id}" title="点击编辑摘要">${hl(note.summary)}</div>`
    : isAnalyzing
      ? `<div class="note-summary placeholder">AI 正在分析摘要与分类...</div>`
      : showAiClassify
        ? `<div class="note-summary placeholder">尚未进行 AI 分析，点击下方按钮开始</div>`
        : "";

  const contentClass = hasSummary && !isSearching ? "note-content collapsed" : "note-content";
  const expandHtml = hasSummary && !isSearching
    ? `<button class="btn-expand" data-id="${note.id}">展开原文</button>`
    : "";

  const domainBadge = `<button type="button" class="domain-badge domain-badge-${note.domain}" data-id="${note.id}" data-domain="${note.domain}" title="点击切换领域">${domainLabel(note.domain)}</button>`;

  return `
    <div class="${cardClass}" data-id="${note.id}">
      ${summaryHtml}
      ${suggestedPreview}
      <div class="${contentClass}">${hl(note.content)}</div>
      ${expandHtml}
      <div class="note-meta">
        <span class="note-time">${formatTime(note.created_at)}</span>
        ${domainBadge}
        ${matchBadge}
        ${tagsHtml}
        ${statusHtml}
        <div class="note-actions">
          ${showAiClassify ? `<button class="btn-ai-classify" data-id="${note.id}">AI 分析分类</button>` : ""}
          ${showConfirm ? `<button class="btn-confirm-classify btn-view-suggest" data-id="${note.id}">确认分类</button>` : ""}
          ${showConfirm ? `<button class="btn-icon btn-reanalyze" data-id="${note.id}">重新分析</button>` : ""}
          ${isAnalyzing ? `<span class="analyzing-hint">分析中...</span>` : ""}
          <button class="btn-icon btn-copy" data-id="${note.id}">复制</button>
          <button class="btn-icon btn-edit" data-id="${note.id}">编辑</button>
          <button class="btn-icon btn-danger btn-delete" data-id="${note.id}">删除</button>
        </div>
      </div>
    </div>
  `;
}

function renderNotes(notes) {
  const container = document.getElementById("notes-container");
  const statusEl = document.getElementById("search-status");

  if (currentSearch.trim()) {
    statusEl.classList.remove("hidden");
    statusEl.textContent = notes.length
      ? `找到 ${notes.length} 条与「${currentSearch}」相关的笔记`
      : "";
  } else {
    statusEl.classList.add("hidden");
    statusEl.textContent = "";
  }

  if (!notes.length) {
    if (currentSearch.trim()) {
      container.innerHTML = `
        <div class="empty-state">
          <svg class="empty-state-icon" width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
          未找到与「${escapeHtml(currentSearch)}」相关的笔记
          <small>试试更短的关键词，或搜索标签名</small>
        </div>`;
    } else {
      const domainHint = domainLabel(currentDomain);
      container.innerHTML = `
        <div class="empty-state">
          <svg class="empty-state-icon" width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>
          暂无${domainHint}笔记
          <small>在上方粘贴内容，点击保存即可开始</small>
        </div>`;
    }
    return;
  }

  const groups = groupByDate(notes);
  let html = "";
  if (currentTagId === "pending" && notes.length) {
    html += `<div class="pending-banner">未分析的笔记点「AI 分析分类」；已分析的笔记点「确认分类」应用标签</div>`;
  }
  if (currentSearch.trim()) {
    html = notes.map(renderNoteCard).join("");
  } else {
    for (const [label, items] of Object.entries(groups)) {
      html += `<div class="date-group"><div class="date-label">${label}</div>`;
      html += items.map(renderNoteCard).join("");
      html += "</div>";
    }
  }
  container.innerHTML = html;
  bindNoteActions();
}

function tagColor(name) {
  const palette = ["#689f38", "#ff7043", "#ffc107", "#ff8a65", "#9ccc65", "#ff8f00"];
  let hash = 0;
  for (let i = 0; i < name.length; i++) hash = name.charCodeAt(i) + ((hash << 5) - hash);
  return palette[Math.abs(hash) % palette.length];
}

function renderTags(tags) {
  const list = document.getElementById("tag-list");
  if (!tags.length) {
    list.innerHTML = `<div class="tag-empty-hint">当前${domainLabel(currentDomain)}下暂无标签</div>`;
    return;
  }
  list.innerHTML = tags
    .map(
      (t) => `
      <button class="tag-item ${currentTagId === String(t.id) ? "active" : ""}" data-tag-id="${t.id}">
        <span class="tag-item-inner">
          <span class="tag-dot" style="background:${tagColor(t.name)}"></span>
          <span class="tag-name">${escapeHtml(t.name)}</span>
        </span>
        <span class="tag-count">${t.note_count}</span>
      </button>
    `
    )
    .join("");

  list.querySelectorAll(".tag-item").forEach((btn) => {
    btn.addEventListener("click", () => selectNav(btn.dataset.tagId));
  });
}

function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str;
  return div.innerHTML;
}

// --- 数据加载 ---

async function loadTags(options = {}) {
  const params = new URLSearchParams();
  if (options.all) {
    params.set("all", "1");
  } else if (currentDomain) {
    params.set("domain", currentDomain);
  }
  const qs = params.toString();
  const tags = await api("/tags" + (qs ? "?" + qs : ""));
  renderTags(tags);
}

async function loadStats() {
  const params = currentDomain ? `?domain=${currentDomain}` : "";
  const stats = await api("/stats" + params);
  const nav = document.getElementById("nav-pending");
  const countEl = document.getElementById("pending-count");
  if (stats.pending_count > 0) {
    nav.classList.remove("hidden");
    countEl.textContent = stats.pending_count;
  } else {
    nav.classList.add("hidden");
    if (currentTagId === "pending") selectNav("");
  }
  document.getElementById("domain-count-work").textContent = stats.work_count ?? 0;
  document.getElementById("domain-count-life").textContent = stats.life_count ?? 0;
  document.getElementById("domain-count-other").textContent = stats.other_count ?? 0;
}

async function loadNotes() {
  let path = "/notes";
  const params = new URLSearchParams();
  if (currentSearch) params.set("q", currentSearch);
  else if (currentTagId === "pending") params.set("pending", "1");
  else if (currentTagId) params.set("tag_id", currentTagId);
  if (currentDomain) params.set("domain", currentDomain);
  const qs = params.toString();
  if (qs) path += "?" + qs;

  const notes = await api(path);
  renderNotes(notes);

  // 如果有正在分类的 note，轮询刷新
  const hasPending = notes.some(
    (n) =>
      n.classify_status === "pending" ||
      n.classify_status === "classifying" ||
      (awaitingClassifyNoteId && n.id === awaitingClassifyNoteId)
  );
  if (hasPending) {
    clearTimeout(pollTimer);
    pollTimer = setTimeout(() => {
      loadNotes();
      loadStats();
    }, 3000);
  } else {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
  loadStats();
  await checkAwaitingClassify(notes);
}

async function checkAwaitingClassify(notes) {
  if (!awaitingClassifyNoteId) return;

  let note = notes.find((n) => n.id === awaitingClassifyNoteId);
  if (!note) {
    try {
      note = await api(`/notes/${awaitingClassifyNoteId}`);
    } catch {
      awaitingClassifyNoteId = null;
      return;
    }
  }

  if (note.classify_status === "suggested") {
    openSuggestModal(note.id);
    awaitingClassifyNoteId = null;
    return;
  }
  if (note.classify_status === "failed") {
    showToast("AI 分析失败，可点「重新分析」");
    awaitingClassifyNoteId = null;
    return;
  }
  if (note.classify_status === "pending" || note.classify_status === "classifying") {
    clearTimeout(pollTimer);
    pollTimer = setTimeout(loadNotes, 2000);
  }
}

// --- 笔记操作 ---

async function saveNote(mode) {
  const input = document.getElementById("note-input");
  const content = input.value.trim();
  if (!content) return;

  const btnDefer = document.getElementById("btn-save-defer");
  const btnNormal = document.getElementById("btn-save-normal");
  btnDefer.disabled = true;
  btnNormal.disabled = true;

  try {
    const note = await api("/notes", {
      method: "POST",
      body: JSON.stringify({ content, mode }),
    });
    input.value = "";
    input.focus();

    if (mode === "normal") {
      awaitingClassifyNoteId = note.id;
      showToast("已保存，AI 分析中...");
    } else {
      showToast("已临时入库");
    }

    resetListFilters();
    await refreshView();
  } catch (e) {
    alert(e.message);
  } finally {
    btnDefer.disabled = false;
    btnNormal.disabled = false;
  }
}

function bindNoteActions() {
  document.querySelectorAll(".note-summary:not(.placeholder)").forEach((el) => {
    el.addEventListener("click", () => {
      // 高亮模式下 textContent 不含 HTML，直接取 innerText
      editSummary(Number(el.dataset.id), el.innerText);
    });
  });

  document.querySelectorAll(".btn-expand").forEach((btn) => {
    btn.addEventListener("click", () => {
      const card = btn.closest(".note-card");
      const content = card.querySelector(".note-content");
      const expanded = content.classList.toggle("expanded");
      content.classList.toggle("collapsed", !expanded);
      btn.textContent = expanded ? "收起原文" : "展开原文";
    });
  });

  document.querySelectorAll(".btn-copy").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.id;
      const note = await api(`/notes/${id}`);
      await navigator.clipboard.writeText(note.content);
      btn.textContent = "已复制";
      setTimeout(() => (btn.textContent = "复制"), 1500);
    });
  });

  document.querySelectorAll(".btn-edit").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.id;
      const note = await api(`/notes/${id}`);
      editingNoteId = id;
      document.getElementById("edit-content").value = note.content;
      document.getElementById("modal-edit").classList.remove("hidden");
    });
  });

  document.querySelectorAll(".btn-delete").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm("确定删除这条笔记？")) return;
      await api(`/notes/${btn.dataset.id}`, { method: "DELETE" });
      await refreshView();
    });
  });

  document.querySelectorAll(".btn-view-suggest").forEach((btn) => {
    btn.addEventListener("click", () => openSuggestModal(Number(btn.dataset.id)));
  });

  document.querySelectorAll(".btn-ai-classify").forEach((btn) => {
    btn.addEventListener("click", () => triggerAiClassify(Number(btn.dataset.id)));
  });

  document.querySelectorAll(".btn-reanalyze").forEach((btn) => {
    btn.addEventListener("click", () => triggerAiClassify(Number(btn.dataset.id)));
  });

  document.querySelectorAll(".domain-badge").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const id = Number(btn.dataset.id);
      const next = nextDomain(btn.dataset.domain);
      try {
        await api(`/notes/${id}/domain`, {
          method: "PUT",
          body: JSON.stringify({ domain: next }),
        });
        showToast(`已改为${domainLabel(next)}`);
        await refreshView();
      } catch (err) {
        alert(err.message);
      }
    });
  });
}

// --- AI 分类建议 ---

async function editSummary(noteId, current) {
  const summary = prompt("编辑摘要", current);
  if (summary === null) return;
  await api(`/notes/${noteId}/summary`, {
    method: "PUT",
    body: JSON.stringify({ summary }),
  });
  await loadNotes();
}

async function openSuggestModal(noteId) {
  suggestNoteId = noteId;
  selectedSuggestTags = [];

  const note = await api(`/notes/${noteId}`);
  if (note.classify_status !== "suggested") {
    showToast("请先点击「AI 分析分类」");
    return;
  }

  const data = await api(`/notes/${noteId}/suggestions`);
  selectedSuggestTags = [...data.suggested_tags];

  const summaryEl = document.getElementById("suggest-summary");
  summaryEl.textContent = note.summary || "（暂无摘要）";

  document.getElementById("modal-suggest-title").textContent = "确认分类";
  document.getElementById("modal-suggest-hint").textContent =
    "AI 已分析完成，请确认或修改标签后应用";

  renderSuggestTags();
  document.getElementById("modal-suggest").classList.remove("hidden");
}

async function triggerAiClassify(noteId) {
  const btn = document.querySelector(`.btn-ai-classify[data-id="${noteId}"]`);
  if (btn) {
    btn.disabled = true;
    btn.textContent = "分析中...";
  }
  try {
    const result = await api(`/notes/${noteId}/classify`, { method: "POST" });
    suggestNoteId = noteId;
    selectedSuggestTags = [...result.suggested_tags, ...result.suggest_new];

    document.getElementById("modal-suggest-title").textContent = "AI 分类建议";
    document.getElementById("modal-suggest-hint").textContent =
      "请确认或修改标签，确认后应用到笔记";

    const summaryEl = document.getElementById("suggest-summary");
    summaryEl.textContent = result.summary || "（暂无摘要）";

    renderSuggestTags();
    document.getElementById("modal-suggest").classList.remove("hidden");
    await loadNotes();
    await loadStats();
  } catch (e) {
    alert(e.message);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "AI 分析分类";
    }
  }
}

function renderSuggestTags() {
  const container = document.getElementById("suggest-tags");
  container.innerHTML = selectedSuggestTags
    .map(
      (name, idx) =>
        `<span class="tag-chip selected removable" data-idx="${idx}">${escapeHtml(name)}</span>`
    )
    .join("");

  container.querySelectorAll(".removable").forEach((chip) => {
    chip.addEventListener("click", () => {
      const idx = Number(chip.dataset.idx);
      selectedSuggestTags = selectedSuggestTags.filter((_, i) => i !== idx);
      renderSuggestTags();
    });
  });
}

async function confirmSuggestTags() {
  if (!suggestNoteId) return;
  if (!selectedSuggestTags.length) {
    alert("请至少选择一个标签，或先运行 AI 分析");
    return;
  }
  await api(`/notes/${suggestNoteId}/apply-tags`, {
    method: "POST",
    body: JSON.stringify({ tag_names: selectedSuggestTags }),
  });
  closeSuggestModal();
  await refreshView();
}

function closeSuggestModal() {
  if (awaitingClassifyNoteId && awaitingClassifyNoteId === suggestNoteId) {
    awaitingClassifyNoteId = null;
  }
  suggestNoteId = null;
  selectedSuggestTags = [];
  document.getElementById("modal-suggest").classList.add("hidden");
  document.getElementById("new-tag-input").value = "";
}

// --- 标签管理 ---

async function openTagManager() {
  const label = domainLabel(currentDomain);
  document.querySelector("#modal-tags .modal-header h2").textContent = `管理标签 · ${label}`;
  document.querySelector("#modal-tags .modal-hint").textContent =
    `仅显示${label}领域下的标签，修改名称或删除不再使用的标签`;

  const tags = await api(`/tags?domain=${currentDomain}`);
  const list = document.getElementById("manage-tag-list");
  if (!tags.length) {
    list.innerHTML = `<div class="tag-empty-hint">当前${label}下暂无标签</div>`;
  } else {
    list.innerHTML = tags
      .map(
        (t) => `
      <div class="manage-item" data-id="${t.id}">
        <input type="text" value="${escapeHtml(t.name)}" />
        <span class="manage-item-count">${t.note_count ?? 0} 篇</span>
        <button class="btn-icon btn-save-tag" data-id="${t.id}">保存</button>
        <button class="btn-icon btn-danger btn-del-tag" data-id="${t.id}">删除</button>
      </div>
    `
      )
      .join("");
  }

  list.querySelectorAll(".btn-save-tag").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const item = btn.closest(".manage-item");
      const name = item.querySelector("input").value.trim();
      if (!name) return;
      await api(`/tags/${btn.dataset.id}`, {
        method: "PUT",
        body: JSON.stringify({ name }),
      });
      await loadTags();
      openTagManager();
    });
  });

  list.querySelectorAll(".btn-del-tag").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm(`删除标签会从${domainLabel(currentDomain)}及所有领域的笔记中移除，确定？`)) return;
      await api(`/tags/${btn.dataset.id}`, { method: "DELETE" });
      await loadTags();
      openTagManager();
    });
  });

  document.getElementById("modal-tags").classList.remove("hidden");
}

// --- 事件绑定 ---

document.getElementById("btn-save-defer").addEventListener("click", () => saveNote("defer"));
document.getElementById("btn-save-normal").addEventListener("click", () => saveNote("normal"));

document.getElementById("search-input").addEventListener(
  "input",
  debounce((e) => {
    currentSearch = e.target.value.trim();
    currentTagId = "";
    clearTagNavActive();
    loadNotes();
  }, 300)
);

document.querySelectorAll(".domain-flag").forEach((el) => {
  el.addEventListener("click", () => selectDomain(el.dataset.domain));
});

document.getElementById("nav-pending")?.addEventListener("click", () => selectNav("pending"));

document.getElementById("btn-suggest-confirm").addEventListener("click", confirmSuggestTags);
document.getElementById("btn-suggest-cancel").addEventListener("click", closeSuggestModal);
document.querySelector("#modal-suggest .modal-backdrop").addEventListener("click", closeSuggestModal);

document.getElementById("btn-add-tag").addEventListener("click", () => {
  const input = document.getElementById("new-tag-input");
  const name = input.value.trim();
  if (name && !selectedSuggestTags.includes(name)) {
    selectedSuggestTags.push(name);
    renderSuggestTags();
  }
  input.value = "";
});

document.getElementById("new-tag-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") document.getElementById("btn-add-tag").click();
});

document.getElementById("btn-manage-tags").addEventListener("click", openTagManager);
document.getElementById("btn-tags-close").addEventListener("click", () => {
  document.getElementById("modal-tags").classList.add("hidden");
});
document.querySelector("#modal-tags .modal-backdrop").addEventListener("click", () => {
  document.getElementById("modal-tags").classList.add("hidden");
});

document.getElementById("btn-create-tag").addEventListener("click", async () => {
  const input = document.getElementById("manage-new-tag");
  const name = input.value.trim();
  if (!name) return;
  try {
    await api("/tags", { method: "POST", body: JSON.stringify({ name }) });
    input.value = "";
    await loadTags();
    openTagManager();
  } catch (e) {
    alert(e.message);
  }
});

document.getElementById("btn-edit-save").addEventListener("click", async () => {
  const content = document.getElementById("edit-content").value.trim();
  if (!content || !editingNoteId) return;
  await api(`/notes/${editingNoteId}`, {
    method: "PUT",
    body: JSON.stringify({ content }),
  });
  editingNoteId = null;
  document.getElementById("modal-edit").classList.add("hidden");
  await loadNotes();
});

document.getElementById("btn-edit-cancel").addEventListener("click", () => {
  editingNoteId = null;
  document.getElementById("modal-edit").classList.add("hidden");
});
document.querySelector("#modal-edit .modal-backdrop").addEventListener("click", () => {
  editingNoteId = null;
  document.getElementById("modal-edit").classList.add("hidden");
});

function debounce(fn, ms) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

// 小屏侧栏折叠
(function initSidebar() {
  const sidebar = document.getElementById("sidebar");
  const overlay = document.getElementById("sidebar-overlay");
  const toggle = document.getElementById("btn-sidebar-toggle");

  function closeSidebar() {
    sidebar.classList.remove("open");
    overlay.classList.remove("visible");
  }

  function openSidebar() {
    sidebar.classList.add("open");
    overlay.classList.add("visible");
  }

  toggle.addEventListener("click", () => {
    if (sidebar.classList.contains("open")) closeSidebar();
    else openSidebar();
  });

  overlay.addEventListener("click", closeSidebar);

  // 选中标签后自动收起（仅小屏）
  document.addEventListener("click", (e) => {
    if (window.innerWidth > 1279) return;
    if (e.target.closest(".tag-item") || e.target.closest("#btn-manage-tags")) {
      closeSidebar();
    }
  });

  window.addEventListener("resize", () => {
    if (window.innerWidth > 1279) closeSidebar();
  });
})();

// 初始化：默认选中「工作」
selectDomain("work");
loadStats();
