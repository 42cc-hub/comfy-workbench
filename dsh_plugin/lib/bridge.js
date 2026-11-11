/**
 * 到本地工作台（Flask，默认 127.0.0.1:7185）的 HTTP 客户端。
 *
 * 只用全局 fetch —— profile 插件由普通 Node 解析加载，裸 `@deepseek-ai/...`
 * 说明符在安装目录之外解析不到，所以整个插件只依赖 `node:*` 和自己的文件。
 */

export const DEFAULT_BASE = 'http://127.0.0.1:7185';

/**
 * 调一次工作台接口。
 * @param {string} base - 工作台根地址。
 * @param {string} path - 以 / 开头的路径。
 * @param {{method?: string, body?: unknown, query?: object, timeoutMs?: number}} [options] - 请求选项。
 * @returns {Promise<object>} 解析后的 JSON；非 JSON 也包成 {ok:false,error}。
 */
export async function call(base, path, options = {}) {
  const { method = 'GET', body, query, timeoutMs = 15000 } = options;
  const url = new URL(path, base || DEFAULT_BASE);
  for (const [key, value] of Object.entries(query || {})) {
    if (value !== undefined && value !== null) url.searchParams.set(key, String(value));
  }
  const init = { method, headers: {} };
  if (body !== undefined) {
    init.headers['content-type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  init.signal = AbortSignal.timeout(timeoutMs);
  let response;
  try {
    response = await fetch(url, init);
  } catch (error) {
    return { ok: false, error: `工作台连不上（${url.origin}）：${error?.message ?? error}` };
  }
  const text = await response.text();
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    data = { ok: false, error: text.slice(0, 300) };
  }
  if (!response.ok) {
    return { ok: false, error: data?.error ?? `HTTP ${response.status}`, status: response.status };
  }
  return data;
}

/**
 * multipart/form-data 调用（导入外部文件用；不经过 JSON 序列化）
 * @param {string} base
 * @param {string} path
 * @param {FormData} form
 * @param {number} [timeoutMs]
 */
export async function callForm(base, path, form, timeoutMs = 60000) {
  const url = new URL(path, base || DEFAULT_BASE);
  const init = { method: 'POST', body: form, signal: AbortSignal.timeout(timeoutMs) };
  let response;
  try {
    response = await fetch(url, init);
  } catch (error) {
    return { ok: false, error: `连不上服务端 ${url.origin}：${error?.message ?? error}` };
  }
  const text = await response.text();
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    data = { ok: false, error: text.slice(0, 300) };
  }
  if (!response.ok) return { ok: false, error: data?.error || `HTTP ${response.status}` };
  return data;
}
