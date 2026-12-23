const state = {
  csrf: "",
  projects: [],
  details: new Map(),
  filter: "all",
  activeId: null,
  uploading: false,
  adminReady: true,
  loginBusy: false,
  coverBusy: false,
  pauseBusy: new Set(),
  deleteBusy: new Set(),
};

const $ = (id) => document.getElementById(id);
const qsa = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const STATUS_INFO = {
  live: { label: "展示中", cls: "", hint: "访客现在可以打开。" },
  paused: { label: "已暂停", cls: "status-paused", hint: "恢复后，原链接仍可用。" },
  expired: { label: "已过期", cls: "status-expired", hint: "重设有效期即可恢复。" },
};

const WEEKDAYS = ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"];
const MAX_ZIP_BYTES = 20 * 1024 * 1024;
let activeUploadXhr = null;
let confirmResolver = null;
let uploadingUI = null;

/* ------------------------------------------------------------------ utilities */

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[ch]));
}

function icon(name, extra = "") {
  return `<svg class="icon${extra ? " " + extra : ""}" aria-hidden="true"><use href="#i-${name}"></use></svg>`;
}

function padId(id) {
  return String(id).padStart(3, "0");
}

function paletteOf(project) {
  return (Number(project.id) - 1) % 4;
}

function firstGlyph(title) {
  const chars = Array.from(String(title || "").trim());
  return chars.length ? chars[0] : "亮";
}

function parseDate(value) {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

function formatShortDate(value) {
  const date = parseDate(value);
  if (!date) return "日期未知";
  const now = new Date();
  const monthDay = `${date.getMonth() + 1}月${date.getDate()}日`;
  return date.getFullYear() === now.getFullYear() ? monthDay : `${date.getFullYear()}年${monthDay}`;
}

function formatFullDate(value) {
  const date = parseDate(value);
  if (!date) return "时间未知";
  const hh = String(date.getHours()).padStart(2, "0");
  const mm = String(date.getMinutes()).padStart(2, "0");
  return `${date.getFullYear()}年${date.getMonth() + 1}月${date.getDate()}日 ${hh}:${mm}`;
}

function formatDateOnly(value) {
  const date = parseDate(value);
  if (!date) return "日期未知";
  return `${date.getFullYear()}年${date.getMonth() + 1}月${date.getDate()}日`;
}

function formatRelative(value) {
  const date = parseDate(value);
  if (!date) return "—";
  const now = new Date();
  const diff = now.getTime() - date.getTime();
  if (diff >= 0 && diff < 60000) return "刚刚";
  if (diff >= 0 && diff < 3600000) return `${Math.floor(diff / 60000)} 分钟前`;
  if (diff >= 0 && diff < 86400000) return `${Math.floor(diff / 3600000)} 小时前`;
  const monthDay = `${date.getMonth() + 1}月${date.getDate()}日`;
  return date.getFullYear() === now.getFullYear() ? monthDay : `${date.getFullYear()}年${monthDay}`;
}

function formatBytes(bytes) {
  const value = Number(bytes) || 0;
  if (value >= 1048576) return `${(value / 1048576).toFixed(2)}\u00a0MB`;
  if (value >= 1024) return `${(value / 1024).toFixed(1)}\u00a0KB`;
  return `${value}\u00a0B`;
}

function remainingText(value) {
  const date = parseDate(value);
  if (!date) return "有效期未知";
  const diff = date.getTime() - Date.now();
  if (diff <= 0) return "已经到期";
  if (diff >= 86400000) return `还剩 ${Math.ceil(diff / 86400000)} 天`;
  if (diff >= 3600000) return `还剩 ${Math.ceil(diff / 3600000)} 小时`;
  return `还剩 ${Math.max(1, Math.ceil(diff / 60000))} 分钟`;
}

function statusInfo(status) {
  return STATUS_INFO[status] || STATUS_INFO.paused;
}

function updateToday() {
  const now = new Date();
  $("todayLabel").textContent = `${now.getMonth() + 1}月${now.getDate()}日 · ${WEEKDAYS[now.getDay()]}`;
}

function toast(message, type = "ok") {
  const region = $("toastRegion");
  if (!region) return;
  const item = document.createElement("div");
  item.className = `toast${type === "error" ? " toast--error" : ""}`;
  item.innerHTML = `${icon(type === "error" ? "alert" : "check")}<span>${esc(message)}</span>`;
  region.appendChild(item);
  window.setTimeout(() => {
    item.classList.add("is-leaving");
    window.setTimeout(() => item.remove(), 260);
  }, type === "error" ? 4300 : 3100);
}

async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (_error) {
    // Fall through to the selection-based method below.
  }
  try {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.top = "0";
    area.style.left = "-9999px";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    area.setSelectionRange(0, area.value.length);
    const ok = document.execCommand("copy");
    area.remove();
    return ok;
  } catch (_error) {
    return false;
  }
}

async function api(path, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const headers = { Accept: "application/json", ...(options.headers || {}) };
  let body;
  if (method !== "GET" && method !== "HEAD") {
    headers["X-CSRF-Token"] = state.csrf;
  }
  if (Object.prototype.hasOwnProperty.call(options, "json")) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.json);
  } else if (Object.prototype.hasOwnProperty.call(options, "body")) {
    body = options.body;
  }
  let response;
  try {
    response = await fetch(path, { method, headers, body, credentials: "same-origin", cache: "no-store" });
  } catch (_error) {
    const error = new Error("连接不上后台服务，请检查网络后再试。");
    error.network = true;
    throw error;
  }
  let data = null;
  const text = await response.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch (_error) {
      data = null;
    }
  }
  if (!response.ok) {
    const error = new Error((data && data.message) || `操作没有成功（HTTP ${response.status}），请稍后再试。`);
    error.status = response.status;
    error.code = data && data.error;
    error.data = data;
    if (response.status === 401 && path !== "/api/login") {
      handleSessionExpired();
    }
    throw error;
  }
  return data;
}

/* ------------------------------------------------------------------ dialogs */

function syncModalState() {
  document.body.classList.toggle("has-modal", Boolean(document.querySelector("dialog[open]")));
}

function openDialog(dialog) {
  if (!dialog || dialog.open) return;
  if (dialog.id === "confirmDialog") dialog.returnValue = "";
  dialog.showModal();
  syncModalState();
}

function closeDialog(dialog) {
  if (dialog && dialog.open) dialog.close();
}

