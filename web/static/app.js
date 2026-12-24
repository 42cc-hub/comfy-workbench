const $ = (sel) => document.querySelector(sel);
const RATIOS = {
  "1:1": [1024, 1024], "3:4": [896, 1152], "2:3": [832, 1216],
  "4:5": [896, 1120], "9:16": [832, 1472], "16:9": [1216, 832],
};
const state = {
  tasks: [], task: null, artifacts: [], jobs: [], comfy: null,
  templates: [], models: null, poll: null,
  selection: new Set(),
  boxSel: new Set(),
  marqueeEndedAt: 0, pending: null, trash: [], trashSel: new Set(), purgeArm: false, purgeAllArm: false, jobHi: null, canvasUid: "",
  view: { x: 0, y: 0, k: 1 }, nodePos: new Map(),
  orphanAnchor: "",
};

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  const ct = res.headers.get("content-type") || "";
  const body = ct.includes("application/json") ? await res.json() : await res.text();
  if (!res.ok) throw new Error(body && body.error ? body.error : `${res.status} ${res.statusText}`);
  return body;
}

const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
};
const badge = (text, cls) => el("span", `badge ${cls || ""}`, text);
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const artById = (id) => state.artifacts.find((a) => a.id === id);
const artByUid = (uid) => state.artifacts.find((a) => a.uid === uid);

// 缩略图/原图 URL 带内容版本（sha 前缀）：文件被外部改过、点过「更新缩略图」后 sha 变了，
// URL 就变，浏览器不会继续拿旧缓存（否则要手动刷新页面才能看到新图）
const artV = (a) => {
  const v = (a && a.sha256) || "";
  return v ? `?v=${v.slice(0, 12)}` : "";
};
const thumbURL = (a) => `/api/art/${encodeURIComponent(a.uid)}/thumb${artV(a)}`;
const rawURL = (a) => `/api/art/${encodeURIComponent(a.uid)}/raw${artV(a)}`;

// ---------------------------------------------------------------- 布局
function setVar(name, value) { document.documentElement.style.setProperty(name, value); }

function saveLayout() {
  localStorage.setItem("wb-layout", JSON.stringify({
    left: parseInt(getComputedStyle(document.documentElement).getPropertyValue("--left-w"), 10),
    right: parseInt(getComputedStyle(document.documentElement).getPropertyValue("--right-w"), 10),
    req: parseInt(getComputedStyle(document.documentElement).getPropertyValue("--req-h"), 10),
  }));
}

function restoreLayout() {
  try {
    const saved = JSON.parse(localStorage.getItem("wb-layout") || "{}");
    if (saved.left) setVar("--left-w", `${saved.left}px`);
    if (saved.right) setVar("--right-w", `${saved.right}px`);
    if (saved.req) setVar("--req-h", `${saved.req}px`);
  } catch { /* 坏的存盘就当没存 */ }
}

function bindDrag(handle, kind) {
  handle.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    handle.setPointerCapture(e.pointerId);
    const startX = e.clientX;
    const startY = e.clientY;
    const leftW = $("#col-left").getBoundingClientRect().width;
    const rightW = $("#col-right").getBoundingClientRect().width;
    const reqH = $("#panel-request").getBoundingClientRect().height;
    const move = (ev) => {
      if (kind === "left") setVar("--left-w", `${clamp(leftW + (ev.clientX - startX), 240, 640)}px`);
      else if (kind === "right") setVar("--right-w", `${clamp(rightW - (ev.clientX - startX), 220, 640)}px`);
      else setVar("--req-h", `${clamp(reqH + (ev.clientY - startY), 120, window.innerHeight * 0.85)}px`);
    };
    const up = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", up);
      saveLayout();
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up);
  });
}

// ---------------------------------------------------------------- bootstrap
async function bootstrap() {
  const data = await api("/api/bootstrap");
  state.tasks = data.tasks;
  state.comfy = data.comfy;
  setStatus({ root: data.root });
  renderComfy(data.comfy);
  renderTasks();
  // 刷新页面后回到上次看的任务，而不是永远落在列表第一个
  const last = localStorage.getItem("wb-task");
  const pick = state.tasks.find((t) => t.id === last) || state.tasks[0];
  if (pick) await selectTask(pick.id);
  else setStatus({ task: "还没有任务，先点「新建」" });
  const q = new URLSearchParams(location.search);
  if (q.get("base")) openCanvas(q.get("base"));
  else if (q.get("tab")) switchTab(q.get("tab"));
}

function renderComfy(c) {
  const p = $("#comfy-pill");
  const g = $("#gpu-pill");
  if (!p || !g) return;
  if (!c) { p.textContent = "ComfyUI ?"; g.textContent = "VRAM ?"; return; }
  if (c.ok) {
    p.textContent = `ComfyUI ${c.comfyui_version || ""}`.trim();
    p.className = "pill ok";
    p.title = "ComfyUI 已连接";
    const dev = (c.devices || [])[0] || {};
    const free = dev.vram_free || 0;
    const total = dev.vram_total || 0;
    if (free) {
      const gb = (v) => (v / 1073741824).toFixed(1);
      g.textContent = total ? `VRAM 空闲 ${gb(free)} / ${gb(total)} GB` : `VRAM 空闲 ${gb(free)} GB`;
      g.className = "pill ok";
    } else {
      g.textContent = "VRAM ?";
      g.className = "pill";
    }
  } else {
    p.textContent = "ComfyUI 未连接";
    p.title = c.error || "";
    p.className = "pill bad";
    g.textContent = "GPU 未知";
    g.className = "pill bad";
  }
}

// ---------------------------------------------------------------- GPU 显存曲线
let gpuTimer = null;

const gpuFmtGB = (v) => (v / 1073741824).toFixed(1);

function positionGpuPop() {
  const pop = $("#gpu-pop"), pill = $("#gpu-pill");
  if (!pop || !pill) return;
  const r = pill.getBoundingClientRect();
  pop.style.top = `${Math.round(r.bottom + 6)}px`;
  pop.style.right = `${Math.round(Math.max(8, window.innerWidth - r.right))}px`;
}

async function refreshGpuHistory() {
  const pop = $("#gpu-pop");
  if (!pop || pop.hidden) return;
  const stats = $("#gpu-pop-stats");
  try {
    const d = await api("/api/gpu/history?seconds=120");
    drawGpuChart(d);
    if (d.total) {
      const pct = Math.round(((d.current_used || 0) / d.total) * 100);
      stats.textContent = `已用 ${gpuFmtGB(d.current_used)} / ${gpuFmtGB(d.total)} GB · ${pct}%`;
      $("#gpu-pop-peak").textContent = `峰值 ${gpuFmtGB(d.peak_used || 0)} GB`;
    } else {
      stats.textContent = "ComfyUI 未连接，暂时没有显存数据";
      $("#gpu-pop-peak").textContent = "";
    }
  } catch (e) {
    stats.textContent = `读取失败：${e.message}`;
  }
}

function drawGpuChart(d) {
  const cv = $("#gpu-chart");
  if (!cv) return;
  const cssW = cv.clientWidth || 340;
  const cssH = cv.clientHeight || 170;
  const dpr = window.devicePixelRatio || 1;
  const pw = Math.round(cssW * dpr), ph = Math.round(cssH * dpr);
  if (cv.width !== pw || cv.height !== ph) { cv.width = pw; cv.height = ph; }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, cssW, cssH);
  const style = getComputedStyle(document.documentElement);
  const line = style.getPropertyValue("--line").trim() || "#2e343e";
  const muted = style.getPropertyValue("--muted").trim() || "#8b94a3";
  const okc = style.getPropertyValue("--ok").trim() || "#4ec27a";
  const L = 34, R = 8, T = 10, B = 18;
  const w = cssW - L - R, h = cssH - T - B;
  const total = d.total || 0;
  const yMax = total > 0 ? total : 1;
  ctx.font = "10px ui-monospace, Consolas, monospace";
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  for (let i = 0; i <= 4; i++) {
    const y = T + h - (h * i) / 4;
    ctx.strokeStyle = line;
    ctx.globalAlpha = i === 0 ? 0.9 : 0.35;
    ctx.beginPath(); ctx.moveTo(L, y + 0.5); ctx.lineTo(L + w, y + 0.5); ctx.stroke();
    ctx.globalAlpha = 1;
    ctx.fillStyle = muted;
    ctx.fillText(gpuFmtGB((yMax * i) / 4), L - 5, y);
  }
  const now = Date.now() / 1000;
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  [[-120, "2 分前"], [-60, "1 分前"], [0, "现在"]].forEach(([off, label], idx) => {
    const x = L + (w * idx) / 2;
    ctx.strokeStyle = line;
    ctx.globalAlpha = 0.25;
    ctx.beginPath(); ctx.moveTo(x + 0.5, T); ctx.lineTo(x + 0.5, T + h); ctx.stroke();
    ctx.globalAlpha = 1;
    ctx.fillStyle = muted;
    ctx.fillText(label, Math.min(L + w - 18, Math.max(L + 18, x)), T + h + 3);
  });
  const samples = d.samples || [];
  const usable = samples.filter((s) => s.ok);
  if (!usable.length) {
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillStyle = muted;
    ctx.fillText("还没有采样（ComfyUI 未连接？）", L + w / 2, T + h / 2);
    return;
  }
  const xOf = (t) => L + w * Math.max(0, Math.min(1, (t - (now - 120)) / 120));
  const yOf = (v) => T + h - h * Math.max(0, Math.min(1, v / yMax));
  const segs = [];
  let cur = [];
  for (const s of samples) {
    if (!s.ok) { if (cur.length) segs.push(cur); cur = []; continue; }
    cur.push(s);
  }
  if (cur.length) segs.push(cur);
  if (!segs.length) return;
  // 面积只填最后一段，避免断点处出现假三角
  const seg = segs[segs.length - 1];
  ctx.beginPath();
  ctx.moveTo(xOf(seg[0].t), T + h);
  for (const s of seg) ctx.lineTo(xOf(s.t), yOf(s.used));
  ctx.lineTo(xOf(seg[seg.length - 1].t), T + h);
  ctx.closePath();
  ctx.fillStyle = okc;
  ctx.globalAlpha = 0.18;
  ctx.fill();
  ctx.globalAlpha = 1;
  ctx.strokeStyle = okc;
  ctx.lineWidth = 1.5;
  for (const part of segs) {
    ctx.beginPath();
    part.forEach((s, i) => {
      const x = xOf(s.t), y = yOf(s.used);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.stroke();
  }
  const last = usable[usable.length - 1];
  ctx.fillStyle = okc;
  ctx.beginPath();
  ctx.arc(xOf(last.t), yOf(last.used), 2.5, 0, Math.PI * 2);
  ctx.fill();
}

function openGpuPop() {
  const pop = $("#gpu-pop");
  if (!pop) return;
  pop.hidden = false;
  positionGpuPop();
  refreshGpuHistory();
  if (!gpuTimer) gpuTimer = setInterval(refreshGpuHistory, 1000);
}

function closeGpuPop() {
  const pop = $("#gpu-pop");
  if (pop) pop.hidden = true;
  if (gpuTimer) { clearInterval(gpuTimer); gpuTimer = null; }
}

function toggleGpuPop() {
  const pop = $("#gpu-pop");
  if (pop && !pop.hidden) closeGpuPop(); else openGpuPop();
}

async function refreshComfy() {
  try { renderComfy((await api("/api/comfy/info")).comfy); }
  catch (e) { renderComfy({ ok: false, error: String(e) }); }
}

const FS = { mode: "new", path: "", parent: null, hasTask: false, selected: "", dirs: [] };

function fsOpen(mode) {
  FS.mode = mode;
  FS.selected = "";
  const typed = $("#fs-typed");
  if (typed) typed.value = "";
  $("#fs-modal").hidden = false;
  $("#fs-title").textContent = mode === "new" ? "新建任务：选一个目录" : "打开任务：选一个含 task.json 的目录";
  $("#fs-new-row").hidden = mode !== "new";
  fsLoad("");
}

function fsClose() { $("#fs-modal").hidden = true; }

async function fsLoad(path) {
  let d;
  try {
    d = await api(`/api/fs/list${path ? `?path=${encodeURIComponent(path)}` : ""}`);
  } catch (e) {
    alert(`读目录失败：${e.message}`);
    return;
  }
  FS.path = d.path || "";
  FS.parent = d.parent;
  FS.hasTask = !!d.has_task;
  FS.dirs = d.dirs || [];
  FS.selected = FS.path;
  $("#fs-path-text").textContent = FS.path || "（盘符）";
  const list = $("#fs-list");
  list.innerHTML = "";
  if (FS.hasTask) {
    list.appendChild(el("div", "fs-task-flag", "✓ 这个目录里已有 task.json：可「打开任务」，新建会拒绝"));
  }
  for (const dir of FS.dirs) {
    const row = el("div", "fs-row", (dir.has_task ? "📁✓ " : "📁 ") + dir.name);
    row.onclick = () => {
      FS.selected = dir.path;
      for (const r of list.querySelectorAll(".fs-row")) r.classList.remove("sel");
      row.classList.add("sel");
      const nm = $("#fs-name");
      if (!nm.value) nm.value = dir.name.toLowerCase().replace(/[^a-z0-9_-]/g, "") || "";
    };
    row.ondblclick = () => fsLoad(dir.path);
    list.appendChild(row);
  }
  if (!FS.dirs.length) list.appendChild(el("div", "fs-empty", "（没有子目录）"));
}

function fsPickUp() { if (FS.parent) fsLoad(FS.parent); else fsLoad(""); }
function fsReload() { fsLoad(FS.path); }

async function fsOk() {
  const typed = ($("#fs-typed") && $("#fs-typed").value || "").trim();
  const target = typed || FS.selected || FS.path;
  try {
    if (FS.mode === "new") {
      const name = ($("#fs-name").value || "").trim().toLowerCase();
      if (!/^[a-z0-9_-]{2,40}$/.test(name)) {
        alert("任务名要小写字母/数字/_/-，2–40 字");
        return;
      }
      let d;
      try {
        d = await api("/api/tasks", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ slug: name, title: name, root: target }),
        });
      } catch (err) {
        if (/task\.json/.test(err.message || "")) {       // 目录里已有任务：直接打开它
          const opened = await api("/api/tasks/open", {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ path: target }),
          });
          state.tasks = (await api("/api/bootstrap")).tasks;
          await selectTask(opened.task.id);
          renderTasks();
          log("sys", `这个目录已有任务，已直接打开 ${opened.task.id}`);
          fsClose();
          $("#f-global").focus();
          return;
        }
        throw err;
      }
      log("sys", `已新建任务 ${d.task.id} → ${d.task.root_path}`);
      state.tasks = (await api("/api/bootstrap")).tasks;   // 新任务要进列表
      await selectTask(d.task.id);                          // 创建即打开
      renderTasks();                                        // 顶部"当前任务"标签刷新
      const g = $("#f-global"); if (g) g.focus();            // 光标落在正文
    } else {
      const d = await api("/api/tasks/open", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: target }),
      });
      state.tasks = (await api("/api/bootstrap")).tasks;
      renderTasks();
      await selectTask(d.task.id);
      log("sys", `已打开任务 ${d.task.id}（${d.task.root_path}）`);
    }
    fsClose();
  } catch (e) {
    alert(`失败：${e.message}`);
  }
}


