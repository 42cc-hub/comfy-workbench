// ==UserScript==
// @name         DSH Pixiv 投稿代理
// @namespace    dsh.pixiv.local
// @version      0.6.4
// @description  从本机 DSH 任务服务读取一份投稿 JSON，一键配齐：图片、标题、说明、全部设定项、标签（可选投稿）；插画页与**小说页（含小说内挿絵上传）**都支持
// @match        https://www.pixiv.net/illustration/create*
// @match        https://www.pixiv.net/novel/upload.php*
// @grant        GM_xmlhttpRequest
// @connect      127.0.0.1
// @run-at       document-idle
// ==/UserScript==

/*
 * 一期投稿 = 一份 job.json，点一次角标按钮全部配好。
 *
 * 为什么要有这个脚本：网页 JS 读不到本地文件路径，所以图片字节由本机服务
 * （pixiv_upload_bridge.py）递过来，脚本把它们拼成**真实的 File 对象**。
 * 服务同时把每一步回执写成 JSONL，agent 读它就知道哪一项成了、哪一项要人补。
 *
 * 实测留下的硬知识（别再踩）：
 *   1) 上传两条路**都可能成**：`input.files = dt.files` + `change` 在新建页面上直接成功；
 *      派发 `dragenter/dragover/drop` 作为兜底。0.1.0 曾记录"input 不吃"——那是**判据错**
 *      （见第 2 条）造成的误判，不是路线错；两条都留，先 input 再 drop。
 *   2) 页面上的 `n/32` 是**标题**的字数计数器，不是张数。判断图片成功只能数缩略图文件名。
 *   3) `性描写` 是**选了年龄限制之后才出现**的必填项，必须排在年龄限制后面配。
 *   4) 标签输入框 = `<input placeholder="标签" maxlength="30">` —— 那个 10 是**标签数量**上限，
 *      不是 maxlength。别按可见性筛（0 宽是常态），**也别把 textarea 放进候选**：
 *      0.4.0 因为给"紧跟在标题后面的控件"最高权重，而实际顺序是「标题 → 简介 → 标签」，
 *      结果标签被整串写进了**简介框**。addTag 里有护栏：抓到标题/简介框直接拒绝写入。
 *   5) 标签的"已加"判定**不能看 innerText**：标签框里有个镜像元素会同步刚敲进输入框的字，
 *      0.4.1 因此把 7 个标签全报成"已加"（实际一个都没进）。只认 `n/10` 计数器，且加完复核一次。
 *   6) 合成 keydown **不会产生字符插入** —— 空格提交多半是控件在 onChange 里看到"尾随空格"才触发的，
 *      所以要直接把空格并进值里（见 space-char 策略），光按空格没有用。
 *   7) 「定时投稿」是 pixiv Premium 功能，本账号用不上，脚本不处理（页面上也没有对应的 input）。
 *
 * 小说页（`/novel/upload.php`，2026-09-27 摸清；对照 `experiments/toilet_care/novel/`）
 *
 *   8) 结构：标题 `input[placeholder="标题"]`、正文 `textarea[aria-label="正文"]`（纯文本＋记法）、
 *      说明 `textarea[placeholder="添加说明文"]`、标签框是那个 **`input[type=text][style*="width: 4px"]`**
 *      的隐形输入（和插画页一样：写值 + 回车提交，计数只认 `n/10`）。
 *   9) 挿絵＝正文里的 **`[uploadedimage:ID]`** 纯文本标签（另有 `[pixivimage:作品ID]` 可引用已投稿作品）。
 *      上传路径：工具栏 `pixiv-icon[name="24/AddImage"]` → 菜单「通过上传添加插画」→ 弹窗里
 *      `.charcoal-modal-dialog input[type=file][multiple]`。**不要点这个 input**（会弹系统文件框），
 *      直接把 File 塞进 `.files` 再派发 change 就不会弹框；然后点「同意并上传」。
 *      接口实测为 `POST /ajax/novel/text/embedded_image/upload`（FormData 字段 `imageFile`，
 *      响应 `{error:false,body:{novelImageId:"25797343"}}`）。
 *      ⚠️ 一次多张时 token 虽是按文件顺序插入（Promise.all 保序），但**先完成先发号**，
 *      所以 0.6.0 选择**逐张上传**：每轮 diff 出新 token，映射由构造保证，不依赖任何顺序假设。
 *      ⚠️ 限制：单张 ≤8MB、≤4096×4096、一篇最多 30 张。
 *  10) **「投稿」按钮的启用条件**（从页面 JS 模块 77342 逆出来的，别再瞎试：
 *      `formValid = n && o && r && l && s && c && d`）：
 *        r = **AI生成作品必须显式选「是/否」**（新建作品时 Undefined ⇒ 投稿永远禁用）← 最常踩
 *        n = 勾了「原创作品」又是单篇时，**必须选 genre**（不勾原创就无所谓）
 *        o = 年龄限制已选（0 全年龄 / 1 R-18 / 2 R-18G）
 *        s = 正文非空、c = 标签 ≥1、d = reCAPTCHA 就绪、l = 描写内容可空
 *      日志式自查：拿按钮的 React fiber 找带 `formValid` 的 props 就能读真假。
 *  11) 选 **R-18 会被页面自动加一个 `R-18` 标签**（占一个标签位，所以自定义标签留 9 个以内）。
 *      小说页**没有**插画页那个「性描写」必填项（只有「描写内容」标题组，无输入框）。
 *  12) ⚠️ **角标别放右下角**：它 380px 宽，会正好压住 pixiv 的「投稿」按钮
 *      （2026-09-27 真事：用户自己点不到投稿，只能让 agent 用 DOM click 绕过）。
 *      现在放左下角，并且整块 `pointer-events:none`（只有执行按钮是 auto）——
 *      即使再压住什么，点击也能穿过去。
 *  13) 脚本自己的 `btn.click()` 是 DOM 直接派发，**不受遮挡影响**；但人手动点会。
 *      所以投稿前先 `scrollIntoView` 再点，两条路都留。
 *
 * 刻意不做自动轮询：只在按下角标按钮时执行一次，否则在别的投稿页会误跑旧任务。
 */