function closeAllDialogs() {
  qsa("dialog[open]").forEach((dialog) => {
    if (dialog.id === "confirmDialog") dialog.returnValue = "cancel";
    dialog.close();
  });
}

function askConfirm({ title, body, confirmLabel = "确认", danger = false }) {
  return new Promise((resolve) => {
    confirmResolver = resolve;
    $("confirmTitle").textContent = title;
    $("confirmBody").textContent = body;
    $("confirmOk").textContent = confirmLabel;
    $("confirmOk").className = `btn ${danger ? "btn-danger" : "btn-primary"}`;
    openDialog($("confirmDialog"));
    window.requestAnimationFrame(() => $("confirmCancel").focus());
  });
}

/* ------------------------------------------------------------------ login */

function setLoginError(message) {
  const box = $("loginError");
  box.textContent = message || "";
  box.hidden = !message;
}

function setLoginBusy(busy) {
  state.loginBusy = busy;
  const submit = $("loginSubmit");
  const input = $("loginPassword");
  const unavailable = !state.adminReady;
  submit.disabled = busy || unavailable;
  input.disabled = busy || unavailable;
  $("loginTogglePassword").disabled = busy || unavailable;
  submit.classList.toggle("is-loading", busy);
  $("loginSubmitLabel").textContent = busy ? "正在核对口令…" : "进入后台";
}

function showLogin(message = "", { adminReady = true } = {}) {
  state.csrf = "";
  state.activeId = null;
  state.uploading = false;
  state.adminReady = adminReady;
  closeAllDialogs();
  $("appView").hidden = true;
  $("loginView").hidden = false;
  $("boot").classList.add("is-done");
  document.title = "登录 · 亮相作品预览台";
  $("loginPassword").classList.remove("is-invalid");
  $("loginPassword").value = "";
  if (!adminReady) {
    setLoginError(message || "后台还没有设置管理口令，请先在服务器完成初始化。");
  } else {
    setLoginError(message);
  }
  setLoginBusy(false);
  syncModalState();
}

function showApp() {
  $("loginView").hidden = true;
  $("appView").hidden = false;
  $("boot").classList.add("is-done");
  document.title = "亮相 · 作品预览台";
  updateToday();
}

function handleSessionExpired() {
  if (!state.csrf) return;
  state.projects = [];
  state.details.clear();
  state.filter = "all";
  state.activeId = null;
  showLogin("登录已失效，请重新输入管理口令。", { adminReady: true });
}

async function onLoginSubmit(event) {
  event.preventDefault();
  if (state.loginBusy || !state.adminReady) return;
  const input = $("loginPassword");
  const value = input.value;
  input.classList.remove("is-invalid");
  if (!value) {
    input.classList.add("is-invalid");
    setLoginError("请先输入管理口令。");
    input.focus();
    return;
  }
  setLoginError("");
  setLoginBusy(true);
  try {
    const data = await api("/api/login", { method: "POST", json: { password: value } });
    state.csrf = data.csrf_token;
    state.projects = [];
    state.details.clear();
    state.filter = "all";
    input.value = "";
    showApp();
    setLoginBusy(false);
    await loadProjects();
  } catch (error) {
    setLoginBusy(false);
    input.classList.add("is-invalid");
    setLoginError(error.message);
    if (error.code === "invalid_password") {
      input.select();
    }
  }
}

function toggleLoginPassword() {
  const input = $("loginPassword");
  const button = $("loginTogglePassword");
  const reveal = input.type === "password";
  input.type = reveal ? "text" : "password";
  button.setAttribute("aria-pressed", reveal ? "true" : "false");
  button.setAttribute("aria-label", reveal ? "隐藏口令" : "显示口令");
  $("loginEyeUse").setAttribute("href", reveal ? "#i-eye-off" : "#i-eye");
  input.focus();
}

async function logout() {
  try {
    await api("/api/logout", { method: "POST" });
  } catch (error) {
    if (error.status !== 401) {
      toast(error.message, "error");
      return;
    }
  }
  state.projects = [];
  state.details.clear();
  state.filter = "all";
  $("projectsGrid").innerHTML = "";
  showLogin("", { adminReady: true });
}

/* ------------------------------------------------------------------ library */

function attachBrokenImageHandlers(root, selector) {
  qsa(selector, root).forEach((img) => {
    const markBroken = () => img.classList.add("is-broken");
    img.addEventListener("error", markBroken, { once: true });
    if (img.complete && img.naturalWidth === 0) markBroken();
  });
}

function emptyArt() {
  return `<div class="empty-art" aria-hidden="true">
    <span class="empty-orb"></span>
    <span class="empty-arch"></span>
    <span class="empty-letter">亮</span>
  </div>`;
}

function renderSkeletons(count = 3) {
  const card = `<article class="project-card skeleton-card" aria-hidden="true">
    <div class="sk sk-cover"></div>
    <div class="card-body">
      <div class="sk sk-line"></div>
      <div class="sk sk-line sk-line--short"></div>
      <div class="sk sk-line sk-line--mid"></div>
      <div class="sk sk-actions"></div>
    </div>
  </article>`;
  const grid = $("projectsGrid");
  grid.innerHTML = Array.from({ length: count }, () => card).join("");
  $("libraryState").hidden = true;
  $("projectsArea").setAttribute("aria-busy", "true");
}

