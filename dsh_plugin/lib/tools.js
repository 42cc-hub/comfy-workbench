/**
 * agent 侧工具：工作台的把手。
 *
 * 设计约定：工具只回**元数据与 id**，不回像素 —— 图片由页面显示，agent 需要看时
 * 走自己的视觉工具并接受 gate 约束。所有返回值都是扁平字段（工作台返回的自由
 * JSON 一律转成字符串），因为注册表对结果 schema 是严格校验的。
 */
import { call, callForm } from './bridge.js';
import { readFile } from 'node:fs/promises';
import { basename } from 'node:path';
import { defineTool } from './toolkit.js';

/** 运行时目录：服务端把 bind.json 写在 D:\\dsh_workbench\\state\\run（不再在仓库里）。 */
function bindJsonPath() {
  const base = process.env.WB_HOME || 'D:\\dsh_workbench';
  const sep = base.includes('\\') ? '\\' : '/';
  return base + sep + 'state' + sep + 'run' + sep + 'bind.json';
}

const TEXT_OUT = { type: 'text' };

/** 只保留前 n 条，避免把一整张资产表塞进上下文。 */
const head = (rows, n) => rows.slice(0, n);

function renderText(value) {
  if (value == null) return [{ ...TEXT_OUT, text: '(no result)' }];
  const { note, ...rest } = value;
  const body = Object.keys(rest).length ? '\n' + JSON.stringify(rest, null, 1) : '';
  return [{ ...TEXT_OUT, text: `${note || ''}${body}` }];
}

function joined(rows, format, limit = 40) {
  return head(rows, limit).map(format).join('\n');
}

/**
 * 构造全部工具定义。
 * @param {{agent?: object, sessionId?: string, taskId?: string}} state - 插件运行态。
 * @param {string} base - 工作台地址。
 * @param {(id: string) => void} remember - 记录 owner 会话。
 * @returns {object[]} 交给 ctx.tools.register 的定义列表。
 */
