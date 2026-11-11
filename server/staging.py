"""把任意来源的图送进 ComfyUI 的 input 目录并改写加载节点。

走 ComfyUI 官方的 POST /upload/image —— 不需要对 G: 有写权限（沙箱下也能跑）。
每次 job 一个子目录；清理是 best-effort（没有删除 API，无写权限时只是留垃圾）。
"""
import os
import re
import shutil
from pathlib import Path

import requests

from comfy_client import BASE

LOAD_IMAGE_FIELDS = {
    "LoadImage": "image",
    "LoadImageMask": "image",
    "LoadImageOutput": "image",
}
SUBFOLDER_ROOT = "wb_input"

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe(name):
    return _SAFE.sub("_", Path(name).name)[:80] or "x.png"


def _upload(path, subfolder):
    name = _safe(path)
    with open(path, "rb") as f:
        r = requests.post(f"{BASE}/upload/image",
                          files={"image": (name, f, "application/octet-stream")},
                          data={"subfolder": subfolder, "type": "input",
                                "overwrite": "true"}, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"上传到 ComfyUI 失败 HTTP {r.status_code}: {r.text[:200]}")
    info = r.json()
    sub = (info.get("subfolder") or "").strip("/")
    return f"{sub}/{info['name']}" if sub else info["name"]


def stage(graph, job_id, sources):
    """sources: {slot: 本地绝对路径}。返回改写记录。"""
    subfolder = f"{SUBFOLDER_ROOT}/{job_id}"
    records = []
    for nid, node in graph.items():
        field = LOAD_IMAGE_FIELDS.get(node.get("class_type"))
        if not field:
            continue
        inputs = node.get("inputs", {})
        value = inputs.get(field)
        if not isinstance(value, str):
            continue
        slot, src = "", None
        if value.startswith("STAGING:"):
            slot = value.split(":", 1)[1]
            src = sources.get(slot)
            if not src:
                raise RuntimeError(f"节点 {nid} 需要 {slot} 图，但这次没有提供")
        elif os.path.isabs(value):
            src, slot = value, f"n{nid}"
        else:
            continue
        if not os.path.isfile(src):
            raise RuntimeError(f"节点 {nid} 的源图不存在：{src}")
        inputs[field] = _upload(src, subfolder)
        records.append({"node": nid, "slot": slot, "src": src,
                        "comfy_path": inputs[field]})
    return records


def cleanup(job_id):
    """没有删除 API：有写权限就直接删，没有就留给后续手动清理。"""
    d = Path(r"G:\ComfyUI_new\input") / SUBFOLDER_ROOT / job_id
    try:
        if d.exists():
            shutil.rmtree(d)
    except Exception:
        pass
