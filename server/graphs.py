"""模板 + 槽位 → 具体 API graph。

槽位约定（agent 手写模板也用同一套）：
  节点上  _meta: {"dsh_slot": "<slot>"}
  文件头  _dsh:  {"engine","base_field","roles":{model,clip,vae}}
"""
import copy
import json
import random
from pathlib import Path

import config

_SIZE_FIELDS = {
    "size": ("width", "height"),
    "crop_size": ("manual_width", "manual_height"),
}


class GraphError(Exception):
    pass


def _paths():
    return sorted(config.TEMPLATE_DIR.glob("*.json"))


def list_templates():
    out = []
    for p in _paths():
        try:
            tpl = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        dsh = tpl.get("_dsh", {})
        out.append({
            "file": p.name,
            "name": dsh.get("name", p.stem),
            "engine": dsh.get("engine", ""),
            "desc": dsh.get("desc", ""),
            "base_field": dsh.get("base_field", ""),
        })
    return out


def load_template(name):
    """name 可以是 _dsh.name，也可以是文件名（含或不含 .json）。"""
    for p in _paths():
        tpl = json.loads(p.read_text(encoding="utf-8"))
        dsh = tpl.get("_dsh", {})
        if name in (dsh.get("name"), p.stem, p.name):
            return tpl, dsh
    raise GraphError(f"没有这个模板：{name}（可用：{', '.join(t['name'] for t in list_templates())}）")


def _insert_loras(graph, dsh, loras):
    roles = dsh.get("roles") or {}
    if not loras:
        return graph
    if "model" not in roles or "clip" not in roles:
        raise GraphError("模板没有声明 roles.model / roles.clip，无法叠 LoRA")
    model_ref = tuple(roles["model"])
    clip_ref = tuple(roles["clip"])
    nid = max((int(k) for k in graph if str(k).isdigit()), default=0) + 1
    inserted = set()          # 刚插进来的 LoRA 节点：它们的引用是对的，不能被下面的改写扫到
    prev_model, prev_clip = model_ref, clip_ref
    for L in loras:
        if not isinstance(L, dict) or not L.get("name"):
            raise GraphError("loras 条目需要 name")
        graph[str(nid)] = {
            "class_type": "LoraLoader",
            "inputs": {
                "model": [prev_model[0], prev_model[1]],
                "clip": [prev_clip[0], prev_clip[1]],
                "lora_name": L["name"],
                "strength_model": float(L.get("strength_model", 1.0)),
                "strength_clip": float(L.get("strength_clip", 1.0)),
            },
        }
        inserted.add(str(nid))
        prev_model, prev_clip = (str(nid), 0), (str(nid), 1)
        nid += 1
    for nid_key, node in graph.items():
        if nid_key in inserted:
            continue
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs", {})
        for field, val in list(inputs.items()):
            if isinstance(val, list) and len(val) == 2 and isinstance(val[0], str):
                if (val[0], val[1]) == model_ref:
                    inputs[field] = [prev_model[0], prev_model[1]]
                elif (val[0], val[1]) == clip_ref:
                    inputs[field] = [prev_clip[0], prev_clip[1]]
    return graph


def _align8(value):
    """对齐到 8 的倍数（ComfyUI 的 latent 尺寸要求）。"""
    return max(8, int(round(float(value) / 8.0)) * 8)


