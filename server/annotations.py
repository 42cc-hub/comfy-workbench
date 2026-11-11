"""Canvas 标注（A##）的统一格式与落盘。

人工画布（`/api/canvas/submit`）和自动检测（`wb_tool pose`）都走这里，
保证「标注」只有一种 JSON 结构、一种登记方式 —— 检测出来的关键点因此能直接
在资产图里当 A## 节点打开、并被人接着改。

结构（与 human_canvas 提交体一致）：
  {tool, version, task, image_uid, size, notes,
   raster: {layers: [...]}, vector: {nodes: [{id,x,y,label}], edges: [{a,b}]},
   artifacts: [...], submitted_at}
"""
import io
import json
import time
from pathlib import Path

import events
import store

SCHEMA_VERSION = 1


def build(task_id, image_uid, size, vector, notes="", layers=None, artifacts=None,
          tool="human-canvas"):
    return {
        "tool": tool,
        "version": SCHEMA_VERSION,
        "task": task_id,
        "image_uid": image_uid,
        "size": size,
        "notes": notes,
        "raster": {"layers": layers or []},
        "vector": {
            "nodes": list((vector or {}).get("nodes") or []),
            "edges": list((vector or {}).get("edges") or []),
        },
        "artifacts": artifacts or [],
        "submitted_at": time.time(),
    }


def load(art):
    """读回一份标注：以任务里 canvas/annotation_*.json 为准（资产目录里那份是登记副本）。"""
    meta = art.get("meta") or "{}"
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except Exception:
            meta = {}
    rel = (meta or {}).get("annotation") or ""
    task = store.get_task(art["task_id"])
    cands = []
    if rel:
        cands.append(store.task_root(task) / rel)
    try:
        cands.append(store.artifact_abs_path(art))
    except Exception:
        pass
    last = None
    for path in cands:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception as e:
            last = e
            continue
        if isinstance(data, dict) and ("vector" in data or "tool" in data):
            return data
        last = ValueError(f"{path} 不是标注结构")
    raise ValueError(f"标注内容读不了：{last}")


def has_content(annotation):
    """空标注（没点/边、没备注）不建资产 —— 人工只画蒙版时不该多出一个 A##。"""
    return bool(annotation["vector"]["nodes"]
                or annotation["vector"]["edges"]
                or (annotation.get("notes") or "").strip())


def register(task_id, annotation, base_uid, label="标注数据", thumbnail=True):
    """写 canvas/annotation_*.json + 登记 A## + 渲染预览缩略图。返回 artifact。"""
    task = store.get_task(task_id)
    out_dir = store.task_root(task) / "canvas"
    out_dir.mkdir(parents=True, exist_ok=True)
    fname = f"annotation_{time.strftime('%Y%m%d-%H%M%S')}.json"
    text = json.dumps(annotation, ensure_ascii=False, indent=1)
    (out_dir / fname).write_text(text, encoding="utf-8")

    art = store.add_artifact(
        task_id, text.encode("utf-8"), fname, kind="annotation",
        origin=annotation.get("tool") or "human-canvas", prefix="A", label=label,
        parent_uid=base_uid or None,
        meta={"annotation": f"canvas/{fname}",
              "nodes": len(annotation["vector"]["nodes"]),
              "edges": len(annotation["vector"]["edges"])})
    art = store.set_gate(art["uid"], verdict="OK", note="annotation：标注数据不是画面")
    if thumbnail:
        try:
            render_thumbnail(task_id, annotation, base_uid, art["id"])
        except Exception:
            pass
    events.publish("artifact.added", {"artifact": art}, task_id)
    return art


def render_thumbnail(task_id, annotation, base_uid, art_id):
    """底图压暗 + 边 + 点 + label，存成该 A## 的缩略图。"""
    from PIL import Image as _Im, ImageDraw as _Dr

    base = None
    if base_uid:
        try:
            base = _Im.open(store.artifact_abs_path(store.get_artifact(base_uid))).convert("RGB")
        except Exception:
            base = None
    if base is None:
        size = annotation.get("size") or [832, 1216]
        base = _Im.new("RGB", (int(size[0]), int(size[1])), (18, 18, 22))
    prev = _Im.eval(base, lambda v: v * 0.55)
    dr = _Dr.Draw(prev)
    pts = {}
    for n in annotation["vector"]["nodes"]:
        pts[n["id"]] = (n["x"], n["y"])
        dr.ellipse([n["x"] - 5, n["y"] - 5, n["x"] + 5, n["y"] + 5],
                   fill=(255, 96, 96), outline=(255, 255, 255))
    for e in annotation["vector"]["edges"]:
        a, b = pts.get(e.get("a")), pts.get(e.get("b"))
        if a and b:
            dr.line([a, b], fill=(120, 220, 255), width=3)
    for n in annotation["vector"]["nodes"]:
        if n.get("label"):
            dr.text((n["x"] + 7, n["y"] - 7), str(n["label"])[:24], fill=(255, 255, 255))
    tp = store.THUMB_DIR / task_id / (art_id + ".webp")
    tp.parent.mkdir(parents=True, exist_ok=True)
    prev.save(tp, "WEBP", quality=86)
