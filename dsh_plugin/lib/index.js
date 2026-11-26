/**
 * comfy-workbench —— 把本地 ComfyUI 工作台接进 DSH。
 *
 * 两条路都通：
 *  1. 拉：agent 调 `wb_handoff` 长轮询等页面提交；
 *  2. 推：本插件的定时器盯 `/internal/pending`，有新请求就 `inject + followup`
 *     唤醒绑定的会话（agent 空闲时 followup 起新回合，运行中只用 inject 不打断）。
 *
 * 只依赖 node:* 和自己的文件：profile 插件由普通 Node 解析加载，裸
 * `@deepseek-ai/...` 说明符在安装目录之外解析不到。
 *
 * @module dsh-comfy-workbench
 */
import { call, DEFAULT_BASE } from './bridge.js';
import { buildTools } from './tools.js';

/** Cordis 插件名。 */
export const name = 'comfy-workbench';

/** 只贡献工具，不依赖其他服务。 */
export const inject = ['tools'];

const WAKE_TICK_MS = 1500;
const NOTIFIED_CAP = 200;

/** 插件运行态：绑定的会话、任务、以及已经推送过唤醒的请求。 */
const state = {
  agent: null,
  sessionId: null,
  taskId: null,
  notified: new Set(),
  seenJobs: new Set(),   // 已经闹钟提醒过的 job uid
  since: 0,              // 已消费到的事件时间（秒），wb_wait 与闹钟共用
  waiting: 0,            // 正在 wb_wait 里等：此时闹钟闭嘴，避免双重打扰
};

/**
 * 挂载插件。
 * @param {object} ctx - Cordis 插件上下文。
 * @param {{base?: string}} [config] - profile patch 里的配置。
 * @returns {void}
 */
export function apply(ctx, config = {}) {
  // 一个插件的注册失败不该拖垮整棵组合树：任何异常只记录，不抛出。
  try {
    const base = config?.base || DEFAULT_BASE;
    const remember = (info) => {
      if (info.sessionId) state.sessionId = info.sessionId;
      if (info.taskId) state.taskId = info.taskId;
      if (info.agent) state.agent = info.agent;
      // 绑定时把游标定在"现在"，否则会把历史 job 全当新事件推一遍
      if (!state.since) state.since = Date.now() / 1000;
    };

    const disposers = [];
    for (const tool of buildTools(state, base, remember)) {
      try {
        const dispose = ctx.tools.register(tool);
        if (typeof dispose === 'function') disposers.push(dispose);
      } catch (error) {
        warn(ctx, `comfy-workbench: 工具 ${tool?.name} 注册失败：${error?.message ?? error}`);
      }
    }

    const timer = setInterval(() => {
      wakeTick(base).catch((error) => {
        warn(ctx, `comfy-workbench wake: ${error?.message ?? error}`);
      });
    }, WAKE_TICK_MS);

    const teardown = () => {
      clearInterval(timer);
      for (const dispose of disposers) {
        try {
          dispose();
        } catch {
          // 注销失败不影响卸载
        }
      }
    };
    if (typeof ctx.effect === 'function') ctx.effect(() => teardown);
    info(ctx, `comfy-workbench ready (base=${base})`);
  } catch (error) {
    warn(ctx, `comfy-workbench: 挂载失败（插件不生效，Host 继续运行）：${error?.message ?? error}`);
  }
}

/**
 * 一次唤醒检查：有新请求就注入一条消息并唤醒绑定的会话。
 * @param {string} base - 工作台地址。
 * @returns {Promise<void>}
 */