function cardHTML(project) {
  const info = statusInfo(project.status);
  const palette = paletteOf(project);
  const live = project.status === "live";
  const paused = project.status === "paused";
  const expired = project.status === "expired";
  const cover = project.cover_url
    ? `<img src="${esc(project.cover_url)}" alt="" loading="lazy" decoding="async">`
    : "";
  const warningClass = project.warning_count ? "card-stat-warn" : "";
  const warningLabel = project.warning_count ? `${project.warning_count} 项改进提醒` : "符合上传规则";
  const toggleLabel = paused ? "恢复展示" : expired ? "链接已过期" : "暂停展示";
  const toggleIcon = paused ? "play" : "pause";
  const toggleClass = paused ? "quick-btn is-resume" : "quick-btn";
  const toggleTitle = paused ? "恢复访客访问原链接" : expired ? "请打开「分享与详情」重新设置有效期" : "暂停访客访问，之后可恢复";
  return `<article class="project-card palette-${palette}" data-id="${Number(project.id)}">
    <div class="card-cover">
      <div class="card-cover-fallback" aria-hidden="true"><span class="fallback-letter">${esc(firstGlyph(project.title))}</span></div>
      ${cover}
      <span class="status-badge ${info.cls}">${esc(info.label)}</span>
      ${live ? `<button type="button" class="cover-open" data-action="preview" aria-label="打开《${esc(project.title)}》的预览" title="打开预览">${icon("external")}</button>` : ""}
    </div>
    <div class="card-body">
      <div class="card-meta"><span>NO. ${padId(project.id)}</span><span>${esc(formatShortDate(project.created_at))}</span></div>
      <h3 class="card-title"><button type="button" class="card-title-btn" data-action="open" title="${esc(project.title)}">${esc(project.title)}</button></h3>
      <div class="card-stats">
        <span><strong>${Number(project.view_count) || 0}</strong> 次浏览</span>
        <span>${esc(formatBytes(project.total_bytes))}</span>
        <span class="${warningClass}">${esc(warningLabel)}</span>
      </div>
      <div class="card-actions">
        <button type="button" class="btn-card-open" data-action="open"><span>分享与详情</span>${icon("arrow")}</button>
      </div>
      <div class="card-quick" role="group" aria-label="《${esc(project.title)}》的快捷操作">
        <button type="button" class="quick-btn" data-action="copy" aria-label="复制《${esc(project.title)}》的预览链接" title="${live ? "复制预览链接" : "链接当前不可用"}"${live ? "" : " disabled"}>${icon("copy")}<span>复制链接</span></button>
        <button type="button" class="quick-btn" data-action="qr" aria-label="查看《${esc(project.title)}》的二维码" title="查看或下载二维码">${icon("qr")}<span>二维码</span></button>
        <button type="button" class="${toggleClass}" data-action="toggle" aria-label="${esc(toggleLabel)}《${esc(project.title)}》" title="${toggleTitle}"${expired ? " disabled" : ""}>${icon(toggleIcon)}<span>${toggleLabel}</span></button>
        <button type="button" class="quick-btn" data-action="preview" aria-label="打开《${esc(project.title)}》的预览" title="${live ? "打开预览" : "链接当前不可用"}"${live ? "" : " disabled"}>${icon("external")}<span>打开预览</span></button>
        <button type="button" class="quick-btn is-danger card-delete-btn" data-action="delete" aria-label="删除《${esc(project.title)}》的资料" title="永久删除这份资料">${icon("trash")}<span>删除资料</span></button>
      </div>
    </div>
  </article>`;
}

function countByStatus() {
  const counts = { all: state.projects.length, live: 0, paused: 0, expired: 0 };
  for (const project of state.projects) {
    if (Object.prototype.hasOwnProperty.call(counts, project.status)) counts[project.status] += 1;
  }
  return counts;
}

function renderProjects() {
  const counts = countByStatus();
  $("libraryCount").textContent = String(counts.all);
  $("navCount").textContent = String(counts.all);
  for (const key of Object.keys(counts)) {
    const badge = document.querySelector(`[data-count="${key}"]`);
    if (badge) badge.textContent = String(counts[key]);
  }
  qsa(".filter-btn").forEach((button) => {
    const active = button.dataset.filter === state.filter;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", active ? "true" : "false");
  });
  const grid = $("projectsGrid");
  const stateBox = $("libraryState");
  $("projectsArea").removeAttribute("aria-busy");
  if (!state.projects.length) {
    grid.innerHTML = "";
    stateBox.innerHTML = `${emptyArt()}
      <h3>作品架还空着，<br>第一场等你开场。</h3>
      <p>把做好的网页 ZIP 投进上面的投递口。按正式平台当前规则体检通过后，这里会出现第一张作品卡和一条可以分享的预览链接；质量或体验建议只作提醒。</p>
      <button type="button" class="btn btn-primary" data-empty="choose">${icon("upload")}选择第一份 ZIP</button>`;
    stateBox.hidden = false;
    return;
  }
  const filtered = state.filter === "all" ? state.projects : state.projects.filter((project) => project.status === state.filter);
  if (!filtered.length) {
    const label = state.filter === "live" ? "展示中" : state.filter === "paused" ? "已暂停" : "已过期";
    grid.innerHTML = "";
    stateBox.innerHTML = `${emptyArt()}
      <h3>“${esc(label)}”这一栏还空着。</h3>
      <p>作品都还在，只是当前分类下没有可展示的卡片。回到全部就能看到它们。</p>
      <button type="button" class="btn btn-ghost" data-empty="clear">查看全部作品</button>`;
    stateBox.hidden = false;
    return;
  }
  stateBox.hidden = true;
  stateBox.innerHTML = "";
  grid.innerHTML = filtered.map(cardHTML).join("");
  attachBrokenImageHandlers(grid, ".card-cover img");
}

async function loadProjects({ silent = false } = {}) {
  if (!silent) renderSkeletons();
  try {
    const data = await api("/api/projects");
    state.projects = Array.isArray(data.projects) ? data.projects : [];
    renderProjects();
  } catch (error) {
    if (error.status === 401) return;
    if (silent) throw error;
    $("projectsArea").removeAttribute("aria-busy");
    $("projectsGrid").innerHTML = "";
    const box = $("libraryState");
    box.innerHTML = `${emptyArt()}
      <h3>作品架暂时没拉动。</h3>
      <p>${esc(error.message)} 已上传的作品不会丢，稍后再刷新即可。</p>
      <button type="button" class="btn btn-primary" data-empty="retry">${icon("refresh")}重新载入作品架</button>`;
    box.hidden = false;
  }
}

function cacheDetail(project) {
  state.details.set(Number(project.id), project);
  const index = state.projects.findIndex((item) => Number(item.id) === Number(project.id));
  if (index >= 0) state.projects[index] = { ...state.projects[index], ...project };
  else state.projects.unshift(project);
}

function projectById(id) {
  return state.details.get(Number(id)) || state.projects.find((item) => Number(item.id) === Number(id)) || null;
}

function openPreviewById(id) {
  const project = projectById(id);
  if (!project) return;
  if (project.status !== "live") {
    toast(project.status === "expired" ? "链接已过期，请先重新设置有效期。" : "链接当前已暂停，请恢复展示后再打开。", "error");
    return;
  }
  const link = document.createElement("a");
  link.href = project.share_url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  document.body.appendChild(link);
  link.click();
  link.remove();
}