// 没有选中任务时：清空任务面板 + 禁用任务相关操作（避免显示上一个任务的残留）
// 只有"有没有任务"决定的按钮：有任务就能用
const TASK_LEVEL_BTNS = [
  "btn-submit", "btn-import", "btn-reveal", "btn-refresh", "btn-relayout", "btn-fit",
  "btn-refresh-thumbs", "btn-say",
];
// 依赖勾选 / 回收站内容的按钮：有任务时由 syncSelectionButtons() / renderTrash() 决定，
// 这里只在"没任务"时强制禁用（以前是所有按钮都被这里重新点亮，才出现"灰一下就亮"）
const SELECTION_BTNS = [
  "btn-del", "btn-prune", "btn-compare", "btn-up-1800", "btn-up-2400", "btn-lock", "btn-canvas-open", "btn-link", "btn-unselect",
];
const TRASH_BTNS = ["btn-restore", "btn-purge", "btn-purge-all"];

function isLocked(a) {
  if (!a) return false;
  try { return !!(JSON.parse(a.meta || "{}").locked); } catch { return false; }
}

/** 锁定资产的**上游**（依赖链）会被清理由自动保护 —— 用粉框标出来，别和勾选状态混淆。 */
function computeShielded() {
  const byUid = new Map(state.artifacts.map((a) => [a.uid, a]));
  const shield = new Set();
  const stack = [];
  for (const a of state.artifacts) {
    if (!isLocked(a)) continue;
    let meta = {};
    try { meta = JSON.parse(a.meta || "{}"); } catch { meta = {}; }
    const ups = [];
    if (a.parent_uid && byUid.has(a.parent_uid)) ups.push(a.parent_uid);
    for (const u of meta.inputs || []) if (byUid.has(u)) ups.push(u);
    stack.push(...ups);
  }
  while (stack.length) {
    const uid = stack.pop();
    if (shield.has(uid)) continue;
    const a = byUid.get(uid);
    if (!a) continue;
    shield.add(uid);
    let meta = {};
    try { meta = JSON.parse(a.meta || "{}"); } catch { meta = {}; }
    if (a.parent_uid && byUid.has(a.parent_uid)) stack.push(a.parent_uid);
    for (const u of meta.inputs || []) if (byUid.has(u)) stack.push(u);
  }
  return shield;
}

function syncSelectionButtons() {
  const n = state.selection.size;
  const set = (id, on) => { const b = document.getElementById(id); if (b) b.disabled = !on; };
  const hasTask = !!state.task;
  set("btn-unselect", hasTask && n > 0);
  set("btn-del", hasTask && n > 0);
  set("btn-prune", hasTask && n > 0);
  set("btn-compare", hasTask && n === 2);
  const upPicks = upscalePicks();
  set("btn-up-1800", hasTask && upPicks.length > 0);
  set("btn-up-2400", hasTask && upPicks.length > 0);
  set("btn-link", hasTask && n === 2);
  const lockBtn = document.getElementById("btn-lock");
  if (lockBtn) {
    const picked = [...state.selection].map((id) => artById(id)).filter(Boolean);
    const allLocked = picked.length > 0 && picked.every(isLocked);
    lockBtn.disabled = !hasTask || n === 0;
    lockBtn.textContent = allLocked ? "解锁" : "锁定";
    lockBtn.title = allLocked
      ? "解除锁定（解除后不再受清理保护，也不算交付材料）"
      : "锁定勾选的资产：清理其它枝干不会动它们，做完后让 agent 直接拿「已锁定」当交付材料（快捷键 L）";
  }
  const cvs = document.getElementById("btn-canvas-open");
  if (cvs) {
    const v = canvasPick();
    cvs.disabled = !hasTask || n === 0 || v.errors.length > 0;
    cvs.title = v.errors.length ? v.errors.join("；")
      : "用 Canvas 打开勾选的底图 / 涂鸦 / 蒙版 / 标注";
  }
  syncLinkButton();
}

function syncNoTaskUI() {
  const has = !!state.task;
  for (const id of TASK_LEVEL_BTNS) {
    const b = document.getElementById(id);
    if (b) b.disabled = !has;
  }
  if (!has) {                       // 没任务：所有依赖内容的按钮一律灰掉
    for (const id of [...SELECTION_BTNS, ...TRASH_BTNS]) {
      const b = document.getElementById(id);
      if (b) b.disabled = true;
    }
  }
  if (has) { syncSelectionButtons(); return; }
  const clear = (sel) => { const n = $(sel); if (n) n.innerHTML = ""; };
  clear("#graph-nodes"); clear("#graph-svg"); clear("#orphan-list");
  clear("#queue-list"); clear("#chat-log");
  const setTxt = (sel, v) => { const n = $(sel); if (n) n.textContent = v; };
  setTxt("#cnt-tree", ""); setTxt("#cnt-orphans", ""); setTxt("#queue-count", "0");
  setTxt("#queue-updated", "");
}

function renderTasks() {
  const sel = $("#task-select");
  sel.innerHTML = "";
  if (!state.tasks.length) {
    const o = el("option", "", "（无任务）");
    o.value = "";
    sel.appendChild(o);
    return;
  }
  for (const t of state.tasks) {
    const o = el("option", "", `${t.id}  ·  ${t.title}`);
    o.value = t.id;
    sel.appendChild(o);
  }
  if (state.task) sel.value = state.task.id;
  const cur = $("#task-cur");
  if (cur) cur.textContent = state.task ? `${state.task.id} · ${state.task.title || ""}` : "（未选任务）";
  syncNoTaskUI();
}

async function selectTask(id) {
  if (!id) return;
  const prevId = state.task && state.task.id;
  const d = await api(`/api/tasks/${encodeURIComponent(id)}`);
  state.task = d.task;
  try { localStorage.setItem("wb-task", id); } catch (e) {}
  state.artifacts = d.artifacts;
  state.jobs = d.jobs;
  state.orphanAnchor = prevId === id ? state.orphanAnchor : "";   // 只有真换任务才作废
  $("#task-select").value = id;
  state.selection = new Set([...state.selection].filter((sid) => artById(sid)));
  renderArtifacts();
  renderQueue();
  loadLog();
  markUpdated();
  const active = state.jobs.filter((j) => ["queued", "dispatching", "running"].includes(j.status));
  setStatus({ task: id, art: `${state.artifacts.length} 个资产`,
              job: active.length ? `${active.length} 个在跑` : "队列空闲" });
  schedulePoll(active.length > 0);
  renderTasks();                       // 顶栏/下拉跟随
  refreshOwner().catch(() => {});
  if (!state.replayed) {
    state.replayed = true;
    api(`/api/tasks/${encodeURIComponent(id)}/messages`).then((m) => {
      for (const row of m.messages) log("agent", row.text, row.level === "highlight" ? "hl" : "");
    }).catch(() => {});
  }
}

let lastOwner = {};

async function refreshOwner() {
  const d = await api("/internal/pending");
  const owner = d.owner || {};
  lastOwner = owner;
  const hasAgent = !!owner.session_id;
  const same = hasAgent && !!state.task && owner.task_id === state.task.id;
  const title = $("#agent-title");
  title.classList.toggle("ok", same);                    // 绿 = 就是这个任务
  title.classList.toggle("warn", hasAgent && !same);     // 黄 = 在线但绑在别处
  const st = $("#agent-state");
  st.textContent = !hasAgent ? ""
    : (same ? owner.session_id.slice(-8) : `在线 · 绑在 ${owner.task_id || "（未指定任务）"}`);
  st.title = st.textContent;                             // 省略号时悬停看全名
  const rb = $("#btn-rebind");
  if (rb) {
    // agent 在别的任务上时：不再"把它切过来"，而是让页面跳到它所在的任务
    // （说一句话就能让它切任务，翻目录找 task.json 才麻烦）
    const away = hasAgent && !same && !!owner.task_id;
    rb.classList.toggle("hidden", !away);
    rb.textContent = "前往该任务";
    rb.title = away
      ? `页面跳到 agent 当前所在的任务 ${owner.task_id}（不改变它的绑定）；要它切回来，直接跟它说一声`
      : "";
    rb.onclick = async () => {
      if (!away) return;
      try {
        await selectTask(owner.task_id);
        log("sys", `已跳到 agent 所在任务 ${owner.task_id}（要让它切走，直接跟它说即可）`);
      } catch (e) {
        log("sys", `跳转失败：${e.message}（任务 ${owner.task_id} 可能已不在这个工作台里）`);
      }
    };
  }
  $("#btn-say").disabled = !same;
  $("#btn-submit").disabled = !same;
}

function schedulePoll(active) {
  if (state.poll) { clearInterval(state.poll); state.poll = null; }
  state.poll = setInterval(() => {
    if (!state.task || document.hidden) return;
    selectTask(state.task.id).catch(() => {});
  }, active ? 2000 : 6000);
}

// ---------------------------------------------------------------- 资产
function toggleSel(id) {
  if (state.selection.has(id)) state.selection.delete(id);
  else state.selection.add(id);
  renderArtifacts();
}

// ---------------------------------------------------------------- 弹出菜单
// 卡片上不留一排按钮：⋯ 或右键都在光标处弹一个菜单，点了就关。
let ctxMenu = null;

function closeMenu() {
  if (!ctxMenu) return;
  ctxMenu.remove();
  ctxMenu = null;
  document.removeEventListener("pointerdown", onDocDown, true);
}

function onDocDown(e) {
  if (ctxMenu && !ctxMenu.contains(e.target)) closeMenu();
}

async function revealArtifact(a) {
  try {
    const d = await api(`/api/art/${encodeURIComponent(a.uid)}/reveal`, { method: "POST" });
    log("sys", `已在资源管理器中定位 ${a.id}：${d.path}`);
  } catch (e) {
    // 兜底：复制绝对路径
    try {
      const d2 = await api(`/api/art/${encodeURIComponent(a.uid)}/path`);
      await navigator.clipboard.writeText(d2.path);
      log("sys", `资源管理器打不开，已复制绝对路径：${d2.path}`);
    } catch (e2) {
      alert(`定位失败：${e.message}；复制路径也失败：${e2.message}`);
    }
  }
}

// 连线：state.selection 是 Set，插入顺序就是点击顺序 —— 先勾=父，后勾=子
// 一个节点可以有多个上游（局部重绘 = 原图 + mask）。连线 = 追加/移除一个上游，不覆盖别的
function upstreamUids(a) {
  const out = [];
  if (a.parent_uid) out.push(a.parent_uid);
  let meta = {};
  try { meta = JSON.parse(a.meta || "{}"); } catch { meta = {}; }
  for (const u of meta.inputs || []) if (!out.includes(u)) out.push(u);
  return out;
}

function linkPair() {
  const ids = [...state.selection];
  if (ids.length !== 2) return null;
  const parent = state.artifacts.find((a) => a.id === ids[0]);
  const child = state.artifacts.find((a) => a.id === ids[1]);
  if (!parent || !child) return null;
  return { parent, child, linked: upstreamUids(child).includes(parent.uid) };
}

function isDoodleArt(a) {
  if (!a) return false;
  if (a.prefix === "D") return true;
  let meta = {};
  try { meta = JSON.parse(a.meta || "{}"); } catch { meta = {}; }
  return ((meta.canvas || {}).kind === "doodle");
}

// 合并：一张图 + 一个涂鸦 → 涂鸦按原比例叠在图上，生成新图（两者都算上游）
function mergePair() {
  const ids = [...state.selection];
  if (ids.length !== 2) return null;
  const picked = ids.map((id) => state.artifacts.find((a) => a.id === id)).filter(Boolean);
  if (picked.length !== 2) return null;
  const doodle = picked.find(isDoodleArt);
  const image = picked.find((a) => !isDoodleArt(a) && a.kind === "image");
  if (!doodle || !image) return null;
  return { image, doodle };
}

/** 能放大的勾选：P##（图）/ C##（副本）；掩版、涂鸦、标注不参与。 */
function upscalePicks() {
  return [...state.selection]
    .map((id) => artById(id))
    .filter((a) => a && (a.prefix === "P" || a.prefix === "C") && a.kind === "image");
}

/** 逐张排 upscale job：长边 1800 / 2400，短边由服务端按原比例补。 */
async function upscaleSelected(longEdge) {
  if (!state.task) return;
  const picks = upscalePicks();
  if (!picks.length) { alert("先勾选至少一张图（P##）"); return; }
  const made = [];
  for (const a of picks) {
    const spec = { template: "upscale", init_image: "@" + a.id, upscale_model: "4x-AnimeSharp.pth" };
    if ((a.w || 0) >= (a.h || 0)) spec.width = longEdge;
    else spec.height = longEdge;
    try {
      const d = await api(`/api/tasks/${encodeURIComponent(state.task.id)}/jobs`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ spec, title: `放大 ${longEdge} ${a.id}` }),
      });
      made.push(`${a.id}→${d.job.id}`);
    } catch (e) {
      log("sys", `放大 ${a.id} 失败：${e.message}`);
    }
  }
  if (made.length) log("sys", `已排放大（长边 ${longEdge}）：` + made.join("，"));
  await selectTask(state.task.id);
}

