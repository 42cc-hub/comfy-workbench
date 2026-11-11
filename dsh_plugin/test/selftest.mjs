/**
 * 插件离线自检：假 ctx 注册工具 → 真 HTTP 打通工作台。
 * 覆盖：wb_attach / wb_status / 页面提交 → wb_handoff 领取 / wb_finish / wb_say。
 */
import { writeFileSync } from 'node:fs';
import { apply } from '../lib/index.js';

const BASE = 'http://127.0.0.1:7185';
const TASK = 'smoke_20261030';
const out = {};

const tools = new Map();
const ctx = {
  tools: { register: (def) => { tools.set(def.name, def); return () => tools.delete(def.name); } },
  logger: { info: (m) => { out.log = (out.log || []).concat(m); }, debug: () => {} },
  effect: (fn) => fn(),
};
apply(ctx, { base: BASE });
out.registered = [...tools.keys()];

const agent = { id: 'test-session-0001', status: 'idle', followup: (m) => { out.followup = m.content?.[0]?.text; }, steer: (m) => { out.steer = m.content?.[0]?.text; } };
const exec = { agent };

const attach = tools.get('wb_attach');
out.attach = await attach.execute({ task: TASK }, exec);

const status = tools.get('wb_status');
out.status = await status.execute({}, exec);

// 页面侧提交一条请求
const created = await (await fetch(`${BASE}/api/tasks/${TASK}/requests`, {
  method: 'POST', headers: { 'content-type': 'application/json' },
  body: JSON.stringify({ kind: 'task', title: '自检请求', text: '画一张 832x1216 的测试图', spec: { template: 'il_t2i', width: 832, height: 1216 } }),
})).json();
out.created = created.request?.uid ?? created;

const handoff = tools.get('wb_handoff');
out.handoff = await handoff.execute({ wait_s: 3 }, exec);

const say = tools.get('wb_say');
out.say = await say.execute({ text: '插件自检：链路已通', level: 'highlight' }, exec);

const finish = tools.get('wb_finish');
out.finish = await finish.execute({ uid: out.handoff.uid, result: '自检完成' }, exec);

// 再领一次，应该空
out.handoff_empty = await handoff.execute({ wait_s: 1 }, exec);

const pending = await (await fetch(`${BASE}/internal/pending?task=${TASK}`)).json();
out.pending_after = pending.pending?.length ?? pending;

writeFileSync(new URL('./selftest.json', import.meta.url), JSON.stringify(out, null, 1));
console.log('selftest done');
process.exit(0);