async function toggleProjectFromCard(id) {
  const project = projectById(id);
  if (!project) return;
  if (project.status === "expired") {
    toast("链接已过期，请打开「分享与详情」重新设置有效期。", "error");
    return;
  }
  if (state.pauseBusy.has(Number(id))) return;
  state.pauseBusy.add(Number(id));
  const resume = project.status !== "live";
  try {
    const data = await api(`/api/projects/${project.id}`, { method: "PATCH", json: { active: resume } });
    cacheDetail(data.project);
    renderProjects();
    toast(resume ? "已恢复展示，原链接可以继续使用。" : "已暂停展示，访客暂时打不开这条链接。");
  } catch (error) {
    if (error.status !== 401) toast(error.message, "error");
  } finally {
    state.pauseBusy.delete(Number(id));
  }
}

function openQrDialog(id) {
  const project = projectById(id);
  if (!project) {
    toast("没有找到这个作品，请刷新页面后再试。", "error");
    return;
  }
  $("qrDialogTitle").textContent = project.title;
  const statusText = project.status === "live"
    ? "当前展示中，用手机扫一扫就能打开作品。"
    : project.status === "paused"
      ? "当前已暂停。恢复展示后，扫码才能打开作品。"
      : "当前已过期。重新设置有效期后，扫码才能打开作品。";
  const statusEl = $("qrDialogStatus");
  statusEl.textContent = statusText;
  statusEl.className = `qr-dialog-status is-${project.status}`;
  const image = $("qrDialogImage");
  image.src = project.qr_url;
  image.alt = `《${project.title}》的预览链接二维码`;
  $("qrDialogUrl").textContent = project.share_url;
  const download = $("downloadQrBtn");
  download.href = project.qr_url;
  download.setAttribute("download", `liangxiang-qr-${project.id}.svg`);
  openDialog($("qrDialog"));
  window.requestAnimationFrame(() => $("closeQrDialogBtn").focus());
}

async function copyQrDialogUrl() {
  const url = $("qrDialogUrl").textContent;
  if (!url) return;
  const copied = await copyText(url);
  if (copied) toast("预览链接已复制，可以发给对方了。");
  else toast("没有复制成功，请选中链接文字手动复制。", "error");
}

async function copyProjectLink(id) {
  const project = projectById(id);
  if (!project) return;
  if (project.status !== "live") {
    toast("链接当前不可用，恢复展示后再复制。", "error");
    return;
  }
  const copied = await copyText(project.share_url);
  if (copied) toast("预览链接已复制，可以发给对方了。");
  else toast("没有复制成功，请打开作品详情手动选择链接。", "error");
}

/* ------------------------------------------------------------------ upload */

function showUploadError(message) {
  const box = $("uploadError");
  box.textContent = message || "";
  box.hidden = !message;
}

function clearUploadError() {
  showUploadError("");
}

function chooseZip() {
  if (state.uploading) {
    toast("上一份还在检查，请稍等片刻。");
    return;
  }
  const input = $("zipInput");
  input.value = "";
  input.click();
}

function setUploadProgress(percent) {
  const safe = Math.max(0, Math.min(100, Number(percent) || 0));
  $("uploadPercent").textContent = `${Math.round(safe)}%`;
  $("uploadProgressBar").style.width = `${safe}%`;
  $("uploadProgress").setAttribute("aria-valuenow", String(Math.round(safe)));
}

function beginUploadUI(file) {
  clearUploadError();
  state.uploading = true;
  $("dropIdle").hidden = true;
  $("dropUploading").hidden = false;
  $("dropCard").classList.add("is-uploading");
  $("dropCard").classList.remove("is-dragging");
  $("uploadFileName").textContent = file.name || "未命名作品.zip";
  $("uploadStage").textContent = "正在接收文件";
  setUploadProgress(0);
  uploadingUI = {
    stageTimer: null,
  };
}

function endUploadUI() {
  if (uploadingUI) {
    window.clearInterval(uploadingUI.stageTimer);
    uploadingUI = null;
  }
  state.uploading = false;
  activeUploadXhr = null;
  $("dropUploading").hidden = true;
  $("dropIdle").hidden = false;
  $("dropCard").classList.remove("is-uploading", "is-dragging");
  $("uploadStage").textContent = "正在接收文件";
  setUploadProgress(0);
}

function validationSummaryHTML(checks) {
  const counts = { fail: 0, warn: 0, manual: 0, pass: 0 };
  for (const check of checks || []) {
    if (Object.prototype.hasOwnProperty.call(counts, check.status)) counts[check.status] += 1;
  }
  return `<span class="summary-chip summary-chip--fail">${counts.fail} 项会被拒绝</span>
    ${counts.warn ? `<span class="summary-chip summary-chip--warn">${counts.warn} 项改进提醒</span>` : ""}
    ${counts.manual ? `<span class="summary-chip summary-chip--manual">${counts.manual} 项需真机确认</span>` : ""}
    <span class="summary-chip summary-chip--pass">${counts.pass} 项静态检查通过</span>`;
}

function showAuditFailure(data) {
  const checks = Array.isArray(data.checks) ? data.checks : [];
  const failed = checks.filter((check) => check.status === "fail").length;
  $("auditDialogTitle").textContent = "这个 ZIP 还不能上传";
  $("auditDialogLead").textContent = failed
    ? `有 ${failed} 项不符合正式平台当前的上传规则，修正后才能生成预览链接。黄色标记的是质量或体验建议，不会阻止上传，也不代表正式平台会拒绝。`
    : (data.message || "这个 ZIP 暂时无法通过体检，请重新打包后再试。");
  $("auditDialogSummary").innerHTML = validationSummaryHTML(checks);
  $("auditDialogChecks").innerHTML = renderAuditGroups(checks);
  openDialog($("auditDialog"));
  window.requestAnimationFrame(() => $("closeAuditBtn").focus());
}

function finishUploadSuccess(project) {
  endUploadUI();
  cacheDetail(project);
  state.filter = "all";
  renderProjects();
  showDrawer(project);
  const warningCount = Number(project.warning_count) || 0;
  toast(warningCount ? `预览链接已生成；另有 ${warningCount} 项质量或体验提醒，不影响上传。` : "预览链接已经生成，符合正式平台当前的上传规则。");
}

function finishUploadFailure(message, responseData = null) {
  endUploadUI();
  if (responseData && responseData.error === "audit_failed") {
    showAuditFailure(responseData);
  } else {
    showUploadError(message || "上传没有成功，请稍后再试。");
  }
}