async function toggleLink() {
  const pair = linkPair();
  if (!pair) return;
  const body = pair.linked
    ? { uid: pair.child.uid, remove_inputs: [pair.parent.id],
        parent: pair.child.parent_uid === pair.parent.uid ? "" : undefined }
    : Object.assign({ uid: pair.child.uid, add_inputs: [pair.parent.id] },
                    pair.child.parent_uid ? {} : { parent: pair.parent.id });
  if (body.parent === undefined) delete body.parent;
  try {
    await api(`/api/tasks/${encodeURIComponent(state.task.id)}/artifacts/relink`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    log("sys", pair.linked
      ? `已清除连线：${pair.child.id} 不再挂在 ${pair.parent.id} 下`
      : `已建立连线：${pair.parent.id} → ${pair.child.id}`
        + `（${pair.child.id} 现有 ${upstreamUids(pair.child).length + 1} 个上游）`);
    await selectTask(state.task.id);
  } catch (e) {
    alert(`改连线失败：${e.message}`);
  }
}

function syncLinkButton() {
  const bk = $("#btn-link");
  if (!bk) return;
  const pair = linkPair();
  bk.disabled = !pair;
  bk.textContent = pair && pair.linked ? "清除连线" : "建立连线";
  bk.title = !pair
    ? "勾选两个资产（先勾父、后勾子）才能连线"
    : (pair.linked ? `清除：让 ${pair.child.id} 不再挂在 ${pair.parent.id} 下`
                   : `建立：${pair.parent.id}（父）→ ${pair.child.id}（子）`);
}

function menuItems(a) {
  const items = [];
  const isMask = a.id.startsWith("M");
  const isAnn = a.kind === "annotation";
  items.push([isLocked(a) ? "🔓 解锁" : "🔒 锁定", () => toggleLockAssets([a])]);
  if (isAnn) {
    items.push(["Canvas 修正标注", () => openCanvas({ base: null, annotation: a })]);
  } else if (!isMask) {
    items.push(["Canvas 编辑", () => openCanvas(a.uid)]);
  }
  if (!isMask && !isAnn) {          // 只有图片才能进 PS；蒙版/标注不给编辑入口
    items.push(["PS 编辑", () => psOpen(a.uid)]);
    items.push(["读回", () => psCheck()]);
    items.push(["刷新缩略图（外部改过）", () => refreshArtifact(a)]);
  }
  items.push(["在文件夹中显示", () => revealArtifact(a)]);
  items.push(["看大图", () => openPreview(a)]);
  return items;
}

// 资产分四类：底图 / 涂鸦(D) / 蒙版(M) / 标注(A)。Canvas 打开时各类最多一个。
function artKind(a) {
  if (a.kind === "annotation" || String(a.id).startsWith("A")) return "annotation";
  if (String(a.id).startsWith("M")) return "mask";
  if (String(a.id).startsWith("D")) return "doodle";
  return "base";
}

function canvasPick() {
  const pick = { base: null, mask: null, doodle: null, annotation: null };
  const dup = [];
  for (const id of state.selection) {
    const a = artById(id);
    if (!a) continue;
    const k = artKind(a);
    if (pick[k]) dup.push(k);
    else pick[k] = a;
  }
  const errs = [];
  if (dup.length) {
    const cn = { base: "底图", mask: "蒙版", doodle: "涂鸦", annotation: "标注" };
    errs.push(`${[...new Set(dup)].map((k) => cn[k]).join("、")} 只能各选一个`);
  }
  if (!pick.base && !pick.annotation) errs.push("要有一张底图（或选一个标注，它自带底图）");
  return { pick, errors: errs };
}

// 这张资产是哪个 job 出的、当时的提示词是什么
function assetJob(a) {
  let meta = {};
  try { meta = JSON.parse(a.meta || "{}"); } catch { meta = {}; }
  const uid = meta.job_uid || "";
  if (!uid) return null;
  return (state.jobs || []).find((j) => j.uid === uid) || null;
}

const BYTE_UNITS = ["B", "KB", "MB", "GB"];

function fmtBytes(n) {
  let v = Number(n);
  if (!isFinite(v) || v < 0) return "?";
  let i = 0;
  while (v >= 1024 && i < BYTE_UNITS.length - 1) { v /= 1024; i += 1; }
  return `${v >= 100 || i === 0 ? Math.round(v) : v.toFixed(1)} ${BYTE_UNITS[i]}`;
}

function fmtTime(ts) {
  if (!ts) return "?";
  const d = new Date(Number(ts) * 1000);
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function artKindName(a) {
  if (a.kind === "annotation" || String(a.id).startsWith("A")) return "标注数据";
  if (String(a.id).startsWith("M")) return "蒙版";
  if (String(a.id).startsWith("D")) return "画布涂鸦";
  if (String(a.origin || "").startsWith("tool:")) return "工具产物";
  return "图片";
}

/** 右列「提示词」下方追加资产信息：基本信息立即可见，谱系/蒙版/标注摘要异步补。 */
function appendAssetInfo(box, a) {
  box.appendChild(el("div", "job-pop-label", "资产信息"));
  box.appendChild(el("div", "job-pop-meta",
    `${a.id} · ${artKindName(a)} · ${a.w || "?"}×${a.h || "?"} · ${fmtBytes(a.bytes)}`));
  box.appendChild(el("div", "job-pop-meta",
    `来源 ${a.origin || "-"} · gate ${a.gate_verdict || "-"}`
    + `${a.gate_release && a.gate_release !== "none" ? " / 人工:" + a.gate_release : ""}`
    + ` · 创建 ${fmtTime(a.created_at)}`));
  if (a.label) box.appendChild(el("div", "job-pop-meta", `标签 ${a.label}`));

  const ph = el("div", "job-pop-meta", "谱系载入中…");
  box.appendChild(ph);
  api(`/api/art/${encodeURIComponent(a.uid)}/info`).then((d) => {
    if (!ph.isConnected) return;              // 菜单已经关了就别再动 DOM
    ph.remove();
    if (!d || d.ok === false) {
      box.appendChild(el("div", "job-pop-meta", `信息读取失败：${(d && d.error) || "未知错误"}`));
      return;
    }
    const lineage = [];
    if (d.parent) lineage.push(`父 ${d.parent.id}`);
    if (d.inputs && d.inputs.length) lineage.push(`上游 ${d.inputs.map((x) => x.id).join(" / ")}`);
    if (d.children && d.children.length) lineage.push(`下游 ${d.children.map((x) => x.id).join(" / ")}`);
    box.appendChild(el("div", "job-pop-meta", lineage.length ? lineage.join(" · ") : "谱系：无（游离/根）"));
    if (d.job) {
      box.appendChild(el("div", "job-pop-meta",
        `来自 ${d.job.id}${d.job.title ? " · " + d.job.title : ""} · ${d.job.status}`));
    }
    if (d.human_canvas) {
      const hc = d.human_canvas || {};
      box.appendChild(el("div", "job-pop-meta",
        `画布图层 ${hc.name || hc.id || "-"}${hc.label ? " / " + hc.label : ""}`
        + `${hc.color ? " · " + hc.color : ""}${hc.opacity != null ? " · 不透明度 " + hc.opacity : ""}`
        + `${hc.visible === false ? " · 隐藏" : ""}`));
    }
    if (d.mask && !d.mask.error) {
      box.appendChild(el("div", "job-pop-meta",
        `蒙版覆盖：红>127 ${d.mask.red_gt127_pct}% · alpha>0 ${d.mask.alpha_gt0_pct}%`
        + ` · 最大通道 ${d.mask.max_channel_gt127_pct}%`));
    } else if (d.mask && d.mask.error) {
      box.appendChild(el("div", "job-pop-meta", `蒙版统计失败：${d.mask.error}`));
    }
    if (d.annotation) {
      if (d.annotation.error) {
        box.appendChild(el("div", "job-pop-meta", `标注读取失败：${d.annotation.error}`));
      } else {
        box.appendChild(el("div", "job-pop-meta",
          `标注：${d.annotation.nodes} 点 · ${d.annotation.edges} 边 · 图层 ${d.annotation.layers}`));
        if (d.annotation.notes) {
          box.appendChild(el("div", "job-pop-text", d.annotation.notes));
        }
        if (d.annotation.labels && d.annotation.labels.length) {
          box.appendChild(el("div", "job-pop-meta", `点标签：${d.annotation.labels.join(", ")}`));
        }
      }
    }
    const det = el("details", "job-pop-raw");
    det.appendChild(el("summary", "", "原始 meta"));
    det.appendChild(el("div", "job-pop-text mono", JSON.stringify(d.meta || {}, null, 1)));
    box.appendChild(det);
  }).catch((e) => {
    if (ph.isConnected) ph.textContent = `信息读取失败：${e.message}`;
  });
}

function promptPanel(a) {
  const box = el("div", "ctx-prompt");
  const job = assetJob(a);
  if (!job) {
    box.appendChild(el("div", "job-pop-head", `${a.id} · ${artKindName(a)}`));
    box.appendChild(el("div", "job-pop-meta empty",
      "非 job 产物（蒙版/涂鸦/标注/导入/工具），没有提示词记录"));
    appendAssetInfo(box, a);
    return box;
  }
  let spec = {};
  try { spec = JSON.parse(job.spec || "{}"); } catch { spec = {}; }
  let ameta = {};
  try { ameta = JSON.parse(a.meta || "{}"); } catch { ameta = {}; }
  const prompt = String(spec.prompt || "").trim();
  const negative = String(spec.negative || "").trim();
  const base = String(spec.base || ameta.base || "").split(/[\\/]/).pop();
  const seed = spec.seed ?? ameta.seed;          // spec 里常是 -1，真正生效的 seed 在资产 meta
  const loras = (ameta.loras || spec.loras || []).map((L) => L && L.name).filter(Boolean).join(", ");
  box.appendChild(el("div", "job-pop-head", `${a.id} · 来自 ${job.id}${job.title ? " · " + job.title : ""}`));
  box.appendChild(el("div", "job-pop-meta",
    `template=${spec.template || ameta.template || "-"} · base=${base || "-"} · `
    + `${a.w || "?"}×${a.h || "?"} · steps=${spec.steps ?? "-"}`
    + ` · cfg=${spec.cfg ?? "-"} · denoise=${spec.denoise ?? "-"} · seed=${seed ?? "-"}`));
  if (loras) box.appendChild(el("div", "job-pop-meta", `lora=${loras}`));
  box.appendChild(el("div", "job-pop-label", "正向提示词"));
  box.appendChild(el("div", "job-pop-text" + (prompt ? "" : " empty"), prompt || "（空）"));
  box.appendChild(el("div", "job-pop-label", "负向提示词"));
  box.appendChild(el("div", "job-pop-text" + (negative ? "" : " empty"), negative || "（空）"));
  appendAssetInfo(box, a);
  return box;
}

function openMenu(a, x, y) {
  closeMenu();
  const m = el("div", "ctx-menu ctx-menu-wide");
  const col = el("div", "ctx-col");
  col.appendChild(el("div", "ctx-title",
    `${a.id} · ${a.w}×${a.h} · ${a.gate_verdict}${a.gate_release && a.gate_release !== "none" ? " / 人工:" + a.gate_release : ""}`));
  for (const [label, fn] of menuItems(a)) {
    const b = el("button", "", label);
    b.onclick = (e) => { e.stopPropagation(); closeMenu(); fn(); };
    col.appendChild(b);
  }

  // Gate 二级菜单：机器判定不动，人工只打放行/拦下标记
  const wrap = el("div", "ctx-subwrap");
  const gateBtn = el("button", "ctx-subbtn", "Gate ▸");
  const sub = el("div", "ctx-sub hidden");
  for (const [label, release] of [["人工放行", "human_ok"], ["人工拦下", "human_block"],
                                  ["清除人工标记", "none"]]) {
    const b = el("button", "", label);
    b.onclick = async (e) => {
      e.stopPropagation();
      closeMenu();
      try {
        await api(`/api/art/${encodeURIComponent(a.uid)}/gate`, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ release }),
        });
        log("sys", `${a.id} 的 gate 人工标记 → ${release}`);
        await selectTask(state.task.id);
      } catch (err) {
        alert(`设置失败：${err.message}`);
      }
    };
    sub.appendChild(b);
  }
  gateBtn.onclick = (e) => { e.stopPropagation(); sub.classList.toggle("hidden"); };
  wrap.appendChild(gateBtn);
  wrap.appendChild(sub);
  col.appendChild(wrap);
  m.appendChild(col);
  m.appendChild(promptPanel(a));      // 右列：这张图的提示词
  document.body.appendChild(m);
  const r = m.getBoundingClientRect();
  m.style.left = `${clamp(x, 8, window.innerWidth - r.width - 8)}px`;
  m.style.top = `${clamp(y, 8, window.innerHeight - r.height - 8)}px`;
  ctxMenu = m;
  setTimeout(() => document.addEventListener("pointerdown", onDocDown, true), 0);
}

// ---------------------------------------------------------------- 大图预览
// 不开新标签页：在页面里浮一层，滚轮缩放、拖动平移、双击复位、点空白或 Esc 关。
const LB = { el: null, img: null, label: null, scale: 1, tx: 0, ty: 0, drag: null };

function applyLB() {
  LB.img.style.transform = `translate(${LB.tx}px, ${LB.ty}px) scale(${LB.scale})`;
  LB.label.textContent = `${LB.img.dataset.art || ""}  ${Math.round(LB.scale * 100)}%`;
}

function buildLightbox() {
  if (LB.el) return;
  const box = el("div", "lightbox hidden");
  const label = el("div", "lb-label");
  const img = el("img");
  const hint = el("div", "lb-hint", "滚轮缩放 · 拖动平移 · 双击复位 · 点空白处或 Esc 关闭");
  box.append(label, img, hint);

  box.addEventListener("pointerdown", (e) => {
    if (e.target !== img) { closePreview(); return; }
    LB.drag = { x: e.clientX, y: e.clientY, tx: LB.tx, ty: LB.ty };
    img.setPointerCapture(e.pointerId);
  });
  img.addEventListener("pointermove", (e) => {
    if (!LB.drag) return;
    LB.tx = LB.drag.tx + (e.clientX - LB.drag.x);
    LB.ty = LB.drag.ty + (e.clientY - LB.drag.y);
    applyLB();
  });
  const endDrag = () => { LB.drag = null; };
  img.addEventListener("pointerup", endDrag);
  img.addEventListener("pointercancel", endDrag);
  box.addEventListener("wheel", (e) => {
    e.preventDefault();
    const r = box.getBoundingClientRect();
    const dx = e.clientX - (r.left + r.width / 2);
    const dy = e.clientY - (r.top + r.height / 2);
    const ns = clamp(LB.scale * (e.deltaY < 0 ? 1.12 : 1 / 1.12), 0.15, 12);
    const k = ns / LB.scale;
    LB.tx = (1 - k) * dx + k * LB.tx;
    LB.ty = (1 - k) * dy + k * LB.ty;
    LB.scale = ns;
    applyLB();
  }, { passive: false });
  img.addEventListener("dblclick", () => {
    LB.scale = 1; LB.tx = 0; LB.ty = 0;
    applyLB();
  });
  document.body.appendChild(box);
  LB.el = box; LB.img = img; LB.label = label;
}

function openPreview(a) {
  if (window.__wbSuppressClick) return;
  closeMenu();
  buildLightbox();
  LB.scale = 1; LB.tx = 0; LB.ty = 0; LB.drag = null;
  LB.img.dataset.art = `${a.id} · ${a.w || "?"}×${a.h || "?"}`;
  LB.img.src = rawURL(a);
  LB.img.alt = a.id;
  applyLB();
  LB.el.classList.remove("hidden");
}

function closePreview() {
  if (!LB.el) return;
  LB.el.classList.add("hidden");
  LB.drag = null;
}

function toggleSelUid(id) {
  if (state.pending) return;          // 预览中冻结勾选，避免红绿框和实际要删的对不上
  if (state.selection.has(id)) state.selection.delete(id);
  else state.selection.add(id);
  renderArtifacts();
}

/** 游离资产当前的显示顺序（id 列表）：Shift 连选按这个顺序取区间。 */
function orphanIdOrder() {
  return [...document.querySelectorAll("#orphan-list .orow")].map((r) => r.dataset.id || "");
}

/** Shift 连选：锚点到目标之间的整段设成同一状态（目标原本没勾→整段勾上，已勾→整段取消）。 */
function selectOrphanRange(fromId, toId) {
  if (state.pending) return;          // 预览中冻结勾选（同 toggleSelUid）
  const ids = orphanIdOrder();
  const i = ids.indexOf(fromId), j = ids.indexOf(toId);
  if (i < 0 || j < 0) { state.orphanAnchor = toId; toggleSelUid(toId); return; }
  const select = !state.selection.has(toId);
  const [lo, hi] = i <= j ? [i, j] : [j, i];
  for (let k = lo; k <= hi; k++) {
    if (select) state.selection.add(ids[k]);
    else state.selection.delete(ids[k]);
  }
  state.orphanAnchor = toId;
  renderArtifacts();
}

function orphanRow(a) {
  const row = el("div", "orow" + cardClass(a));
  row.dataset.uid = a.uid;
  row.dataset.id = a.id;
  const pick = el("input", "pick");
  pick.type = "checkbox";
  pick.checked = state.selection.has(a.id);
  pick.title = `选择 ${a.id}（Shift 连选）`;
  pick.onclick = (e) => {
    if (e.shiftKey && state.orphanAnchor) {
      e.preventDefault();
      selectOrphanRange(state.orphanAnchor, a.id);
      return;
    }
    state.orphanAnchor = a.id;
    toggleSelUid(a.id);
  };
  row.appendChild(pick);
  // 编号常驻显示（勾选框右边）：不然只能在悬停提示/右键菜单里看到
  row.appendChild(el("span", "oid", a.id));

  const img = el("img");
  img.loading = "lazy";
  img.src = thumbURL(a);
  // 详情（编号/尺寸/审查结论）挪到悬浮提示与右键菜单里
  img.title = a.kind === "annotation"
    ? `${a.id} · ${a.label || "标注"} · gate=${a.gate_verdict || "-"}（Shift 连选）`
    : `${a.id} · ${a.w || "?"}×${a.h || "?"} · gate=${a.gate_verdict || "-"}（Shift 连选）`;
  img.onclick = (e) => {
    if (e.shiftKey && state.orphanAnchor) { e.preventDefault(); selectOrphanRange(state.orphanAnchor, a.id); return; }
    openPreview(a);
  };
  img.onerror = () => { img.remove(); row.appendChild(el("span", "doc", "📄")); };
  row.appendChild(img);
  if (isLocked(a)) {
    row.classList.add("locked");
    const lm = el("span", "lockmark", "🔒");
    lm.title = "已锁定：清理其它枝干不会动它，可当交付材料（上游会一起受保护，粉框）";
    row.appendChild(lm);
  } else if ((state.shielded || new Set()).has(a.uid)) {
    row.classList.add("shield");
    row.title = "锁定资产的依赖链（上游）：清理时会一起保留";
  }

  const menu = el("button", "ghost tiny orow-menu", "⋯");
  menu.title = "更多操作";
  menu.onclick = (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    openMenu(a, r.right - 170, r.bottom + 4);
  };
  row.appendChild(menu);
  row.addEventListener("contextmenu", (e) => { e.preventDefault(); openMenu(a, e.clientX, e.clientY); });
  return row;
}