async function wakeTick(base) {
  if (!state.taskId || !state.agent) return;
  const data = await call(base, '/internal/pending', { query: { task: state.taskId }, timeoutMs: 4000 });
  if (data.ok && Array.isArray(data.pending)) {
    for (const item of data.pending) {
      if (state.notified.has(item.uid)) continue;
      state.notified.add(item.uid);
      while (state.notified.size > NOTIFIED_CAP) {
        const oldest = state.notified.values().next().value;
        state.notified.delete(oldest);
      }
      deliver(item);
    }
  }
  // 完成闹钟：job 结束/失败就给 agent 推一条消息（wb_wait 正在等时不推，避免双重打扰）
  if (state.waiting > 0) return;
  const waited = await call(base, '/internal/wait',
    { query: { task: state.taskId, wait: 0, since: state.since || 0, no_requests: 1 }, timeoutMs: 8000 });
  if (!waited.ok) return;
  if (waited.since) state.since = waited.since;
  for (const ev of (waited.events || [])) {
    if (ev.kind !== 'job' || !ev.uid || state.seenJobs.has(ev.uid)) continue;
    state.seenJobs.add(ev.uid);
    while (state.seenJobs.size > NOTIFIED_CAP) {
      const oldest = state.seenJobs.values().next().value;
      state.seenJobs.delete(oldest);
    }
    deliverAlarm(ev);
  }
}

/**
 * 把一条页面请求送进会话。
 * @param {{uid: string, kind: string, title: string}} item - 待处理的请求。
 * @returns {void}
 */
function deliver(item) {
  const agent = state.agent;
  if (!agent) return;
  const label = item.kind === 'chat' ? '页面消息' : '页面请求';
  const text = `[工作台] ${label} ${item.uid}${item.title ? '：' + item.title : ''}。`
    + '调 wb_handoff 取回完整内容（spec/参数/引用图），处理完用 wb_finish 关掉它。';
  const message = {
    id: globalThis.crypto.randomUUID(),
    role: 'user',
    content: [{ type: 'text', text }],
    source: { kind: 'plugin', plugin: 'comfy-workbench', form: 'relay' },
  };
  try {
    const running = agent.status === 'running';
    if (running && typeof agent.steer === 'function') agent.steer(message);
    else if (typeof agent.followup === 'function') agent.followup(message);
  } catch {
    // 唤醒失败时让拉取路径兜底，不打断工具流程
  }
}


/**
 * 完成闹钟：把"某个 job 结束/失败"作为一条消息推进会话。
 * 只报事实与产物编号，附一句纪律提醒；是否继续由 agent 决定。
 * @param {{id: string, status: string, error?: string, artifacts?: object[]}} ev
 * @returns {void}
 */
function deliverAlarm(ev) {
  const agent = state.agent;
  if (!agent) return;
  const arts = (ev.artifacts || []).map((a) => `${a.id} ${a.w}×${a.h}`).join(', ') || '（没产出资产）';
  const head = ev.status === 'failed'
    ? `${ev.id} 失败：${String(ev.error || '').slice(0, 200)}`
    : `${ev.id} 完成 → ${arts}`;
  const text = `[工作台·闹钟] ${head}。`
    + '这是提醒不是指令：要不要继续排、要不要交付由你决定。'
    + '看图判断交给用户（页面大图/对比卡），不要自己读图或裁剪放大检查细节；'
    + '接着排下一张，或调 wb_handoff 接新需求。';
  const message = {
    id: globalThis.crypto.randomUUID(),
    role: 'user',
    content: [{ type: 'text', text }],
    source: { kind: 'plugin', plugin: 'comfy-workbench', form: 'alarm' },
  };
  try {
    const running = agent.status === 'running';
    if (running && typeof agent.steer === 'function') agent.steer(message);
    else if (typeof agent.followup === 'function') agent.followup(message);
  } catch {
    // 推送失败就让 wb_wait / wb_status 兜底
  }
}

/** 记一行日志，不依赖具体的 logger 形状。 */
function info(ctx, message) {
  if (typeof ctx.logger?.info === 'function') ctx.logger.info(message);
}

/** 记一行警告，同上。 */
function warn(ctx, message) {
  if (typeof ctx.logger?.warn === 'function') ctx.logger.warn(message);
  else if (typeof ctx.logger?.info === 'function') ctx.logger.info(message);
}

/** 仅供本地验证脚本读取内部状态（不影响注册表）。 */
export { state, wakeTick };
