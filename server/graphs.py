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


def _align_to(value, step):
    """按模板声明的尺寸对齐（MOSS 要求 16 的倍数，其余是 8）。用 +0.5 取整，避开 Python 的银行家舍入。"""
    step = int(step or 8)
    return max(step, int(float(value) / float(step) + 0.5) * step)


MOSS_LABELS = ("object", "character", "text")


def check_moss_prompt(prompt):
    """校验 MOSS 的结构化提示词（JSON 布局），返回 (kind, warnings)。

    kind: "json" = 已是模型要的 abs_centralized/yxyx 布局；"text" = 普通自然语言 caption。
    「草稿格式」（abs/xyxy）会**直接报错**——它和模型要的坐标系不同，放过去只会静默摆错位置。
    规范来自 moss-image-prompt-enhancer 的 compile_prompt.py（草稿 → 编译），这里只做派发前体检。
    """
    text = str(prompt or "").strip()
    if not text.startswith("{"):
        return "text", []
    try:
        data = json.loads(text)
    except Exception as e:
        raise GraphError("prompt 看起来是 JSON 但解析失败：%s。"
                         "（MOSS 的布局提示词请用 moss-image-prompt-enhancer 的 compile_prompt.py 生成，"
                         "输出必须是单行 JSON）" % e)
    if not isinstance(data, dict):
        raise GraphError("MOSS 结构化提示词必须是 JSON 对象（summary + items）")
    for k, v in (("bbox_coord_space", "abs_centralized"), ("bbox_format", "yxyx")):
        if k in data and data[k] != v:
            raise GraphError(
                "这是**草稿格式**（%s=%r），MOSS 要 %r。先用 moss-image-prompt-enhancer 的 "
                "compile_prompt.py 把 draft.json 编译成单行 prompt.txt 再喂进来。" % (k, data[k], v))
    items = data.get("items")
    if not isinstance(items, list) or not items:
        raise GraphError("MOSS 布局 JSON 缺少非空的 items[]（每项要有 label / bbox）")
    warnings = []
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            raise GraphError("items[%d] 不是对象" % i)
        label = it.get("label")
        if label not in MOSS_LABELS:
            warnings.append("items[%d].label=%r 不在规范词表 object/character/text 里" % (i, label))
        bbox = it.get("bbox")
        if not (isinstance(bbox, list) and len(bbox) == 4 and all(isinstance(x, (int, float)) for x in bbox)):
            raise GraphError("items[%d].bbox 必须是 4 个数字 [y_min,x_min,y_max,x_max]" % i)
        if label == "text" and not str(it.get("text") or "").strip():
            warnings.append("items[%d] 是 text 但没给 text 字段（画面里不会出现字）" % i)
    summary = data.get("summary")
    if not isinstance(summary, dict) or not str(summary.get("caption") or "").strip():
        warnings.append("summary.caption 为空（整图风格/场景要靠它挑大梁）")
    return "json", warnings



def validate_spec(name, spec):
    """入队前体检（不构图、不解析源图）：模板存在 / engine 规则 / MOSS JSON 提示词。

    返回 {"engine","prompt_format","warnings":[...]}；不合规抛 GraphError。
    这样 agent 一提交就能看到问题，而不是等派发时才失败成一条 failed job。
    """
    spec = dict(spec or {})
    _tpl, dsh = load_template(name)
    engine = dsh.get("engine") or ""
    if engine == "moss" and (spec.get("loras") or []):
        raise GraphError("MOSS-Image 不吃 Anima/Illustrious 的 LoRA（权重结构不兼容）；"
                         "角色长相/服装请写成自然语言描述")
    kind, warnings = "text", []
    if (dsh.get("prompt_format") or "") == "moss" or engine == "moss":
        kind, warnings = check_moss_prompt(spec.get("prompt", ""))
    return {"engine": engine, "prompt_format": kind, "warnings": warnings}


def build(name, spec, source_sizes=None):
    """按模板 + spec 构图。source_sizes 可选：{slot: (w, h)}，用于按源图比例补尺寸。"""
    spec = dict(spec or {})
    tpl, dsh = load_template(name)
    graph = copy.deepcopy({k: v for k, v in tpl.items() if k != "_dsh"})
    dsh = copy.deepcopy(dsh)

    base_field = dsh.get("base_field") or ""
    base_value = spec.get("base")
    step = int(dsh.get("size_align") or 8)      # MOSS 要 16 的倍数，其余 8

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
                        h = _align_to(w * sh / sw, step)
                    elif has_h and not has_w:
                        w = _align_to(h * sw / sh, step)
                    elif not has_w and not has_h:
                        h = _align_to(w * sh / sw, step)
                    inputs[fw], inputs[fh] = w, h
                elif has_w != has_h:
                    raise GraphError(
                        f"{dsh.get('name', name)} 的宽高只给了一个维度，又没有源图可推断比例；"
                        "width 和 height 要么都给，要么给 init_image 让它按源图比例算")
                else:
                    # 两个维度都显式给了：按模板对齐（MOSS 必须是 16 的倍数，否则 latent 直接报错）
                    inputs[fw] = _align_to(inputs[fw], step)
                    inputs[fh] = _align_to(inputs[fh], step)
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
                    h = _align_to(float(w) * sh / sw, step)
                elif has_h and not has_w:
                    w = _align_to(float(h) * sw / sh, step)
            elif has_w != has_h:
                raise GraphError(f"{dsh.get('name', name)} 只给了一个维度、又没有底图可以推比例；"
                                 "width/height 要么都给，要么都不给（按底图尺寸）")
            node["inputs"]["width"] = int(w)
            node["inputs"]["height"] = int(h)

    # MOSS 的权重是 DiT + Qwen3.5 编码器，Anima/Illustrious 的 LoRA 结构不兼容：
    # 静默忽略会让人以为"LoRA 没生效"，这里直接拒绝。
    if (dsh.get("engine") or "") == "moss" and (spec.get("loras") or []):
        raise GraphError("MOSS-Image 不吃 Anima/Illustrious 的 LoRA（权重结构不兼容）；"
                         "角色长相/服装请写成自然语言描述（可参考该 LoRA 的 trainedWords/ss_tag_frequency）")

    prompt_kind, prompt_warnings = "text", []
    if (dsh.get("prompt_format") or "") == "moss" or (dsh.get("engine") or "") == "moss":
        prompt_kind, prompt_warnings = check_moss_prompt(spec.get("prompt", ""))

    graph = _insert_loras(graph, dsh, spec.get("loras") or [])

    meta = {
        "template": dsh.get("name", name),
        "engine": dsh.get("engine", ""),
        "seed": int(seed),
        "base": base_value or "",
        "loras": spec.get("loras") or [],
        "prompt_format": prompt_kind,
        "spec": spec,
    }
    if prompt_warnings:
        meta["prompt_warnings"] = prompt_warnings
    return graph, meta
