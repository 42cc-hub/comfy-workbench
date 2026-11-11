"""提交前校验：节点类存在、必填输入齐全、引用都指向存在的节点。不需要 GPU。"""
import json
import threading
import time

import comfy

_cache = {"t": 0.0, "info": None}
_lock = threading.Lock()
_TTL = 300.0


def object_info(force=False):
    with _lock:
        if force or not _cache["info"] or time.time() - _cache["t"] > _TTL:
            _cache["info"] = comfy.get("/object_info", timeout=60)
            _cache["t"] = time.time()
        return _cache["info"]


def _refs(inputs):
    for k, v in inputs.items():
        if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and isinstance(v[1], int):
            yield k, v


def validate(graph):
    """返回 (ok, errors)。错误写成「节点 3 KSampler: 缺少必填 cfg」这种能直接照抄修改的形式。"""
    info = object_info()
    errors = []
    for nid, node in graph.items():
        if not isinstance(node, dict) or "class_type" not in node:
            errors.append(f"节点 {nid}: 不是合法的节点对象（缺 class_type）")
            continue
        cls = node["class_type"]
        if cls not in info:
            errors.append(f"节点 {nid}: 未知节点类 {cls}（本机没有这个节点）")
            continue
        spec = info[cls].get("input", {})
        required = spec.get("required", {}) or {}
        inputs = node.get("inputs", {}) or {}
        for field in required:
            if field not in inputs:
                errors.append(f"节点 {nid} {cls}: 缺少必填输入 {field}")
        for field, ref in _refs(inputs):
            if ref[0] not in graph:
                errors.append(f"节点 {nid} {cls}: 输入 {field} 指向不存在的节点 {ref[0]}")
    # 依赖环检测（ComfyUI 会拒绝自环/环；这里提前给出更容易读的错误）
    state = {}

    def walk(nid, trail):
        mark = state.get(nid)
        if mark == "done":
            return None
        if mark == "visiting":
            return trail + [nid]
        state[nid] = "visiting"
        node = graph.get(nid)
        if isinstance(node, dict):
            for _field, ref in _refs(node.get("inputs", {}) or {}):
                if ref[0] in graph:
                    found = walk(ref[0], trail + [nid])
                    if found:
                        return found
        state[nid] = "done"
        return None

    for nid in list(graph.keys()):
        if nid in state:
            continue
        loop = walk(nid, [])
        if loop:
            chain = " -> ".join(loop + [loop[0]] if loop[0] != loop[-1] else loop)
            errors.append(f"节点 {loop[0]}: 依赖环 {chain}（图里有循环引用，ComfyUI 会拒绝）")
            break

    # 输出节点
    if not any(n.get("class_type") in ("PreviewImage", "SaveImage", "ImageSave") or
               str(n.get("class_type", "")).startswith("Save")
               for n in graph.values() if isinstance(n, dict)):
        errors.append("图里没有输出节点（PreviewImage / SaveImage）")
    return (not errors), errors


def strip(graph):
    """去掉模板里的 _dsh 与 _meta，只留 ComfyUI 认识的东西。"""
    out = {}
    for nid, node in graph.items():
        if nid == "_dsh":
            continue
        clean = {k: v for k, v in node.items() if k != "_meta"}
        out[nid] = clean
    return out


def dumps(graph):
    return json.dumps(graph, ensure_ascii=False, indent=1, sort_keys=True)