function clearBoxSel() {
  state.boxSel = new Set();
  document.querySelectorAll("#graph-nodes .gnode.boxsel")
    .forEach((n) => n.classList.remove("boxsel"));
}

function setBoxSel(uids) {
  state.boxSel = new Set(uids);
  document.querySelectorAll("#graph-nodes .gnode").forEach((n) => {
    n.classList.toggle("boxsel", state.boxSel.has(n.dataset && n.dataset.uid));
  });
}

function graphNode(a, x, y, x0, y0) {
  const node = el("div", "gnode" + cardClass(a));
  node.style.left = `${x}px`;
  node.style.top = `${y}px`;
  node.dataset.uid = a.uid;
  node.dataset.bx = String(x0);        // 布局基准坐标（组拖动时要用）
  node.dataset.by = String(y0);
  node.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || (e.target.closest && e.target.closest("input,button"))) return;
    const sx = e.clientX, sy = e.clientY;
    const ox = x, oy = y;
    // 框选组内拖动 = 整组移动
    const group = [...(state.boxSel || [])]
      .filter((u) => u !== a.uid)
      .map((u) => ({ uid: u, node: document.querySelector(`#graph-nodes .gnode[data-uid="${u}"]`) }))
      .filter((o) => o.node)
      .map((o) => ({
        uid: o.uid,
        node: o.node,
        sx: parseFloat(o.node.style.left) || 0,
        sy: parseFloat(o.node.style.top) || 0,
        bx: parseFloat(o.node.dataset.bx) || 0,
        by: parseFloat(o.node.dataset.by) || 0,
      }));
    let dragging = false;
    const move = (ev) => {
      if (!dragging) {
        if (Math.hypot(ev.clientX - sx, ev.clientY - sy) < 4) return;
        dragging = true;
      }
      ev.preventDefault();
      const k = state.view.k || 1;
      let nx = ox + (ev.clientX - sx) / k;
      let ny = oy + (ev.clientY - sy) / k;
      nx = Math.max(0, nx);
      ny = Math.max(0, ny);
      const dx = nx - ox, dy = ny - oy;
      node.style.left = `${nx}px`;
      node.style.top = `${ny}px`;
      state.nodePos.set(a.uid, { dx: nx - x0, dy: ny - y0 });
      for (const o of group) {
        const gx = Math.max(0, o.sx + dx);
        const gy = Math.max(0, o.sy + dy);
        o.node.style.left = `${gx}px`;
        o.node.style.top = `${gy}px`;
        state.nodePos.set(o.uid, { dx: gx - o.bx, dy: gy - o.by });
      }
      redrawEdges();
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      if (dragging) {
        window.__wbSuppressClick = true;
        setTimeout(() => { window.__wbSuppressClick = false; }, 0);
        renderArtifacts();
      }
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
  });
  node.title = `${a.id} · ${a.w || "?"}×${a.h || "?"} · ${a.gate_verdict}`;
  const thumb = el("div", "tthumb");
  if (a.kind === "annotation") {
    const im = el("img");
    im.loading = "lazy";
    im.src = thumbURL(a);
    im.title = "点开在 Canvas 里修正点/边与蒙版";
    im.onclick = () => openCanvas({ base: null, annotation: a });
    im.onerror = () => { im.remove(); thumb.appendChild(el("div", "doc", "📄")); };
    thumb.appendChild(im);
  } else {
    const img = el("img");
    img.loading = "lazy";
    img.src = thumbURL(a);
    img.onclick = () => openPreview(a);
    thumb.appendChild(img);
  }
  const pick = el("input", "pick");
  pick.type = "checkbox";
  pick.checked = state.selection.has(a.id);
  pick.onchange = () => toggleSelUid(a.id);
  node.appendChild(thumb);
  node.appendChild(pick);
  node.appendChild(el("div", "ttag", a.id));
  if (isLocked(a)) {
    node.classList.add("locked");
    const lm = el("span", "lockmark", "🔒");
    lm.title = "已锁定：清理其它枝干不会动它，可当交付材料（上游会一起受保护，粉框）";
    node.appendChild(lm);
  } else if ((state.shielded || new Set()).has(a.uid)) {
    node.classList.add("shield");
    node.title = "锁定资产的依赖链（上游）：清理时会一起保留";
  }
  // 勾选顺序就是父子顺序：正好两个时，第一个标"父"、第二个标"子"
  const orderIds = [...state.selection];
  if (orderIds.length === 2) {
    const pos = orderIds.indexOf(a.id);
    if (pos === 0) node.appendChild(el("span", "ord parent", "父"));
    else if (pos === 1) node.appendChild(el("span", "ord child", "子"));
  }
  node.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    openMenu(a, e.clientX, e.clientY);
  });
  return node;
}

/** 把资产分成「树里的」和「游离的」，树按 tidy 布局算坐标。 */
function computeForest() {
  const arts = state.artifacts;
  const byUid = new Map(arts.map((a) => [a.uid, a]));
  // 全部上游：parent_uid + meta.inputs（合成/拼图/采纳申报的多输入都算上游）
  const parentsOf = new Map();
  for (const a of arts) {
    const ps = [];
    if (a.parent_uid && byUid.has(a.parent_uid)) ps.push(a.parent_uid);
    let meta = {};
    try { meta = JSON.parse(a.meta || "{}"); } catch { meta = {}; }
    for (const uid of (meta.inputs || [])) {
      if (typeof uid === "string" && byUid.has(uid) && uid !== a.uid && !ps.includes(uid)) ps.push(uid);
    }
    parentsOf.set(a.uid, ps);
  }
  const children = new Map();
  for (const a of arts) {
    for (const p of parentsOf.get(a.uid)) {
      if (!children.has(p)) children.set(p, []);
      children.get(p).push(a);
    }
  }
  for (const list of children.values()) list.sort((x, y) => x.created_at - y.created_at);

  // 深度 = max(上游深度)+1（多上游取最深的，免得卡片压在它自己的来源旁边）
  const depthMemo = new Map();
  const depthOf = (uid, stack = new Set()) => {
    if (depthMemo.has(uid)) return depthMemo.get(uid);
    if (stack.has(uid)) return 0;
    stack.add(uid);
    const ps = parentsOf.get(uid) || [];
    const d = ps.length ? 1 + Math.max(...ps.map((p) => depthOf(p, stack))) : 0;
    stack.delete(uid);
    depthMemo.set(uid, d);
    return d;
  };

  const inTree = (a) => (parentsOf.get(a.uid) || []).length > 0 || children.has(a.uid);
  const roots = arts.filter((a) => inTree(a) && (parentsOf.get(a.uid) || []).length === 0);
  const orphans = arts.filter((a) => !inTree(a));

  // —— 按连通子图分组布局 ——
  // 1) 无向邻接（父子边 + meta.inputs 的多输入边）
  const adj = new Map();
  for (const a of arts) adj.set(a.uid, new Set());
  for (const a of arts) {
    for (const p of (parentsOf.get(a.uid) || [])) {
      adj.get(a.uid).add(p);
      if (adj.has(p)) adj.get(p).add(a.uid);
    }
  }

  // 2) 连通分量（只看在树里的节点），按"该分量最早节点"的时间排序
  const seenComp = new Set();
  const comps = [];
  for (const a of arts) {
    if (!inTree(a) || seenComp.has(a.uid)) continue;
    const stack = [a.uid];
    seenComp.add(a.uid);
    const comp = [];
    while (stack.length) {
      const u = stack.pop();
      comp.push(byUid.get(u));
      for (const v of (adj.get(u) || [])) {
        if (!seenComp.has(v)) { seenComp.add(v); stack.push(v); }
      }
    }
    comp.sort((x, y) => (x.created_at || 0) - (y.created_at || 0));
    comps.push(comp);
  }
  comps.sort((c1, c2) => (c1[0].created_at || 0) - (c2[0].created_at || 0));

  // 3) 每个分量内部：层 = 深度，层内按父节点平均位置（重心）排序，行从 0 开始
  const placed = [];
  let yOffset = 0;
  for (const comp of comps) {
    const inComp = new Set(comp.map((a) => a.uid));
    const minDepth = Math.min(...comp.map((a) => depthOf(a.uid)));
    const layers = new Map();
    for (const a of comp) {
      const d = depthOf(a.uid) - minDepth;
      if (!layers.has(d)) layers.set(d, []);
      layers.get(d).push(a);
    }
    const depths = [...layers.keys()].sort((x, y) => x - y);
    for (const d of depths) layers.get(d).sort((x, y) => (x.created_at || 0) - (y.created_at || 0));

    const posIndex = new Map();
    for (let pass = 0; pass < 3; pass += 1) {
      for (const d of depths) {
        const list = layers.get(d);
        if (d === 0) {
          list.sort((x, y) => (x.created_at || 0) - (y.created_at || 0));
        } else {
          const bary = (a) => {
            const ps = (parentsOf.get(a.uid) || []).filter((p) => inComp.has(p) && posIndex.has(p));
            if (!ps.length) return Number.MAX_SAFE_INTEGER;
            return ps.reduce((sum, p) => sum + posIndex.get(p), 0) / ps.length;
          };
          list.sort((x, y) => (bary(x) - bary(y)) || ((x.created_at || 0) - (y.created_at || 0)));
        }
        list.forEach((a, i) => posIndex.set(a.uid, i));
      }
    }

    let tall = 0;
    for (const d of depths) {
      const list = layers.get(d);
      tall = Math.max(tall, list.length);
      list.forEach((a, i) => placed.push({ a, depth: d, row: yOffset + i }));
    }
    yOffset += tall + 0.11;          // 子图之间也保持 ≈1/8 卡片高度的缝                 // 分量之间留一条缝，绝不共用行
  }

  // 额外输入：局部重绘这类是"底图 + 蒙版 → 产物"，主线条只挂了底图，蒙版画虚线
  const byDisplayId = new Map(arts.map((a) => [a.id, a]));
  const byUidAll = new Map(arts.map((a) => [a.uid, a]));
  const jobByUid = new Map((state.jobs || []).map((j) => [j.uid, j]));
  const extra = [];
  // meta.inputs 已经是实线上游（见上），这里只补 job.spec 派生的 init/mask 参考线
  for (const a of arts) {
    const j = a.job_uid && jobByUid.get(a.job_uid);
    if (!j) continue;
    let spec = {};
    try { spec = JSON.parse(j.spec || "{}"); } catch { spec = {}; }
    for (const key of ["init_image", "mask_image"]) {
      const ref = spec[key];
      if (typeof ref !== "string" || !ref.startsWith("@")) continue;
      const srcArt = byDisplayId.get(ref.slice(1));
      if (!srcArt || srcArt.uid === a.uid) continue;
      if ((parentsOf.get(a.uid) || []).includes(srcArt.uid)) continue;   // 实线已经画了
      extra.push([srcArt.uid, a.uid, key]);
    }
  }
  return { placed, orphans, children, extra };
}

function renderArtifacts() {
  const treeWrap = $("#graph-nodes");
  const svg = $("#graph-svg");
  const list = $("#orphan-list");
  if (!treeWrap || !svg || !list) return;
  state.shielded = computeShielded();

  const { placed, orphans, children, extra } = computeForest();
  const NW = 112, NH = 114, GAPX = 28, GAPY = 12;   // 卡片更大、间隙收紧（纵向 ≈ 卡片高 1/8）
  const pos = new Map();
  for (const p of placed) {
    pos.set(p.a.uid, { x: p.depth * (NW + GAPX), y: p.row * (NH + GAPY) });
  }
  // 尺寸按"真实外框"算：拖动过的卡片可能远在布局坐标之外，不能只看 depth/row
  let maxRight = 0, maxBottom = 0;
  for (const p of placed) {
    const q = pos.get(p.a.uid);
    const off = state.nodePos.get(p.a.uid) || { dx: 0, dy: 0 };
    maxRight = Math.max(maxRight, q.x + off.dx + NW + 40);
    maxBottom = Math.max(maxBottom, q.y + off.dy + NH + 40);
  }
  const W = Math.max(maxRight, 1);
  const H = Math.max(maxBottom, 1);
  svg.setAttribute("width", String(Math.max(W, 1)));
  svg.setAttribute("height", String(Math.max(H, 1)));
  svg.style.width = `${Math.max(W, 1)}px`;
  svg.style.height = `${Math.max(H, 1)}px`;
  treeWrap.style.width = `${Math.max(W, 1)}px`;
  treeWrap.style.height = `${Math.max(H, 1)}px`;

  // 连线：只记边表（父子实线 / 额外输入虚线），实际画线由 redrawEdges() 从 DOM 位置算
  const edgeList = [];
  for (const p of placed) {
    for (const kid of (children.get(p.a.uid) || [])) {
      edgeList.push({ from: p.a.uid, to: kid.uid, dashed: false });
    }
  }
  // 额外输入（虚线）：从蒙版/底图/其它输入指向产物
  for (const [fromUid, toUid] of (extra || [])) {
    edgeList.push({ from: fromUid, to: toUid, dashed: true });
  }
  state.lastEdges = edgeList;

  treeWrap.innerHTML = "";
  for (const p of placed) {
    const q = pos.get(p.a.uid);
    const off = state.nodePos.get(p.a.uid) || { dx: 0, dy: 0 };
    const bx = q.x + 20, by = q.y + 20;
    treeWrap.appendChild(graphNode(p.a, bx + off.dx, by + off.dy, bx, by));
  }
  redrawEdges();
  setBoxSel(state.boxSel || new Set());
  applyGraphView();
  if (!placed.length) treeWrap.appendChild(el("div", "tree-empty", "还没有互相有来源关系的图 —— 生成时会自动挂上父节点。"));

  list.innerHTML = "";
  for (const a of orphans) list.appendChild(orphanRow(a));
  if (!orphans.length) list.appendChild(el("p", "empty", "没有游离资产。"));
  // 资产图为空（全是游离图）时把整块宽度让给游离资产，别让大图挤在一条窄缝里
  const splitEl = document.querySelector(".assets-split");
  if (splitEl) splitEl.classList.toggle("tree-empty-view", placed.length === 0);

  $("#cnt-tree").textContent = `(${placed.length})`;
  $("#cnt-orphans").textContent = `(${orphans.length})`;
  $("#asset-count").textContent = state.artifacts.length ? `(${state.artifacts.length})` : "";
  $("#asset-empty").classList.toggle("hidden", state.artifacts.length > 0);
  const selOrder = [...state.selection];
  $("#sel-count").textContent = state.selection.size
    ? `已选 ${state.selection.size}`
      + (state.selection.size === 2 ? `（父 ${selOrder[0]} → 子 ${selOrder[1]}）` : "")
      + `（${["base", "doodle", "mask", "annotation"]
        .filter((k) => [...state.selection].some((id) => artById(id) && artKind(artById(id)) === k))
        .map((k) => ({ base: "底图", doodle: "涂鸦", mask: "蒙版", annotation: "标注" })[k])
        .join("+")}）`
    : "";
  syncSelectionButtons();
}