def build(name, spec, source_sizes=None):
    """按模板 + spec 构图。source_sizes 可选：{slot: (w, h)}，用于按源图比例补尺寸。"""
    spec = dict(spec or {})
    tpl, dsh = load_template(name)
    graph = copy.deepcopy({k: v for k, v in tpl.items() if k != "_dsh"})
    dsh = copy.deepcopy(dsh)

    base_field = dsh.get("base_field") or ""
    base_value = spec.get("base")

    seed = spec.get("seed")
    if seed is None or int(seed) < 0:
        seed = random.randrange(0, 2 ** 31 - 1)

    overrides = spec.get("extra_inputs") or {}
    scale_nodes = []

    for nid, node in graph.items():
        if not isinstance(node, dict):
            continue
        inputs = node.setdefault("inputs", {})
        slot = (node.get("_meta") or {}).get("dsh_slot")

        for field, value in (overrides.get(nid) or {}).items():
            inputs[field] = value

        if slot == "base" and base_value and base_field:
            inputs[base_field] = base_value
        elif slot == "positive":
            inputs["text"] = spec.get("prompt", "")
        elif slot == "negative":
            inputs["text"] = spec.get("negative", "")
        elif slot == "sampler":
            for k in ("steps", "cfg", "sampler_name", "scheduler", "denoise"):
                if k in spec and k in inputs:
                    inputs[k] = spec[k]
            inputs["seed"] = int(seed)
        elif slot in _SIZE_FIELDS:
            fw, fh = _SIZE_FIELDS[slot]
            if spec.get("width") is not None and fw in inputs:
                inputs[fw] = int(spec["width"])
            if spec.get("height") is not None and fh in inputs:
                inputs[fh] = int(spec["height"])
            if fw in inputs and fh in inputs:
                has_w = spec.get("width") is not None
                has_h = spec.get("height") is not None
                src = (source_sizes or {}).get("init")
                if src and src[0] and src[1]:
                    sw, sh = float(src[0]), float(src[1])
                    w, h = int(inputs[fw]), int(inputs[fh])
                    if has_w and not has_h:
                        h = _align8(w * sh / sw)
                    elif has_h and not has_w:
                        w = _align8(h * sw / sh)
                    elif not has_w and not has_h:
                        h = _align8(w * sh / sw)
                    inputs[fw], inputs[fh] = w, h
                elif has_w != has_h:
                    raise GraphError(
                        f"{dsh.get('name', name)} 的宽高只给了一个维度，又没有源图可推断比例；"
                        "width 和 height 要么都给，要么给 init_image 让它按源图比例算")
        elif slot == "lllite":
            # ControlNet / LLLite 应用节点：模型权重与强度走 spec，其余（image/model 连线）由模板定
            if spec.get("lllite_model"):
                inputs["lllite_name"] = spec["lllite_model"]
            for key in ("strength", "start_percent", "end_percent"):
                if spec.get(key) is not None and key in inputs:
                    inputs[key] = float(spec[key])
        elif slot == "init_image":
            inputs["image"] = "STAGING:init"
        elif slot == "control_image":
            inputs["image"] = "STAGING:control"      # 第二张图：骨架/控制图
        elif slot == "init_scale":
            scale_nodes.append(nid)                  # 后面统一算目标尺寸
        elif slot == "mask_image":
            inputs["image"] = "STAGING:mask"
        elif slot == "upscale_model" and spec.get("upscale_model"):
            inputs["model_name"] = spec["upscale_model"]

    # init_scale：img2img 的底图缩放节点
    #   给了 width/height → 缩到目标画布（只给一边按底图比例补另一边）
    #   一个都没给   → 删掉这个节点，直接按底图原尺寸出图
    if scale_nodes:
        has_w = spec.get("width") is not None
        has_h = spec.get("height") is not None
        src = (source_sizes or {}).get("init")
        for nid in scale_nodes:
            node = graph.get(nid)
            if not isinstance(node, dict):
                continue
            if not has_w and not has_h:
                upstream = list((node.get("inputs") or {}).get("image") or [])
                graph.pop(nid, None)
                for other in graph.values():
                    if not isinstance(other, dict):
                        continue
                    for field, val in (other.get("inputs") or {}).items():
                        if isinstance(val, list) and len(val) == 2 and val[0] == nid:
                            other["inputs"][field] = upstream
                continue
            w = spec.get("width")
            h = spec.get("height")
            if src and src[0] and src[1]:
                sw, sh = float(src[0]), float(src[1])
                if has_w and not has_h:
                    h = _align8(float(w) * sh / sw)
                elif has_h and not has_w:
                    w = _align8(float(h) * sw / sh)
            elif has_w != has_h:
                raise GraphError(f"{dsh.get('name', name)} 只给了一个维度、又没有底图可以推比例；"
                                 "width/height 要么都给，要么都不给（按底图尺寸）")
            node["inputs"]["width"] = int(w)
            node["inputs"]["height"] = int(h)

    graph = _insert_loras(graph, dsh, spec.get("loras") or [])

    meta = {
        "template": dsh.get("name", name),
        "engine": dsh.get("engine", ""),
        "seed": int(seed),
        "base": base_value or "",
        "loras": spec.get("loras") or [],
        "spec": spec,
    }
    return graph, meta
