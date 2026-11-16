"""GPU 显存占用采样：服务端常驻 1 Hz，环形缓冲保留最近 2 分钟。

页面上的 VRAM 徽标原来只显示"此刻空闲多少"，采一次就丢；跑图时想按占用曲线判断
进度（模型加载那一段抬升、KSampler 期间走平）就看不到。这里在服务端一直采，
点击徽标时读最近 120 秒。只调用 ComfyUI 的 GET /system_stats，不占 GPU。
"""
import collections
import threading
import time

import comfy

INTERVAL = 1.0          # 采样周期（秒）
WINDOW = 120            # 保留多少秒

_samples = collections.deque(maxlen=WINDOW)
_lock = threading.Lock()
_started = False


def _probe():
    """返回一条采样；ComfyUI 不可达时返回带 ok=False 的占位，让曲线断在那里。"""
    try:
        stats = comfy.get("/system_stats", timeout=1.5)
    except Exception:
        return {"t": time.time(), "used": 0, "total": 0, "ok": False}
    dev = (stats.get("devices") or [{}])[0] or {}
    total = int(dev.get("vram_total") or 0)
    free = int(dev.get("vram_free") or 0)
    if not total:
        return {"t": time.time(), "used": 0, "total": 0, "ok": False}
    used = max(0, total - free)
    return {"t": time.time(), "used": used, "total": total, "ok": True}


def _loop():
    while True:
        s = _probe()
        with _lock:
            _samples.append(s)
        time.sleep(INTERVAL)


def ensure_started():
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="gpu-sampler").start()


def history(seconds=WINDOW):
    ensure_started()
    now = time.time()
    cut = now - max(1.0, float(seconds))
    with _lock:
        rows = [r for r in _samples if r["t"] >= cut]
    ok_rows = [r for r in rows if r["ok"]]
    total = ok_rows[-1]["total"] if ok_rows else 0
    current = ok_rows[-1]["used"] if ok_rows else 0
    peak = max((r["used"] for r in ok_rows), default=0)
    return {
        "interval": INTERVAL,
        "window": int(seconds),
        "total": total,
        "current_used": current,
        "peak_used": peak,
        "samples": [
            {"t": round(r["t"], 2), "used": r["used"], "total": r["total"], "ok": r["ok"]}
            for r in rows
        ],
    }