function cardClass(a) {
  let cls = state.selection.has(a.id) ? " selected" : "";
  const p = pendingClass(a);
  cls += p;
  const hi = state.jobHi;
  if (hi && !p) {                       // 删除预览优先，别和高亮混色
    if (hi.inputs.has(a.uid)) cls += " jinput";
    else if (hi.outputs.has(a.uid)) cls += " joutput";
  }
  return cls;
}

function highlightJob(j) {
  if (!j) return;
  const inputs = new Set();
  const outputs = new Set();
  if (j.input_ref) {
    const src = state.artifacts.find((a) => a.id === j.input_ref);
    if (src) inputs.add(src.uid);
  }
  for (const a of state.artifacts) if (a.job_uid === j.uid) outputs.add(a.uid);
  if (!inputs.size && !outputs.size) {
    state.jobHi = null;
    renderArtifacts();
    log("sys", `${j.id} 没有关联的资产（输入/输出都没了）。`);
    return;
  }
  state.jobHi = { inputs, outputs, jobId: j.id };
  renderArtifacts();
  log("sys", `${j.id}：输入 ${inputs.size} 张（黄框）、输出 ${outputs.size} 张（绿框）`);
}

async function loadTrash() {
  if (!state.task) return;
  const d = await api(`/api/tasks/${encodeURIComponent(state.task.id)}/trash`);
  state.trash = d.artifacts || [];
  state.trashSel = new Set([...state.trashSel].filter((u) => state.trash.some((a) => a.uid === u)));
  renderTrash();
}

function trashRootOf(a) {
  const all = new Map();
  for (const x of state.artifacts) all.set(x.uid, x);
  for (const x of state.trash) all.set(x.uid, x);
  let cur = a;
  let guard = 0;
  while (cur.parent_uid && all.has(cur.parent_uid) && guard++ < 64) cur = all.get(cur.parent_uid);
  return { root: cur, alive: state.artifacts.some((x) => x.uid === cur.uid) };
}

function renderTrash() {
  const list = $("#trash-list");
  if (!list) return;
  list.innerHTML = "";
  $("#trash-count").textContent = state.trash.length ? `(${state.trash.length})` : "";
  $("#trash-empty").classList.toggle("hidden", state.trash.length > 0);
  const btn = $("#btn-restore");
  if (btn) btn.disabled = state.trashSel.size === 0;
  const purge = $("#btn-purge");
  if (purge) {
    purge.classList.toggle("hidden", state.trash.length === 0);
    purge.disabled = state.trashSel.size === 0;
    purge.textContent = state.purgeArm && state.trashSel.size
      ? `确认永久删除 ${state.trashSel.size} 个`
      : "永久清空";
  }
  const all = $("#btn-purge-all");
  if (all) {
    all.classList.toggle("hidden", state.trash.length === 0);
    all.disabled = state.trash.length === 0;
    all.textContent = state.purgeAllArm && state.trash.length
      ? `确认清空 ${state.trash.length} 个`
      : "清空回收站";
  }

  // 按枝干分组：同一根下的删除项放一起，根还活着的标「枝干」，根也删了的标「整枝」
  const groups = new Map();
  for (const a of state.trash) {
    const { root, alive } = trashRootOf(a);
    const key = root.uid;
    if (!groups.has(key)) groups.set(key, { root: root.id, alive, items: [] });
    groups.get(key).items.push(a);
  }
  for (const g of groups.values()) {
    // 只有同枝干多项时才占一整行标题；单项把枝干写进卡片信息里，省得每格都顶一条标题
    if (g.items.length > 1) {
      list.appendChild(el("div", "tgroup",
        `枝干 ${g.root}${g.alive ? "（根还在图上）" : "（整枝已删）"} · ${g.items.length} 项`));
    }
    for (const a of g.items) {
      // 3 列卡片：勾选叠在左上，缩略图在上，编号/尺寸/枝干一行
      const row = el("div", "trow" + (state.trashSel.has(a.uid) ? " selected" : ""));
      const pick = el("input", "pick");
      pick.type = "checkbox";
      pick.checked = state.trashSel.has(a.uid);
      pick.title = `选择 ${a.id}`;
      pick.onchange = () => {
        if (state.trashSel.has(a.uid)) state.trashSel.delete(a.uid);
        else state.trashSel.add(a.uid);
        state.purgeArm = false;
        renderTrash();
      };
      row.appendChild(pick);
      const img = el("img", "timg");
      img.loading = "lazy";
      img.alt = a.id;
      img.onerror = () => { img.remove(); };
      img.src = thumbURL(a);
      row.appendChild(img);
      const info = el("div", "tinfo");
      info.appendChild(el("span", "oid", a.id));
      info.appendChild(el("span", "ometa",
        a.kind === "annotation" ? "标注" : `${a.w || "?"}×${a.h || "?"}`));
      info.appendChild(el("span", "ometa",
        a.id === g.root ? "枝干根" : `枝干 ${g.root}${g.alive ? "" : "（整枝）"}`));
      row.appendChild(info);
      list.appendChild(row);
    }
  }
}

async function purgeSelected() {
  if (!state.task || !state.trashSel.size) return;
  if (!state.purgeArm) {          // 第一次点：进入待确认
    state.purgeArm = true;
    renderTrash();
    log("sys", `再点一次「确认永久删除 ${state.trashSel.size} 个」才会真删（不可恢复）`);
    return;
  }
  const d = await api(`/api/tasks/${encodeURIComponent(state.task.id)}/trash/purge`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ uids: [...state.trashSel] }),
  });
  state.purgeArm = false;
  state.trashSel.clear();
  log("sys", `已永久删除 ${d.removed} 个：${(d.ids || []).join(", ")}`);
  await selectTask(state.task.id);
  await loadTrash();
}

async function purgeAll() {
  if (!state.task || !state.trash.length) return;
  if (!state.purgeAllArm) {
    state.purgeAllArm = true;
    renderTrash();
    log("sys", `再点一次「确认清空 ${state.trash.length} 个」才会真删（不可恢复）`);
    return;
  }
  const d = await api(`/api/tasks/${encodeURIComponent(state.task.id)}/trash/purge`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ uids: state.trash.map((a) => a.uid) }),
  });
  state.purgeAllArm = false;
  state.trashSel.clear();
  log("sys", `回收站已清空：永久删除 ${d.removed} 个`);
  await selectTask(state.task.id);
  await loadTrash();
}

async function restoreSelected() {
  if (!state.task || !state.trashSel.size) return;
  const d = await api(`/api/tasks/${encodeURIComponent(state.task.id)}/restore`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ uids: [...state.trashSel] }),
  });
  log("sys", `已还原 ${d.restored} 个：${(d.ids || []).join(", ")}`
    + (d.orphaned && d.orphaned.length ? `；其中 ${d.orphaned.join(", ")} 的父节点已不在图上 → 落到游离资产` : ""));
  state.trashSel.clear();
  state.purgeArm = false;
  await selectTask(state.task.id);
  await loadTrash();
}

function pendingClass(a) {
  const p = state.pending;
  if (!p) return "";
  if (p.dropIds && p.dropIds.has(a.id)) return " drop";
  if (p.keepUids && p.keepUids.has(a.uid)) return " keep";
  return "";
}

/** 保留集合 = 勾选的 + 全部祖先 + 全部后代（和服务器 expand_keep 同一套规则）。 */
function expandKeepUids(ids) {
  const byUid = new Map(state.artifacts.map((a) => [a.uid, a]));
  const byId = new Map(state.artifacts.map((a) => [a.id, a]));
  const children = new Map();
  for (const a of state.artifacts) {
    const p = a.parent_uid;
    if (p && byUid.has(p)) {
      if (!children.has(p)) children.set(p, []);
      children.get(p).push(a);
    }
  }
  // 保留 = 勾选的 + 祖先链 + 自己的子树（祖先的其它子分支不算，那正是要清理的"别的枝干"）
  const keep = new Set();
  const up = (uid) => {
    const self = byUid.get(uid);
    let p = self ? self.parent_uid : null;
    while (p && byUid.has(p) && !keep.has(p)) {
      keep.add(p);
      p = byUid.get(p).parent_uid;
    }
  };
  const down = (uid) => {
    for (const k of (children.get(uid) || [])) {
      if (!keep.has(k.uid)) { keep.add(k.uid); down(k.uid); }
    }
  };
  const chosen = ids.map((id) => byId.get(id)).filter(Boolean);
  for (const a of chosen) { keep.add(a.uid); up(a.uid); }
  for (const a of chosen) down(a.uid);
  return keep;
}

async function startPending(mode) {
  if (!state.task) return;
  const sel = [...state.selection];
  if (!sel.length) { alert("先勾选资产"); return; }
  const byId = new Map(state.artifacts.map((a) => [a.id, a]));
  const dropIds = new Set();
  const dropUids = [];
  const skippedLocked = [];
  if (mode === "delete") {
    for (const id of sel) {
      const a = byId.get(id);
      if (!a) continue;
      if (isLocked(a)) { skippedLocked.push(a.id); continue; }   // 锁定的不参与删除
      dropIds.add(a.id);
      dropUids.push(a.uid);
    }
    if (skippedLocked.length) {
      log("sys", `锁定的 ${skippedLocked.join(", ")} 不会被删除（要删先解锁）`);
    }
  } else {
    // 让服务端算"真会删的那批"，红框按它画 —— 预览与执行同一份数据（锁定的由服务端自动保留）
    const keep = sel.map((id) => (byId.get(id) || {}).uid).filter(Boolean);
    const plan = await api(`/api/tasks/${encodeURIComponent(state.task.id)}/artifacts/prune`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ keep, dry_run: true }),
    });
    if (plan.locked_kept) log("sys", `本任务有 ${plan.locked_kept} 个锁定资产，清理会自动保留它们`);
    for (const uid of plan.drop_uids || []) dropUids.push(uid);
    const dropSet = new Set(dropUids);
    for (const a of state.artifacts) if (dropSet.has(a.uid)) dropIds.add(a.id);
  }
  if (!dropUids.length) { log("sys", "没有需要清理的资产。"); return; }
  const keepUids = new Set(state.artifacts
    .filter((a) => !dropUids.includes(a.uid)).map((a) => a.uid));
  state.pending = { mode, dropIds, dropUids, keepUids };
  renderArtifacts();
  renderPendingDialog();
}

function closeCompare() {
  const c = $("#cmp");
  if (c) c.remove();
}

function openCompare(a, b) {
  closeCompare();
  const [before, after] = (a.created_at || 0) <= (b.created_at || 0) ? [a, b] : [b, a];
  const wrap = el("div", "cmp");
  wrap.id = "cmp";
  const box = el("div", "cmp-box");
  const i1 = el("img");
  i1.src = rawURL(before);
  i1.alt = before.id;
  const i2 = el("img");
  i2.src = rawURL(after);
  i2.alt = after.id;
  // 每张图各套一个不参与缩放的裁剪层：clip-path 落在屏幕坐标上，
  // 才能和分割线（同样在屏幕坐标）始终对齐；直接裁在 <img> 上会随 transform 一起缩放/平移。
  const l1 = el("div", "cmp-layer");
  const l2 = el("div", "cmp-layer");
  l1.appendChild(i1);
  l2.appendChild(i2);
  const handle = el("div", "cmp-handle");
  const tagA = el("div", "cmp-tag a", before.id);
  const tagB = el("div", "cmp-tag b", after.id);
  const hint = el("div", "cmp-hint",
    "滚轮缩放 · 左键拖分割线 · 中键拖动平移 · 双击复位 · 空白处点击/Esc 关闭");
  box.append(l1, l2, handle, tagA, tagB, hint);
  wrap.appendChild(box);

  let split = 50;
  let zoom = 1, panX = 0, panY = 0;

  const applySplit = () => {
    l2.style.clipPath = `inset(0 0 0 ${split}%)`;   // 裁屏幕坐标的整块，不随图缩放
    handle.style.left = `${split}%`;
  };
  const applyView = () => {
    const t = `translate(${panX}px, ${panY}px) scale(${zoom})`;
    i1.style.transform = t;
    i2.style.transform = t;
  };
  const resetView = () => { zoom = 1; panX = 0; panY = 0; applyView(); };
  applySplit();
  applyView();

  // 左键：拖分割线
  box.addEventListener("pointerdown", (e) => {
    if (e.button === 1) return;                    // 中键留给平移
    if (e.button !== 0) return;
    e.preventDefault();
    box.setPointerCapture(e.pointerId);
    const move = (ev) => {
      const r = box.getBoundingClientRect();
      split = Math.min(100, Math.max(0, ((ev.clientX - r.left) / r.width) * 100));
      applySplit();
    };
    const up = () => {
      box.removeEventListener("pointermove", move);
      box.removeEventListener("pointerup", up);
    };
    box.addEventListener("pointermove", move);
    box.addEventListener("pointerup", up);
    move(e);
  });

  // 中键：拖动平移（缩放后浏览细节）
  box.addEventListener("pointerdown", (e) => {
    if (e.button !== 1) return;
    e.preventDefault();
    box.setPointerCapture(e.pointerId);
    const sx = e.clientX, sy = e.clientY, ox = panX, oy = panY;
    const move = (ev) => {
      panX = ox + (ev.clientX - sx);
      panY = oy + (ev.clientY - sy);
      applyView();
    };
    const up = () => {
      box.removeEventListener("pointermove", move);
      box.removeEventListener("pointerup", up);
    };
    box.addEventListener("pointermove", move);
    box.addEventListener("pointerup", up);
  });

  // 滚轮：以光标为中心缩放
  box.addEventListener("wheel", (e) => {
    e.preventDefault();
    const r = box.getBoundingClientRect();
    const cx = e.clientX - (r.left + r.width / 2);
    const cy = e.clientY - (r.top + r.height / 2);
    const old = zoom;
    zoom = Math.min(8, Math.max(1, zoom * (e.deltaY < 0 ? 1.15 : 1 / 1.15)));
    const f = zoom / old;
    panX = cx - (cx - panX) * f;
    panY = cy - (cy - panY) * f;
    if (zoom === 1) { panX = 0; panY = 0; }
    applyView();
  }, { passive: false });

  box.addEventListener("dblclick", resetView);
  wrap.addEventListener("click", (e) => { if (e.target === wrap) closeCompare(); });
  document.body.appendChild(wrap);
}

function closePendingDialog() {
  const d = $("#pending-dialog");
  if (d) d.remove();
}

