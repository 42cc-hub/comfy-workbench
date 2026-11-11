"""ComfyUI 客户端：提交、history、取图、WebSocket 进度、释放显存。

进度只能从 /ws 拿（HTTP 没有进度接口）；完成状态用 /history 轮询判断，不依赖 WS 完整性。
"""
import asyncio
import json
import os
import threading
import time
import uuid

import aiohttp
import requests

BASE = "http://127.0.0.1:7187"


class ComfyError(Exception):
    pass


def new_client_id():
    return uuid.uuid4().hex


def _fmt_node_errors(err):
    out = []
    for nid, info in (err.get("node_errors") or {}).items():
        cls = info.get("class_type", "?")
        for e in info.get("errors") or []:
            out.append(f"节点 {nid} {cls}: {e.get('message')} {e.get('details', '')}".strip())
    if err.get("error"):
        out.insert(0, str(err["error"].get("message") or err["error"]))
    return "; ".join(out)


def submit(graph, client_id):
    try:
        r = requests.post(f"{BASE}/prompt",
                          json={"prompt": graph, "client_id": client_id}, timeout=60)
    except Exception as e:
        raise ComfyError(f"连不上 ComfyUI：{type(e).__name__}: {e}") from e
    data = {}
    try:
        data = r.json()
    except Exception:
        pass
    if r.status_code != 200 or data.get("node_errors"):
        raise ComfyError(_fmt_node_errors(data) or f"提交失败 HTTP {r.status_code}")
    pid = data.get("prompt_id")
    if not pid:
        raise ComfyError(f"提交后没有 prompt_id：{data}")
    return pid


def history(prompt_id):
    try:
        r = requests.get(f"{BASE}/history/{prompt_id}", timeout=20)
        return r.json() or {}
    except Exception:
        return {}


def view(filename, subfolder="", type_="temp"):
    r = requests.get(f"{BASE}/view", timeout=60,
                     params={"filename": filename, "subfolder": subfolder, "type": type_})
    if r.status_code != 200:
        raise ComfyError(f"取图失败 HTTP {r.status_code}: {filename}")
    return r.content


def interrupt():
    try:
        requests.post(f"{BASE}/interrupt", json={}, timeout=10)
    except Exception:
        pass


def free(unload_models=True, free_memory=True):
    r = requests.post(f"{BASE}/free",
                      json={"unload_models": unload_models, "free_memory": free_memory},
                      timeout=30)
    return {"status": r.status_code, "body": r.text[:200]}


def queue():
    return requests.get(f"{BASE}/queue", timeout=10).json()


def alive():
    try:
        return requests.get(f"{BASE}/system_stats", timeout=5).status_code == 200
    except Exception:
        return False


class ProgressState:
    """prompt_id → {node, value, max, ts}，WS 线程写、worker 读。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._d = {}

    def update(self, prompt_id, node, value=None, mx=None, done=False):
        with self._lock:
            cur = self._d.setdefault(prompt_id, {})
            if node is not None:
                cur["node"] = node
            if value is not None:
                cur["value"] = value
            if mx is not None:
                cur["max"] = mx
            if done:
                cur["done"] = True
            cur["ts"] = time.time()

    def get(self, prompt_id):
        with self._lock:
            return dict(self._d.get(prompt_id) or {})

    def clear(self, prompt_id):
        with self._lock:
            self._d.pop(prompt_id, None)


class ProgressWS(threading.Thread):
    daemon = True

    def __init__(self, client_id, state):
        super().__init__(name="comfy-ws")
        self.client_id = client_id
        self.state = state
        self._stop_flag = threading.Event()

    def stop(self):
        self._stop_flag.set()

    def run(self):
        while not self._stop_flag.is_set():
            try:
                asyncio.run(self._session())
            except Exception as exc:
                # 静默重试会掩盖真正的 bug（例如方法名与 Thread 内部属性冲突），所以留一行输出
                print(f"[comfy-ws] {type(exc).__name__}: {exc}", flush=True)
                time.sleep(3)

    async def _session(self):
        url = f"{BASE.replace('http', 'ws')}/ws?clientId={self.client_id}"
        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(url, heartbeat=20) as ws:
                async for msg in ws:
                    if self._stop_flag.is_set():
                        return
                    if msg.type == aiohttp.WSMsgType.TEXT:
                        try:
                            ev = json.loads(msg.data)
                        except Exception:
                            continue
                        self._on_comfy_event(ev)
                    elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                        return

    def _on_comfy_event(self, ev):
        t = ev.get("type")
        d = ev.get("data") or {}
        pid = d.get("prompt_id")
        if os.environ.get("WB_WS_DEBUG"):
            try:
                with open(r"D:\dsh_workbench\state\run\ws_debug.log", "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"type": t, "pid": pid,
                                         "keys": sorted(d.keys())[:12],
                                         "value": d.get("value"), "max": d.get("max")},
                                        ensure_ascii=False) + "\n")
            except Exception:
                pass
        if not pid:
            return
        if t == "progress":
            self.state.update(pid, d.get("node"), d.get("value"), d.get("max"))
        elif t == "executing":
            if d.get("node") is None:
                self.state.update(pid, None, done=True)
            else:
                self.state.update(pid, d.get("node"))
        elif t == "execution_start":
            self.state.update(pid, None, 0, 0)