export function buildTools(state, base, remember) {
  const taskId = () => state.taskId;

  return [
    {
      name: 'wb_start',
      description: 'Start the local workbench backend (Flask at 127.0.0.1:7185) as a detached background process, wait until /health passes, then report the bind token and the page task. Use this instead of searching the filesystem for the project — it knows where server/app.py lives. Then call wb_attach().',
      parameters: {
        type: 'object', additionalProperties: false,
        properties: {
          python: { type: 'string', description: '可选：python 解释器路径（默认 E:\\conda\\envs\\sdenv\\python.exe，可用环境变量 WB_PYTHON 覆盖）' },
          restart: { type: 'boolean', description: 'true = 先杀掉 :7185 上正在跑的实例再启动（服务端代码改过时必须用）' },
        },
      },
      output: {
        schema: { type: 'object', additionalProperties: false,
          properties: { ok: { type: 'boolean' }, base: { type: 'string' },
            started: { type: 'boolean' }, token: { type: 'string' }, task: { type: 'string' },
            note: { type: 'string' } } },
        render: (_a, v) => renderText(v),
      },
      async execute(args = {}) {
        // 仓库里声明的版本（和 /health 比对，判断跑的是不是磁盘上的新码）
        let repoVer = '';
        try {
          const { readFile } = await import('node:fs/promises');
          const cfg = await readFile(new URL('../../server/config.py', import.meta.url), 'utf8');
          const m = cfg.match(/VERSION\s*=\s*["']([^"']+)/);
          if (m) repoVer = m[1];
        } catch { repoVer = ''; }
        const alive = await call(base, '/api/bootstrap');
        if (alive.ok && !args.restart) {
          let liveVer = '';
          try {
            const h = await call(base, '/health');
            liveVer = h.version || '';
          } catch { liveVer = ''; }
          const stale = repoVer && liveVer && repoVer !== liveVer;
          return { ok: true, base, started: false, token: '', task: '',
            note: `工作台已经在跑（${(alive.tasks || []).length} 个任务）。直接 wb_attach()。`
              + (stale ? ` 注意：在跑的是 ${liveVer}，仓库是 ${repoVer} —— 服务端代码改过就调 wb_start({restart:true}) 换新码。` : '') };
        }
        if (alive.ok && args.restart) {
          // :7185 上常驻的是旧进程，先按端口杀掉（Windows / PowerShell）
          try {
            const { execFile } = await import('node:child_process');
            await new Promise((resolve) => {
              execFile('powershell', ['-NoProfile', '-Command',
                "Get-NetTCPConnection -LocalPort 7185 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }"],
              () => resolve());
            });
            await new Promise((r) => setTimeout(r, 1200));
          } catch { /* 杀不掉就继续尝试启动 */ }
        }
        const { spawn } = await import('node:child_process');
        const { fileURLToPath } = await import('node:url');
        const app = fileURLToPath(new URL('../../server/app.py', import.meta.url));
        const cwd = fileURLToPath(new URL('../../', import.meta.url));
        const py = args.python || process.env.WB_PYTHON || 'E:\\conda\\envs\\sdenv\\python.exe';
        let child;
        try {
          child = spawn(py, [app], { cwd, detached: true, stdio: 'ignore', windowsHide: true });
          child.unref();
        } catch (error) {
          return { ok: false, base, started: false, token: '', task: '',
            note: `启动失败：${error?.message ?? error}。app=${app}，python=${py}` };
        }
        let lastErr = '';
        for (let i = 0; i < 40; i += 1) {
          await new Promise((r) => setTimeout(r, 500));
          const d = await call(base, '/api/bootstrap');
          if (d.ok) {
            let bind = {};
            try {
              const { readFile } = await import('node:fs/promises');
              bind = JSON.parse(await readFile(
                bindJsonPath(), 'utf8'));
            } catch { bind = {}; }
            return { ok: true, base, started: true, token: bind.token || '', task: bind.task || '',
              note: `工作台已启动（版本 ${repoVer || '?'}，pid≈${child.pid}）。bind token=${bind.token || '?'}，`
                + `页面当前任务=${bind.task || '(空)'}。接着调 wb_attach()。` };
          }
          lastErr = d.error || lastErr;
        }
        return { ok: false, base, started: false, token: '', task: '',
          note: `20 秒内没起来：${lastErr || '无响应'}。app=${app}，python=${py}（可传 python 参数换解释器）` };
      },
    },

    {
      name: 'wb_probe',
      description: 'Check whether the workbench backend is alive: returns base, tasks and ComfyUI status. Call this first when any wb_* tool reports a connection problem.',
      parameters: { type: 'object', additionalProperties: false, properties: {} },
      output: {
        schema: { type: 'object', additionalProperties: false,
          properties: { ok: { type: 'boolean' }, base: { type: 'string' },
            tasks: { type: 'string' }, comfy: { type: 'string' }, note: { type: 'string' } } },
        render: (_a, v) => renderText(v),
      },
      async execute() {
        const boot = await call(base, '/api/bootstrap');
        if (!boot.ok) {
          return { ok: false, base, tasks: '', comfy: '',
            note: `${boot.error || '连不上工作台'}（base=${base}）。若你刚自己拉起后端：'
              + '后端没起就调 wb_start（它知道 server/app.py 在哪，会以 detached 常驻进程拉起并等健康检查）；'
              + '起来后 wb_attach()。` };
        }
        const ids = (boot.tasks || []).slice(0, 6).map((t) => t.id).join(', ');
        let comfy = 'unknown';
        try {
          const c = await call(base, '/api/comfy/info');
          comfy = c.ok ? `ComfyUI ${c.comfyui_version || ''}`.trim() : '未连接';
        } catch { comfy = 'unknown'; }
        return { ok: true, base, tasks: ids, comfy,
          note: `工作台活着：${(boot.tasks || []).length} 个任务（${ids}）；${comfy}。` };
      },
    },

    {
      name: 'wb_help',
      description: 'Workbench handbook — also the home of the technique docs (prompt structure, tag review, style presets, '
            + 'repaint params, pipeline, troubleshooting). Call it whenever you are unsure how to phrase a prompt, '
            + 'which params a workflow wants, or what an error means. No arg returns the agent guide plus the topic list; '
            + 'topic=pick one of: techniques | prompt | cheatsheet | tags | styles | anima | moss | pipeline | trouble | gate | mask | repaint | skills | cloud | craft.',
      parameters: {
        type: 'object', additionalProperties: false,
        properties: {
          topic: { type: 'string', description: 'techniques | prompt | cheatsheet | tags | styles | anima | moss | pipeline | trouble | gate | mask | repaint | skills | cloud | craft | list' },
        },
      },
      output: {
        schema: { type: 'object', additionalProperties: false, properties: { text: { type: 'string' } } },
        render: (_a, v) => [{ ...TEXT_OUT, text: v.text }],
      },
      async execute(args = {}) {
        const FILE = {
          guide: 'AGENT_GUIDE.md',
          techniques: 'TECHNIQUES.md',
          prompt: 'skills/prompt_writing.md',
          cheatsheet: 'skills/prompt_cheatsheet.md',
          tags: 'skills/tag_review.md',
          styles: 'skills/style_presets_wai_anima.md',
          anima: 'skills/anima_turbo_route.md',
          moss: 'MOSS.md',
          pipeline: 'skills/production_pipeline.md',
          trouble: 'skills/troubleshooting.md',
          gate: 'skills/output_safety_gate.md',
          mask: 'skills/localization_and_masks.md',
          repaint: 'REPAINT.md',
          templates: 'REPAINT.md',
          skills: 'skills/README.md',
          cloud: 'skills/localization_and_masks.md',
          craft: 'skills/prompt_craft.md',
        };
        const LIST = '可用 topic：' + Object.keys(FILE).join(' | ')
          + '\n（都是 docs/ 下的 markdown，也可以直接用文件读取工具看原文）';
        const topic = String(args.topic || '').toLowerCase();
        if (topic === 'list') return { text: LIST };
        const name = FILE[topic] || 'AGENT_GUIDE.md';
        try {
          const { readFile } = await import('node:fs/promises');
          const p = new URL('../../docs/' + name, import.meta.url);
          let text = await readFile(p, 'utf8');
          const LIMIT = 12000;
          if (text.length > LIMIT) {
            text = text.slice(0, LIMIT)
              + `\n\n…（已截断，共 ${text.length} 字符；完整文件：docs/${name}，用文件读取工具看全文）`;
          }
          return { text: (topic && FILE[topic] ? '' : LIST + '\n\n---\n\n') + text };
        } catch {
          return { text: LIST + `\n（读不到 docs/${name}）` };
        }
      },
    },

    {
      name: 'wb_attach',
      description:
        'Bind this Session to the local ComfyUI workbench (the page the human submits from) and '
        + 'return its current task, assets and templates. Call this BEFORE any other wb_* tool; '
        + 'it also makes this Session the one the page wakes. Omit `task` to bind the newest task. '
        + 'For technique docs (prompt wording, repaint params, style presets, tag review) call wb_help '
        + '{topic:"techniques"} — do not guess these.',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          task: { type: 'string', description: 'Workbench task id like "smoke_20261030". Omit for the newest.' },
          token: { type: 'string', description: 'Bind code from the page (「复制绑定码」). Optional; it only proves you meant this workbench.' },
        },
      },
      output: {
        schema: {
          type: 'object',
          additionalProperties: false,
          properties: {
            ok: { type: 'boolean' }, task: { type: 'string' },
            n_artifacts: { type: 'integer' }, n_jobs: { type: 'integer' },
            assets: { type: 'string' }, templates: { type: 'string' }, note: { type: 'string' },
          },
        },
        render: (_a, v) => renderText(v),
      },
      async execute(args, exec) {
        // 绑定码文件：agent 自己拉起后端时，服务端会把 base/token/当前任务写在这里
        let bindCode = null;
        try {
          const { readFile } = await import('node:fs/promises');
          bindCode = JSON.parse(await readFile(
            bindJsonPath(), 'utf8'));
        } catch { bindCode = null; }

        let id = args.task;
        if (!id) {
          const boot = await call(base, '/api/bootstrap');
          if (!boot.ok) {   // 连不上 ≠ 没有任务：把真实原因（含 base）原样交给 agent
            return { ok: false, task: '', n_artifacts: 0, n_jobs: 0, assets: '', templates: '',
              note: `${boot.error || '工作台连不上'}。base=${base}；如果你刚自己拉起后端，`
                + '后端没起就调 wb_start（一条 tool call 拉起并等健康检查），再重试 wb_attach。' };
          }
          if (!boot.tasks?.length) {
            return { ok: false, task: '', n_artifacts: 0, n_jobs: 0, assets: '', templates: '',
              note: '工作台活着，但还没有任务 —— 先在页面点「新建任务」。' };
          }
          // 优先绑定"页面当前打开的任务"（bind.json 里的 task），而不是最新那个
          const pageTask = bindCode?.task;
          id = (pageTask && boot.tasks.some((t) => t.id === pageTask)) ? pageTask : boot.tasks[0].id;
        }
        const ctxData = await call(base, '/internal/context', { query: { task: id } });
        if (!ctxData.ok) {
          return { ok: false, task: id, n_artifacts: 0, n_jobs: 0, assets: '', templates: '',
            note: `绑定失败：${ctxData.error ?? '未知错误'}` };
        }
        const sessionId = exec?.agent?.id;
        remember({ sessionId, taskId: id, agent: exec?.agent });
        state.sessionId = sessionId;
        state.taskId = id;
        state.agent = exec?.agent ?? state.agent;
        const ownerResp = await call(base, '/internal/owner',
          { method: 'POST', body: { session_id: sessionId, task: id,
            token: args.token || bindCode?.token || '' } });
        if (ownerResp && ownerResp.ok === false) {
          return { ok: false, task: id, n_artifacts: 0, n_jobs: 0, assets: '', templates: '',
            note: `绑定被拒绝：${ownerResp.error || '绑定码不对'}` };
        }
        const assets = joined(ctxData.artifacts, (a) =>
          `${a.id} ${a.w}×${a.h} gate=${a.gate} origin=${a.origin} ${a.label || ''}`.trim());
        const templates = joined(ctxData.templates, (t) => `${t.name} (${t.engine}) — ${t.desc}`);
        return {
          ok: true, task: id,
          n_artifacts: ctxData.artifacts.length, n_jobs: ctxData.jobs.length,
          assets, templates,
          note: `已绑定任务 ${id}：${ctxData.artifacts.length} 个资产、${ctxData.jobs.length} 个任务项。`
            + '页面现在会在这个会话空闲时唤醒它。'
            + '技巧文档在 wb_help：{topic:"techniques"} 是本机实测总结，prompt/tags/styles/repaint 是原文。',
        };
      },
    },

    {
      name: 'wb_status',
      description:
        'Compact snapshot of the bound workbench task: assets (id, size, gate verdict), recent job '
        + 'items with status/progress/error, and the owner Session. No pixels, no file paths.',
      parameters: { type: 'object', additionalProperties: false, properties: {} },
      output: {
        schema: {
          type: 'object',
          additionalProperties: false,
          properties: {
            ok: { type: 'boolean' }, task: { type: 'string' },
            assets: { type: 'string' }, jobs: { type: 'string' }, note: { type: 'string' },
          },
        },
        render: (_a, v) => renderText(v),
      },
      async execute() {
        if (!taskId()) return { ok: false, task: '', assets: '', jobs: '', note: '先调 wb_attach。' };
        const data = await call(base, '/internal/context', { query: { task: taskId() } });
        if (!data.ok) return { ok: false, task: taskId(), assets: '', jobs: '', note: data.error };
        return {
          ok: true, task: taskId(),
          assets: joined(data.artifacts, (a) => `${a.id} ${a.w}×${a.h} gate=${a.gate} ${a.label || ''}`.trim()),
          jobs: joined(data.jobs, (j) =>
            `${j.id} ${j.status} ${Math.round((j.progress || 0) * 100)}% ${j.title || ''} ${j.error || ''}`.trim()),
          note: `${data.artifacts.length} 个资产 / ${data.jobs.length} 个任务项。`
            + ' 给用户看结果时请用工作台页面（资产视图点缩略图看大图、选两张点「对比」做滑动对比）；'
            + '不要自己读图/裁剪放大来检查细节（人看得又快又准），也不要调 dsh_show_media 把图塞进对话。',
        };
      },
    },

    {
      name: 'wb_handoff',
      description:
        'Take the next request the human submitted on the workbench page (long-polls). A "task" request '
        + 'carries a brief (template/model/aspect/long_edge/denoise hints, global + step text, refs) — '
        + 'read brief_json and decide the real workflow/params yourself; a "chat" request carries a '
        + 'message to answer. Returns uid="" when nothing arrived within the wait.',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          wait_s: { type: 'integer', description: 'How long to wait, 1..300 (default 60).' },
        },
      },
      output: {
        schema: {
          type: 'object',
          additionalProperties: false,
          properties: {
            ok: { type: 'boolean' }, uid: { type: 'string' }, kind: { type: 'string' },
            title: { type: 'string' }, text: { type: 'string' },
            spec_json: { type: 'string' }, refs_json: { type: 'string' },
            brief_json: { type: 'string' }, note: { type: 'string' },
          },
        },
        render: (_a, v) => renderText(v),
      },
      async execute(args) {
        if (!taskId()) return { ok: false, uid: '', kind: '', title: '', text: '', spec_json: '', refs_json: '', brief_json: '{}', note: '先调 wb_attach。' };
        const wait = Math.min(Math.max(Number(args?.wait_s) || 60, 1), 300);
        const data = await call(base, '/internal/handoff',
          { query: { task: taskId(), wait }, timeoutMs: (wait + 20) * 1000 });
        if (!data.ok) return { ok: false, uid: '', kind: '', title: '', text: '', spec_json: '', refs_json: '', brief_json: '{}', note: data.error };
        const req = data.request;
        if (!req) return { ok: true, uid: '', kind: '', title: '', text: '', spec_json: '', refs_json: '', brief_json: '{}',
          note: `等 ${wait}s 没有新请求。` };
        const payload = JSON.parse(req.payload || '{}');
        state.notified.add(req.uid);
        return {
          ok: true, uid: req.uid, kind: payload.kind || '', title: payload.title || '',
          text: payload.text || '',
          spec_json: JSON.stringify(payload.spec || {}),
          refs_json: JSON.stringify(payload.refs || []),
          brief_json: JSON.stringify(payload.brief || {}),
          note: `取到请求 ${req.uid}（${payload.kind || '?'}）${payload.title ? '：' + payload.title : ''}。`
            + '处理完调 wb_finish 关掉它。',
        };
      },
    },

    {
      name: 'wb_wait',
      description:
        '通用等待（排完图后的默认动作）：阻塞到绑定任务有 job 结束（done/failed/cancelled）、'
        + '或有人在页面提交了新请求、或超时，返回事件摘要。用它代替轮询 wb_status；'
        + '等待期间 agent 空闲，不会占用算力。开始时先查待处理请求，有就立刻返回——人在页面上发消息/提需求会马上叫醒你，不用等满 wait_s。不要为了"检查"去读图：图交给用户在页面上判断。',
      parameters: {
        type: 'object', additionalProperties: false,
        properties: {
          wait_s: { type: 'integer', description: '最长等多久，1..300（默认 120）。' },
        },
      },
      output: {
        schema: {
          type: 'object', additionalProperties: false,
          properties: {
            ok: { type: 'boolean' }, events: { type: 'string' },
            count: { type: 'integer' }, since: { type: 'string' }, note: { type: 'string' },
          },
        },
        render: (_a, v) => renderText(v),
      },
      async execute(args = {}) {
        if (!taskId()) return { ok: false, events: '', count: 0, since: '', note: '先调 wb_attach。' };
        const wait = Math.min(Math.max(Number(args?.wait_s) || 120, 1), 300);
        if (!state.since) state.since = Date.now() / 1000;
        // 先看待处理请求：等待期间人发消息/提需求时，游标可能已被推送路径越过，
        // 只靠 /internal/wait 的 since 会漏掉；直接查 pending 最稳，也避免盲等满 wait_s。
        const pendingNow = async () => {
          try {
            const p = await call(base, '/internal/pending', { query: { task: taskId() }, timeoutMs: 8000 });
            return p && p.ok && Array.isArray(p.pending) ? p.pending : [];
          } catch {
            return [];
          }
        };
        const pendingLines = (items) => items.map((it) =>
          `请求 ${it.uid} 待处理${it.title ? '：' + it.title : ''}（用 wb_handoff 取）`);
        const firstPending = await pendingNow();
        if (firstPending.length) {
          return {
            ok: true, events: pendingLines(firstPending).join('\n'), count: firstPending.length,
            since: String(Math.round((state.since || 0) * 1000)),
            note: '有页面请求正等着：先 wb_handoff 取回内容处理，处理完再回来等。',
          };
        }
        state.waiting = (state.waiting || 0) + 1;
        let data;
        try {
          data = await call(base, '/internal/wait', {
            query: { task: taskId(), wait, since: state.since },
            timeoutMs: (wait + 25) * 1000,
          });
        } finally {
          state.waiting = Math.max(0, (state.waiting || 1) - 1);
        }
        if (!data.ok) return { ok: false, events: '', count: 0, since: '', note: data.error };
        state.since = data.since || state.since;
        const events = data.events || [];
        if (state.seenJobs instanceof Set) {
          for (const ev of events) if (ev.kind === 'job' && ev.uid) state.seenJobs.add(ev.uid);
        }
        const lines = events.map((ev) => {
          if (ev.kind === 'job') {
            const arts = (ev.artifacts || []).map((a) => `${a.id} ${a.w}×${a.h}`).join(', ') || '无产出';
            return ev.status === 'failed'
              ? `${ev.id} 失败：${String(ev.error || '').slice(0, 160)}`
              : `${ev.id} ${ev.status} → ${arts}`;
          }
          return `请求 ${ev.uid} 待处理${ev.title ? '：' + ev.title : ''}（用 wb_handoff 取）`;
        });
        if (!events.length) {
          // 超时/无事发生：再确认一次 pending（等待期间到达、但游标刚好越过的请求）
          const stillPending = await pendingNow();
          if (stillPending.length) {
            return {
              ok: true, events: pendingLines(stillPending).join('\n'), count: stillPending.length,
              since: String(Math.round((state.since || 0) * 1000)),
              note: '有页面请求正等着：先 wb_handoff 取回内容处理，处理完再回来等。',
            };
          }
        }
        return {
          ok: true, events: lines.join('\n'), count: events.length,
          since: String(Math.round((state.since || 0) * 1000)),
          note: events.length
            ? `${events.length} 个事件。决定权在人：看图/挑图交给用户，不要自己读图检查。`
            : `等了 ${wait}s 没有新事件。可以去写下一批提示词、调 wb_handoff 接需求，或再等一次。`,
        };
      },
    },

    {
      name: 'wb_run',
      description:
        'Queue one job on the workbench: the server builds the API graph from a template + parameters '
        + '(and stacks LoRA chains itself), stages input images, submits to ComfyUI, gates the result '
        + 'and shows it on the page. Returns immediately with a job id — the page shows live progress. '
        + 'Unsure about template/base/denoise/cfg or prompt wording? wb_help {topic:"techniques"} '
        + 'or {topic:"repaint"} first; hardcode nothing you have not checked.',
      parameters: {
        type: 'object',
        additionalProperties: true,
        properties: {
          spec: { type: 'object', additionalProperties: true, description: 'Job spec. template: anima_t2i|anima_img2img|repaint_anima|anima_lllite_pose|anima_lllite_img2img|anima_lllite_any|anima_lllite_any_img2img|il_t2i|repaint_sd|moss_t2i|upscale|load_preview. '
        + 'anima_lllite_pose 走 LLLite pose ControlNet：init_image 给骨架图（wb_tool pose 产出的 P##），可给 lllite_model（默认 anima-lllite-pose-1.safetensors）/ strength（默认 1.0）/ start_percent / end_percent。'
        + 'anima_lllite_img2img = 底图 + 骨架二合一：init_image 是底图（如灰度参考图）、control_image 是骨架图，denoise 走 KSampler（0.8–0.9 保构图），lllite_* 同上。'
        + 'moss_t2i = MOSS-Image（5.1B DiT，布局 bbox + 画面内文字）：prompt 可以是自然语言句子，也可以是**编译后**的单行 JSON 布局（abs_centralized/yxyx，草稿格式会被拒并提示去 moss-image-prompt-enhancer 编译）；width/height 必须是 16 的倍数（工作台自动对齐）；steps 25 / cfg 2.5 / sampler er_sde / scheduler simple；**不吃 LoRA**。base: moss_image_sft_int8_convrot.safetensors（或 MOSS Image_2.5D_sft_pruned_int8_mix.safetensors）。细节 wb_help {topic:"moss"}。'
        + 'base(是权重文件名, 不是页面下拉 token): anima-turbo-v1.1.safetensors | anima-base-v1.0.safetensors | anima-aesthetic-v1.1.safetensors | waiANIMA_v10Base10.safetensors | Illustrious\\anime\\waiIllustriousSDXL_v170.safetensors | moss_image_sft_int8_convrot.safetensors. Also: prompt, negative, width, height(8 的倍数；moss 是 16), seed(-1 随机), steps, cfg, sampler_name, scheduler, denoise(省略=1.0), loras[{name,strength_model,strength_clip}], inputs(["@P14","@D02"] 申报全部上游，多对一必填), init_image("@P0001" 或绝对路径), mask_image("@M0001"), upscale_model。尺寸只给 width 或只给 height 时，有 init_image 的模板（upscale）会按源图比例算另一个维度；t2i 这类没有源图的必须两个都给。调 wb_help 拿完整速查。' },
          title: { type: 'string', description: 'Queue label shown to the human.' },
          count: { type: 'integer', description: '批量抽卡：一次入队几张（1..32）。固定 seed 会依次 +1（可复现），seed=-1 则各自随机。' },
        },
        required: ['spec'],
      },
      output: {
        schema: {
          type: 'object',
          additionalProperties: false,
          properties: {
            ok: { type: 'boolean' }, job: { type: 'string' }, status: { type: 'string' },
            note: { type: 'string' },
          },
        },
        render: (_a, v) => renderText(v),
      },
      async execute(args) {
        if (!taskId()) return { ok: false, job: '', status: '', note: '先调 wb_attach。' };
        const data = await call(base, `/api/tasks/${encodeURIComponent(taskId())}/jobs`, {
          method: 'POST',
          body: { spec: args.spec || {}, title: args.title || '', count: args.count || 1 },
        });
        if (!data.ok) return { ok: false, job: '', status: '', note: `入队失败：${data.error}` };
        // count>1 时服务端返回 {jobs:[...]}；单张返回 {job:{...}}。两种都要认，
        // 否则"报错但其实已入队"，agent 重试就会重复抽卡。
        if (data.jobs && data.jobs.length) {
          const ids = data.jobs.map((j) => j.id).join(', ');
          return { ok: true, job: ids, status: 'queued',
            note: `已入队 ${data.jobs.length} 个：${ids}。排完就调 wb_wait 等结果（或等系统闹钟推消息），不要反复调 wb_status 轮询；图交给用户看。` };
        }
        const job = data.job;
        return { ok: true, job: job.id, status: job.status,
          note: `已入队 ${job.id}（${job.status}）。排完就调 wb_wait 等结果（或等系统闹钟推消息），不要反复调 wb_status 轮询；图交给用户看。` };
      },
    },

    {
      name: 'wb_finish',
      description: 'Close a workbench request after handling it. The page shows the result text.',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          uid: { type: 'string', description: 'Request uid from wb_handoff.' },
          result: { type: 'string', description: 'One-line outcome for the human.' },
        },
        required: ['uid'],
      },
      output: {
        schema: {
          type: 'object', additionalProperties: false,
          properties: { ok: { type: 'boolean' }, uid: { type: 'string' }, note: { type: 'string' } },
        },
        render: (_a, v) => renderText(v),
      },
      async execute(args) {
        const data = await call(base, '/internal/finish',
          { method: 'POST', body: { uid: args.uid, result: args.result || '' } });
        return { ok: data.ok === true, uid: args.uid, note: data.ok ? `已关闭 ${args.uid}。` : data.error };
      },
    },

    {
      name: 'wb_say',
      description:
        'Say something in the workbench page chat panel. level="highlight" pins it visually (use for '
        + 'conclusions the human must not miss); default "normal" is an ordinary line.',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          text: { type: 'string', description: 'Message body, one short paragraph.' },
          level: { type: 'string', enum: ['normal', 'highlight'], description: 'Visual weight.' },
        },
        required: ['text'],
      },
      output: {
        schema: { type: 'object', additionalProperties: false, properties: { ok: { type: 'boolean' }, note: { type: 'string' } } },
        render: (_a, v) => renderText(v),
      },
      async execute(args) {
        const data = await call(base, '/internal/say', {
          method: 'POST',
          body: { text: args.text, level: args.level || 'normal', task_id: taskId() || '' },
        });
        return { ok: data.ok === true, note: data.ok ? '已发到页面。' : data.error };
      },
    },

    {
      name: 'wb_import',
      description:
        'Adopt a local image file into the task as an asset, and declare its lineage: parent="@P0004" '
        + 'makes it a child of that asset in the asset tree. Use it for images the agent produced itself '
        + '(a composite, a harmonized paste, a Blender render, a download) so the tree stays truthful. '
        + 'Paths must be readable by the server (project dir, task dir, or D:\\dsh_workbench\\state).',
      parameters: {
        type: 'object',
        additionalProperties: true,
        properties: {
          path: { type: 'string', description: '本机绝对路径' },
          parent: { type: 'string', description: '父资产引用，如 "@P0004"；不填就是游离资产' },
          label: { type: 'string', description: '给它起个名字（默认用文件名）' },
        },
                  inputs: { type: 'array', items: { type: 'string' },
            description: '可选：多输入申报，如 ["@P14","@D02"]' },
        required: ['path'],
      },
      output: {
        schema: {
          type: 'object', additionalProperties: false,
          properties: {
            ok: { type: 'boolean' }, id: { type: 'string' },
            parent: { type: 'string' }, note: { type: 'string' },
          },
        },
        render: (_a, v) => renderText(v),
      },
            async execute(args) {
        if (!taskId()) return { ok: false, id: '', parent: '', note: '需要先 wb_attach' };
        let buf;
        try {
          buf = await readFile(String(args.path));
        } catch (error) {
          return { ok: false, id: '', parent: args.parent || '', note: `读不到文件：${error?.message || error}` };
        }
        const form = new FormData();
        form.append('file', new Blob([buf]), basename(String(args.path)) || 'import.png');
        if (args.parent) form.append('parent', args.parent);
        if (args.label) form.append('label', args.label);
        const d = await callForm(base, `/api/tasks/${encodeURIComponent(taskId())}/import`, form);
        if (!d.ok) return { ok: false, id: '', parent: args.parent || '', note: d.error };
        const a = (d.artifacts || [])[0] || {};
        // 多来源申报：import 只认 parent，inputs 用 relink 补
        if ((args.inputs || []).length) {
          await call(base, `/api/tasks/${encodeURIComponent(taskId())}/artifacts/relink`, {
            method: 'POST',
            body: { uid: a.uid, inputs: args.inputs },
          });
        }
        return {
          ok: true, id: a.id, parent: args.parent || '',
          note: `${a.id} 已入库（${a.w}×${a.h}，gate ${a.gate_verdict}）`
            + (args.parent ? `，挂在 ${args.parent} 下面` : '，游离资产'),
        };
      },
    },

    {
      name: 'wb_relink',
      description: 'Edit an asset\'s position in the asset graph: set parent="P14" (or "" to clear), and/or inputs=["P14","D02"]. Use it to repair a wrong lineage (e.g. a repaint that only recorded the doodle as its source). Cycle-forming edits are rejected.',
      parameters: {
        type: 'object', additionalProperties: false,
        properties: {
          uid: { type: 'string', description: '资产编号，如 P11 / @P11' },
          parent: { type: 'string', description: '新的父节点（主来源）；传空字符串表示清空' },
          inputs: { type: 'array', items: { type: 'string' }, description: '全部上游（多对一）' },
        },
        required: ['uid'],
      },
      output: {
        schema: { type: 'object', additionalProperties: false,
          properties: { ok: { type: 'boolean' }, id: { type: 'string' }, parent: { type: 'string' },
            inputs: { type: 'string' }, note: { type: 'string' } } },
        render: (_a, v) => renderText(v),
      },
      async execute(args = {}) {
        if (!taskId()) return { ok: false, id: '', parent: '', inputs: '', note: '先调 wb_attach' };
        const id = String(args.uid || '').trim().replace(/^@/, '').toUpperCase();
        const d = await call(base, `/api/tasks/${encodeURIComponent(taskId())}/artifacts/relink`, {
          method: 'POST',
          body: {
            uid: `${taskId()}:${id}`,
            parent: args.parent === undefined ? undefined : String(args.parent || ''),
            inputs: args.inputs,
          },
        });
        if (!d.ok) return { ok: false, id, parent: '', inputs: '', note: d.error || '改不动' };
        const a = d.artifact;
        let meta = {};
        try { meta = JSON.parse(a.meta || '{}'); } catch { meta = {}; }
        const ups = (meta.inputs || []).map((u) => String(u).split(':').pop()).join(', ');
        return { ok: true, id: a.id,
          parent: String(a.parent_uid || '').split(':').pop(),
          inputs: ups,
          note: `${a.id} 的上游已更新：parent=${String(a.parent_uid || '-').split(':').pop() || '-'} inputs=[${ups}]` };
      },
    },

    {
      name: 'wb_asset_detail',
      description: 'Everything about one asset in a single call: absolute file path, size, gate verdict + full WD14 tags, parent and all upstream inputs, seed, and the job that produced it. Use this instead of searching task folders or parsing PNG metadata.',
      parameters: {
        type: 'object', additionalProperties: false,
        properties: { id: { type: 'string', description: '资产编号，如 P01 / M02 / D01 / C01' } },
        required: ['id'],
      },
      output: {
        schema: { type: 'object', additionalProperties: false,
          properties: { ok: { type: 'boolean' }, id: { type: 'string' }, path: { type: 'string' },
            size: { type: 'string' }, gate: { type: 'string' }, tags: { type: 'string' },
            lineage: { type: 'string' }, seed: { type: 'string' }, note: { type: 'string' } } },
        render: (_a, v) => renderText(v),
      },
      async execute(args = {}) {
        if (!taskId()) return { ok: false, id: '', path: '', size: '', gate: '', tags: '',
          lineage: '', seed: '', note: '先调 wb_attach' };
        const want = String(args.id || '').trim().replace(/^@/, '').toUpperCase();
        const d = await call(base, `/api/tasks/${encodeURIComponent(taskId())}`);
        if (!d.ok) return { ok: false, id: want, path: '', size: '', gate: '', tags: '',
          lineage: '', seed: '', note: d.error || '读不到任务' };
        const a = (d.artifacts || []).find((x) => String(x.id).toUpperCase() === want);
        if (!a) return { ok: false, id: want, path: '', size: '', gate: '', tags: '',
          lineage: '', seed: '', note: `任务里没有 ${want}（现有：${(d.artifacts || []).map((x) => x.id).join(', ')}）` };
        let meta = {};
        try { meta = JSON.parse(a.meta || '{}'); } catch { meta = {}; }
        let tags = [];
        try { tags = JSON.parse(a.gate_tags || '[]'); } catch { tags = []; }
        // 真实路径问服务端：任务目录可能在仓库外（如 G:\task_manage\tasks\...），别自己拼 <repo>\task\<id>\
        let pinfo = {};
        try { pinfo = await call(base, `/api/art/${encodeURIComponent(`${taskId()}:${a.id}`)}/path`); } catch { pinfo = {}; }
        const path = pinfo.path || '';
        const gone = pinfo.exists === false;
        const up = [];
        if (a.parent_uid) up.push('parent=' + String(a.parent_uid).split(':').pop());
        for (const u of (meta.inputs || [])) up.push('input=' + String(u).split(':').pop());
        const seed = meta.seed !== undefined && meta.seed !== null ? String(meta.seed) : '';
        return {
          ok: true, id: a.id, path,
          size: `${a.w || '?'}×${a.h || '?'}`,
          gate: `${a.gate_verdict || '?'}${a.gate_release && a.gate_release !== 'none' ? '/' + a.gate_release : ''}`,
          tags: tags.slice(0, 40).join(', ') + (tags.length > 40 ? ` …(${tags.length})` : ''),
          lineage: up.join(' ') || '(根节点)',
          seed,
          note: `${a.id} ${a.w}×${a.h} gate=${a.gate_verdict} origin=${a.origin || '?'} job=${String(a.job_uid || '').split(':').pop() || '-'}`
            + (a.gate_note ? ` ｜ ${String(a.gate_note).slice(0, 80)}` : '')
            + (gone
                ? ` ｜ 文件已不在原处（${pinfo.state === 'trashed' ? '已删除，进回收站' : pinfo.state || '状态未知'}'`
                  + `${pinfo.trash_path ? `，回收站在 ${pinfo.trash_path}` : ''}）`
                : ''),
        };
      },
    },

    {
      name: 'wb_tool',
      description:
        'Run one of the workbench mechanical tools on an asset (pure CPU, results registered as assets). `delete` is the exception: args {uids:["@P32","P33"]} moves those assets to the trash can (soft delete, restorable from the page); it does not register a product. '
        + 'parts (people/hands/feet/digit check) | matte (cut a flat background with SAM) | mask (compose a mask '
        + 'from boxes/ellipses ± existing masks) | maskview (tint a mask over the image) | harmonize (match tone/seam '
        + 'of a paste) | composite (over/add/screen/multiply/diff two images, optional mask) | diff (two images → '
        + 'diff image + changed-region mask) | resize (snap to multiple of 8) | stats (quality check, with ref= '
        + 'detects collapsed repaint) | export (JPEG q95 4:4:4) | mask_people (de-overlap N person masks) | '
        + 'censor (按掩版打码/平涂：src=@P13, mask=@M01, cell=32（实测区间 16–64）, fill=black|white|grey|r,g,b, '
        + 'cells=[16,32,64] 一次出多档, gate_after=true 跑 WD14 看关键点是否消失；掩版空/掩版外有像素变化/cell 越界 → 拒绝出图). '
        + 'edges (控制图：默认 XDoG 墨线 + skeleton 1px 中心线，零模型 CPU，src=@P04, long_edge=1600, mode=xdog|valley|valley_skel|canny|gray|both, thr=0.85, skeleton=true, dilate=0；canny/gray/both 是旧 r27 实现保留回退；产物黑线白底、parent=@src，可直接当 anima_lllite_any 的 init_image；thr 是 Lab L 绝对差、对比度不同要调). '
        + 'pose (本地二次元骨骼识别：src=@P04 → 关键点写成 Canvas 标注 A## + 骨架图 P##，骨架图可直接给 anima_lllite_pose 当 init_image；多人图默认 detect="largest" 只取面积最大那个人，可给 detect="all" 或 person=N，返回里带 each person 的 bbox/点数/missing 关节；也给 anno="@A08"：不跑检测器，直接把（人改过的）标注重渲染成骨架图 P## 用来出图；骨架默认 OpenPose-18 配色（按关节/肢体分色 + 自动补 neck），多人调试可用 palette="person" 切回一人一色). '
        + 'cloud_edit (云端图生图/编辑：src=@P04, prompt=指令, model=wan2.7-image（本账号实测）, refs=["@P.."]；同步 9–50s、约 ¥0.10/次；输出 PNG 无 alpha、尺寸会被模型放大，产物 parent=@src；红线内容会被服务端审核拒) '
        + 'cloud_cutout (云端分色抠图：src=@P04, target="蓝色弓", model=wan2.7-image, fix 细弦用 refine="blue"（掩版 7px 邻域蓝色并集 + 3x3 闭运算；云掩版对细弦几乎必漏，grow 补不上）→ 白=目标掩版 M## + 透明底 RGBA + 黑底 P##，parent=@src) '
        + 'Products record meta.inputs so the asset graph shows the real upstream.',
      parameters: {
        type: 'object',
        additionalProperties: true,
        properties: {
          name: { type: 'string', enum: ['pose', 'parts', 'matte', 'mask', 'maskview', 'harmonize',
        'composite', 'diff', 'resize', 'stats', 'export', 'mask_people', 'censor', 'edges', 'cloud_edit', 'cloud_cutout', 'delete'] },
          args: { type: 'object', additionalProperties: true, description: 'Tool arguments, e.g. {"src":"@P0004","masks":true} or {"like":"@P0004","boxes":["100,200,400,600"],"feather":12} or {"base":"@P0004","masks":["@M0001"]}' },
        },
        required: ['name'],
      },
      output: {
        schema: {
          type: 'object', additionalProperties: false,
          properties: {
            ok: { type: 'boolean' }, tool: { type: 'string' }, text: { type: 'string' },
            artifacts: { type: 'string' }, seconds: { type: 'number' }, note: { type: 'string' },
          },
        },
        render: (_a, v) => renderText(v),
      },
      async execute(args) {
        if (!taskId()) return { ok: false, tool: '', text: '', artifacts: '', seconds: 0, note: '先调 wb_attach。' };
        const data = await call(base, `/api/tasks/${encodeURIComponent(taskId())}/tools/${encodeURIComponent(args.name)}`, {
          method: 'POST', body: { args: args.args || {} }, timeoutMs: 900000,
        });
        if (!data.ok) return { ok: false, tool: args.name, text: '', artifacts: '', seconds: 0, note: data.error };
        const arts = (data.artifacts || []).map((a) => `${a.id} ${a.w}×${a.h} ${a.gate_verdict}`).join('\n');
        return {
          ok: true, tool: args.name, text: data.text || '', artifacts: arts,
          seconds: Number(data.seconds) || 0,
          note: `${args.name} 完成（${data.seconds}s），产物：${(data.artifacts || []).map((a) => a.id).join(', ') || '无'}`,
        };
      },
    },

    {
      name: 'wb_free',
      description: 'Ask ComfyUI to unload models and free VRAM (the GPU is shared with other work).',
      parameters: { type: 'object', additionalProperties: false, properties: {} },
      output: {
        schema: {
          type: 'object', additionalProperties: false,
          properties: { ok: { type: 'boolean' }, body: { type: 'string' }, note: { type: 'string' } },
        },
        render: (_a, v) => renderText(v),
      },
      async execute() {
        const data = await call(base, '/api/comfy/free', { method: 'POST' });
        const body = JSON.stringify(data.result ?? {});
        return { ok: data.ok === true, body, note: data.ok ? `已请求释放显存：${body}` : data.error };
      },
    },
  ].map((tool) => defineTool(tool));
}