function renderPendingDialog() {
  closePendingDialog();
  const p = state.pending;
  if (!p) return;
  const box = el("div", "");
  box.id = "pending-dialog";
  const head = el("div", "pd-head");
  head.appendChild(el("div", "pd-title",
    p.mode === "delete" ? "删除所选" : "清理其它枝干"));
  head.appendChild(el("div", "pd-counts",
    `保留 ${p.keepUids.size} 个 · 移入 trash_can ${p.dropIds.size} 个`));
  box.appendChild(head);

  const list = el("div", "pd-list");
  for (const a of state.artifacts) {
    if (!p.dropIds.has(a.id)) continue;
    const row = el("div", "pd-row");
    if (a.kind !== "annotation") {
      const img = el("img");
      img.src = thumbURL(a);
      img.loading = "lazy";
      row.appendChild(img);
    }
    row.appendChild(el("span", "pd-id", a.id));
    row.appendChild(el("span", "pd-meta",
      a.kind === "annotation" ? "标注" : `${a.w || "?"}×${a.h || "?"}`));
    list.appendChild(row);
  }
  box.appendChild(list);

  const foot = el("div", "pd-foot");
  const cancel = el("button", "ghost", "取消");
  cancel.onclick = () => { state.pending = null; closePendingDialog(); renderArtifacts(); };
  const ok = el("button", "primary", `确认移入 trash_can（${p.dropIds.size}）`);
  ok.onclick = () => confirmPending().catch((e) => alert(`失败：${e.message}`));
  foot.appendChild(el("span", "hint", "绿框＝保留，红框＝移走；只搬不删，可搬回"));
  foot.appendChild(cancel);
  foot.appendChild(ok);
  box.appendChild(foot);
  document.body.appendChild(box);
}

async function confirmPending() {
  const p = state.pending;
  if (!p || !state.task) return;
  let d;
  try {
    // 两种模式都走 delete：删的就是预览里红框的那批 uid，一模一样
    d = await api(`/api/tasks/${encodeURIComponent(state.task.id)}/artifacts/delete`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ uids: p.dropUids }),
    });
  } catch (e) {
    state.pending = null;
    closePendingDialog();
    renderArtifacts();
    throw e;
  }
  log("sys", p.mode === "delete"
    ? `已移入 trash_can：${(d.ids || []).join(", ")}`
    : `清理完成：移入 trash_can ${d.moved} 个（保留 ${p.keepUids.size} 个）`);
  state.pending = null;
  closePendingDialog();
  renderArtifacts();
  await selectTask(state.task.id);
}

function redrawEdges() {
  const svg = $("#graph-svg");
  const nodes = $("#graph-nodes");
  if (!svg || !nodes) return;
  const box = new Map();
  let maxRight = 0, maxBottom = 0;
  for (const node of nodes.children) {
    const uid = node.dataset && node.dataset.uid;
    if (!uid) continue;
    box.set(uid, {
      x: node.offsetLeft || parseFloat(node.style.left) || 0,
      y: node.offsetTop || parseFloat(node.style.top) || 0,
      w: node.offsetWidth || 112,
      h: node.offsetHeight || 114,
    });
    maxRight = Math.max(maxRight, (node.offsetLeft || 0) + (node.offsetWidth || 112) + 40);
    maxBottom = Math.max(maxBottom, (node.offsetTop || 0) + (node.offsetHeight || 114) + 40);
  }
  // 容器与 SVG 一起长到能装下所有卡片（拖动后卡片会超出原始布局）
  if (maxRight > 0) {
    svg.setAttribute("width", String(maxRight));
    svg.setAttribute("height", String(maxBottom));
    svg.style.width = `${maxRight}px`;
    svg.style.height = `${maxBottom}px`;
    svg.style.overflow = "visible";            // 允许线画到视口外
    nodes.style.width = `${maxRight}px`;
    nodes.style.height = `${maxBottom}px`;
  }

  const paths = [];
  for (const e of (state.lastEdges || [])) {
    const a = box.get(e.from);
    const b = box.get(e.to);
    if (!a || !b) continue;
    const x1 = a.x + a.w, y1 = a.y + a.h / 2;
    const x2 = b.x - 6, y2 = b.y + b.h / 2;   // 留出箭头尖的位置，别顶到卡片边上
    const mx = (x1 + x2) / 2;
    paths.push(e.dashed
      ? `<path d="M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}" fill="none" stroke="#7f6a3c" stroke-width="1.5" stroke-dasharray="5 4" marker-end="url(#arwd)" />`
      : `<path d="M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}" fill="none" stroke="#3b4654" stroke-width="1.5" marker-end="url(#arw)" />`);
  }
  // 有向箭头：父 → 子（虚线是 job.spec 派生的 init/mask 关系，也带箭头）
  const defs = '<defs>'
    + '<marker id="arw" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
    + '<path d="M0,0 L10,5 L0,10 z" fill="#3b4654"/></marker>'
    + '<marker id="arwd" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
    + '<path d="M0,0 L10,5 L0,10 z" fill="#7f6a3c"/></marker>'
    + '</defs>';
  svg.innerHTML = defs + paths.join("");
}

function relayoutGraph() {
  state.nodePos = new Map();          // 丢掉手动偏移
  state.view = { x: 0, y: 0, k: 1 };
  renderArtifacts();
  fitGraphView();
}

function fitGraphView() {
  const wrap = $("#graph-wrap");
  const nodes = $("#graph-nodes");
  if (!wrap || !nodes) return;
  const kids = [...nodes.children].filter((n) => n.dataset && n.dataset.uid);
  if (!kids.length) { state.view = { x: 0, y: 0, k: 1 }; applyGraphView(); return; }
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const n of kids) {
    const x = n.offsetLeft || 0, y = n.offsetTop || 0;
    minX = Math.min(minX, x); minY = Math.min(minY, y);
    maxX = Math.max(maxX, x + (n.offsetWidth || 112));
    maxY = Math.max(maxY, y + (n.offsetHeight || 114));
  }
  const pad = 24;
  const vw = wrap.clientWidth, vh = wrap.clientHeight;
  const w = Math.max(1, maxX - minX), h = Math.max(1, maxY - minY);
  const k = Math.min(2, Math.max(0.1, Math.min((vw - pad * 2) / w, (vh - pad * 2) / h)));
  state.view.k = k;
  state.view.x = pad - minX * k + Math.max(0, (vw - pad * 2 - w * k) / 2);
  state.view.y = pad - minY * k + Math.max(0, (vh - pad * 2 - h * k) / 2);
  applyGraphView();
}

function applyGraphView() {
  const svg = $("#graph-svg");
  const nodes = $("#graph-nodes");
  const v = state.view;
  const tf = `translate(${v.x}px, ${v.y}px) scale(${v.k})`;
  for (const el2 of [svg, nodes]) {
    if (!el2) continue;
    el2.style.transform = tf;
    el2.style.transformOrigin = "0 0";
  }
}

function bindGraphPanZoom() {
  const wrap = $("#graph-wrap");
  if (!wrap || wrap.dataset.bound === "1") return;
  wrap.dataset.bound = "1";

  // 右键空白处拖拽 = 框选（仅影响布局移动）；右键点一下 = 取消框选
  wrap.addEventListener("pointerdown", (e) => {
    if (e.button !== 2) return;
    if (e.target.closest && e.target.closest(".gnode")) return;
    e.preventDefault();
    const box = el("div", "marquee");
    document.body.appendChild(box);
    const start = { x: e.clientX, y: e.clientY };
    let moved = false;
    let rect = null;
    const move = (ev) => {
      moved = true;
      const x1 = Math.min(start.x, ev.clientX), y1 = Math.min(start.y, ev.clientY);
      const x2 = Math.max(start.x, ev.clientX), y2 = Math.max(start.y, ev.clientY);
      rect = { x1, y1, x2, y2 };
      box.style.left = `${x1}px`;
      box.style.top = `${y1}px`;
      box.style.width = `${x2 - x1}px`;
      box.style.height = `${y2 - y1}px`;
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      box.remove();
      state.marqueeEndedAt = Date.now();      // 紧跟其后的 contextmenu 不能清掉刚选好的框
      if (!moved || !rect) { clearBoxSel(); return; }
      const sel = new Set();
      document.querySelectorAll("#graph-nodes .gnode").forEach((n) => {
        const r = n.getBoundingClientRect();
        if (!(r.right < rect.x1 || r.left > rect.x2 || r.bottom < rect.y1 || r.top > rect.y2)) {
          sel.add(n.dataset.uid);
        }
      });
      setBoxSel(sel);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  });
  wrap.addEventListener("contextmenu", (e) => {
    if (Date.now() - (state.marqueeEndedAt || 0) < 500) {        // 松手补发的 contextmenu
      e.preventDefault();
      return;
    }
    if (e.target.closest && e.target.closest(".gnode")) return;   // 卡片右键由卡片自己处理
    e.preventDefault();
    clearBoxSel();
  });

  // 滚轮缩放（以光标为中心）
  wrap.addEventListener("wheel", (e) => {
    const r = wrap.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top;
    const v = state.view;
    const k2 = Math.min(4, Math.max(0.2, v.k * Math.exp(-e.deltaY * 0.0015)));
    v.x = mx - (mx - v.x) * (k2 / v.k);
    v.y = my - (my - v.y) * (k2 / v.k);
    v.k = k2;
    applyGraphView();
    e.preventDefault();
  }, { passive: false });

  // 中键拖动平移；左键在空白处（没点在卡片上）拖动也平移
  wrap.addEventListener("pointerdown", (e) => {
    const onCard = e.target.closest && e.target.closest(".gnode");
    if (e.button !== 1 && !(e.button === 0 && !onCard)) return;
    e.preventDefault();
    wrap.setPointerCapture(e.pointerId);
    const sx = e.clientX, sy = e.clientY;
    const ox = state.view.x, oy = state.view.y;
    wrap.style.cursor = "grabbing";
    const move = (ev) => {
      state.view.x = ox + (ev.clientX - sx);
      state.view.y = oy + (ev.clientY - sy);
      applyGraphView();
    };
    const up = () => {
      wrap.style.cursor = "";
      wrap.removeEventListener("pointermove", move);
      wrap.removeEventListener("pointerup", up);
    };
    wrap.addEventListener("pointermove", move);
    wrap.addEventListener("pointerup", up);
  });
}

function bindAssetsSplit() {
  const handle = $("#split-assets");
  if (!handle) return;
  handle.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    handle.setPointerCapture(e.pointerId);
    const box = $("#pane-tree").parentElement.getBoundingClientRect();
    const move = (ev) => {
      const pct = clamp(((ev.clientX - box.left) / box.width) * 100, 22, 86);
      setVar("--img-pct", `${pct}%`);
      localStorage.setItem("wb-img-pct", String(Math.round(pct)));
    };
    const up = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", up);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up);
  });
}

async function psOpen(uid) {
  const d = await api("/api/ps/open", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ uid }),
  });
  log("sys", d.ok ? d.note : `PS 打开失败：${d.error}`);
}