function handleZipFile(file) {
  if (!file || state.uploading) return;
  clearUploadError();
  const name = file.name || "作品.zip";
  if (!/\.zip$/i.test(name)) {
    showUploadError("这里只接收 .zip 压缩包。请把已经做好的网页资料按交付要求打包成 ZIP，再重新选择。");
    return;
  }
  if (!file.size) {
    showUploadError("这个 ZIP 是空的，请重新导出后再上传。");
    return;
  }
  if (file.size > MAX_ZIP_BYTES) {
    showUploadError(`这个 ZIP 有 ${formatBytes(file.size)}，超过 20 MB 上限。压缩图片和 BGM 后再上传。`);
    return;
  }

  beginUploadUI(file);
  const xhr = new XMLHttpRequest();
  activeUploadXhr = xhr;
  xhr.open("POST", "/api/projects", true);
  xhr.withCredentials = true;
  xhr.timeout = 180000;
  xhr.setRequestHeader("Content-Type", "application/zip");
  xhr.setRequestHeader("X-CSRF-Token", state.csrf);
  xhr.setRequestHeader("X-File-Name", encodeURIComponent(name));

  xhr.upload.onprogress = (event) => {
    if (!event.lengthComputable) return;
    const percent = Math.min(62, Math.round((event.loaded / event.total) * 62));
    if (uploadingUI) uploadingUI.uploaded = true;
    setUploadProgress(percent);
    if (event.loaded >= event.total) $("uploadStage").textContent = "正在解开压缩包";
  };
  xhr.upload.onload = () => {
    if (uploadingUI) {
      uploadingUI.stageTimer && window.clearInterval(uploadingUI.stageTimer);
      let shown = Math.max(68, Number($("uploadProgress").getAttribute("aria-valuenow")) || 68);
      $("uploadStage").textContent = "正在逐项体检";
      uploadingUI.stageTimer = window.setInterval(() => {
        shown = Math.min(95, shown + (shown < 84 ? 5 : 2));
        setUploadProgress(shown);
        if (shown >= 86) $("uploadStage").textContent = "正在布置舞台";
      }, 480);
    }
  };
  xhr.onload = () => {
    let data = null;
    try {
      data = xhr.responseText ? JSON.parse(xhr.responseText) : null;
    } catch (_error) {
      data = null;
    }
    if (xhr.status === 201 && data && data.project) {
      if (uploadingUI) {
        window.clearInterval(uploadingUI.stageTimer);
        uploadingUI.stageTimer = null;
      }
      $("uploadStage").textContent = "布置完成";
      setUploadProgress(100);
      window.setTimeout(() => finishUploadSuccess(data.project), 280);
      return;
    }
    if (xhr.status === 401) {
      endUploadUI();
      handleSessionExpired();
      return;
    }
    const message = (data && data.message) || `上传没有成功（HTTP ${xhr.status}），请稍后再试。`;
    finishUploadFailure(message, data);
  };
  xhr.onerror = () => finishUploadFailure("网络中断了，ZIP 没有传完。检查网络后再试一次。");
  xhr.ontimeout = () => finishUploadFailure("检查等得太久，上传已停止。请稍后再试，若文件较大，可以先压缩素材。");
  xhr.onabort = () => finishUploadFailure("上传已取消。");
  xhr.send(file);
}

/* ------------------------------------------------------------------ audit rendering */

function auditRowHTML(check) {
  const status = ["pass", "warn", "fail", "manual"].includes(check.status) ? check.status : "warn";
  const iconName = status === "pass" ? "check" : status === "manual" ? "info" : "alert";
  return `<div class="audit-row audit-row--${status}">
    <span class="audit-icon">${icon(iconName)}</span>
    <div><div class="audit-label">${esc(check.label || "检查项")}</div><div class="audit-detail">${esc(check.detail || "")}</div></div>
  </div>`;
}

function groupAuditRows(checks) {
  const groups = new Map();
  for (const check of checks) {
    const key = check.group || "检查";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(check);
  }
  return Array.from(groups.entries()).map(([group, rows]) => `<div class="audit-group">
    <p class="audit-group-title">${esc(group)}<span>${rows.length} 项</span></p>
    ${rows.map(auditRowHTML).join("")}
  </div>`).join("");
}

function renderAuditGroups(checks) {
  const list = (checks || []).map((item, index) => ({ ...item, _order: index }));
  const rank = { fail: 0, warn: 1, manual: 2, pass: 3 };
  const priority = list
    .filter((item) => item.status !== "pass")
    .sort((a, b) => (rank[a.status] ?? 1) - (rank[b.status] ?? 1) || a._order - b._order);
  const passed = list.filter((item) => item.status === "pass");
  let html = "";
  if (priority.length) html += groupAuditRows(priority);
  if (passed.length) {
    html += `<details class="audit-details"><summary>${icon("check")} 查看已通过的 ${passed.length} 项静态检查</summary>${groupAuditRows(passed)}</details>`;
  }
  return html || `<p class="audit-lead">这份作品没有可展示的体检记录。</p>`;
}

/* ------------------------------------------------------------------ project drawer */