(function () {
  'use strict';

  const PORTS = [8790, 8791, 8792];
  const BADGE_MARK = { info: '·', ok: '✓', warn: '!', error: '×' };
  // 脚本自带版本：Tampermonkey 缓存旧版时，回执里会显示旧版本号 → 一眼看出"以为更新了其实没更"
  const SCRIPT_VERSION = (typeof GM_info !== 'undefined' && GM_info && GM_info.script
    && GM_info.script.version) || 'unknown';

  let BASE = null;
  let lastJobId = null;
  let running = false;
  let badgeEl = null;
  let badgeLines = [];

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  // ---------------------------------------------------------------- transport

  function mimeOf(name) {
  // 投稿图现在默认是 JPG：File 的 MIME 必须跟着扩展名走，否则 pixiv 那边按 PNG 解析会失败
  const m = /\.([a-z0-9]+)$/i.exec(String(name || ""));
  const ext = m ? m[1].toLowerCase() : "";
  const table = { jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png",
                  webp: "image/webp", gif: "image/gif" };
  return table[ext] || "image/png";
}

function gm(method, url, opts = {}) {
    return new Promise((resolve, reject) => {
      GM_xmlhttpRequest({
        method,
        url,
        responseType: opts.responseType || 'text',
        data: opts.data,
        headers: opts.headers,
        timeout: 20000,
        onload: (r) => (r.status >= 200 && r.status < 300
          ? resolve(r.response)
          : reject(new Error(`${method} ${url} → HTTP ${r.status}`))),
        onerror: () => reject(new Error(`${method} ${url} → 网络错误`)),
        ontimeout: () => reject(new Error(`${method} ${url} → 超时`)),
      });
    });
  }

  async function discover() {
    if (BASE) return BASE;
    for (const port of PORTS) {
      try {
        const t = await gm('GET', `http://127.0.0.1:${port}/ping`);
        if (String(t).trim() === 'dsh-pixiv-bridge') {
          BASE = `http://127.0.0.1:${port}`;
          return BASE;
        }
      } catch (e) { /* 端口没开就试下一个 */ }
    }
    return null;
  }

  function sendReport(level, message, extra) {
    badge(level, message);
    console.log(`[dsh-pixiv] ${level}: ${message}`, extra ?? '');
    if (!BASE) return;
    gm('POST', `${BASE}/report`, {
      data: JSON.stringify({ job: lastJobId, level, message, extra, ts: Date.now() }),
      headers: { 'Content-Type': 'application/json' },
    }).catch(() => {});
  }

  // ------------------------------------------------------------------ badge

  function mountBadge() {
    if (badgeEl || !document.body) return;
    badgeEl = document.createElement('div');
    badgeEl.style.cssText = [
      // ⚠️ 放**左下角**：原先在右下角（right:12px）会盖住 pixiv 的「投稿」按钮 ——
      //    2026-09-27 用户就是这样点不到投稿的（视口 1366 宽时角标横跨 x≈974-1354，
      //    而投稿按钮在 x≈943-1019）。角标再小也可能压住，所以位置挪开。
      'position:fixed', 'left:12px', 'bottom:12px', 'z-index:2147483647',
      // 兜底：整块默认**不吃鼠标事件**（真压住了也能点穿到下面的按钮），
      // 只有那个执行按钮显式 pointer-events:auto，保证还能点它。
      'pointer-events:none',
      'font:12px/1.5 ui-monospace,Consolas,monospace', 'color:#e6edf7',
      'background:rgba(16,22,32,.94)', 'border:1px solid #2c3a4f', 'border-radius:8px',
      'padding:8px 10px', 'max-width:380px', 'white-space:pre-wrap',
      'box-shadow:0 6px 24px rgba(0,0,0,.4)',
    ].join(';');

    const log = document.createElement('div');
    log.id = 'dsh-pixiv-log';
    log.textContent = 'DSH 投稿代理已就绪';

    const run = document.createElement('button');
    run.textContent = '拉取任务并执行';
    run.style.cssText = 'display:block;width:100%;margin-top:6px;padding:4px;cursor:pointer;'
      + 'background:#1f6feb;color:#fff;border:0;border-radius:5px;font:inherit;pointer-events:auto';
    run.onclick = () => runOnce(true);

    badgeEl.appendChild(log);
    badgeEl.appendChild(run);
    document.body.appendChild(badgeEl);
  }

  function badge(level, message) {
    mountBadge();
    const log = document.getElementById('dsh-pixiv-log');
    if (!log) return;
    badgeLines.push(`${BADGE_MARK[level] || '·'} ${message}`);
    badgeLines = badgeLines.slice(-16);
    log.textContent = badgeLines.join('\n');
  }

  // ------------------------------------------------------------ dom helpers

  function bodyText() {
    return document.body ? document.body.innerText : '';
  }

  function isVisible(el) {
    if (!el || !el.getBoundingClientRect) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  // React 的 value tracker 只认**原型 setter**（直接 el.value= 会被它忽略）
  function setNativeValue(el, value) {
    const proto = el instanceof HTMLTextAreaElement
      ? HTMLTextAreaElement.prototype
      : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value);
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function reactProps(el) {
    const key = Object.keys(el).find((k) => k.startsWith('__reactProps$'));
    return key ? el[key] : null;
  }

  function findButtonByText(text) {
    return [...document.querySelectorAll('button')]
      .filter((b) => b.textContent.trim() === text && isVisible(b));
  }

  function findTitleInput() {
    return [...document.querySelectorAll('input')].find((i) => {
      const type = (i.getAttribute('type') || 'text').toLowerCase();
      if (!['text', ''].includes(type)) return false;
      if ((i.placeholder || '').includes('搜索')) return false;   // 站点头部搜索框
      return isVisible(i);
    });
  }

  function findDescriptionArea() {
    return [...document.querySelectorAll('textarea')].find(isVisible);
  }

  // ------------------------------------------------------------------ images

  // 坑：页面上那个 "n/32" 是**标题**的字数计数器。张数只能数缩略图旁的文件名。
  function uploadedCount() {
    const names = [...document.querySelectorAll('button, a, div, span')]
      .filter((el) => el.children.length === 0)
      .map((el) => el.textContent.trim())
      .filter((t) => /\.(png|jpe?g|gif|webp)$/i.test(t));
    const uniq = new Set(names.map((n) => n.toLowerCase()));
    if (uniq.size > 0) return uniq.size;
    const m = bodyText().match(/(\d+)\s*張/);
    return m ? Number(m[1]) : 0;
  }

  async function buildFiles(job) {
    const out = [];
    for (const f of job.files || []) {
      const buf = await gm('GET', `${BASE}/file?name=${encodeURIComponent(f.name)}`,
        { responseType: 'arraybuffer' });
      if (!buf || buf.byteLength === 0) throw new Error(`${f.name} 取到 0 字节`);
      out.push(new File([buf], f.filename || f.name, { type: f.type || mimeOf(f.name) }));
    }
    return out;
  }

  function toDataTransfer(files) {
    const dt = new DataTransfer();
    for (const f of files) dt.items.add(f);
    return dt;
  }

  function uploadViaInput(files) {
    const input = document.querySelector('input[type=file]');
    if (!input) return false;
    input.files = toDataTransfer(files).files;
    input.dispatchEvent(new Event('change', { bubbles: true }));
    return true;
  }

  // 手动拖放走的就是这三个事件。React 在 #root 上挂监听，派发到 body 不会向下传播，
  // 所以从「添加图片」按钮往上找祖先当靶子。
  function uploadViaDrop(files) {
    const dt = toDataTransfer(files);
    const targets = [];
    const btn = findButtonByText('添加图片')[0];
    for (let el = btn, i = 0; el && i < 4; i++, el = el.parentElement) targets.push(el);
    const root = document.querySelector('#root');
    if (root) targets.push(root);
    for (const t of targets) {
      for (const type of ['dragenter', 'dragover', 'drop']) {
        t.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt }));
      }
    }
    return targets.length;
  }

  async function waitForCount(want, timeoutMs) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      if (uploadedCount() >= want) return true;
      await sleep(400);
    }
    return false;
  }

  // ---------------------------------------------------------------- settings

  // 短文案（`是`/`否`/`无`）在页面上会撞车，所以先在**所属区块**里找，再退到全页
  function sectionFor(headingText) {
    const hits = [...document.querySelectorAll('div, section, fieldset, li')]
      .filter((el) => el.textContent && el.textContent.includes(headingText));
    hits.sort((a, b) => a.textContent.length - b.textContent.length);
    return hits[0] || null;
  }

  /*
   * 一个选项的文案可能来自好几个地方：`aria-label`、`title`、`<label for>`、外层 `<label>`、
   * 或者相邻的一两层容器。只认 `<label>` 会漏 —— pixiv 各处设定项的文案来源并不统一。
   * 于是把所有来源都收进来当"候选文案"。
   */
  function descriptorsFor(input) {
    const out = [];
    const push = (s) => {
      const t = (s || '').replace(/\s+/g, ' ').trim();
      if (t && !out.includes(t)) out.push(t);
    };
    push(input.getAttribute('aria-label'));
    push(input.getAttribute('title'));
    if (input.id) {
      const l = document.querySelector(`label[for="${CSS.escape(input.id)}"]`);
      if (l) push(l.innerText);
    }
    const wrap = input.closest('label');
    if (wrap) push(wrap.innerText);
    let p = input.parentElement;
    for (let i = 0; i < 2 && p; i++, p = p.parentElement) {
      const t = (p.innerText || '').replace(/\s+/g, ' ').trim();
      if (t && t.length <= 80) push(t);   // 更长的多半是把整个区块包住的大容器，忽略
    }
    return out;
  }

  function findOption(label, scopeHeading) {
    const scopes = [];
    if (scopeHeading) {
      const s = sectionFor(scopeHeading);
      if (s) scopes.push(s);
    }
    scopes.push(document);
    for (const scope of scopes) {
      const rows = [...scope.querySelectorAll('input[type=radio], input[type=checkbox]')]
        .map((input) => ({ input, texts: descriptorsFor(input) }));
      // 1) 任一来源**精确**等于文案
      const exact = rows.find((r) => r.texts.some((t) => t === label));
      if (exact) return exact.input;
      // 2) 退一步做包含匹配，取"文案最短"的那个，避免命中包住整个区块的容器
      const partial = rows
        .map((r) => ({
          r,
          t: r.texts.filter((t) => t.includes(label)).sort((a, b) => a.length - b.length)[0],
        }))
        .filter((x) => x.t)
        .sort((a, b) => a.t.length - b.t.length)[0];
      if (partial) return partial.r.input;
    }
    return null;
  }

  function readOption(label, scopeHeading) {
    const el = findOption(label, scopeHeading);
    return el ? el.checked : null;
  }

  // 复选框必须**先读状态再决定点不点**：对已勾选的再点一下会取消勾选。
  function setOption(label, want, scopeHeading) {
    const el = findOption(label, scopeHeading);
    if (!el) return { ok: false, state: null, why: '页面上找不到这个选项' };
    if (el.checked === want) return { ok: true, state: el.checked, why: '本来就是这个状态' };
    el.click();
    const state = el.checked;
    return { ok: state === want, state, why: state === want ? '已点击' : '点击后状态不符' };
  }

  /*
   * job.json 里 settings 的值是"人写的"（`r18` / `public` / `true`），页面要的是
   * radio 的 `value`（0/1/2…）或可见文案（是/否、全年龄/R-18）。这里做一次翻译。
   */
  function settingsPlan(settings) {
    const s = settings || {};
    const low = (v) => String(v === undefined || v === null ? '' : v).toLowerCase();
    const truthy = (v) => v === true || low(v) === 'true' || low(v) === '是';
    const plan = [];
    if (s.ageLimit !== undefined) {
      const table = {
        r18: ['1', ['R-18']], 'r-18': ['1', ['R-18']], '18': ['1', ['R-18']],
        r18g: ['2', ['R-18G']], 'r-18g': ['2', ['R-18G']],
        all: ['0', ['全年龄']], '全年龄': ['0', ['全年龄']], none: ['0', ['全年龄']],
      };
      const row = table[low(s.ageLimit)] || ['0', ['全年龄']];
      plan.push({ group: 'ageLimit', heading: '年龄限制', values: [row[0]], labels: row[1], critical: true });
    }
    if (s.sexualContent !== undefined) {
      plan.push({ group: 'sexualContent', heading: '性描写',
        values: [], labels: truthy(s.sexualContent) ? ['是', '有'] : ['否', '无'], critical: true });
    }
    if (s.aiGenerated !== undefined) {
      plan.push({ group: 'aiGenerated', heading: 'AI生成作品',
        values: truthy(s.aiGenerated) ? ['2'] : ['1'],
        labels: truthy(s.aiGenerated) ? ['是', '使用'] : ['否', '不使用'], critical: true });
    }
    if (s.visibility !== undefined) {
      const table = {
        public: ['0', ['所有人', '公开']], all: ['0', ['所有人', '公开']],
        login: ['1', ['仅登录用户可见']], '仅登录用户可见': ['1', ['仅登录用户可见']],
        mypixiv: ['3', ['仅限好P友']], private: ['4', ['不公开', '非公开']],
      };
      const row = table[low(s.visibility)] || ['0', ['所有人', '公开']];
      plan.push({ group: 'visibility', heading: '公开范围', values: [row[0]], labels: row[1], critical: false });
    }
    if (s.comments !== undefined) {
      plan.push({ group: 'comments', heading: '作品评论功能',
        values: truthy(s.comments) ? ['0'] : ['1'],
        labels: truthy(s.comments) ? ['是', '开启'] : ['否', '关闭'], critical: false });
    }
    return plan;
  }

  /*
   * 选项定位：先用 radio 的 `value` 找（和小说页同款方案，最稳）；
   * 找不到再退回文案匹配（descriptorsFor）。返回 {ok,state,why}。
   */
  function setRadioSmart(heading, values, labels, want) {
    const hits = [...document.querySelectorAll('div,fieldset')]
      .filter((e) => (e.textContent || '').includes(heading))
      .filter((e) => [...e.querySelectorAll('input[type=radio]')].some((r) => values.includes(r.value)));
    hits.sort((a, b) => a.textContent.length - b.textContent.length);
    let el = null;
    if (hits.length) {
      el = [...hits[0].querySelectorAll('input[type=radio]')].find((r) => values.includes(r.value));
    }
    if (!el) {
      const scope = sectionFor(heading) || document;
      const rows = [...scope.querySelectorAll('input[type=radio], input[type=checkbox]')]
        .map((input) => ({ input, texts: descriptorsFor(input) }));
      const hit = rows.find((r) => r.texts.some((t) => labels.includes(t)))
        || rows.find((r) => r.texts.some((t) => labels.some((lb) => t.includes(lb))));
      el = hit ? hit.input : null;
    }
    if (!el) {
      return { ok: false, state: null,
        why: `区块「${heading}」里找不到 value=${values.join('/') || '-'} 或文案 ${labels.join('/')} 的选项` };
    }
    if (el.checked === want) return { ok: true, state: true, why: '本来就是这个状态' };
    el.click();
    return { ok: el.checked === want, state: el.checked, why: el.checked === want ? '已点击' : '点击后状态不符' };
  }

  async function applySettings(settings, results, fail) {
    const failures = fail || { failed: [], critical: [] };
    for (const item of settingsPlan(settings)) {
      const r = setRadioSmart(item.heading, item.values, item.labels, true);
      await sleep(400);   // 选「年龄限制」会动态插入「性描写」区块
      results.push([item.heading, item.labels[0] || item.values[0] || true, r.state, r.why]);
      if (!r.ok) {
        failures.failed.push(item.heading);
        if (item.critical) failures.critical.push(item.heading);
      }
      sendReport(r.ok ? 'ok' : (item.critical ? 'error' : 'warn'),
        r.ok ? `设定「${item.heading}」已设置（${r.why}）`
             : `设定「${item.heading}」失败：${r.why}${item.critical ? '（关键项）' : ''}`);
    }
    for (const [key, label, scope] of [
      ['allowBookmark', '允许他人将自己的作品添加至珍藏册', '珍藏册'],
      ['original', '原创作品', '原创作品'],
    ]) {
      if (settings[key] === undefined) { results.push([label, 'skip', null, '未指定']); continue; }
      const want = settings[key] === true;
      const r = setOption(label, want, scope);
      await sleep(250);
      results.push([label, want, r.state, r.why]);
      sendReport(r.ok ? 'ok' : 'warn',
        r.ok ? `复选「${label}」= ${want}（${r.why}）` : `复选「${label}」= ${want} 失败：${r.why}`);
    }
    // 「定时投稿」不处理：它是 pixiv Premium 功能，本账号用不上（页面上也没有可点的 input）。
    if (failures.critical.length) {
      sendReport('error',
        `⚠ 本次投稿有 ${failures.critical.length} 项关键设定未生效：${failures.critical.join('、')}`
        + ' —— 不要直接投稿，先在页面上手动确认');
    }
    // 汇总一行，事后不看截图也能核对（设定项不会写进 job.json，回执就是唯一证据）
    // 复选项的"生效"= 实际状态等于目标（want=false 时 state=false 是正确的，别当成失败）
    const describe = ([heading, want, state, why]) => {
      if (want === 'skip') return `${heading}=未指定`;
      if (state === null || state === undefined) return `${heading}=未找到`;
      if (typeof want === 'boolean') {
        return `${heading}=${state === want ? (want ? '是' : '否') : `✗未生效(实际=${state ? '是' : '否'})`}`;
      }
      return `${heading}=${state ? String(want == null ? '' : want) : `✗未生效(${why})`}`;
    };
    const failedCount = results.filter((row) => {
      const [, want, state] = row;
      if (want === 'skip') return false;
      if (state === null || state === undefined) return true;
      if (typeof want === 'boolean') return state !== want;
      return !state;
    }).length;
    sendReport(failures.critical.length ? 'error' : 'ok',
      `设定项汇总（${results.length - failedCount}/${results.length} 生效）：`
      + results.map(describe).join(' · '));
    return failures;
  }

  // -------------------------------------------------------------------- tags

  function tagCount() {
    const m = bodyText().match(/(\d+)\s*\/\s*10/);
    return m ? Number(m[1]) : -1;
  }

  function hasCounterNearby(el) {
    let p = el;
    for (let i = 0; i < 5 && p; i++, p = p.parentElement) {
      if (/\/\s*10/.test(p.innerText || '')) return true;
    }
    return false;
  }

  function inputDescriptor(el) {
    return [el.id, el.getAttribute('name'), el.getAttribute('role'),
      el.getAttribute('placeholder'), el.getAttribute('aria-label'),
      el.getAttribute('maxlength')].filter(Boolean).join(' ').toLowerCase();
  }

  /*
   * 标签输入框的真实结构（2026-09-17 由用户贴出的 HTML 确认）：
   *   <label>…<input type="text" maxlength="30" placeholder="标签">…<span>0</span>/10</label>
   * 所以第一优先就是 **placeholder 等于「标签」的 input**（`maxlength` 是 30，
   * 那个 10 是**标签数量**上限，不是 maxlength —— 早先按 maxlength=10 猜是错的）。
   *
   * 退路打分制**只认 input**：0.4.0 把 textarea 也放进候选，并且给"紧跟在标题后面的控件"
   * 最高权重，结果**简介框**（标题 → 简介 → 标签，简介夹在中间）拿了最高分，
   * 标签被整串写进了简介里 —— 真实事故，别再犯。
   */
  function findTagInput() {
    const exact = [...document.querySelectorAll('input')].find((el) => {
      const ph = (el.getAttribute('placeholder') || '').trim();
      return ph === '标签' || ph === 'タグ' || ph.toLowerCase() === 'tag';
    });
    if (exact) return exact;
    const ranked = tagInputRanked();
    return ranked.length && ranked[0].score > 0 ? ranked[0].el : null;
  }

  function tagInputRanked() {
    const all = [...document.querySelectorAll('input')];      // 只认 input，多行框不是标签框
    const title = findTitleInput();
    const titleIdx = title ? all.indexOf(title) : -1;
    return all
      .filter((el) => {
        if (el === title) return false;
        if (!['text', ''].includes((el.getAttribute('type') || 'text').toLowerCase())) return false;
        if ((el.getAttribute('placeholder') || '').includes('搜索')) return false;
        return true;
      })
      .map((el) => {
        const desc = inputDescriptor(el);
        const idx = all.indexOf(el);
        let score = 0;
        if (/标签|タグ|tag/.test(desc)) score += 10;
        if (/combobox/.test(desc)) score += 4;
        if (titleIdx >= 0 && idx > titleIdx) score += 5;       // 标题之后的 input，越近越像
        if (hasCounterNearby(el)) score += 3;
        if (!isVisible(el)) score += 1;    // 0 宽是这个控件的正常状态，不是排除理由
        return { el, score, desc, vis: isVisible(el), idx };
      })
      .sort((a, b) => b.score - a.score || a.idx - b.idx);
  }

  // 抓不到时把现场 dump 进回执，下一次就知道该按什么特征抓（别再瞎猜选择器）
  function tagInputDiagnostics() {
    const ranked = tagInputRanked();
    const list = ranked.length ? ranked : [...document.querySelectorAll('input, textarea')]
      .map((el) => ({ el, score: -1, desc: inputDescriptor(el), vis: isVisible(el) }));
    return list.slice(0, 10).map((r) => ({
      tag: r.el.tagName,
      type: r.el.getAttribute('type'),
      score: r.score,
      desc: r.desc,
      vis: r.vis,
      w: Math.round(r.el.getBoundingClientRect().width),
      near10: hasCounterNearby(r.el),
      outer: r.el.outerHTML.slice(0, 110),
    }));
  }

  /*
   * 读出「已加标签区」的文字。用含 n/10 计数器的那个最近祖先当边界
   * （实际结构里计数器与已加标签都在标签框外层那个 <label> 内）；
   * 不能拿 document.body.innerText 判断——推荐标签列表里也有同一个词，会永远误判成"已加"。
   */
  function chipsText() {
    const input = findTagInput();
    if (!input) return '';
    const label = input.closest('label');
    if (label && /\/\s*10/.test(label.innerText || '')) return label.innerText;
    let el = input.parentElement;
    for (let i = 0; i < 4 && el; i++, el = el.parentElement) {
      const t = el.innerText || '';
      if (/\/\s*10/.test(t)) return t;
    }
    return '';
  }

  // 幂等的关键：已经加过的标签直接跳过，重跑不会把已加的标签再点一次
  function hasTag(tag) {
    return chipsText().includes(tag);
  }

  function fireKey(input, key) {
    const code = key === ' ' ? 'Space' : key;
    const kc = key === ' ' ? 32 : (key === 'Enter' ? 13 : 0);
    for (const type of ['keydown', 'keypress', 'keyup']) {
      input.dispatchEvent(new KeyboardEvent(type, {
        key, code, keyCode: kc, which: kc, bubbles: true, cancelable: true,
      }));
    }
  }

  function firePaste(input, text) {
    const dt = new DataTransfer();
    dt.setData('text/plain', text);
    input.dispatchEvent(new ClipboardEvent('paste', {
      clipboardData: dt, bubbles: true, cancelable: true,
    }));
  }

  /*
   * 候选列表里的条目长这样：`髪飾り 4793 件`。点它是 React 自己的 onClick，
   * 比合成键盘事件可靠，所以在键盘路线之前先试它。
   * 用「以该标签开头 **且** 带 N 件」双重条件，避免误点到推荐标签或别的列表项。
   */
  function clickSuggestion(tag) {
    const items = [...document.querySelectorAll('li, [role=option]')]
      .filter((el) => isVisible(el))
      .filter((el) => {
        const t = el.textContent.replace(/\s+/g, ' ').trim();
        return t.startsWith(tag) && /\d+\s*件/.test(t);
      })
      .sort((a, b) => a.textContent.length - b.textContent.length);
    if (!items.length) return false;
    items[0].click();
    return true;
  }

  /*
   * 兜底诊断：从 React fiber 上找"字符串数组"——标签列表多半就长这样。
   * 找不到输入框、或所有注入策略都失效时，把现场发回给 agent 定方案。
   */
  function fiberTagCandidates(input) {
    const key = Object.keys(input).find((k) => k.startsWith('__reactFiber$'));
    let fiber = key ? input[key] : null;
    const out = [];
    for (let depth = 0; fiber && depth < 25 && out.length < 8; depth++, fiber = fiber.return) {
      for (const [where, bag] of [['props', fiber.memoizedProps], ['state', fiber.memoizedState]]) {
        if (!bag || typeof bag !== 'object') continue;
        for (const [k, v] of Object.entries(bag)) {
          if (Array.isArray(v) && v.length <= 12 && v.every((x) => typeof x === 'string')) {
            out.push({
              depth,
              component: typeof fiber.type === 'function' ? (fiber.type.name || 'fn') : String(fiber.type),
              where, key: k, value: v,
            });
          }
        }
      }
    }
    return out;
  }

  // 标签区现场（HTML + fiber 候选），只在需要定方案时发一次
  function tagScene() {
    const input = findTagInput();
    const label = input ? input.closest('label') : null;
    return {
      counter: tagCount(),
      chipsText: chipsText().replace(/\s+/g, ' ').slice(0, 200),
      tagBlockHTML: label ? label.outerHTML.replace(/\s+/g, ' ').slice(0, 1100) : '(no label)',
      fiberTags: input ? fiberTagCandidates(input) : [],
    };
  }

  /*
   * 标签是唯一没办法离线验证的一环：页内派发的事件一样 isTrusted=false。
   * 所以按「候选点击 → 空格 → 回车 → 粘贴 → 失焦 → 直接调 React 处理器」依次试，
   * 每条路**只认 n/10 计数器**：标签框里还有个镜像元素会把刚敲的字也算进 innerText，
   * 0.4.1 就是因为拿 innerText 当判据，报了一串"已加"的假阳性（实际一个都没进）。
   * 加完还要等 900ms 复核一次，防止"加进去又被撤掉"也记成成功。
   */
  async function addTag(tag) {
    const input = findTagInput();
    if (!input) return { ok: false, why: '找不到标签输入框' };
    // 护栏：定位错了宁可报错，也不许把标签写进标题/简介框（0.4.0 真出过这个事故）
    if (input === findTitleInput() || input === findDescriptionArea()) {
      return { ok: false, why: '定位到了标题/简介框，已拒绝写入（标签框没找到）' };
    }
    const before = tagCount();
    const committed = async () => {
      await sleep(350);
      if (tagCount() <= before) return false;
      await sleep(900);
      return tagCount() > before;
    };

    const attempts = [
      ['suggestion-click', async () => {
        input.focus(); setNativeValue(input, tag); await sleep(350);
        return clickSuggestion(tag);
      }],
      /*
       * 手柄打是"文字 + 空格"一起进 onChange 的：浏览器把空格**插进输入框**，
       * 控件的 onChange 看到尾随空格 → 剥离并提交。
       * 合成 keydown **不会产生字符插入**，所以光按空格永远没用 —— 这里直接把空格
       * 并进值里，再补一次 beforeinput/input，模拟真实插入。
       */
      ['space-char', async () => {
        input.focus();
        setNativeValue(input, tag);
        await sleep(200);
        input.dispatchEvent(new InputEvent('beforeinput', {
          inputType: 'insertText', data: ' ', bubbles: true, cancelable: true,
        }));
        setNativeValue(input, `${tag} `);
        await sleep(150);
        fireKey(input, ' ');
        return true;
      }],
      ['space', async () => {
        input.focus(); setNativeValue(input, tag); await sleep(150);
        fireKey(input, ' '); return true;
      }],
      ['enter', async () => {
        input.focus(); setNativeValue(input, tag); await sleep(350);
        fireKey(input, 'Enter'); return true;
      }],
      ['paste', async () => {
        input.focus(); setNativeValue(input, ''); await sleep(100);
        firePaste(input, tag); return true;
      }],
      ['blur', async () => {
        input.focus(); setNativeValue(input, tag); await sleep(200);
        input.blur();
        input.dispatchEvent(new FocusEvent('focusout', { bubbles: true }));
        return true;
      }],
      ['react-props', async () => {
        const props = reactProps(input);
        if (!props) return false;
        setNativeValue(input, tag);
        if (typeof props.onKeyDown === 'function') {
          props.onKeyDown({
            key: ' ', code: 'Space', keyCode: 32, which: 32,
            target: input, currentTarget: input,
            preventDefault() {}, stopPropagation() {}, nativeEvent: {},
          });
        }
        if (typeof props.onChange === 'function') {
          props.onChange({ target: input, currentTarget: input, nativeEvent: {} });
        }
        return true;
      }],
    ];

    const tried = [];
    for (const [name, run] of attempts) {
      let fired = false;
      try { fired = await run(); } catch (e) { tried.push(`${name}(异常)`); continue; }
      if (!fired) { tried.push(`${name}(无候选)`); continue; }
      if (await committed()) return { ok: true, strategy: name };
      tried.push(name);
      setNativeValue(input, '');
      await sleep(150);
    }
    return { ok: false, why: `${tried.join('/')} 都没让计数上涨（${before}→${tagCount()}）` };
  }

  // 有些实现支持一次粘贴一串（逗号/换行分隔）。同样只认计数器，不碰 innerText。
  async function bulkPaste(tags) {
    const input = findTagInput();
    if (!input) return 0;
    const before = tagCount();
    input.focus();
    firePaste(input, tags.join(', '));
    await sleep(700);
    return Math.max(0, tagCount() - before);
  }

  // -------------------------------------------------------------------- main

  async function applyJob(job) {
    const want = (job.files || []).length;

    // 1) 图片（幂等：页面上张数够了就跳过，重跑不会把图叠成两份）
    const have = uploadedCount();
    if (job.skipUpload === true || have >= want) {
      sendReport('info', `跳过上传（页面上已有 ${have} 张，任务要 ${want} 张）`);
    } else {
      const files = await buildFiles(job);
      sendReport('info', `已取到 ${files.length} 个文件（${files.map((f) => f.name).join(', ')}）`);
      let route = 'input.files+change';
      uploadViaInput(files);
      let ok = await waitForCount(want, 5000);
      if (!ok) {
        sendReport('warn', 'input 路线没吃进去，改派发 drop 事件');
        route = 'drop';
        uploadViaDrop(files);
        ok = await waitForCount(want, 12000);
      }
      if (!ok) {
        sendReport('error', `图片没上传成功（数到 ${uploadedCount()}/${want} 张缩略图）—— 停下来等你处理`);
        return { uploaded: false };
      }
      sendReport('ok', `图片已加入（${uploadedCount()} 张缩略图）［${route} 路线］`);
    }

    // 2) 标题 / 说明
    let description = job.description || '';
    if (job.descriptionFile) {
      description = await gm('GET', `${BASE}/text?name=${encodeURIComponent(job.descriptionFile)}`);
    }
    // 空说明（留白、0 字节）时 /text 会返回 undefined ⇒ 不兜底的话下面 description.length 抛
    // "Cannot read properties of undefined (reading 'length')"，且崩在标签之后的收尾处（2026-09-23 实遇）
    description = description || '';
    if (job.title) {
      const el = findTitleInput();
      if (el) { el.focus(); setNativeValue(el, job.title); sendReport('ok', `标题已填（${job.title.length} 字）`); }
      else sendReport('warn', '没找到标题输入框');
    }
    if (description) {
      const el = findDescriptionArea();
      if (el) { el.focus(); setNativeValue(el, description); sendReport('ok', `说明已填（${description.length} 字）`); }
      else sendReport('warn', '没找到说明输入框');
    }

    // 3) 设定项。顺序要紧：年龄限制会动态插入「性描写」，所以每一步之间留时间让 DOM 稳定。
    const settingResults = [];
    let settingsFailures = { failed: [], critical: [] };
    if (job.settings) settingsFailures = await applySettings(job.settings, settingResults);

    // 4) 标签。三种来源统一走「已存在就跳过」，所以整份任务可以反复重跑
    const tagResults = { recommended: [], custom: [], strategy: null };
    const recommended = (job.tags && job.tags.recommended) || job.recommendedTags || [];
    const custom = (job.tags && job.tags.custom) || job.customTags || [];

    for (const tag of recommended) {
      if (hasTag(tag)) {
        tagResults.recommended.push({ tag, ok: true, why: '已存在，跳过' });
        continue;
      }
      // pixiv 的推荐列表只是快捷方式：列表里没有不代表加不进去 —— 输入文本再敲空格同样能提交
      let ok = clickRecommendedTag(tag);
      let why = ok ? '点了推荐按钮' : '';
      if (!ok) {
        const typed = await addTag(tag);
        ok = typed.ok;
        why = ok ? `推荐列表没有，改用输入+空格（${typed.strategy} 路线）`
                 : `推荐列表没有，输入也失败：${typed.why}`;
      }
      tagResults.recommended.push({ tag, ok, why });
      sendReport(ok ? 'ok' : 'warn', ok ? `标签已加：${tag}（${why}）` : `标签加不进去：${tag} —— ${why}`);
      await sleep(400);
    }

    // 抓不到输入框时先把现场 dump 回去，别只留一句"找不到"
    if (custom.length && !findTagInput()) {
      sendReport('warn', '抓不到标签输入框——把页面上的输入控件现场发回去',
        { diagnostics: tagInputDiagnostics() });
    }

    /*
     * 自定义标签**不做"已存在就跳过"**：`hasTag` 靠 innerText，而标签框里那个镜像元素
     * 会把刚敲进输入框的字也算进去，于是"看起来已加"其实没加（0.4.1 实录，7 个标签全漏）。
     * 重复添加由 pixiv 自己忽略，宁可多试一次也不要漏。
     */
    const pending = custom.slice();
    if (pending.length) {
      const gained = await bulkPaste(pending);
      if (gained > 0) {
        tagResults.strategy = 'bulk-paste';
        sendReport('ok', `整串粘贴生效：一次加进 ${gained} 个标签`);
      }
      for (const tag of pending) {
        const r = await addTag(tag);
        tagResults.custom.push({ tag, ok: r.ok, why: r.why, strategy: r.strategy });
        if (r.ok && !tagResults.strategy) tagResults.strategy = r.strategy;
        sendReport(r.ok ? 'ok' : 'warn',
          r.ok ? `标签已加：${tag}（${r.strategy} 路线）` : `标签需手输：${tag} —— ${r.why}`);
        await sleep(300);
      }
    }
    const tagTotal = tagCount();
    // 目标总数按 job 自己的意图算（推荐 + 自定义），不要把 10 写死 ✗
    // —— 2026-09-24 实遇：job 里只有 3 推荐 + 5 自定义 = 8，脚本却按 10 报"还差 2 个，需要人工输入"，
    //    会让人误以为漏了标签。上限 10 是 pixiv 的约束，不是我们的目标。
    const intendedTotal = (((job.tags && job.tags.recommended) || job.recommendedTags || []).length)
      + ((custom && custom.length) || 0);
    sendReport('info', `标签计数 ${tagTotal}/${intendedTotal}`);
    if (tagTotal < intendedTotal && custom.length) {
      sendReport('warn', `标签还差 ${intendedTotal - tagTotal} 个，脚本没能自动补上，需要人工输入`);
    }
    // 标签区现场：抓不到输入框、或还有标签没进去时发回去，供下一次定方案
    if (custom.length && tagTotal < intendedTotal) {
      sendReport('info', '标签区现场（HTML + React fiber 上的字符串数组候选）', tagScene());
    }

    // 5) 汇总
    const summary = {
      images: uploadedCount(),
      title: job.title ? job.title.length : 0,
      description: description.length,
      settings: settingResults,
      settingsFailures,
      tags: tagResults,
      tagCount: tagTotal,
    };
    sendReport('info', `配置完成：图 ${summary.images} / 标题 ${summary.title} / 说明 ${summary.description} / 标签 ${tagTotal}`, summary);

    // 6) 投稿（只有 submit=true 才点）
    if (job.submit === true) {
      if (settingsFailures.critical.length) {
        sendReport('error', `关键设定未生效（${settingsFailures.critical.join('、')}），不自动点投稿——请人工确认后手动投稿`);
        return { ...summary, submitted: false, settingsBlocked: true };
      }
      const btns = findButtonByText('投稿').filter((b) => b.getBoundingClientRect().top > 400);
      const btn = btns[btns.length - 1];
      if (!btn) { sendReport('error', '没找到底部「投稿」按钮'); return { ...summary, submitted: false }; }
      if (btn.disabled || btn.getAttribute('aria-disabled') === 'true') {
        sendReport('warn', '「投稿」按钮是禁用状态，可能有必填项没填完');
        return { ...summary, submitted: false };
      }
      btn.scrollIntoView({ block: 'center' });   // 先滚到视野里（DOM click 不怕遮挡，但便于人核对）
      btn.click();
      sendReport('ok', '已点「投稿」—— 页面即将跳转，回执可能断在这里');
      await sleep(5000);
      sendReport('info', `当前地址：${location.href}`);
      return { ...summary, submitted: true };
    }

    sendReport('ok', '任务执行完毕（submit=false，没有点投稿）');
    return { ...summary, submitted: false };
  }

  // ============================================================== 小说（novel）
  //
  // 小说页和插画页是两套完全不同的东西，所以单独一条分支：正文是含记法的纯文本，
  // 「插图」是正文里的 `[uploadedimage:ID]` 文本标签。流程＝逐张上传挿絵拿 ID →
  // 把 bodyFile 里的 {{IMGN}} 换成标签写进正文 → 标题/说明 → 设定项 → 中文标签。

  const NOVEL_SEL = {
    title: 'input[placeholder="标题"]',
    body: 'textarea[aria-label="正文"]',
    label: 'textarea[placeholder="添加说明文"]',
  };

  const novelTitleInput = () => document.querySelector(NOVEL_SEL.title);
  const novelBodyArea = () => document.querySelector(NOVEL_SEL.body);
  const novelLabelArea = () => document.querySelector(NOVEL_SEL.label);

  // 标签框是那个 4px 宽的隐形 input（0 宽是常态，别按可见性筛）
  function novelTagInput() {
    return [...document.querySelectorAll('input[type=text]')]
      .find((i) => (i.getAttribute('style') || '').includes('width: 4px')) || null;
  }

  function novelTokenIds() {
    const b = novelBodyArea();
    if (!b) return [];
    return (b.value.match(/\[uploadedimage:\d+\]/g) || []).map((s) => s.match(/\d+/)[0]);
  }

  function btnByText(text) {
    return [...document.querySelectorAll('button')].find((b) => (b.textContent || '').trim() === text) || null;
  }

  async function waitFor(fn, ms, step = 300) {
    const end = Date.now() + ms;
    for (;;) {
      let v = false;
      try { v = fn(); } catch (e) { v = false; }
      if (v) return true;
      if (Date.now() > end) return false;
      await sleep(step);
    }
  }

  // 取"文字最短且包含标题词"的容器 —— 直接 querySelector 会命中把整页包住的父节点
  function novelGroup(heading) {
    const hits = [...document.querySelectorAll('div')].filter((e) => (e.textContent || '').includes(heading));
    hits.sort((a, b) => a.textContent.length - b.textContent.length);
    return hits[0] || null;
  }

  // 选项的定位：先找**确实含有该 value 的 radio**的那些容器，再取文字最短的那个当区块。
  // ⚠️ 只按"文字最短"会命中标题那个叶子 div（里面一个 radio 都没有）——0.6.0 首跑就这样漏了
  //    4 个设定项（年龄限制/AI生成作品/公开范围/评论），所以必须带上"含目标 radio"这个条件。
  function novelSetRadio(heading, value, want) {
    const hits = [...document.querySelectorAll('div,fieldset')]
      .filter((e) => (e.textContent || '').includes(heading))
      .filter((e) => [...e.querySelectorAll('input[type=radio]')].some((r) => r.value === value));
    hits.sort((a, b) => a.textContent.length - b.textContent.length);
    const el = hits.length ? [...hits[0].querySelectorAll('input[type=radio]')].find((r) => r.value === value) : null;
    if (!el) return { ok: false, why: `区块「${heading}」里找不到 value=${value} 的选项` };
    if (el.checked === want) return { ok: true, why: '本来就是这个状态' };
    el.click();
    return { ok: el.checked === want, why: el.checked === want ? '已点击' : '点击后状态不符' };
  }

  function novelCheckbox(labelText) {
    return [...document.querySelectorAll('input[type=checkbox]')].find((i) => {
      const lab = i.closest('label');
      return lab && (lab.textContent || '').includes(labelText);
    }) || null;
  }

  function novelTagCount() {
    const m = (document.body.innerText || '').match(/(\d+)\s*\/\s*10(?!\d)/);
    return m ? Number(m[1]) : -1;
  }

  // 标签区的现场文字（用来判断"是不是本来就已经加过这个标签"）
  function novelTagRegionText() {
    const input = novelTagInput();
    let el = input ? input.parentElement : null;
    for (let i = 0; i < 4 && el; i++, el = el.parentElement) {
      const t = el.innerText || '';
      if (/\/\s*10/.test(t)) return t;
    }
    return '';
  }

  async function novelAddTag(tag) {
    const input = novelTagInput();
    if (!input) return { ok: false, why: '找不到小说标签框（4px 隐形 input）' };
    if (novelTagRegionText().includes(tag)) return { ok: true, why: '已存在，跳过' };
    const before = novelTagCount();
    input.focus();
    setNativeValue(input, tag);
    await sleep(250);
    for (const type of ['keydown', 'keypress', 'keyup']) {
      input.dispatchEvent(new KeyboardEvent(type, {
        key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true,
      }));
    }
    const ok = await waitFor(() => novelTagCount() > before, 2500);
    if (!ok) {
      setNativeValue(input, '');
      // 计数没涨也可能是"本来就有"（重跑时常见）——按现场文字复核一次，别误报
      if (novelTagRegionText().includes(tag)) return { ok: true, why: '已存在（计数未变）' };
      return { ok: false, why: `计数没涨（${before}→${novelTagCount()}）` };
    }
    return { ok: true, why: '回车提交' };
  }

  /*
   * 逐张上传一张挿絵，返回它的 ID。
   * 不点那个 file input —— 点了会弹系统文件对话框，脚本就卡住了；直接塞 files + change。
   */
  async function novelUploadOne(file) {
    const before = novelTokenIds().length;
    const icon = document.querySelector('pixiv-icon[name="24/AddImage"]');
    const addBtn = icon ? icon.closest('button') : null;
    if (!addBtn) return { ok: false, why: '找不到挿絵工具栏按钮（24/AddImage）' };
    addBtn.click();
    if (!(await waitFor(() => btnByText('通过上传添加插画'), 5000))) return { ok: false, why: '挿絵菜单没弹出' };
    btnByText('通过上传添加插画').click();
    if (!(await waitFor(() => document.querySelector('.charcoal-modal-dialog input[type=file]'), 7000))) {
      return { ok: false, why: '上传弹窗里没有 file input' };
    }
    const fi = document.querySelector('.charcoal-modal-dialog input[type=file]');
    const dt = new DataTransfer();
    dt.items.add(file);
    fi.files = dt.files;
    fi.dispatchEvent(new Event('change', { bubbles: true }));
    if (!(await waitFor(() => { const b = btnByText('同意并上传'); return b && !b.disabled; }, 12000))) {
      return { ok: false, why: '「同意并上传」没变成可用（文件没被接受？）' };
    }
    btnByText('同意并上传').click();
    const grew = await waitFor(() => novelTokenIds().length > before, 120000, 500);
    const ids = novelTokenIds();
    return { ok: grew, id: grew ? ids[ids.length - 1] : null, why: grew ? '已插入标签' : '等不到 [uploadedimage:] 标签' };
  }

  async function applyNovelJob(job) {
    const body = novelBodyArea();
    if (!body) { sendReport('error', '这不是小说投稿页（找不到正文框）—— 打开 /novel/upload.php 再点角标'); return { ok: false }; }

    // 0) 先清空正文：逐张上传时 token 插在光标处，最后我们整段覆盖
    setNativeValue(body, '');

    // 1) 逐张上传挿絵（顺序 = job.files 顺序 = {{IMG1..N}}）
    const files = await buildFiles(job);
    const ids = [];
    sendReport('info', `小说：准备上传 ${files.length} 张挿絵（逐张，避免并行乱序）`);
    for (let i = 0; i < files.length; i++) {
      const r = await novelUploadOne(files[i]);
      sendReport(r.ok ? 'ok' : 'error',
        r.ok ? `挿絵 ${i + 1}/${files.length} 已上传 → ${r.id}` : `挿絵 ${i + 1}/${files.length} 失败：${r.why}`);
      if (!r.ok) return { ok: false, uploaded: i, images: ids.length };
      ids.push(r.id);
      await sleep(400);
    }

    // 2) 正文：{{IMGN}} → [uploadedimage:idN]
    let text = (await gm('GET', `${BASE}/text?name=${encodeURIComponent(job.bodyFile)}`)) || '';
    for (let i = 0; i < ids.length; i++) text = text.split(`{{IMG${i + 1}}}`).join(`[uploadedimage:${ids[i]}]`);
    const left = text.match(/\{\{IMG\d+\}\}/g);
    if (left) sendReport('warn', `正文里还有没替换的占位符：${left.join(' ')}`);
    setNativeValue(body, text);
    await sleep(500);
    const wrote = novelBodyArea().value.length;
    sendReport(wrote === text.length ? 'ok' : 'warn',
      `正文已写入 ${wrote}/${text.length} 字，${ids.length} 张挿絵${wrote === text.length ? '' : '（长度不符，可能被截断）'}`);

    // 3) 标题 / 说明（小说页的说明＝「説明」，不是插画页那个简介）
    if (job.title) {
      const t = novelTitleInput();
      if (t) { t.focus(); setNativeValue(t, job.title); sendReport('ok', `标题已填（${job.title.length} 字）`); }
      else sendReport('warn', '没找到标题框');
    }
    if (job.caption) {
      const l = novelLabelArea();
      if (l) { l.focus(); setNativeValue(l, job.caption); sendReport('ok', `说明已填（${job.caption.length} 字）`); }
      else sendReport('warn', '没找到说明框');
    }

    // 4) 设定项。**AI生成作品必须显式选**，否则「投稿」永远禁用（页面 JS 模块 77342）
    const s = job.settings || {};
    const one = async (heading, value, want, sleepMs) => {
      const r = novelSetRadio(heading, value, want);
      sendReport(r.ok ? 'ok' : 'warn', `${heading}=${value === '0' && heading === '公开范围' ? '所有人' : value}（${r.why}）`);
      await sleep(sleepMs);
      return r;
    };
    if (s.ageLimit !== undefined) await one('年龄限制', { '全年龄': '0', 'R-18': '1', 'R-18G': '2' }[s.ageLimit] || '0', true, 700);
    if (s.aiGenerated !== undefined) await one('AI生成作品', s.aiGenerated === '是' ? '2' : '1', true, 500);
    if (s.visibility !== undefined) await one('公开范围', { '所有人': '0', '仅登录用户可见': '1', '仅限好P友': '3', '不公开': '4' }[s.visibility] || '0', true, 400);
    if (s.comments !== undefined) await one('作品评论功能', s.comments === '开启' ? '0' : '1', true, 400);
    for (const [key, label] of [['original', '原创作品'], ['allowBookmark', '允许']]) {
      if (s[key] === undefined) continue;
      const el = novelCheckbox(label);
      if (!el) { sendReport('warn', `找不到「${label}」勾选框`); continue; }
      const want = s[key] === true;
      if (el.checked !== want) el.click();
      sendReport(el.checked === want ? 'ok' : 'warn', `${label}=${want}（${el.checked === want ? '已设置' : '点击后状态不符'}）`);
      await sleep(350);
    }

    // 5) 标签（中文即可；R-18 那个是页面自动加的，别重复加）
    const wanted = ((job.tags && job.tags.custom) || job.customTags || []).filter((t) => t !== 'R-18');
    const tagResults = [];
    for (const tag of wanted) {
      if ((document.body.innerText || '').includes('追加标签') && novelTagCount() >= 10) break;
      const r = await novelAddTag(tag);
      tagResults.push({ tag, ...r });
      sendReport(r.ok ? 'ok' : 'warn', r.ok ? `标签已加：${tag}` : `标签需手输：${tag} —— ${r.why}`);
      await sleep(300);
    }

    const postBtn = [...document.querySelectorAll('button')].filter((b) => (b.textContent || '').trim() === '投稿').pop();
    const summary = { images: novelTokenIds().length, title: (job.title || '').length, tags: novelTagCount(), tagsResult: tagResults, postDisabled: postBtn ? postBtn.disabled : null };
    sendReport('info', `小说配置完成：挿絵 ${summary.images} / 标题 ${summary.title} / 标签 ${summary.tags} / 投稿按钮${postBtn && !postBtn.disabled ? '可用' : '仍禁用'}`, summary);

    if (job.submit === true) {
      if (!postBtn || postBtn.disabled) { sendReport('warn', '「投稿」按钮是禁用状态，可能有必填项没配好'); return { ...summary, submitted: false }; }
      postBtn.scrollIntoView({ block: 'center' });
      postBtn.click();
      sendReport('ok', '已点「投稿」—— 页面即将跳转，回执可能断在这里');
      await sleep(5000);
      sendReport('info', `当前地址：${location.href}`);
      return { ...summary, submitted: true };
    }
    sendReport('ok', '小说任务执行完毕（submit=false，没有点投稿）');
    return summary;
  }

  function clickRecommendedTag(tag) {
    const btn = findButtonByText(tag)[0];
    if (!btn) return false;
    btn.click();
    return true;
  }

  async function runOnce(interactive) {
    if (running) return;
    running = true;
    try {
      mountBadge();
      if (!(await discover())) {
        badge('error', '没连上本机服务（127.0.0.1:8790）—— 服务没启动？');
        return;
      }
      const job = JSON.parse(await gm('GET', `${BASE}/job`));
      if (!job || !job.id) { badge('warn', '任务文件里没有 id'); return; }
      sendReport('info', `脚本版本 ${SCRIPT_VERSION} · 服务 ${BASE} · 任务 ${job.id}`);
      if (interactive && job.id === lastJobId) {
        badge('warn', `任务 ${job.id} 刚跑过，改 job.json 换个 id 再跑`);
        return;
      }
      lastJobId = job.id;
      badgeLines = [];
      // 小说页 / type=novel 走另一条分支（正文是记法文本、插图是 [uploadedimage:ID]）
      const novel = job.type === 'novel' || location.pathname === '/novel/upload.php';
      if (novel && job.type !== 'novel') badge('warn', '这是小说投稿页，但任务没写 type=novel —— 按小说流程执行');
      const res = novel ? await applyNovelJob(job) : await applyJob(job);
      badge(res.submitted ? 'ok' : 'info', res.submitted ? '已提交' : '待你确认后投稿');
    } catch (e) {
      sendReport('error', `执行异常：${e && e.message ? e.message : e}`);
    } finally {
      running = false;
    }
  }

  // 控制台手动入口，方便在 F12 里单独试
  window.__dshPixiv = { run: () => runOnce(false), status: () => ({ BASE, lastJobId, running }) };

  mountBadge();
  badge('info', `DSH 投稿代理 v${SCRIPT_VERSION} 已就绪（插画 / 小说）；点下面的按钮拉取任务`);
})();
