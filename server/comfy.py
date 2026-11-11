"""ComfyUI 只读探针。只调用 GET 接口，绝不提交 prompt / 不占 GPU。"""
import requests

BASE = "http://127.0.0.1:7187"


def get(path, timeout=4):
    r = requests.get(BASE + path, timeout=timeout)
    r.raise_for_status()
    return r.json()


def alive():
    try:
        stats = get("/system_stats", 3)
        sysinfo = stats.get("system", {})
        return {
            "ok": True,
            "base": BASE,
            "comfyui_version": sysinfo.get("comfyui_version"),
            "ram_total": sysinfo.get("ram_total"),
            "ram_free": sysinfo.get("ram_free"),
            "devices": [
                {k: d.get(k) for k in ("name", "vram_total", "vram_free", "torch_vram_total")}
                for d in stats.get("devices", [])
            ],
        }
    except Exception as e:
        return {"ok": False, "base": BASE, "error": f"{type(e).__name__}: {e}"}


def enum(node, field):
    """枚举输入有两种形状并存：旧版 [ [options], {...} ]，0.24+ 版 [ "COMBO", {"options": [...]} ]。"""
    info = get(f"/object_info/{node}")
    spec = info.get(node, {}).get("input", {}).get("required", {}).get(field)
    if not spec:
        return []
    head = spec[0]
    if isinstance(head, list):
        return head
    if head == "COMBO" and len(spec) > 1 and isinstance(spec[1], dict):
        return spec[1].get("options", []) or []
    return []


def checkpoints():
    return enum("CheckpointLoaderSimple", "ckpt_name")


def loras():
    return enum("LoraLoader", "lora_name")


def queue():
    q = get("/queue")
    return {"running": q.get("queue_running", []), "pending": q.get("queue_pending", [])}