function populateDrawer(project) {
  const info = statusInfo(project.status);
  const checks = Array.isArray(project.checks) ? project.checks : [];
  const counts = { pass: 0, warn: 0, fail: 0, manual: 0 };
  for (const check of checks) {
    if (Object.prototype.hasOwnProperty.call(counts, check.status)) counts[check.status] += 1;
  }
  $("drawerNumber").textContent = `NO. ${padId(project.id)}`;
  $("projectTitleInput").value = project.title;
  $("saveTitleBtn").disabled = true;
  $("saveTitleBtn").textContent = "保存";
  $("drawerMeta").textContent = `${formatFullDate(project.created_at)} 上传 · ${project.file_count} 个文件 · 解压后 ${formatBytes(project.total_bytes)} · ZIP ${formatBytes(project.zip_bytes)}`;

  $("drawerCover").className = `drawer-cover palette-${paletteOf(project)}`;
  $("drawerCoverFallback").textContent = firstGlyph(project.title);
  const coverImage = $("drawerCoverImg");
  coverImage.classList.remove("is-broken");
  if (project.cover_url) {
    coverImage.hidden = false;
    coverImage.alt = `《${project.title}》的封面`;
    if (coverImage.getAttribute("src") !== project.cover_url) coverImage.src = project.cover_url;
  } else {
    coverImage.hidden = true;
    coverImage.removeAttribute("src");
  }

  $("drawerStatus").className = `status-badge ${info.cls}`;
  $("drawerStatus").textContent = info.label;

  $("shareUrl").textContent = project.share_url;
  $("qrImage").src = project.qr_url;
  $("qrImage").alt = `《${project.title}》预览链接二维码`;

  const expired = project.status === "expired";
  const live = project.status === "live";
  const paused = project.status === "paused";
  $("activeHint").textContent = `${info.label} · ${info.hint}`;
  $("shareStatusRow").className = `share-status-row is-${project.status}`;
  const pauseButton = $("pauseToggleButton");
  pauseButton.textContent = expired ? "链接已过期" : live ? "暂停展示" : "恢复展示";
  pauseButton.disabled = expired;
  pauseButton.classList.toggle("is-resume", paused);
  pauseButton.setAttribute(
    "aria-label",
    expired ? "链接已过期，请先重新设置有效期" : live ? "暂停展示，访客将暂时无法打开链接" : "恢复展示，访客可继续用原链接访问"
  );

  const expiryKey = project.expiry_days === null || project.expiry_days === undefined ? "permanent" : String(project.expiry_days);
  qsa("[data-expiry]", $("expiryControl")).forEach((button) => {
    const active = button.dataset.expiry === expiryKey;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", active ? "true" : "false");
  });
  if (!project.expires_at) {
    $("expiryHint").textContent = "长期有效，可随时暂停或删除。";
  } else if (project.status === "expired") {
    $("expiryHint").textContent = `已于 ${formatDateOnly(project.expires_at)} 到期。`;
  } else {
    $("expiryHint").textContent = `有效至 ${formatDateOnly(project.expires_at)} · ${remainingText(project.expires_at)}`;
  }

  $("viewCount").textContent = String(Number(project.view_count) || 0);
  $("lastViewed").textContent = project.last_viewed_at ? `最近浏览 ${formatRelative(project.last_viewed_at)}` : "还没有人打开过";

  const auditPill = $("auditPill");
  auditPill.textContent = counts.warn ? `${counts.warn} 项改进提醒` : "符合上传规则";
  auditPill.className = `audit-pill${counts.warn ? " is-warn" : ""}`;
  if (counts.fail) {
    $("auditLead").textContent = `这份记录里有 ${counts.fail} 项不符合正式平台上传规则；正常上架的作品不会出现这一情况，请重新上传。`;
  } else if (counts.warn) {
    $("auditLead").textContent = `已经可以预览，符合正式平台的上传规则。有 ${counts.warn} 项质量或体验提醒，不影响分享链接；另有 ${counts.manual} 项需要你亲眼确认。`;
  } else {
    $("auditLead").textContent = `已经可以预览，静态体检与正式平台当前上传规则一致；另有 ${counts.manual} 项是静态检查替代不了的真机确认。`;
  }
  $("auditGroups").innerHTML = renderAuditGroups(checks);

  const images = Array.isArray(project.images) ? project.images : [];
  $("coverBlock").hidden = images.length === 0;
  $("coverChoices").innerHTML = images.map((image) => `<button type="button" class="cover-choice${image.path === project.cover_path ? " is-active" : ""}" data-cover="${esc(image.path)}" title="${esc(image.path)}" aria-label="使用 ${esc(image.path)} 作为封面" aria-pressed="${image.path === project.cover_path ? "true" : "false"}">
    <img src="${esc(image.url)}" alt="" loading="lazy" decoding="async">
  </button>`).join("");
  attachBrokenImageHandlers($("coverChoices"), "img");
}

function showDrawer(project) {
  state.activeId = Number(project.id);
  populateDrawer(project);
  openDialog($("projectDialog"));
  $("drawerScroll").scrollTop = 0;
}

async function openProject(id) {
  const numericId = Number(id);
  try {
    const data = await api(`/api/projects/${numericId}`);
    cacheDetail(data.project);
    renderProjects();
    showDrawer(data.project);
  } catch (error) {
    if (error.status !== 401) toast(error.message, "error");
  }
}

function currentDetail() {
  return state.activeId === null ? null : state.details.get(Number(state.activeId)) || null;
}

function updateTitleButton() {
  const project = currentDetail();
  const value = $("projectTitleInput").value.trim();
  $("saveTitleBtn").disabled = !project || !value || value === project.title;
}

async function saveTitle() {
  const project = currentDetail();
  if (!project) return;
  const draft = $("projectTitleInput").value.trim().replace(/\s+/g, " ");
  if (!draft) {
    toast("作品名称不能为空。", "error");
    $("projectTitleInput").focus();
    return;
  }
  if (draft === project.title) {
    updateTitleButton();
    return;
  }
  const button = $("saveTitleBtn");
  button.disabled = true;
  button.textContent = "保存中";
  try {
    const data = await api(`/api/projects/${project.id}`, { method: "PATCH", json: { title: draft } });
    cacheDetail(data.project);
    renderProjects();
    populateDrawer(data.project);
    toast("作品名称已保存。");
  } catch (error) {
    button.textContent = "保存";
    updateTitleButton();
    if (error.status !== 401) toast(error.message, "error");
  }
}

async function copyShareFromDrawer() {
  const project = currentDetail();
  if (!project) return;
  const copied = await copyText(project.share_url);
  if (copied) toast("预览链接已复制，可以发给对方了。");
  else toast("没有复制成功，请长按或手动选择链接文字复制。", "error");
}

async function patchCurrent(payload, successMessage) {
  const project = currentDetail();
  if (!project) return null;
  try {
    const data = await api(`/api/projects/${project.id}`, { method: "PATCH", json: payload });
    cacheDetail(data.project);
    renderProjects();
    populateDrawer(data.project);
    if (successMessage) toast(typeof successMessage === "function" ? successMessage(data.project) : successMessage);
    return data.project;
  } catch (error) {
    if (error.status !== 401) toast(error.message, "error");
    return null;
  }
}

async function onExpiryClick(button) {
  const project = currentDetail();
  if (!project) return;
  const value = button.dataset.expiry;
  const days = value === "permanent" ? null : Number(value);
  if (days !== null && (!Number.isInteger(days) || days < 1)) return;
  const wasExpired = project.status === "expired";
  const payload = { expiry_days: days };
  if (wasExpired) payload.active = true;
  return await patchCurrent(payload, (result) => {
    if (wasExpired && result.status === "live") {
      return days === null ? "已改为长期有效，预览链接已恢复。" : `已设为 ${days} 天有效，预览链接已恢复。`;
    }
    if (result.status === "paused") return "有效期已经更新，链接仍处于暂停状态。";
    if (days === null) return "已设为长期有效，直到你手动暂停或删除。";
    return `有效期已更新：从今天起 ${days} 天。`;
  });
}