async function refreshAllThumbs() {
  if (!state.task) return;
  const btn = $("#btn-refresh-thumbs");
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = "更新中…";
  try {
    const d = await api(`/api/tasks/${encodeURIComponent(state.task.id)}/artifacts/refresh-thumbs`,
                        { method: "POST" });
    let msg = `已按磁盘内容刷新 ${d.refreshed} 个缩略图`;
    if (d.skipped) msg += `，跳过 ${d.skipped} 个非图片`;
    if (d.errors && d.errors.length) msg += `，${d.errors.length} 个失败：${d.errors.slice(0, 3).join("；")}`;
    log("sys", msg);
    await selectTask(state.task.id);
  } catch (e) {
    alert(`更新缩略图失败：${e.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = label;
  }
}

async function refreshArtifact(a) {
  try {
    const d = await api(`/api/art/${encodeURIComponent(a.uid)}/refresh`, { method: "POST" });
    log("sys", `已按磁盘内容刷新 ${a.id}（${d.artifact.w}×${d.artifact.h}）`);
    await selectTask(state.task.id);
  } catch (e) {
    alert(`刷新失败：${e.message}`);
  }
}

/** 锁定/解锁：全已锁 → 解锁，否则锁定（按钮、右键菜单、快捷键 L 都走这里）。 */
async function toggleLockAssets(list) {
  if (!state.task) return;
  const picked = (list || []).filter(Boolean);
  if (!picked.length) { alert("先勾选要锁定的资产"); return; }
  const locked = !picked.every(isLocked);
  try {
    const d = await api(`/api/tasks/${encodeURIComponent(state.task.id)}/artifacts/lock`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ uids: picked.map((a) => a.uid), locked }),
    });
    log("sys", `${locked ? "已锁定" : "已解锁"} ${picked.length} 个：${d.ids.join(", ")}`
      + `（本任务共锁定 ${d.locked_total} 个）`);
    await selectTask(state.task.id);
  } catch (e) {
    alert(`锁定失败：${e.message}`);
  }
}

async function psCheck() {
  const d = await api("/api/ps/check", { method: "POST" });
  if (!d.ok) { log("sys", `读回失败：${d.error}`); return; }
  log("sys", d.changed
    ? `读回成功 → ${d.artifact.id}（副本 ${d.copy ? d.copy.id : ""} 的缩略图/尺寸已按保存内容刷新）`
    : "文件没变化。");
  if (d.changed) await selectTask(state.task.id);
}

async function importFiles(files) {
  if (!state.task) { alert("先建一个任务"); return; }
  const fd = new FormData();
  for (const f of files) fd.append("file", f);
  const d = await api(`/api/tasks/${encodeURIComponent(state.task.id)}/import`,
                      { method: "POST", body: fd });
  log("sys", `导入 ${d.artifacts.length} 张：` +
      d.artifacts.map((a) => `${a.id}(${a.gate_verdict})`).join(", "));
  await selectTask(state.task.id);
}

// ---------------------------------------------------------------- 文件拖放导入
let fileDragDepth = 0;

function dragHasFiles(e) {
  const dt = e && e.dataTransfer;
  if (!dt) return false;
  return Array.from(dt.types || []).includes("Files");
}

function bindFileDrop() {
  // app.js 在 drop-hint 之前执行（script 在 body 中段），元素要惰性查
  const show = () => {
    const hint = $("#drop-hint");
    const text = $("#drop-hint-text");
    if (!hint || !text) return;
    text.textContent = state.task
      ? `松手导入到「${state.task.title || state.task.id}」`
      : "先建一个任务，再把图片拖进来";
    hint.classList.remove("hidden");
  };
  const hide = () => {
    const hint = $("#drop-hint");
    if (hint) hint.classList.add("hidden");
  };

  window.addEventListener("dragenter", (e) => {
    if (!dragHasFiles(e)) return;          // 内部拖拽（排队列/资产）不接管
    e.preventDefault();
    fileDragDepth += 1;
    show();
  });
  window.addEventListener("dragover", (e) => {
    if (!dragHasFiles(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  });
  window.addEventListener("dragleave", (e) => {
    if (!dragHasFiles(e)) return;
    fileDragDepth = Math.max(0, fileDragDepth - 1);
    if (!fileDragDepth) hide();
  });
  window.addEventListener("drop", async (e) => {
    if (!dragHasFiles(e)) return;
    e.preventDefault();
    fileDragDepth = 0;
    hide();
    const files = Array.from((e.dataTransfer && e.dataTransfer.files) || []);
    if (!files.length) return;
    if (!state.task) { alert("先建一个任务，再把图片拖进来"); return; }
    try {
      await importFiles(files);
    } catch (err) {
      alert(`导入失败：${err.message}`);
    }
  });
  window.addEventListener("blur", () => { fileDragDepth = 0; hide(); });
}

// ---------------------------------------------------------------- 尺寸
function queuedOrderFromDom() {
  const queued = new Set(state.jobs.filter((j) => j.status === "queued").map((j) => j.uid));
  return [...document.querySelectorAll("#queue-list li")]
    .map((li) => li.dataset.uid)
    .filter((uid) => uid && queued.has(uid));
}

async function dropOn(targetUid) {
  if (!dragUid || dragUid === targetUid || !state.task) return;
  const order = queuedOrderFromDom();
  if (!order.includes(dragUid)) return;
  const next = order.filter((u) => u !== dragUid);
  const at = next.indexOf(targetUid);
  next.splice(at < 0 ? next.length : at, 0, dragUid);
  dragUid = null;
  await api(`/api/tasks/${encodeURIComponent(state.task.id)}/jobs/order`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ uids: next }),
  });
  await selectTask(state.task.id);
}

let jobPopDocHandler = null;

function closeJobPrompt() {
  const p = $("#job-prompt-pop");
  if (p) p.remove();
  if (jobPopDocHandler) {
    document.removeEventListener("pointerdown", jobPopDocHandler, true);
    jobPopDocHandler = null;
  }
}

function parseLayoutPrompt(text) {
  // MOSS 的结构化提示词：单行 JSON（summary + items[]）。普通 caption 返回 null。
  const t = String(text || "").trim();
  if (!t.startsWith("{")) return null;
  try {
    const d = JSON.parse(t);
    if (d && Array.isArray(d.items) && d.summary) return d;
  } catch { /* 不是 JSON 就当普通提示词 */ }
  return null;
}

function openJobPrompt(j, x, y) {
  closeJobPrompt();
  let spec = {};
  try { spec = JSON.parse(j.spec || "{}"); } catch { spec = {}; }
  const prompt = String(spec.prompt || "").trim();
  const negative = String(spec.negative || "").trim();
  const base = String(spec.base || "").split(/[\\/]/).pop();
  const layout = parseLayoutPrompt(prompt);
  const pop = el("div", "job-pop");
  pop.id = "job-prompt-pop";
  pop.appendChild(el("div", "job-pop-head", `${j.id}${j.title ? " · " + j.title : ""}`));
  pop.appendChild(el("div", "job-pop-meta",
    `template=${spec.template || "-"} · base=${base || "-"} · denoise=${spec.denoise ?? "-"} · seed=${spec.seed ?? "-"}`));
  if (layout) {
    const coord = [layout.bbox_coord_space, layout.bbox_format].filter(Boolean).join(" / ");
    pop.appendChild(el("div", "job-pop-label",
      `结构化布局（${layout.items.length} 个元素${coord ? " · " + coord : ""}）`));
    const cap = String((layout.summary && layout.summary.caption) || "").trim();
    if (cap) {
      pop.appendChild(el("div", "job-pop-label", "整体（summary.caption）"));
      pop.appendChild(el("div", "job-pop-text", cap));
    }
    const box = el("div", "job-pop-items");
    layout.items.forEach((it, i) => {
      const row = el("div", "job-pop-item");
      const label = String((it && it.label) || "?");
      const text = String((it && it.text) || "").trim();
      const caption = String((it && it.caption) || "").trim();
      const bbox = Array.isArray(it && it.bbox) ? it.bbox.map((n) => Math.round(Number(n))).join(", ") : "";
      row.appendChild(el("div", "job-pop-item-head", `[${i + 1}] ${label}${text ? " 「" + text + "」" : ""}`));
      if (caption) row.appendChild(el("div", "job-pop-item-cap", caption));
      if (bbox) row.appendChild(el("div", "job-pop-bbox", `${layout.bbox_format === "yxyx" ? "y0,x0,y1,x1=" : "bbox="}${bbox}`));
      box.appendChild(row);
    });
    pop.appendChild(box);
    const det = el("details", "job-pop-raw");
    det.appendChild(el("summary", "", "原始 JSON"));
    det.appendChild(el("div", "job-pop-text mono", prompt));
    pop.appendChild(det);
  } else {
    pop.appendChild(el("div", "job-pop-label", "正向提示词"));
    pop.appendChild(el("div", "job-pop-text" + (prompt ? "" : " empty"), prompt || "（空）"));
  }
  if (negative) {
    pop.appendChild(el("div", "job-pop-label", "负向提示词"));
    pop.appendChild(el("div", "job-pop-text", negative));
  }
  if (j.error) {
    pop.appendChild(el("div", "job-pop-label", "错误"));
    pop.appendChild(el("div", "job-pop-text err", String(j.error).slice(0, 400)));
  }
  document.body.appendChild(pop);
  const w = 460;
  let h = pop.offsetHeight || 200;
  const left = Math.min(x, window.innerWidth - w - 16);
  const top = Math.min(y, window.innerHeight - Math.min(h, 420) - 16);
  pop.style.left = `${Math.max(8, left)}px`;
  pop.style.top = `${Math.max(8, top)}px`;
  jobPopDocHandler = (ev) => { if (!pop.contains(ev.target)) closeJobPrompt(); };
  setTimeout(() => document.addEventListener("pointerdown", jobPopDocHandler, true), 0);
}

let refreshTimer = null;

function scheduleRefresh(delay = 150) {
  if (refreshTimer) return;
  refreshTimer = setTimeout(() => {
    refreshTimer = null;
    if (state.task) selectTask(state.task.id).catch(() => {});
  }, delay);
}

function markUpdated() {
  const el2 = $("#queue-updated");
  if (!el2) return;
  const t = new Date();
  el2.textContent = `更新于 ${String(t.getHours()).padStart(2, "0")}:${String(t.getMinutes()).padStart(2, "0")}:${String(t.getSeconds()).padStart(2, "0")}`;
}

function renderQueue() {
  const list = $("#queue-list");
  // 记住"渲染前是否停在底部"：是的话渲染后再滚到最新，否则保持用户位置
  const stuckBottom = !list.firstChild
    || (list.scrollHeight - list.scrollTop - list.clientHeight) < 24;
  list.innerHTML = "";
  $("#queue-count").textContent = state.jobs.length;
  $("#queue-empty").classList.toggle("hidden", state.jobs.length > 0);
  for (const j of state.jobs) {
    const li = el("li");
    li.dataset.uid = j.uid;
    if (j.status === "queued") {
      li.draggable = true;
      li.classList.add("draggable");
      li.addEventListener("dragstart", (e) => { dragUid = j.uid; e.dataTransfer.effectAllowed = "move"; });
      li.addEventListener("dragover", (e) => {
        if (!dragUid) return;
        e.preventDefault();
        li.classList.add("drop-target");
      });
      li.addEventListener("dragleave", () => li.classList.remove("drop-target"));
      li.addEventListener("drop", (e) => {
        e.preventDefault();
        li.classList.remove("drop-target");
        dropOn(j.uid).catch(() => {});
      });
      li.addEventListener("dragend", () => {
        dragUid = null;
        document.querySelectorAll("#queue-list li").forEach((x) => x.classList.remove("drop-target"));
      });
    }
    const row = el("div", "qrow");
    li.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      openJobPrompt(j, e.clientX, e.clientY);
    });
    row.appendChild(el("span", "qid", j.id));
    row.appendChild(el("span", "", j.title || "(无标题)"));
    const pct = Math.round((j.progress || 0) * 100);
    const label = (j.status === "running" && pct > 0 && pct < 100)
      ? `running ${pct}%` : j.status;
    row.appendChild(el("span", `qstatus s-${j.status}`, label));
    if (["queued", "dispatching", "running"].includes(j.status)) {
      const btn = el("button", "ghost tiny", "取消");
      btn.onclick = async () => {
        await api(`/api/jobs/${encodeURIComponent(j.uid)}/cancel`, { method: "POST" });
        selectTask(state.task.id);
      };
      row.appendChild(btn);
    }
    li.appendChild(row);
    li.title = "双击：在资产视图里高亮这一项的输入(黄)/输出(绿)";
    li.addEventListener("dblclick", () => highlightJob(j));
    const bar = el("progress");
    bar.max = 100;
    bar.value = Math.round((j.progress || 0) * 100);
    li.appendChild(bar);
    if (j.error) li.appendChild(el("div", "qerr", j.error.slice(0, 200)));
    list.appendChild(li);
  }
  if (stuckBottom) list.scrollTop = list.scrollHeight;   // 默认停在最新一条
}

// ---------------------------------------------------------------- agent
function buildLogLine(who, text, cls) {
  const m = el("div", `msg ${cls || ""}`);
  m.appendChild(el("div", "who", who));
  m.appendChild(el("div", "", text));
  return m;
}

function renderLogLine(who, text, cls) {
  const box = $("#chat-log");
  if (!box) return;
  box.appendChild(buildLogLine(who, text, cls));
  box.scrollTop = box.scrollHeight;
}

function log(who, text, cls) {
  renderLogLine(who, text, cls);
  if (state.log) {
    state.log.lastTs = Date.now() / 1000;
    state.log.count += 1;
  }
  // 落盘（异步、失败不影响 UI）
  if (who === "sys" || who === "agent") {
    const tid = state.task && state.task.id;
    if (tid) {
      api(`/api/tasks/${encodeURIComponent(tid)}/log`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ who, text: String(text), level: cls === "hl" ? "highlight" : "normal" }),
      }).catch(() => {});
    }
  }
}

const LOG_PAGE = 100;

function resetLogState() {
  state.log = { taskId: state.task && state.task.id, firstTs: null, lastTs: null, count: 0 };
}

function logRowKey(row) {
  return `${row.ts}|${row.who}|${row.text}`;
}

async function loadLog(opts = {}) {
  const box = $("#chat-log");
  if (!box || !state.task) return;
  const tid = state.task.id;
  if (!state.log || state.log.taskId !== tid) resetLogState();

  const older = !!opts.older;
  const before = older ? state.log.firstTs : null;
  const qs = `limit=${LOG_PAGE}${before ? `&before=${before}` : ""}`;
  let lines;
  try {
    const d = await api(`/api/tasks/${encodeURIComponent(tid)}/log?${qs}`);
    lines = d.lines || [];
  } catch {
    return;
  }

  if (older) {
    if (!lines.length) {                       // 没有更早的了
      const more = $("#log-more");
      if (more) more.remove();
      state.log.firstTs = state.log.firstTs || 0;
      state.log.noMore = true;
      return;
    }
    const beforeH = box.scrollHeight;
    const frag = document.createDocumentFragment();
    for (const row of lines) {
      frag.appendChild(buildLogLine(row.who === "agent" ? "agent" : "sys", row.text,
        row.level === "highlight" ? "hl" : ""));
    }
    const first = box.firstChild;
    box.insertBefore(frag, first);
    box.scrollTop += box.scrollHeight - beforeH;   // 保持阅读位置
    state.log.firstTs = lines[0].ts;
    state.log.count += lines.length;
    return;
  }

  // 最近一段：内容没变就什么都不做（这就是不闪的关键）
  const lastKey = lines.length ? logRowKey(lines[lines.length - 1]) : "";
  if (state.log.lastKey === lastKey && state.log.count >= lines.length) return;

  // 首次 / 任务切换 / 日志被截断 → 整段重建
  if (!state.log.lastTs || lines.length < state.log.count - 5) {
    box.innerHTML = "";
    for (const row of lines) {
      box.appendChild(buildLogLine(row.who === "agent" ? "agent" : "sys", row.text,
        row.level === "highlight" ? "hl" : ""));
    }
  } else {
    // 增量：只追加比已加载最后一条更新的
    for (const row of lines) {
      if (row.ts > (state.log.lastTs || 0)) {
        box.appendChild(buildLogLine(row.who === "agent" ? "agent" : "sys", row.text,
          row.level === "highlight" ? "hl" : ""));
      }
    }
  }
  state.log.lastTs = lines.length ? lines[lines.length - 1].ts : null;
  state.log.lastKey = lastKey;
  state.log.firstTs = lines.length ? lines[0].ts : null;
  state.log.count = Math.max(state.log.count, lines.length);
  box.scrollTop = box.scrollHeight;

  // 顶部「加载更多」
  let more = $("#log-more");
  if (lines.length >= LOG_PAGE && !state.log.noMore) {
    if (!more) {
      more = el("div", "log-more", "↑ 加载更多");
      more.id = "log-more";
      more.onclick = () => loadLog({ older: true });
      box.insertBefore(more, box.firstChild);
    }
  } else if (more) {
    more.remove();
  }
}

function buildBrief() {
  const auto = $("#f-denoise-auto").checked;
  return {
    template: $("#f-template").value,
    model: $("#f-model").value,
    aspect: $("#f-ratio").value,
    long_edge: $("#f-long").value,
    denoise: auto ? null : Number($("#f-denoise").value),
    global: $("#f-global").value.trim(),
    step: $("#f-step").value.trim(),
    refs: [...state.selection],
  };
}

async function submitRequest() {
  if (!state.task) { alert("先选任务"); return; }
  const brief = buildBrief();
  if (!brief.global && !brief.step) { alert("至少写一句全局需求或本步说明"); return; }
  const title = [brief.template, brief.model, brief.aspect].filter((x) => x && x !== "auto").join(" · ")
    || "页面需求";
  const d = await api(`/api/tasks/${encodeURIComponent(state.task.id)}/requests`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ kind: "task", title, brief, refs: brief.refs }),
  });
  log("你", `提交给 agent：${d.request.uid}（${title}，引用 ${brief.refs.length} 张）`);
  await selectTask(state.task.id);
}

async function revealTask() {
  if (!state.task) { alert("先选任务"); return; }
  const d = await api(`/api/tasks/${encodeURIComponent(state.task.id)}/reveal`, { method: "POST" });
  log("sys", `已在资源管理器打开：${d.path}`);
}

const FORM_KEY = "wb-form";

function saveForm() {
  const f = {
    template: $("#f-template").value,
    model: $("#f-model").value,
    ratio: $("#f-ratio").value,
    long: $("#f-long").value,
    denoise: $("#f-denoise").value,
    auto: $("#f-denoise-auto").checked,
    global: $("#f-global").value,
    step: $("#f-step").value,
  };
  try { localStorage.setItem(FORM_KEY, JSON.stringify(f)); } catch { /* 隐私模式 */ }
}

function restoreForm() {
  let f = {};
  try { f = JSON.parse(localStorage.getItem(FORM_KEY) || "{}") || {}; } catch { f = {}; }
  const setSel = (id, v) => {
    if (!v) return;
    const el2 = $(id);
    if ([...el2.options].some((o) => o.value === v)) el2.value = v;
  };
  setSel("#f-template", f.template);
  setSel("#f-model", f.model);
  setSel("#f-ratio", f.ratio);
  setSel("#f-long", f.long);
  if (f.denoise != null) $("#f-denoise").value = f.denoise;
  if (typeof f.auto === "boolean") $("#f-denoise-auto").checked = f.auto;
  if (typeof f.global === "string") $("#f-global").value = f.global;
  if (typeof f.step === "string") $("#f-step").value = f.step;
  $("#f-denoise").disabled = $("#f-denoise-auto").checked;
  $("#f-denoise-out").textContent = Number($("#f-denoise").value).toFixed(2);
}

/** 折叠行的摘要：全自动就写「全自动」，改过的项按「名称值」列出。 */
function updateAdvSummary() {
  const box = $("#adv-summary");
  if (!box) return;
  const changed = [];
  for (const [sel, name] of [["#f-template", "模板"], ["#f-model", "模型"], ["#f-ratio", "比例"], ["#f-long", "尺寸"]]) {
    const el = $(sel);
    if (!el) continue;
    if (el.value && el.value !== "auto") {
      changed.push(`${name} ${el.selectedOptions[0] ? el.selectedOptions[0].textContent : el.value}`);
    }
  }
  if ($("#f-denoise-auto") && !$("#f-denoise-auto").checked) {
    changed.push(`denoise ${Number($("#f-denoise").value).toFixed(2)}`);
  }
  box.textContent = changed.length ? changed.join(" · ") : "全自动";
  box.title = box.textContent;
}

function bindFormPersist() {
  restoreForm();
  for (const sel of ["#f-template", "#f-model", "#f-ratio", "#f-long", "#f-denoise-auto"]) {
    $(sel).addEventListener("change", () => { saveForm(); updateAdvSummary(); });
  }
  for (const inp of ["#f-denoise", "#f-global", "#f-step"]) {
    $(inp).addEventListener("input", () => { saveForm(); updateAdvSummary(); });
  }
  updateAdvSummary();
}

async function copyBind() {
  const d = await api(`/api/bind${state.task ? "?task=" + encodeURIComponent(state.task.id) : ""}`);
  const text = d.text || "";
  try {
    await navigator.clipboard.writeText(text);
    log("sys", `绑定码已复制（${d.token}）。把它粘给任意 agent，让它用 dsh-comfy-workbench 插件的 wb_attach 连接。`);
  } catch {
    log("sys", `剪贴板不可用，手动复制这段发给 agent：${text}`);
  }
}

async function sendChat() {
  if (!state.task) { alert("先建一个任务"); return; }
  const text = $("#chat-text").value.trim();
  if (!text) return;
  $("#chat-text").value = "";
  log("你", text);
  await api(`/api/tasks/${encodeURIComponent(state.task.id)}/chat`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  });
  await selectTask(state.task.id);
}

// ---------------------------------------------------------------- 画布入口
// 画布 = dsh-man-in-loop 的 human_canvas editor（多图层蒙版 + 关键点/边 + 注释），
// 以 iframe 嵌进来；它的提交打到 /api/canvas/submit，图层在这里变成 M#### 资产。
let canvasPoll = null;

function loadCanvas(sel) {
  const frame = $("#c-frame");
  if (!frame || !state.task) return;
  const q = ["task=" + encodeURIComponent(state.task.id)];
  const put = (k, a) => { if (a && a.uid) q.push(`${k}=${encodeURIComponent(a.uid)}`); };
  put("uid", sel.base);
  put("ann", sel.annotation);
  put("mask", sel.mask);
  put("doodle", sel.doodle);
  q.push("v=" + Date.now());      // 防 iframe 缓存旧画布
  frame.src = `/canvas-editor?${q.join("&")}`;
}

function startCanvasPoll() {
  if (canvasPoll) clearInterval(canvasPoll);
  let last = state.artifacts.length;
  canvasPoll = setInterval(async () => {
    if (!$("#tab-draw") || $("#tab-draw").classList.contains("hidden") || !state.task) return;
    const d = await api(`/api/tasks/${encodeURIComponent(state.task.id)}`).catch(() => null);
    if (!d) return;
    if (d.artifacts.length !== last) {
      last = d.artifacts.length;
      selectTask(state.task.id).catch(() => {});
    }
  }, 2500);
}

function openCanvas(sel) {
  // 兼容老调用：给一个 uid 字符串 = 只开底图
  const pick = typeof sel === "string"
    ? { base: state.artifacts.find((a) => a.uid === sel) || null, mask: null, doodle: null, annotation: null }
    : sel;
  state.canvasSel = pick;
  state.canvasUid = pick.base ? pick.base.uid : "";
  switchTab("draw");
  loadCanvas(pick);
  startCanvasPoll();
}

function switchTab(name) {
  document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x.dataset.tab === name));
  $("#tab-assets").classList.toggle("hidden", name !== "assets");
  $("#tab-draw").classList.toggle("hidden", name !== "draw");
  $("#tab-trash").classList.toggle("hidden", name !== "trash");
  state.jobHi = null;
  if (name === "trash") loadTrash().catch(() => {});
  if (name === "draw") {
    const frame = $("#c-frame");
    if (frame && frame.dataset.loaded !== "1") {
      frame.dataset.loaded = "1";
      loadCanvas(state.canvasSel || { base: null });
    }
    startCanvasPoll();
  }
}

// ---------------------------------------------------------------- SSE
function connectSSE() {
  const es = new EventSource("/api/events");
  es.onopen = () => setStatus({ conn: "SSE 已连接" });
  es.onerror = () => setStatus({ conn: "SSE 断开，重连中…" });
  es.addEventListener("ev", (e) => {
    const ev = JSON.parse(e.data);
    const mine = !ev.task_id || (state.task && ev.task_id === state.task.id);
    if (!mine) return;
    if (ev.kind === "job.progress" && state.task) {
      // 进度：只更新这一条进度条，不整页刷新（高频事件）
      const p = ev.payload || {};
      const j = (state.jobs || []).find((x) => x.uid === p.uid);
      if (j && typeof p.progress === "number") {
        j.progress = p.progress;
        const bar = document.querySelector(`#queue-list li[data-uid="${p.uid}"] progress`);
        if (bar) bar.value = Math.round(p.progress * 100);
        if (p.node) {
          const li = document.querySelector(`#queue-list li[data-uid="${p.uid}"]`);
          const st = li && li.querySelector(".qstatus");
          if (st) {
            const pct2 = Math.round(p.progress * 100);
            st.textContent = (pct2 > 0 && pct2 < 100) ? `running ${pct2}%` : "running";
          }
        }
      }
      return;
    }
    if ((ev.kind === "job.queued" || ev.kind === "job.cancelling"
         || ev.kind === "job.failed") && state.task) {
      scheduleRefresh(120);
      if (ev.kind === "job.failed") log("sys", `失败：${ev.payload.error}`, "sys");
      return;
    }
    if (ev.kind === "artifact.added" && state.task) {
      selectTask(state.task.id).catch(() => {});
    } else if ((ev.kind === "task.opened" || ev.kind === "task.created") && ev.payload && ev.payload.task) {
      const t = ev.payload.task;
      api("/api/bootstrap").then((b) => { state.tasks = b.tasks; renderTasks(); })
        .catch(() => {});
      selectTask(t.id)
        .then(() => log("sys", `agent 已打开任务 ${t.id}（页面已跟随）`, "hl"))
        .catch(() => {});
    } else if (ev.kind === "agent.say") {
      const p = ev.payload || {};
      log("agent", p.text || "", p.level === "highlight" ? "hl" : "");
    } else if (ev.kind === "request.created") {
      log("sys", `页面提交了 ${ev.payload.request?.uid || "请求"}，等待 agent 取走…`, "sys");
    } else if (ev.kind === "request.done") {
      log("sys", `请求 ${ev.payload.uid} 已处理${ev.payload.result ? "：" + ev.payload.result : ""}`, "sys");
    } else if (ev.kind === "agent.attach") {
      refreshOwner().catch(() => {});
    } else if (ev.kind === "job.failed") {
      log("sys", `失败：${ev.payload.error}`, "sys");
      selectTask(state.task.id).catch(() => {});
    } else if (ev.kind === "job.done") {
      log("sys", `${ev.payload.id} 完成 → ${(ev.payload.artifacts || []).join(", ")}`);
    }
  });
}

