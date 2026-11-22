"""右击资产时的信息卡数据：谱系 + 来源 job + 蒙版/标注摘要（只读，纯 CPU）。

页面原来右击只在右列给一张图的提示词；蒙版 / 标注 / 涂鸦 / 工具产物没有 job，就只剩
"没有提示词记录"一句。这里补上这些资产本身的数据：父/上游/下游、画布图层元信息、
蒙版覆盖率（红>127 / alpha>0 / 最大通道）、标注点数/边数/备注/标签、来源 job。
"""
import json

import annotations
import store


def _brief(a):
    return {"id": a["id"], "uid": a["uid"], "w": a.get("w"), "h": a.get("h")}


def _mask_stats(path):
    """蒙版覆盖率：口径与 repaint 归一一致（红通道白区为主），三个数都报出来避免误读。"""
    try:
        import numpy as np
        from PIL import Image
        with Image.open(path) as im:
            arr = np.asarray(im.convert("RGBA"))
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}
    n = int(arr.shape[0] * arr.shape[1])
    if not n:
        return {"error": "空图"}
    r, g, b, a = arr[..., 0], arr[..., 1], arr[..., 2], arr[..., 3]
    return {
        "pixels": n,
        "size": [int(arr.shape[1]), int(arr.shape[0])],
        "red_gt127_pct": round(100.0 * float((r > 127).mean()), 2),
        "alpha_gt0_pct": round(100.0 * float((a > 0).mean()), 2),
        "max_channel_gt127_pct": round(
            100.0 * float((np.maximum(np.maximum(r, g), b) > 127).mean()), 2),
        "mean_rgb": [int(r.mean()), int(g.mean()), int(b.mean())],
    }


def build(uid):
    art = store.get_artifact(uid)
    tid = art["task_id"]
    rows = store.list_artifacts(tid, state="kept") + store.list_artifacts(tid, state="trashed")
    by_uid = {a["uid"]: a for a in rows}
    try:
        meta = json.loads(art.get("meta") or "{}")
    except Exception:
        meta = {}

    def ref(one_uid):
        a = by_uid.get(one_uid)
        if a:
            return _brief(a)
        return {"uid": one_uid, "id": str(one_uid).split(":")[-1], "missing": True}

    parent = _brief(by_uid[art["parent_uid"]]) if art.get("parent_uid") in by_uid else None
    inputs = [ref(u) for u in (meta.get("inputs") or [])]
    children = []
    for a in rows:
        if a["uid"] == art["uid"]:
            continue
        try:
            m = json.loads(a.get("meta") or "{}")
        except Exception:
            m = {}
        if a.get("parent_uid") == art["uid"] or art["uid"] in (m.get("inputs") or []):
            children.append(_brief(a))

    job = None
    juid = meta.get("job_uid")
    if juid:
        for j in store.list_jobs(tid):
            if j.get("uid") == juid:
                job = {"id": j.get("id"), "uid": j.get("uid"),
                       "title": j.get("title"), "status": j.get("status")}
                break

    info = {
        "ok": True,
        "artifact": _brief(art),
        "kind": art.get("kind"),
        "prefix": art.get("prefix"),
        "state": art.get("state"),
        "origin": art.get("origin"),
        "label": art.get("label"),
        "bytes": art.get("bytes"),
        "sha256": art.get("sha256"),
        "created_at": art.get("created_at"),
        "mtime": art.get("mtime"),
        "gate": {"verdict": art.get("gate_verdict"),
                 "release": art.get("gate_release"),
                 "tags": art.get("gate_tags")},
        "parent": parent,
        "inputs": inputs,
        "children": children,
        "job": job,
        "human_canvas": meta.get("human_canvas"),
        "meta": meta,
    }

    if art.get("kind") == "annotation":
        try:
            ann = annotations.load(art)
            vec = ann.get("vector") or {}
            nodes = vec.get("nodes") or []
            info["annotation"] = {
                "nodes": len(nodes),
                "edges": len(vec.get("edges") or []),
                "layers": len((ann.get("raster") or {}).get("layers") or []),
                "notes": ann.get("notes") or "",
                "labels": [str(n.get("label")) for n in nodes if n.get("label")][:24],
                "image_uid": ann.get("image_uid") or "",
            }
        except Exception as e:
            info["annotation"] = {"error": f"{type(e).__name__}: {e}"}
    elif str(art.get("id") or "").startswith("M"):
        try:
            info["mask"] = _mask_stats(store.artifact_abs_path(art))
        except Exception as e:
            info["mask"] = {"error": f"{type(e).__name__}: {e}"}

    return info