async function onPauseToggle() {
  const project = currentDetail();
  if (!project) return;
  if (project.status === "expired") {
    toast("链接已经过期，请先重新设置有效期。", "error");
    $("expiryControl").querySelector("button")?.focus();
    return;
  }
  const resume = project.status !== "live";
  await patchCurrent(
    { active: resume },
    resume ? "预览已恢复，原来的链接可以继续使用。" : "预览已暂停，访客暂时打不开这条链接。"
  );
}

async function onCoverChoice(button) {
  const project = currentDetail();
  if (!project || state.coverBusy) return;
  const path = button.dataset.cover;
  if (!path || path === project.cover_path) return;
  state.coverBusy = true;
  try {
    const data = await api(`/api/projects/${project.id}`, { method: "PATCH", json: { cover_path: path } });
    cacheDetail(data.project);
    renderProjects();
    populateDrawer(data.project);
    toast("封面已经更换。");
  } catch (error) {
    if (error.status !== 401) toast(error.message, "error");
  } finally {
    state.coverBusy = false;
  }
}

async function rotateLink() {
  const project = currentDetail();
  if (!project) return;
  const confirmed = await askConfirm({
    title: "换一条新链接？",
    body: "旧链接会立刻失效。已经收到旧链接的人需要你重新发送新链接；作品本身和浏览记录不受影响。",
    confirmLabel: "换一条新链接",
    danger: false,
  });
  if (!confirmed) return;
  try {
    const data = await api(`/api/projects/${project.id}/rotate`, { method: "POST" });
    cacheDetail(data.project);
    renderProjects();
    populateDrawer(data.project);
    toast("新链接已生成，旧链接已经失效。");
  } catch (error) {
    if (error.status !== 401) toast(error.message, "error");
  }
}

async function deleteProject(id) {
  const project = projectById(id);
  if (!project || state.deleteBusy.has(Number(id))) return;
  const confirmed = await askConfirm({
    title: "删除这份资料？",
    body: `《${project.title}》的资料文件、预览链接、二维码和浏览记录都会一起删除，无法恢复。`,
    confirmLabel: "确认删除",
    danger: true,
  });
  if (!confirmed) return;
  state.deleteBusy.add(Number(id));
  try {
    await api(`/api/projects/${project.id}`, { method: "DELETE" });
    state.details.delete(Number(project.id));
    state.projects = state.projects.filter((item) => Number(item.id) !== Number(project.id));
    if (Number(state.activeId) === Number(project.id)) {
      state.activeId = null;
      closeDialog($("projectDialog"));
    }
    renderProjects();
    toast("这份资料已删除：文件、预览链接和浏览记录都已清除。");
  } catch (error) {
    if (error.status !== 401) toast(error.message, "error");
  } finally {
    state.deleteBusy.delete(Number(id));
  }
}

function deleteCurrentProject() {
  const project = currentDetail();
  if (project) deleteProject(project.id);
}

function deleteProjectFromCard(id) {
  deleteProject(id);
}

/* ------------------------------------------------------------------ password settings */

function openSettings() {
  $("passwordForm").reset();
  $("passwordError").hidden = true;
  $("passwordError").textContent = "";
  $("savePasswordBtn").disabled = false;
  $("savePasswordBtn").textContent = "更新管理口令";
  openDialog($("settingsDialog"));
  window.requestAnimationFrame(() => $("currentPassword").focus());
}

function showPasswordError(message) {
  const box = $("passwordError");
  box.textContent = message;
  box.hidden = !message;
}

async function onChangePassword(event) {
  event.preventDefault();
  showPasswordError("");
  const current = $("currentPassword").value;
  const next = $("newPassword").value;
  const repeat = $("confirmPassword").value;
  if (!current) {
    showPasswordError("请先输入当前口令。");
    $("currentPassword").focus();
    return;
  }
  if (next.length < 10) {
    showPasswordError("新口令至少需要 10 个字符。");
    $("newPassword").focus();
    return;
  }
  if (next !== repeat) {
    showPasswordError("两次输入的新口令不一样，请再核对一次。");
    $("confirmPassword").focus();
    return;
  }
  if (next === current) {
    showPasswordError("新口令不能和当前口令一样。");
    $("newPassword").focus();
    return;
  }
  const button = $("savePasswordBtn");
  button.disabled = true;
  button.textContent = "正在更新…";
  try {
    const data = await api("/api/password", { method: "POST", json: { current_password: current, new_password: next } });
    closeDialog($("settingsDialog"));
    $("passwordForm").reset();
    toast(data.message || "管理口令已更新。");
  } catch (error) {
    if (error.status !== 401) showPasswordError(error.message);
  } finally {
    button.disabled = false;
    button.textContent = "更新管理口令";
  }
}

/* ------------------------------------------------------------------ events & boot */