function setStatus(patch) {
  if (patch.root !== undefined) $("#st-root").textContent = patch.root;
  if (patch.task !== undefined) $("#st-task").textContent = patch.task;
  if (patch.art !== undefined) $("#st-art").textContent = patch.art;
  if (patch.job !== undefined) $("#st-job").textContent = patch.job;
  if (patch.conn !== undefined) $("#st-conn").textContent = patch.conn;
}

// ---------------------------------------------------------------- wiring
// 资产视图快捷键（焦点在输入框/下拉框里时不抢键；按钮禁用时等同没按）
const ASSET_KEYS = {
  d: "#btn-unselect",     // 取消勾选
  x: "#btn-del",          // 删除勾选
  y: "#btn-prune",        // 清理其它枝干
  c: "#btn-compare",      // 对比
  l: "#btn-lock",         // 锁定/解锁
  a: "#btn-link",         // 建立/取消连线
};

function assetShortcut(e) {
  if (e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
  const t = e.target;
  const tag = String((t && t.tagName) || "").toLowerCase();
  if (tag === "input" || tag === "textarea" || tag === "select" || (t && t.isContentEditable)) return;
  if (document.querySelector(".ctx-menu") || document.querySelector("#job-prompt-pop")) return;
  if (document.querySelector("#cmp")) return;          // 对比卡开着
  const sel = ASSET_KEYS[String(e.key || "").toLowerCase()];
  if (!sel) return;
  const btn = document.querySelector(sel);
  if (!btn || btn.disabled) return;
  e.preventDefault();
  btn.click();
}

function wire() {
  restoreLayout();
  bindDrag($("#split-left"), "left");
  bindDrag($("#split-right"), "right");
  bindDrag($("#split-left-h"), "req");

  $("#task-select").addEventListener("change", (e) => {
    state.pending = null; closePendingDialog(); state.selection.clear();
    selectTask(e.target.value);
  });

  const on = (sel, fn) => { const el2 = $(sel); if (el2) el2.addEventListener("click", fn); };
  on("#btn-relayout", () => relayoutGraph());
  on("#btn-fit", () => fitGraphView());
  on("#btn-refresh-thumbs", refreshAllThumbs);
  on("#btn-refresh", () => { if (state.task) selectTask(state.task.id).catch((e) => alert(`刷新失败：${e.message}`)); });
  on("#btn-new-task", () => fsOpen("new"));
  on("#btn-open-task", () => {
    let inp = $("#task-json-file");
    if (!inp) {
      inp = document.createElement("input");
      inp.type = "file";
      inp.id = "task-json-file";
      inp.accept = ".json,application/json";
      inp.style.display = "none";
      document.body.appendChild(inp);
      inp.addEventListener("change", async () => {
        if (!inp.files.length) return;
        const fd = new FormData();
        fd.append("file", inp.files[0]);
        try {
          const d = await api("/api/tasks/open-json", { method: "POST", body: fd });
          state.tasks = (await api("/api/bootstrap")).tasks;
          renderTasks();
          await selectTask(d.task.id);
          log("sys", `已打开任务 ${d.task.id}（${d.task.root_path}）`);
        } catch (e) {
          alert(`打开失败：${e.message}（旧格式请用目录浏览器）`);
          fsOpen("open");
        } finally {
          inp.value = "";
        }
      });
    }
    inp.click();
  });

  $("#btn-check").addEventListener("click", async () => {
    const r = (await api("/api/check")).report;
    log("校对", `干净=${r.clean} · 缺文件 ${r.missing.length} · 未索引 ${r.unindexed.length}` +
        ` · 卡 running ${r.stale_jobs.length}`, "sys");
  });

  $("#gpu-pill").addEventListener("click", toggleGpuPop);
  $("#gpu-pill").addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggleGpuPop(); }
  });
  $("#gpu-pop-close").addEventListener("click", closeGpuPop);
  document.addEventListener("pointerdown", (e) => {
    const pop = $("#gpu-pop");
    if (!pop || pop.hidden) return;
    if (pop.contains(e.target) || e.target === $("#gpu-pill")) return;
    closeGpuPop();
  }, true);

  $("#btn-free").addEventListener("click", async () => {
    const d = await api("/api/comfy/free", { method: "POST" });
    log("sys", `已请求 ComfyUI 卸载模型释放显存：${JSON.stringify(d.result)}`);
    refreshComfy();
  });

  $("#btn-import").addEventListener("click", () => $("#import-file").click());
  $("#import-file").addEventListener("change", async (e) => {
    if (!e.target.files.length) return;
    try { await importFiles([...e.target.files]); }
    catch (err) { alert(`导入失败：${err.message}`); }
    e.target.value = "";
  });

  bindFileDrop();

  $("#btn-submit").addEventListener("click", () => submitRequest().catch((e) => alert(`提交失败：${e.message}`)));
  $("#btn-say").addEventListener("click", () => sendChat().catch((e) => alert(`发送失败：${e.message}`)));
  $("#btn-bind").addEventListener("click", () => copyBind().catch((e) => alert(`复制失败：${e.message}`)));
  $("#btn-reveal").addEventListener("click", () => revealTask().catch((e) => alert(`打开失败：${e.message}`)));
  $("#btn-restore").addEventListener("click", () => restoreSelected().catch((e) => alert(`还原失败：${e.message}`)));
  $("#btn-purge").addEventListener("click", () => purgeSelected().catch((e) => alert(`清空失败：${e.message}`)));
  $("#btn-purge-all").addEventListener("click", () => purgeAll().catch((e) => alert(`清空失败：${e.message}`)));
  $("#btn-del").addEventListener("click", () => startPending("delete").catch((e) => alert(`失败：${e.message}`)));
  $("#btn-prune").addEventListener("click", () => startPending("prune").catch((e) => alert(`失败：${e.message}`)));
  $("#btn-unselect").addEventListener("click", () => {
    state.selection.clear();
    state.pending = null;
    renderArtifacts();
  });
  $("#btn-link").addEventListener("click", toggleLink);

$("#btn-canvas-open").addEventListener("click", () => {
  const { pick, errors } = canvasPick();
  if (errors.length) { alert("用 Canvas 打开：\n" + errors.join("\n")); return; }
  openCanvas(pick);
});

$("#btn-up-1800").addEventListener("click", () => upscaleSelected(1800).catch((e) => alert(`放大失败：${e.message}`)));
  $("#btn-up-2400").addEventListener("click", () => upscaleSelected(2400).catch((e) => alert(`放大失败：${e.message}`)));
  $("#btn-lock").addEventListener("click", () => {
    const picked = [...state.selection].map((id) => artById(id)).filter(Boolean);
    toggleLockAssets(picked);
  });
  $("#btn-compare").addEventListener("click", () => {
    const picked = [...state.selection].map((id) => artById(id)).filter(Boolean);
    if (picked.length !== 2) { alert("选中正好两张图再点对比"); return; }
    openCompare(picked[0], picked[1]);
  });
  bindAssetsSplit();
  bindGraphPanZoom();
  document.addEventListener("dragstart", (e) => {
    // 资产图里的图片不允许被浏览器原生拖动（会拖出半透明影子、位置也不同步）
    if (e.target && e.target.closest && e.target.closest("#graph-wrap, .orow, #cmp")) e.preventDefault();
  });
  window.addEventListener("resize", () => {
    if (state.artifacts && state.artifacts.length) redrawEdges();
  });
  const savedPct = localStorage.getItem("wb-img-pct");
  if (savedPct) setVar("--img-pct", `${savedPct}%`);

  $("#chat-text").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) sendChat().catch(() => {});
  });

  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => switchTab(t.dataset.tab)));


  $("#f-denoise").addEventListener("input", (e) => {
    $("#f-denoise-out").textContent = Number(e.target.value).toFixed(2);
  });
  $("#f-denoise-auto").addEventListener("change", (e) => {
    $("#f-denoise").disabled = e.target.checked;
  });
  bindFormPersist();
  $("#btn-lora").addEventListener("click", () => {
    window.open("http://127.0.0.1:7187/loras", "_blank");
  });

  setInterval(refreshComfy, 30000);
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { closeMenu(); closePreview(); closeCompare(); fsClose(); closeJobPrompt(); closeGpuPop(); }
    else assetShortcut(e);
  });
  window.addEventListener("resize", closeMenu);
  window.addEventListener("resize", () => {
    const pop = $("#gpu-pop");
    if (pop && !pop.hidden) { positionGpuPop(); refreshGpuHistory(); }
  });
  // 页面滚动要关菜单，但菜单/提示词面板【内部】的滚动不能关 —— 否则提示词看不完
  window.addEventListener("scroll", (e) => {
    const t = e.target;
    // 事件目标是 window/document 时 contains() 不可用（不是 Node），别让它抛错把关闭逻辑跳过
    if (ctxMenu && t instanceof Node && (t === ctxMenu || ctxMenu.contains(t))) return;
    closeMenu();
  }, true);
}

wire();
window.WBRefresh = () => { if (state.task) selectTask(state.task.id).catch(() => {}); };
bootstrap().catch((e) => log("sys", `启动失败：${e.message}`));
connectSSE();