function bindEvents() {
  $("loginForm").addEventListener("submit", onLoginSubmit);
  $("loginPassword").addEventListener("input", () => {
    $("loginPassword").classList.remove("is-invalid");
    if (state.adminReady) setLoginError("");
  });
  $("loginTogglePassword").addEventListener("click", toggleLoginPassword);

  $("navUpload").addEventListener("click", chooseZip);
  $("navLibrary").addEventListener("click", () => {
    $("library").scrollIntoView({ behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
  });
  $("openSettings").addEventListener("click", openSettings);
  $("logoutButton").addEventListener("click", logout);
  $("chooseZip").addEventListener("click", (event) => {
    event.stopPropagation();
    chooseZip();
  });
  $("dropIdle").addEventListener("click", (event) => {
    if (event.target.closest("button")) return;
    if (window.getSelection && String(window.getSelection()).trim()) return;
    chooseZip();
  });
  $("zipInput").addEventListener("change", () => {
    const file = $("zipInput").files && $("zipInput").files[0];
    if (file) handleZipFile(file);
  });

  const dropCard = $("dropCard");
  ["dragenter", "dragover"].forEach((name) => {
    dropCard.addEventListener(name, (event) => {
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = state.uploading ? "none" : "copy";
      if (!state.uploading) dropCard.classList.add("is-dragging");
    });
  });
  dropCard.addEventListener("dragleave", (event) => {
    if (!dropCard.contains(event.relatedTarget)) dropCard.classList.remove("is-dragging");
  });
  dropCard.addEventListener("drop", (event) => {
    event.preventDefault();
    dropCard.classList.remove("is-dragging");
    if (state.uploading) {
      toast("上一份还在检查，请稍等片刻。");
      return;
    }
    const file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
    if (file) handleZipFile(file);
    else toast("没有读到拖入的文件，请点击选择 ZIP。", "error");
  });
  ["dragover", "drop"].forEach((name) => {
    window.addEventListener(name, (event) => {
      if ($("appView").hidden) return;
      event.preventDefault();
      if (name === "drop" && !dropCard.contains(event.target)) {
        toast("把 ZIP 文件拖到顶部的投递口里。", "error");
      }
    });
  });

  $("projectsGrid").addEventListener("click", (event) => {
    const button = event.target.closest("[data-action]");
    if (!button || button.disabled) return;
    const card = button.closest("[data-id]");
    if (!card) return;
    const id = Number(card.dataset.id);
    const action = button.dataset.action;
    if (action === "open") openProject(id);
    else if (action === "copy") copyProjectLink(id);
    else if (action === "qr") openQrDialog(id);
    else if (action === "toggle") toggleProjectFromCard(id);
    else if (action === "preview") openPreviewById(id);
    else if (action === "delete") deleteProjectFromCard(id);
  });
  $("libraryState").addEventListener("click", (event) => {
    const button = event.target.closest("[data-empty]");
    if (!button) return;
    const action = button.dataset.empty;
    if (action === "choose") chooseZip();
    else if (action === "retry") loadProjects();
    else if (action === "clear") {
      state.filter = "all";
      renderProjects();
    }
  });
  qsa(".filter-btn").forEach((button) => {
    button.addEventListener("click", () => {
      state.filter = button.dataset.filter || "all";
      renderProjects();
    });
  });

  $("closeDrawer").addEventListener("click", () => closeDialog($("projectDialog")));
  $("projectDialog").addEventListener("close", () => {
    state.activeId = null;
    syncModalState();
  });
  $("projectDialog").addEventListener("click", (event) => {
    if (event.target === $("projectDialog")) closeDialog($("projectDialog"));
  });
  $("drawerCoverImg").addEventListener("error", () => $("drawerCoverImg").classList.add("is-broken"));
  $("projectTitleInput").addEventListener("input", updateTitleButton);
  $("projectTitleInput").addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      if (!$("saveTitleBtn").disabled) saveTitle();
    }
  });
  $("saveTitleBtn").addEventListener("click", saveTitle);
  $("copyShareButton").addEventListener("click", copyShareFromDrawer);
  $("shareQrButton").addEventListener("click", () => {
    if (state.activeId !== null) openQrDialog(state.activeId);
  });
  $("qrOpenButton").addEventListener("click", () => {
    if (state.activeId !== null) openQrDialog(state.activeId);
  });
  $("pauseToggleButton").addEventListener("click", onPauseToggle);
  $("shareUrl").addEventListener("click", () => {
    const selection = window.getSelection();
    if (!selection) return;
    const range = document.createRange();
    range.selectNodeContents($("shareUrl"));
    selection.removeAllRanges();
    selection.addRange(range);
  });
  $("openPreviewBtn").addEventListener("click", () => {
    if (state.activeId !== null) openPreviewById(state.activeId);
  });
  $("expiryControl").addEventListener("click", (event) => {
    const button = event.target.closest("[data-expiry]");
    if (button) onExpiryClick(button);
  });
  $("rotateLinkBtn").addEventListener("click", rotateLink);
  $("deleteProjectBtn").addEventListener("click", deleteCurrentProject);
  $("coverChoices").addEventListener("click", (event) => {
    const button = event.target.closest("[data-cover]");
    if (button) onCoverChoice(button);
  });

  $("closeQrDialogBtn").addEventListener("click", () => closeDialog($("qrDialog")));
  $("qrDialog").addEventListener("click", (event) => {
    if (event.target === $("qrDialog")) closeDialog($("qrDialog"));
  });
  $("qrDialogCopyBtn").addEventListener("click", copyQrDialogUrl);

  $("closeAuditBtn").addEventListener("click", () => closeDialog($("auditDialog")));
  $("auditCloseFoot").addEventListener("click", () => closeDialog($("auditDialog")));
  $("auditChooseAgain").addEventListener("click", () => {
    closeDialog($("auditDialog"));
    window.setTimeout(chooseZip, 30);
  });
  $("auditDialog").addEventListener("click", (event) => {
    if (event.target === $("auditDialog")) closeDialog($("auditDialog"));
  });

  $("closeSettingsBtn").addEventListener("click", () => closeDialog($("settingsDialog")));
  $("settingsDialog").addEventListener("click", (event) => {
    if (event.target === $("settingsDialog")) closeDialog($("settingsDialog"));
  });
  $("passwordForm").addEventListener("submit", onChangePassword);
  ["currentPassword", "newPassword", "confirmPassword"].forEach((id) => {
    $(id).addEventListener("input", () => {
      if (!$("passwordError").hidden) showPasswordError("");
    });
  });

  $("confirmOk").addEventListener("click", () => $("confirmDialog").close("confirm"));
  $("confirmCancel").addEventListener("click", () => $("confirmDialog").close("cancel"));
  $("confirmDialog").addEventListener("close", () => {
    const resolver = confirmResolver;
    confirmResolver = null;
    syncModalState();
    if (resolver) resolver($("confirmDialog").returnValue === "confirm");
  });
  qsa("dialog").forEach((dialog) => dialog.addEventListener("close", syncModalState));

  window.addEventListener("pageshow", (event) => {
    if (event.persisted && state.csrf && !$("appView").hidden) loadProjects({ silent: true }).catch(() => {});
  });
}

async function boot() {
  bindEvents();
  updateToday();
  try {
    const session = await api("/api/session");
    if (session && session.authenticated) {
      state.csrf = session.csrf_token;
      showApp();
      await loadProjects();
    } else {
      const ready = !session || session.admin_ready !== false;
      showLogin(
        ready ? "" : "后台还没有设置管理口令，请先在服务器完成初始化。",
        { adminReady: ready }
      );
    }
  } catch (_error) {
    showLogin("暂时连不上后台服务，请确认服务已经启动后再试。", { adminReady: true });
  }
}

boot();
