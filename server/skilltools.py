"""机械工具：把 skill 里的脚本包成一次调用，产物自动登记成资产。

设计原则：脚本本身一行不改（skill 是真源），这里只负责
  解析 @P0004 这类引用 → 建工作目录 → 跑子进程 → 解析输出 → 登记产物。
所有工具都返回 {ok, text, data, artifacts}，错误带上 stderr 尾巴。
"""
import json
import subprocess
import time
from pathlib import Path

import config
import events
import annotations
import pose_detect
import store

PY = r"E:\conda\envs\sdenv\python.exe"
SCRIPTS = Path(r"C:\Users\Administrator\.dsh\skills\comfyui-image-generation\scripts")
TOOLS_PY = SCRIPTS / "tools"
EDGE_INK = Path(__file__).resolve().parent / "edge_ink.py"
SAM_CKPT = Path(r"C:\Users\Administrator\.dsh\skills\comfyui-image-generation\models"
                r"\sams\sam_vit_b_01ec64.pth")


class ToolError(Exception):
    pass


def _run(args, timeout=900):
    t0 = time.time()
    proc = subprocess.run([PY] + [str(a) for a in args], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return {
        "code": proc.returncode,
        "out": proc.stdout or "",
        "err": proc.stderr or "",
        "seconds": round(time.time() - t0, 1),
    }


def _resolve(task_id, value):
    """@P0004 / @M0001 → 绝对路径；绝对路径原样。"""
    if not isinstance(value, str):
        raise ToolError("输入要给 @Pxxxx 引用或绝对路径")
    text = value.strip()
    if text.startswith("@"):
        art = store.find_artifact(task_id, text[1:].upper())
        if not art:
            raise ToolError(f"引用不存在：{text}")
        return store.artifact_abs_path(art)
    p = Path(text)
    if not p.is_file():
        raise ToolError(f"文件不存在：{text}")
    return p


def _workdir(task_id, name, tag=""):
    task = store.get_task(task_id)
    root = store.task_root(task) / "canvas"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    d = root / f"{name}_{stamp}{('_' + tag) if tag else ''}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _resolve_uid(task_id, value):
    """@P0004 / @M0001 → 资产 uid；别的一律 None。"""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text.startswith("@"):
        return None
    art = store.find_artifact(task_id, text[1:].upper())
    return art["uid"] if art else None


def _collect(task_id, workdir, name, skip=(), parent_uid=None, inputs=None):
    """把工作目录里的 PNG 登记成资产：名字里有 mask 的按 M 编号。
    parent_uid 给了就把产物挂到那个资产下面（工具产物也是谱系的一部分）。"""
    made = []
    skip = {str(s) for s in skip}
    for path in sorted(workdir.rglob("*.png")):
        if str(path) in skip:
            continue
        is_mask = "mask" in path.name.lower() or "掩版" in path.name
        art = store.add_artifact(
            task_id, path.read_bytes(), path.name,
            origin=f"tool:{name}", prefix="M" if is_mask else "P",
            label=f"{name}/{path.stem}", parent_uid=parent_uid,
            meta={"tool": name, "tool_dir": str(workdir), "inputs": inputs or []})
        if is_mask:
            art = store.set_gate(art["uid"], verdict="OK", note="mask：蒙版不是画面")
        made.append(art)
    return made


# ------------------------------------------------------------------ tools

def delete(task_id, args):
    """定向软删除（进回收站，可还原）：uids=["@P32","P33"]，也接受 "P32,P33"。"""
    raw = args.get("uids") or args.get("assets") or []
    if isinstance(raw, str):
        raw = raw.replace("，", ",").split(",")
    uids, missing = [], []
    for item in raw:
        key = str(item).strip().lstrip("@").upper()
        if not key:
            continue
        art = store.find_artifact(task_id, key)
        if art:
            if art["uid"] not in uids:
                uids.append(art["uid"])
        else:
            missing.append(key)
    if not uids:
        raise ToolError("没找到要删的资产（给 uids=[\"@P32\",\"P33\"]）"
                        + (f"；不存在：{', '.join(missing)}" if missing else ""))
    res = store.trash_artifacts(task_id, uids, reason=args.get("reason") or "agent-delete")
    ids = [m["id"] for m in res["moved"]]
    text = f"已移入回收站 {len(ids)} 个：{', '.join(ids)}" if ids else "没有可移动的资产"
    if missing:
        text += f"；不存在：{', '.join(missing)}"
    return {"ok": True, "seconds": 0, "artifacts": [],
            "data": {"ids": ids, "missing": missing, "trash_dir": res["trash_dir"]},
            "text": text + "（页面「回收站」可还原，不是物理删除）"}


def pose(task_id, args):
    """骨骼识别 → Canvas 标注 A## + 骨架图 P##。

    两种用法：
      src=@P04 / 绝对路径  → 跑本地检测器（anime_detection_suite M1）；
      anno=@A08           → 不跑检测器，直接拿（人手改过的）标注点/边重新渲染骨架图。
    """
    anno = args.get("anno") or args.get("annotation")
    if anno:
        return _pose_from_annotation(task_id, anno,
                                     str(args.get("palette") or "openpose"))
    src = _resolve(task_id, args.get("src", ""))
    src_uid = _resolve_uid(task_id, args.get("src"))
    src_name = Path(src).name.lower()
    if src_uid is None:
        # 同一张参考图重复识别要复用同一个 P##：资产落盘会改名（P35_pose_xxx.png），
        # 所以按 meta.src_name（原始文件名）匹配，不能按 rel_path 比
        for art in store.list_artifacts(task_id):
            try:
                meta = json.loads(art.get("meta") or "{}")
            except Exception:
                continue
            if str(meta.get("src_name") or "").lower() == src_name:
                src_uid = art["uid"]
                break
    if src_uid is None:
        art = store.add_artifact(
            task_id, Path(src).read_bytes(), Path(src).name, origin="pose-src", prefix="P",
            label=f"pose 参考 {Path(src).stem}",
            meta={"tool": "pose", "kind": "pose_source", "src_name": Path(src).name})
        src_uid = art["uid"]
        events.publish("artifact.added", {"artifact": art}, task_id)
    d = _workdir(task_id, "pose")
    det = pose_detect.detect(src, d, imgsz=int(args.get("imgsz") or 1280))
    if not det["chains"]:
        raise ToolError("没检测到骨架（图里没有人？或姿势太极端丢了关键点）")
    persons = pose_detect.describe(det["chains"])
    # 多人图默认只取面积最大那个人：叠起来的骨架出图必乱
    try:
        picked, pick_idx = pose_detect.select(det["chains"], args.get("detect") or "largest",
                                             args.get("person"))
    except pose_detect.PoseError as e:
        raise ToolError(str(e))
    size = det["size"] if det["size"][0] else _img_size(src)
    vector = pose_detect.to_vector(picked)
    skel = pose_detect.render_skeleton(size, picked, d / "pose_skeleton.png",
                                      palette=str(args.get("palette") or "openpose"))
    # 只登记骨架图本身：检测器会在同目录留下 _tmp_* 裁图，_collect 的 rglob 会把它们也收成资产
    inputs = [src_uid] if src_uid else []
    skel_art = store.add_artifact(
        task_id, skel.read_bytes(), skel.name, origin="tool:pose", prefix="P",
        label="pose/骨架图", parent_uid=src_uid,
        meta={"tool": "pose", "kind": "pose_skeleton", "inputs": inputs})
    skel_art = store.set_gate(skel_art["uid"], verdict="OK", note="骨架控制图：不是画面")
    events.publish("artifact.added", {"artifact": skel_art}, task_id)
    made = [skel_art]
    miss = pose_detect.missing(picked)
    # 为什么选它：默认按面积最大，person=N 是显式指定，detect=all 是全留
    ranked = sorted(det["chains"], key=lambda c: c["area"], reverse=True)
    if args.get("person") is not None:
        reason = f"person={args.get('person')} 显式指定"
    elif str(args.get("detect") or "largest").lower() == "all":
        reason = f"detect=all，全部 {len(picked)} 条都保留"
    else:
        second = ranked[1]["area"] if len(ranked) > 1 else 0
        reason = (f"默认取面积最大（area={picked[0]['area']}"
                  + (f"，次大 {second}，{picked[0]['area'] / max(1, second):.2f}×" if second else "")
                  + "）")
    # 端点（腕/踝/髋）缺了 LLLite 控形会明显漂：缺得多就直接建议先补点
    ends = [m for m in miss if m.endswith(("wrist", "ankle", "hip"))]
    if not miss:
        hint = ""
    elif len(miss) > 3:
        hint = (f"缺 {len(miss)} 个点（{', '.join(miss)}）—— 建议先在 Canvas 补点再出图，"
                "否则 LLLite 控形会漂")
    elif ends:
        hint = f"缺四肢端点 {', '.join(ends)}：LLLite 控形可能漂，能在 Canvas 补就补"
    else:
        hint = f"缺 {', '.join(miss)}（可在 Canvas 补）"
    where = ""
    if len(persons) > 1:
        if pick_idx is None:
            where = (f"；检测到 {len(persons)} 个人，全部保留（detect=all，{len(vector['nodes'])} 点）")
        else:
            where = (f"；检测到 {len(persons)} 个人，取 #{pick_idx}（bbox={picked[0]['bbox']}，"
                     f"需要全部用 detect=\"all\" 或 person=N）")
    if hint:
        where += "；" + hint
    ann = annotations.build(
        task_id, src_uid, list(size), vector,
        notes=f"pose-detect：anime_detection_suite M1（{pose_detect.summary(det)}）{where}",
        layers=[], artifacts=[a["id"] for a in made], tool="pose-detect")
    ann_art = annotations.register(task_id, ann, src_uid, label="骨骼标注")
    skel_id = next((a["id"] for a in made if "skeleton" in Path(a["rel_path"]).name), "")
    return {"ok": True, "seconds": 0,
            "data": {"nodes": len(vector["nodes"]), "edges": len(vector["edges"]),
                     "palette": str(args.get("palette") or "openpose"),
                     "persons": persons, "picked": pick_idx, "reason": reason,
                     "detect": str(args.get("detect") or "largest"),
                     "missing": miss, "hint": hint, "flags": det["flags"],
                     "annotation": ann_art["id"], "skeleton": skel_id},
            "text": f"骨骼识别：{pose_detect.summary(det)} → {reason}"
                    + (f" → 取 #{pick_idx} bbox={picked[0]['bbox']}"
                       if (len(persons) > 1 and pick_idx is not None) else "")
                    + f" → 标注 {ann_art['id']}（{len(vector['nodes'])} 点 / {len(vector['edges'])} 边），"
                    f"骨架图 {skel_id}（可直接给 anima_lllite_pose 当 init_image）"
                    + (f"；{hint}" if hint else ""),
            "artifacts": made + [ann_art]}


def _pose_from_annotation(task_id, token, palette="openpose"):
    """标注 A## → 骨架图 P##（人手改完的点终于能出图了）。"""
    art = store.find_artifact(task_id, str(token).lstrip("@").upper())
    if not art:
        raise ToolError(f"标注不存在：{token}")
    if art["kind"] != "annotation":
        raise ToolError(f"{art['id']} 不是标注（kind={art['kind']}）")
    try:
        ann = annotations.load(art)
    except Exception as e:
        raise ToolError(f"标注读不了：{e}")
    vector = ann.get("vector") or {}
    nodes = vector.get("nodes") or []
    if len(nodes) < 2:
        raise ToolError(f"{art['id']} 里只有 {len(nodes)} 个点：先在 Canvas 里补上关节点再渲染")
    size = ann.get("size") or [832, 1216]
    if not (int(size[0]) and int(size[1])):
        base = ann.get("image_uid") or art.get("parent_uid")
        size = _img_size(store.artifact_abs_path(store.get_artifact(base))) if base else [832, 1216]
    d = _workdir(task_id, "pose_render")
    out = pose_detect.render_vector(size, vector, d / "pose_skeleton.png",
                                   palette=palette)
    base_uid = ann.get("image_uid") or art.get("parent_uid")
    inputs = [u for u in (base_uid, art["uid"]) if u]
    skel = store.add_artifact(
        task_id, Path(out["path"]).read_bytes(), "pose_skeleton.png", origin="tool:pose",
        prefix="P", label=f"pose/骨架图（改自 {art['id']}）", parent_uid=base_uid,
        meta={"tool": "pose", "kind": "pose_skeleton", "from_annotation": art["id"],
              "inputs": inputs})
    skel = store.set_gate(skel["uid"], verdict="OK", note="骨架控制图：不是画面")
    events.publish("artifact.added", {"artifact": skel}, task_id)
    warn = "" if out["edges"] else "；标注里没有边（只有点），LLLite 只能看到关节点"
    return {"ok": True, "seconds": 0,
            "data": {"annotation": art["id"], "skeleton": skel["id"],
                     "nodes": out["nodes"], "edges": out["edges"], "size": list(size),
                     "palette": out.get("palette"), "neck_added": out.get("neck_added")},
            "text": f"从标注 {art['id']} 渲染骨架 {skel['id']}"
                    f"（{out['nodes']} 点 / {out['edges']} 边，{size[0]}×{size[1]}）"
                    f"—— 可直接给 anima_lllite_pose 当 init_image{warn}",
            "artifacts": [skel]}


def _img_size(path):
    from PIL import Image as Im
    with Im.open(path) as im:
        return list(im.size)


def parts(task_id, args):
    """人 / 手 / 脚 / 指趾 / 口塞 / 掩版检查（anime_detection_suite）。"""
    src = _resolve(task_id, args.get("src", ""))
    d = _workdir(task_id, "parts")
    cmd = [SCRIPTS / "check_parts.py", "--src", src, "--out", d, "--json"]
    if args.get("masks"):
        cmd.append("--mask")
    if args.get("person_masks"):
        cmd.append("--person-masks")
    if args.get("feature_masks"):
        cmd.append("--feature-masks")
    if args.get("recipe"):
        cmd += ["--recipe", args["recipe"]]
    for cls in args.get("ignore_cls") or []:
        cmd += ["--ignore-cls", cls]
    res = _run(cmd, timeout=900)
    data = {}
    for line in reversed(res["out"].splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
                break
            except Exception:
                continue
    if not data and res["code"] != 0:
        raise ToolError(f"check_parts 失败（code {res['code']}）：{res['err'][-600:]}")
    summary = data.get("summary") or data
    text = json.dumps(summary, ensure_ascii=False)[:1800]
    made = _collect(task_id, d, "parts", skip=[src], parent_uid=_resolve_uid(task_id, args.get("src")))
    return {"ok": True, "seconds": res["seconds"], "data": summary, "text": text,
            "artifacts": made}


def matte(task_id, args):
    """抠掉纯色背景（自家渲的平背景图）：matte_flat_bg.py。"""
    src = _resolve(task_id, args.get("src", ""))
    d = _workdir(task_id, "matte")
    out = d / "cut"
    cmd = [SCRIPTS / "matte_flat_bg.py", src, "--out", out]
    if args.get("tol") is not None:
        cmd += ["--tol", args["tol"]]
    if SAM_CKPT.is_file():
        cmd += ["--ckpt", SAM_CKPT]
    res = _run(cmd, timeout=900)
    if res["code"] != 0:
        raise ToolError(f"matte_flat_bg 失败：{res['err'][-600:]}")
    made = _collect(task_id, d, "matte", skip=[src], parent_uid=_resolve_uid(task_id, args.get("src")))
    return {"ok": True, "seconds": res["seconds"], "data": {},
            "text": (res["out"][-1200:] or "抠图完成"), "artifacts": made}


def mask(task_id, args):
    """合成蒙版：图元 + 并/差已有蒙版。mask_compose.py。

    from_layer=@D01/@M06：把画布图层（或任何彩色/带 alpha 的图）转成二值蒙版再参与合成——
    解决「蓝色/深色笔刷图层红通道=0，repaint 静默不重绘」。
    """
    d = _workdir(task_id, "mask")
    # 工作目录是复用的（固定名 mask.png）：先清掉上一轮的图，否则 _collect 会把旧图重新登记成新资产
    for old in d.glob("*.png"):
        try:
            old.unlink()
        except OSError:
            pass
    out = d / "mask.png"
    cmd = [SCRIPTS / "mask_compose.py"]
    like = args.get("like")
    from_layer = args.get("from_layer")
    layer_band = None
    if from_layer:
        import masks
        lp = _resolve(task_id, from_layer)
        band = masks.binary_from_layer(lp)
        band_path = d / "from_layer_mask.png"
        band.convert("RGB").save(band_path, "PNG")
        layer_band = {"path": str(band_path), "size": band.size,
                      "cover": round(masks.stats(lp)["alpha"], 4)}
        # 没给尺寸基准就用图层本身的尺寸
        if not like and not args.get("size"):
            cmd += ["--size", f"{band.width}x{band.height}"]
    if like:
        like_path = _resolve(task_id, like)
        cmd += ["--like", like_path]
        cmd += ["--rgba", d / "mask_rgba.png"]
    elif args.get("size"):
        cmd += ["--size", args["size"]]
    elif not from_layer:
        raise ToolError("mask 需要 like=@P0004 或 size=832x1216（或用 from_layer=@D01）")
    if layer_band:
        cmd += ["--union", layer_band["path"]]
    for box in args.get("boxes") or []:
        cmd += ["--box", box]
    for ell in args.get("ellipses") or []:
        cmd += ["--ellipse", ell]
    for circ in args.get("circles") or []:
        cmd += ["--circle", circ]
    for extra in args.get("union") or []:
        cmd += ["--union", _resolve(task_id, extra)]
    for sub in args.get("sub") or []:
        cmd += ["--sub", _resolve(task_id, sub)]
    for key in ("shrink", "grow", "feather"):
        if args.get(key) is not None:
            cmd += [f"--{key}", args[key]]
    cmd += ["--out", out]
    res = _run(cmd, timeout=300)
    if res["code"] != 0:
        raise ToolError(f"mask_compose 失败：{res['err'][-600:]}")
    like_uid = _resolve_uid(task_id, args.get("like"))
    layer_uid = _resolve_uid(task_id, from_layer) if from_layer else None
    # mask_rgba.png 是给画布回看的中间层（alpha 反相：重绘区 alpha=0），不是蒙版；
    # 登记成 M## 只会让人误把它当 mask_image（红通道覆盖 46.98% 却不对应真实重绘区）
    skip = [str(d / "mask_rgba.png")]
    if layer_band:
        skip.append(layer_band["path"])
    made = _collect(task_id, d, "mask", skip=skip,
                    parent_uid=like_uid or layer_uid,
                    inputs=[u for u in (like_uid, layer_uid) if u])
    return {"ok": True, "seconds": res["seconds"],
            "data": {"from_layer": {k: v for k, v in (layer_band or {}).items() if k != "path"}} if layer_band else {},
            "text": f"生成了 {len(made)} 个蒙版：{', '.join(a['id'] for a in made)}"
                    + (f"（from_layer {from_layer} 已转二值，alpha 覆盖 {layer_band['cover'] * 100:.1f}%）"
                       if layer_band else ""),
            "artifacts": made}


def maskview(task_id, args):
    """把蒙版叠在原图上给人/agent 看（不占 GPU）。mask_overlay.py。"""
    base = _resolve(task_id, args.get("base", ""))
    masks = [_resolve(task_id, m) for m in (args.get("masks") or [])]
    if not masks:
        raise ToolError("maskview 需要 masks=[\"@M0001\"]")
    d = _workdir(task_id, "maskview")
    out = d / "overlay.png"
    cmd = [TOOLS_PY / "mask_overlay.py", base] + masks + ["--out", out]
    if args.get("alpha") is not None:
        cmd += ["--alpha", args["alpha"]]
    res = _run(cmd, timeout=300)
    if res["code"] != 0 or not out.is_file():
        raise ToolError(f"mask_overlay 失败：{(res['err'] or res['out'])[-600:]}")
    made = _collect(task_id, d, "maskview", parent_uid=_resolve_uid(task_id, args.get("base")))
    return {"ok": True, "seconds": res["seconds"], "data": {},
            "text": f"叠加图 → {made[0]['id'] if made else '(无)'}", "artifacts": made}


def harmonize(task_id, args):
    """把 PATCH 按 MASK 贴到 BASE 上并做色调/锐度/颗粒匹配（scripts/harmonize.py）。"""
    base = _resolve(task_id, args.get("base", ""))
    patch = _resolve(task_id, args.get("patch", ""))
    mask = _resolve(task_id, args.get("mask", ""))
    d = _workdir(task_id, "harmonize")
    out = d / "harmonized.png"
    cmd = [SCRIPTS / "harmonize.py", base, patch, "--mask", mask, "--out", str(out),
           "--match", args.get("match") or "lab",
           "--feather", str(args.get("feather", 6)),
           "--shrink", str(args.get("shrink", 1)),
           "--ao", str(args.get("ao", 0.0)),
           "--ao-width", str(args.get("ao_width", 14)),
           "--grain", str(args.get("grain") or "auto")]
    if args.get("ao_dir"):
        cmd += ["--ao-dir", args["ao_dir"]]
    if args.get("no_sharp"):
        cmd.append("--no-sharp")
    if args.get("report"):
        cmd.append("--report")
    res = _run(cmd, timeout=900)
    if res["code"] != 0 or not out.is_file():
        raise ToolError(f"harmonize 失败：{(res['err'] or res['out'])[-800:]}")
    made = _collect(task_id, d, "harmonize", skip=[base, patch, mask],
                    parent_uid=_resolve_uid(task_id, args.get("base")))
    # --report 打印的 seam 数值在 stdout 里，原样带给 agent，方便他判断"还像不像贴上去的"
    return {"ok": True, "seconds": res["seconds"], "data": {},
            "text": (res["out"][-1200:] or "融合完成") + (
                f" → {made[0]['id']}" if made else ""),
            "artifacts": made}


def composite(task_id, args):
    """把 over 叠加到 base 上（over/add/screen/multiply/diff），可给 mask 限定区域。"""
    from PIL import Image as Im, ImageChops
    base_p = _resolve(task_id, args.get("base", ""))
    over_p = _resolve(task_id, args.get("over", "") or args.get("overlay", ""))
    mode = (args.get("mode") or "over").lower()
    d = _workdir(task_id, "composite")
    out = d / "composite.png"
    base = Im.open(base_p).convert("RGBA")
    over = Im.open(over_p).convert("RGBA")
    if over.size != base.size:
        over = over.resize(base.size, Im.LANCZOS)
    if mode == "over":
        res = Im.alpha_composite(base, over)
    else:
        fn = {"add": ImageChops.add, "screen": ImageChops.screen,
              "multiply": ImageChops.multiply, "diff": ImageChops.difference}.get(mode)
        if not fn:
            raise ToolError(f"不认识 mode={mode}（over/add/screen/multiply/diff）")
        blended = fn(base.convert("RGB"), over.convert("RGB")).convert("RGBA")
        sel = over.getchannel("A")
        if args.get("mask"):
            m = Im.open(_resolve(task_id, args["mask"])).convert("L")
            if m.size != base.size:
                m = m.resize(base.size, Im.LANCZOS)
            sel = m
        res = Im.composite(blended, base, sel)
    res.save(out)
    inputs = [_resolve_uid(task_id, args.get("base")), _resolve_uid(task_id, args.get("over") or args.get("overlay"))]
    made = _collect(task_id, d, "composite", skip=[base_p, over_p],
                    parent_uid=inputs[0], inputs=[u for u in inputs if u])
    return {"ok": True, "seconds": 0, "data": {},
            "text": f"叠加完成（{mode}）→ {made[0]['id'] if made else '(无)'}", "artifacts": made}


def diff(task_id, args):
    """两图求差：产出 diff 图 + 变化区蒙版（超过阈值再膨胀）。"""
    from PIL import Image as Im, ImageChops, ImageFilter
    a_p = _resolve(task_id, args.get("a", ""))
    b_p = _resolve(task_id, args.get("b", ""))
    thr = int(args.get("threshold", 12))
    grow = int(args.get("grow", 14))
    d = _workdir(task_id, "diff")
    A = Im.open(a_p).convert("RGB")
    B = Im.open(b_p).convert("RGB")
    if A.size != B.size:
        B = B.resize(A.size, Im.LANCZOS)
    df = ImageChops.difference(A, B)
    df.save(d / "diff.png")
    mask = df.convert("L").point(lambda v: 255 if v >= thr else 0)
    if grow > 0:
        mask = mask.filter(ImageFilter.MaxFilter(2 * grow + 1))
    feather = int(args.get("feather") or 0)
    if feather > 0:
        mask = mask.filter(ImageFilter.GaussianBlur(feather))
    mask.save(d / "changed_mask.png")
    data = list(mask.getdata())
    changed = sum(1 for v in data if v)
    ratio = changed / (mask.width * mask.height)
    bbox = mask.getbbox()
    inputs = [_resolve_uid(task_id, args.get("a")), _resolve_uid(task_id, args.get("b"))]
    made = _collect(task_id, d, "diff", skip=[a_p, b_p],
                    parent_uid=inputs[0], inputs=[u for u in inputs if u])
    return {"ok": True, "seconds": 0, "data": {"changed_ratio": round(ratio, 4), "changed_px": changed, "bbox": list(bbox) if bbox else None},
            "text": f"差异 {ratio*100:.2f}% → " + ", ".join(a["id"] for a in made),
            "artifacts": made}


def sheet(task_id, args):
    """拼对比图/联系表：N 张 → 网格 PNG（白底、定宽缩略图、可选图注）。"""
    from PIL import Image as Im, ImageDraw
    refs = args.get("paths") or args.get("refs") or []
    if not refs:
        raise ToolError("sheet 需要 paths=['@P0004','@P0005',...]")
    paths = [_resolve(task_id, r) for r in refs]
    cols = max(1, int(args.get("cols") or 2))
    thumb = int(args.get("thumb_max") or 520)
    labels = args.get("labels") or []
    ims = []
    for p in paths:
        im = Im.open(p).convert("RGB")
        im.thumbnail((thumb, thumb), Im.LANCZOS)
        ims.append(im)
    cw = max(i.width for i in ims)
    ch = max(i.height for i in ims)
    rows = (len(ims) + cols - 1) // cols
    pad = 8
    lab = 18 if labels else 0
    canvas = Im.new("RGB", (cols * (cw + pad) + pad, rows * (ch + lab + pad) + pad), (255, 255, 255))
    dr = ImageDraw.Draw(canvas)
    for idx, im in enumerate(ims):
        r, c = divmod(idx, cols)
        x = pad + c * (cw + pad) + (cw - im.width) // 2
        y = pad + r * (ch + lab + pad)
        canvas.paste(im, (x, y))
        if labels and idx < len(labels):
            dr.text((x, y + ch + 3), str(labels[idx]), fill=(30, 30, 30))
    d = _workdir(task_id, "sheet")
    out = d / "sheet.png"
    canvas.save(out)
    inputs = [_resolve_uid(task_id, r) for r in refs]
    made = _collect(task_id, d, "sheet", skip=paths,
                    parent_uid=inputs[0] if inputs else None,
                    inputs=[u for u in inputs if u])
    return {"ok": True, "seconds": 0,
            "data": {"cells": len(ims), "size": list(canvas.size)},
            "text": f"对比图 {len(ims)} 格 {canvas.size[0]}×{canvas.size[1]} → "
                    + (made[0]["id"] if made else "(无)"),
            "artifacts": made}


def resize(task_id, args):
    """尺寸规整：长边/宽高 → 缩放到 8 的倍数（向下取整），Lanczos。"""
    from PIL import Image as Im
    src = _resolve(task_id, args.get("src", ""))
    im = Im.open(src)
    w0, h0 = im.size
    mo = max(1, int(args.get("multiple_of") or 8))

    def snap(v):
        return max(mo, int(v) // mo * mo)

    long_side, W, H = args.get("long_side"), args.get("width"), args.get("height")
    if long_side:
        sc = float(long_side) / max(w0, h0)
        nw, nh = w0 * sc, h0 * sc
    elif W and H:
        nw, nh = float(W), float(H)
    elif W:
        sc = float(W) / w0
        nw, nh = w0 * sc, h0 * sc
    elif H:
        sc = float(H) / h0
        nw, nh = w0 * sc, h0 * sc
    else:
        nw, nh = float(w0), float(h0)
    nw, nh = snap(nw), snap(nh)
    d = _workdir(task_id, "resize")
    out = d / "resized.png"
    im.convert("RGBA").resize((nw, nh), Im.LANCZOS).save(out)
    was_trunc = (w0 % mo != 0) or (h0 % mo != 0) or (nw % mo != 0) or (nh % mo != 0)
    made = _collect(task_id, d, "resize", skip=[src],
                    parent_uid=_resolve_uid(task_id, args.get("src")))
    return {"ok": True, "seconds": 0,
            "data": {"width": nw, "height": nh, "from": [w0, h0], "was_truncated": was_trunc},
            "text": f"{w0}×{h0} → {nw}×{nh}（8 倍数对齐）" + ("" if not was_trunc else " · 原尺寸不是 8 的倍数"),
            "artifacts": made}


def stats(task_id, args):
    """画质体检：单图给绝对值；给 ref 时比"边缘能量/对比度"的退化（重绘后崩画的判据）。"""
    from PIL import Image as Im, ImageFilter
    import numpy as np

    def measure(path):
        g = Im.open(path).convert("L")
        arr = np.asarray(g, dtype=np.float32)
        lap = np.asarray(g.filter(ImageFilter.Kernel(
            (3, 3), [0, 1, 0, 1, -4, 1, 0, 1, 0], scale=1)), dtype=np.float32)
        return {"mean": float(arr.mean()), "p99": float(np.percentile(arr, 99)),
                "laplacian_var": float(lap.var())}

    def verdict_of(m):
        if m["laplacian_var"] < 3.5 or m["p99"] < 150 or m["mean"] < 30:
            return "broken"
        if m["laplacian_var"] < 6.0:
            return "flat"
        return "ok"

    src_path = _resolve(task_id, args.get("src", ""))
    now = measure(src_path)
    out = {k: round(v, 1) for k, v in now.items()}
    out["verdict"] = verdict_of(now)
    text = (f"mean {now['mean']:.1f} / p99 {now['p99']:.1f} / lap {now['laplacian_var']:.1f}"
            f" → {out['verdict']}")

    ref = args.get("ref") or args.get("compare_to")
    if ref:
        prev = measure(_resolve(task_id, ref))
        lap_drop = (prev["laplacian_var"] - now["laplacian_var"]) / max(prev["laplacian_var"], 1e-6)
        p99_drop = (prev["p99"] - now["p99"]) / max(prev["p99"], 1e-6)
        out.update({
            "ref": {k: round(v, 1) for k, v in prev.items()},
            "delta_laplacian": round(now["laplacian_var"] - prev["laplacian_var"], 1),
            "delta_p99": round(now["p99"] - prev["p99"], 1),
            "laplacian_drop_ratio": round(lap_drop, 3),
            "p99_drop_ratio": round(p99_drop, 3),
        })
        # 判据：边缘能量掉 >30% 或对比度 p99 掉 >25% ⇒ 疑似重绘崩坏（换种子重跑）
        out["verdict"] = ("degraded" if (lap_drop > 0.30 or p99_drop > 0.25) else out["verdict"])
        text += (f"\n对比参考：lap {prev['laplacian_var']:.1f} → {now['laplacian_var']:.1f}"
                 f"（{'下降' if lap_drop >= 0 else '上升'} {abs(lap_drop)*100:.0f}%），"
                 f"p99 {prev['p99']:.1f} → {now['p99']:.1f}"
                 f"（{'下降' if p99_drop >= 0 else '上升'} {abs(p99_drop)*100:.0f}%）→ {out['verdict']}")
    return {"ok": True, "seconds": 0, "data": out, "text": text, "artifacts": []}


def export(task_id, args):
    """交付导出：RGBA→RGB(白底) + JPEG q95 4:4:4，可顺带缩到目标长边。"""
    from PIL import Image as Im
    src = _resolve(task_id, args.get("src", ""))
    fmt = (args.get("format") or "jpeg").lower()
    q = int(args.get("quality") or 95)
    im = Im.open(src)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Im.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])          # 只吃 alpha，避免"贴出整块矩形"
        im = bg
    else:
        im = im.convert("RGB")
    ls = args.get("long_side")
    if ls:
        im.thumbnail((int(ls), int(ls)), Im.LANCZOS)
    d = _workdir(task_id, "export")
    ext = "jpg" if fmt in ("jpeg", "jpg") else fmt
    out = d / ("export." + ext)
    if ext in ("jpg", "jpeg"):
        im.save(out, "JPEG", quality=q, subsampling=0)   # 0 = 4:4:4
    else:
        im.save(out)
    made = _collect(task_id, d, "export", skip=[src],
                    parent_uid=_resolve_uid(task_id, args.get("src")))
    return {"ok": True, "seconds": 0,
            "data": {"bytes": out.stat().st_size, "format": ext, "size": list(im.size)},
            "text": f"导出 {ext.upper()} q{q} {im.size[0]}×{im.size[1]} "
                    f"{out.stat().st_size // 1024} KB → " + (made[0]["id"] if made else "(无)"),
            "artifacts": made}


def mask_people(task_id, args):
    """多人蒙版去重叠：按 priority 顺序把重叠像素判给靠前的人，输出每人一份互不重叠的蒙版。"""
    import numpy as np
    from PIL import Image as Im
    refs = args.get("masks") or []
    if len(refs) < 2:
        raise ToolError("mask_people 至少给两个蒙版：masks=['@M01','@M02']")
    priority = args.get("priority") or list(range(len(refs)))
    paths = [_resolve(task_id, r) for r in refs]
    arrs = []
    for p in paths:
        im = Im.open(p).convert("L")
        arrs.append(np.asarray(im) > 127)
    shape = arrs[0].shape
    for a in arrs:
        if a.shape != shape:
            raise ToolError("蒙版尺寸不一致，先 resize 到同一尺寸")
    owner = np.full(shape, -1, dtype=np.int16)
    overlap_px = 0
    for idx in priority:
        m = arrs[idx]
        overlap_px += int(np.count_nonzero(m & (owner >= 0)))
        owner[(owner < 0) & m] = idx
    d = _workdir(task_id, "mask_people")
    made = []
    for idx in range(len(arrs)):
        own = (owner == idx)
        if not own.any():
            continue
        out = d / f"person{idx}_mask.png"
        Im.fromarray((own * 255).astype(np.uint8), mode="L").save(out)
        made.append(out)
    made = _collect(task_id, d, "mask_people", skip=paths,
                    parent_uid=None, inputs=[_resolve_uid(task_id, r) for r in refs])
    total = int(shape[0] * shape[1])
    return {"ok": True, "seconds": 0,
            "data": {"people": len(arrs), "overlap_px": overlap_px,
                     "overlap_ratio": round(overlap_px / total, 4)},
            "text": f"{len(arrs)} 人蒙版去重叠：重叠 {overlap_px} px（{overlap_px/total*100:.2f}%）→ "
                    + ", ".join(a["id"] for a in made),
            "artifacts": made}


def _sha256_file(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_fill(text):
    named = {"black": (0, 0, 0), "white": (255, 255, 255), "grey": (128, 128, 128),
             "gray": (128, 128, 128)}
    value = str(text).strip().lower()
    if value in named:
        return named[value]
    hexed = value.lstrip("#")
    if len(hexed) == 6 and all(c in "0123456789abcdef" for c in hexed):
        return tuple(int(hexed[i:i + 2], 16) for i in (0, 2, 4))
    try:
        parts = [int(float(v)) for v in value.split(",")]
    except ValueError:
        parts = []
    if len(parts) != 3 or any(v < 0 or v > 255 for v in parts):
        raise ToolError("fill 只能是 black/white/grey、R,G,B 或 #RRGGBB")
    return tuple(parts)


def _gate_snapshot(path):
    """WD14 快照：判断打码后用**关键点词汇是否消失**（不是拿 verdict 说事）。"""
    import gate
    info = gate.classify(path)
    return {"verdict": info["verdict"], "rating": info["rating"],
            "keypoints": info["block_tags"], "watch": info["watch_tags"],
            "tags": info["tags"], "threshold": info.get("threshold", 0.35)}


def _gate_public(snap):
    if not snap:
        return None
    return {k: snap[k] for k in ("verdict", "rating", "keypoints", "watch")}


def censor(task_id, args):
    """按掩版打码（马赛克 / 平涂）→ 产物入库 → WD14 前后对比。

    三条硬校验（掩版空 / 掩版外像素变化 / cell 越界）直接报错，绝不出"看起来打了码其实没盖住"的图。
    """
    import numpy as np
    from PIL import Image as Im, ImageFilter

    src_ref = args.get("src", "")
    src_path = _resolve(task_id, src_ref)
    src_uid = _resolve_uid(task_id, src_ref)
    src_art = store.get_artifact(src_uid) if src_uid else None
    src_id = src_art["id"] if src_art else src_path.stem
    mask_ref = args.get("mask") or ""
    mask_path = _resolve(task_id, mask_ref) if mask_ref else None
    mask_uid = _resolve_uid(task_id, mask_ref)
    box = str(args.get("box") or "").strip()
    if not mask_path and not box:
        raise ToolError("要 mask=@Mxx 或 box=x0,y0,x1,y1 至少一个")

    warnings = []
    try:
        cell = int(args.get("cell", 32))
    except (TypeError, ValueError):
        raise ToolError("cell 要是整数")
    if cell < 8 or cell > 128:
        raise ToolError(f"cell={cell} 越界：允许 8–128（本项目实测区间 16–64）")
    if cell < 16 or cell > 64:
        warnings.append(f"cell={cell} 不在实测区间 16–64，颗粒度可能不合适")

    fill_text = str(args.get("fill") or "").strip()
    fill = _parse_fill(fill_text) if fill_text else None
    cells = [int(c) for c in (args.get("cells") or [])] if not fill else []
    if fill and args.get("cells"):
        warnings.append("同时给了 cells 和 fill：以 fill 为准，忽略 cells")
    for c in cells:
        if c < 8 or c > 128:
            raise ToolError(f"cells 里的 {c} 越界：允许 8–128")
        if c < 16 or c > 64:
            warnings.append(f"cells 里的 {c} 不在实测区间 16–64")
    if not cells and not fill:
        cells = [cell]
    if not cells and fill:
        cells = [cell]                     # 占位，仅用于命名

    base = np.asarray(Im.open(src_path).convert("RGB")).copy()
    h, w = base.shape[:2]
    mask = np.zeros((h, w), dtype=bool)
    if mask_path is not None:
        src_mask = np.asarray(Im.open(mask_path).convert("L")) > 0   # 与 mosaic_censor.py 一致：非零=要打码
        if src_mask.shape != (h, w):
            raise ToolError(f"掩版尺寸 {src_mask.shape[1]}×{src_mask.shape[0]} 与原图 {w}×{h} 不一致："
                            "先把它 resize 成同尺寸（或直接用画布同尺寸的掩版）")
        mask |= src_mask
    if box:
        parts = [int(float(v)) for v in box.replace(" ", "").split(",")]
        if len(parts) != 4:
            raise ToolError("box 要 x0,y0,x1,y1")
        x0, y0, x1, y1 = parts
        xa, xb = sorted((max(0, min(w, x0)), max(0, min(w, x1))))
        ya, yb = sorted((max(0, min(h, y0)), max(0, min(h, y1))))
        mask[ya:yb, xa:xb] = True
    dilate = int(args.get("dilate") or 0)
    if dilate < 0:
        raise ToolError("dilate 不能为负")
    if dilate:
        radius = dilate
        img = Im.fromarray((mask.astype(np.uint8) * 255))
        mask = np.asarray(img.filter(ImageFilter.MaxFilter(radius * 2 + 1))) > 127

    covered = int(mask.sum())
    total = h * w
    if covered == 0:
        raise ToolError("REFUSED：掩版是空的——打码后什么也没盖住，不出图（先检查 M## 是否画上了）")
    outside = ~mask

    if fill is None:
        def cover_of(c):
            small = Im.fromarray(base).resize((max(1, w // c), max(1, h // c)), Im.BILINEAR)
            return np.asarray(small.resize((w, h), Im.NEAREST))
    else:
        def cover_of(_c):
            arr = np.zeros_like(base)
            arr[:, :] = np.asarray(fill, dtype=np.uint8)
            return arr

    before = _gate_snapshot(src_path) if args.get("gate_after", True) else None
    d = _workdir(task_id, "censor")
    made, results = [], []
    for c in cells:
        cover = cover_of(c)
        result = base.copy()
        result[mask] = cover[mask]
        if outside.any():
            delta = np.abs(result[outside].astype(np.int16) - base[outside].astype(np.int16))
            outside_max = int(delta.max())
        else:
            outside_max = 0
        if outside_max != 0:
            raise ToolError(f"REFUSED：掩版外有像素变化（max diff {outside_max}）——拒绝写出")

        mode = "fill" if fill is not None else "mosaic"
        stem = f"censor_{mode}" + ("_" + "_".join(str(v) for v in fill) if fill else f"_cell{c}")
        out = d / f"{stem}.png"
        Im.fromarray(result).save(out)
        out_sha = _sha256_file(out)
        after = _gate_snapshot(out) if args.get("gate_after", True) else None
        label = f"{src_id} {'打码' if fill is None else '平涂'}" + \
                (f" cell{c}" if fill is None else f" {fill_text or 'fill'}")
        art = store.add_artifact(
            task_id, out.read_bytes(), out.name, origin="tool:censor", prefix="P",
            label=label, parent_uid=src_uid,
            meta={"tool": "censor", "tool_dir": str(d), "inputs": [src_uid, mask_uid],
                  "cell": None if fill is not None else c, "mode": mode,
                  "fill": list(fill) if fill is not None else None, "dilate": dilate,
                  "covered_px": covered, "coverage_pct": round(covered / total * 100, 3),
                  "outside_mask_max_diff": outside_max,
                  "src_sha256": _sha256_file(src_path), "out_sha256": out_sha})
        if after:
            store.set_gate(art["uid"], verdict=after["verdict"], tags=after["tags"],
                           threshold=after.get("threshold", 0.35),
                           note="censor after：看关键点是否消失")
        else:
            # 显式跳过复核时留一句，别让 gate=pending 看起来像"还没处理"
            store.set_gate(art["uid"], note="censor：gate_after=false，未复核（关键点未验证）")
        report = {
            "schema": 1, "src": str(src_path), "src_asset": src_uid,
            "mask": str(mask_path) if mask_path else None, "mask_asset": mask_uid,
            "out": str(out), "asset": art["id"], "cell": None if fill is not None else c,
            "mode": mode, "fill": list(fill) if fill is not None else None, "dilate": dilate,
            "covered_px": covered, "coverage_pct": round(covered / total * 100, 3),
            "outside_mask_max_diff": outside_max,
            "src_sha256": _sha256_file(src_path),
            "mask_sha256": _sha256_file(mask_path) if mask_path else None,
            "out_sha256": out_sha,
            "gate_before": _gate_public(before), "gate_after": _gate_public(after),
            "warnings": list(warnings),
        }
        (d / f"{stem}.report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        result_row = {
            "cell": None if fill is not None else c, "mode": mode,
            "asset": art["id"], "uid": art["uid"],
            "covered_px": covered, "coverage_pct": report["coverage_pct"],
            "outside_mask_max_diff": outside_max, "sha256": out_sha,
            "gate_before": report["gate_before"], "gate_after": report["gate_after"],
            "report": str(d / f"{stem}.report.json"),
        }
        results.append(result_row)
        made.append(art)

    before_public = _gate_public(before)
    if len(results) == 1:
        data = dict(results[0])
        data["gate_before"] = before_public
        data["warnings"] = list(warnings)
        text = (f"{'平涂' if fill is not None else '马赛克'} → {results[0]['asset']}："
                f"盖住 {covered} px（{results[0]['coverage_pct']:.3f}%），掩版外 max diff "
                f"{results[0]['outside_mask_max_diff']}；"
                + ("关键点 " + (", ".join((before_public or {}).get('keypoints') or [])
                                or "无") + " → "
                   + (", ".join((results[0]['gate_after'] or {}).get('keypoints') or []) or "无")
                   if before_public else "未跑 WD14 复核"))
    else:
        data = {"mode": results[0]["mode"], "cells": [r["cell"] for r in results],
                "covered_px": covered, "coverage_pct": results[0]["coverage_pct"],
                "outside_mask_max_diff": 0, "gate_before": before_public,
                "results": results, "warnings": list(warnings)}
        text = (f"马赛克 {len(results)} 档 → " + ", ".join(r["asset"] for r in results)
                + f"（盖住 {covered} px，{results[0]['coverage_pct']:.3f}%）")
    if warnings:
        text += "\n· " + "；".join(warnings)
    return {"ok": True, "seconds": 0, "data": data, "text": text, "artifacts": made}


def edges(task_id, args):
    """边缘控制图（LLLite any 风格迁移第一步）：默认 XDoG 墨线，零模型 CPU。

    src=@P0004，long_edge=1600（实测安全上限），multiple_of=8。
    mode=xdog（默认，XDoG 墨线 + skeleton 1px 中心线）| valley | valley_skel |
         canny | gray | both（后三者是旧的 r27 实现，保留回退）。
    xdog：Lab L → 3×3 预平滑 → DoG(σ=0.8, k=1.9, gamma=0.995) → d < -thr(0.85)
          → clean_ink 去实心团块 → 可选 skeletonize；黑线白底。
    实测（1600×1096，对比 r27 Canny）：XDoG skel 墨线 4.19% / 1px / 0.2–0.4s，
        Canny 原始边 95.7% 落在 XDoG skel 2px 邻域内，另补约 29% Canny 漏掉的低对比线；
        连通块 727（Canny 104），纹理更碎。1px 对 LLLite 偏细时加 dilate=1。
    valley / valley_skel 为备选（谷值只覆盖约 62% Canny 边，不建议当默认）。
    产物与源同尺寸族（8 的倍数），parent=@src、inputs=[@src]，可直接喂 anima_lllite_any。
    算法源：视频生成会话的 edge_ink.py（D:/tem/edge_xdog_export）；
        真源 pipeline_annot3.py（XDoG）/ pipeline7.py（detect_ink）/ pipeline_sem2.py（clean_ink）。
    """
    from PIL import Image as Im
    import numpy as np
    import cv2

    src_ref = args.get("src", "")
    path = _resolve(task_id, src_ref)
    raw = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if img is None:
        raise ToolError(f"读不了图片：{path}")
    h0, w0 = img.shape[:2]

    mode = str(args.get("mode") or "xdog").lower()
    if mode not in ("xdog", "valley", "valley_skel", "canny", "gray", "both"):
        raise ToolError("mode 只能是 xdog / valley / valley_skel / canny / gray / both")
    long_edge = args.get("long_edge", 1600)
    long_edge = int(long_edge) if long_edge else 0
    mo = max(1, int(args.get("multiple_of") or 8))

    if mode in ("xdog", "valley", "valley_skel"):
        d = _workdir(task_id, "edges")
        out = d / f"{mode}.png"
        skeleton = args.get("skeleton")
        if skeleton is None:
            skeleton = (mode == "xdog")          # valley 默认不骨架化；valley_skel 自带骨架
        skeleton = bool(skeleton) or mode == "valley_skel"
        cmd = [str(EDGE_INK), str(path), str(out), "--mode", mode,
               "--long-edge", str(long_edge), "--multiple-of", str(mo)]
        if skeleton and mode != "valley_skel":
            cmd += ["--skeleton"]
        for key, flag in (
            ("sigma", "--sigma"), ("k", "--k"), ("gamma", "--gamma"),
            ("thr", "--thr"), ("preblur", "--preblur"), ("gate", "--gate"),
            ("clean_width", "--clean-width"), ("clean_min", "--clean-min"),
            ("canny_lo", "--canny-lo"), ("canny_hi", "--canny-hi"),
            ("gate_dilate", "--gate-dilate"),
        ):
            if args.get(key) is not None:
                cmd += [flag, str(args[key])]
        if args.get("no_clean"):
            cmd += ["--no-clean"]
        dilate = max(0, int(args.get("dilate") or 0))
        if dilate:
            cmd += ["--dilate", str(dilate)]
        res = _run(cmd, timeout=300)
        if res["code"] != 0 or not out.is_file():
            detail = (res["out"] + "\n" + res["err"]).strip()[-700:]
            raise ToolError(f"edge_ink 失败（exit {res['code']}）：{detail}")
        out_img = Im.open(out).convert("L")
        nw, nh = out_img.size
        mask = np.asarray(out_img) < 128
        ink = round(100.0 * float(mask.mean()), 3)
        n, _ = cv2.connectedComponents(mask.astype(np.uint8), 8)
        src_uid = _resolve_uid(task_id, src_ref)
        made = _collect(task_id, d, "edges", skip=[path],
                        parent_uid=src_uid, inputs=[src_uid] if src_uid else [])
        kind = {
            "xdog": "XDoG 墨线" + (" + 骨架" if skeleton else ""),
            "valley": "谷值墨线" + (" + 骨架" if skeleton else ""),
            "valley_skel": "谷值 + Canny 门 + 骨架",
        }[mode]
        bits = [f"{path.name}: {w0}×{h0} → {nw}×{nh}", kind, f"墨线 {ink}%"]
        return {"ok": True, "seconds": res["seconds"],
                "data": {"from": [w0, h0], "width": nw, "height": nh, "mode": mode,
                         "long_edge": long_edge, "ink_pct": ink, "components": int(n - 1),
                         "skeleton": skeleton, "dilate": dilate},
                "text": " · ".join(bits) + " → " + (", ".join(a["id"] for a in made) or "(无)"),
                "artifacts": made}

    def snap(v):
        return max(mo, int(round(float(v) / mo)) * mo)

    if long_edge and max(w0, h0) != long_edge:
        sc = float(long_edge) / max(w0, h0)
        nw, nh = snap(w0 * sc), snap(h0 * sc)
    else:
        nw, nh = snap(w0), snap(h0)
    small = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA) \
        if (nw, nh) != (w0, h0) else img.copy()

    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    blur = int(args.get("blur") or 3)
    if blur > 1 and blur % 2 == 0:
        blur += 1                    # GaussianBlur 的核必须是奇数
    soft = cv2.GaussianBlur(gray, (blur, blur), 0) if blur > 1 else gray.copy()

    low_k = float(args.get("low_k") or 0.66)
    high_k = float(args.get("high_k") or 1.33)
    dilate = max(0, int(args.get("dilate", 1)))
    invert = bool(args.get("invert", True))

    med = float(np.median(soft))
    lo = int(max(0, low_k * med))
    hi = int(min(255, max(lo + 20, high_k * med)))
    ink = None
    d = _workdir(task_id, "edges")
    if mode in ("canny", "both"):
        e = cv2.Canny(soft, lo, hi, L2gradient=True)
        if dilate:
            e = cv2.dilate(e, np.ones((2, 2), np.uint8), iterations=dilate)
        if invert:
            e = 255 - e
        ink = round(100.0 * float((e < 128).mean()), 3)
        Im.fromarray(e.astype(np.uint8), mode="L").save(d / "canny.png")
    if mode in ("gray", "both"):
        Im.fromarray(soft.astype(np.uint8), mode="L").save(d / "gray.png")

    src_uid = _resolve_uid(task_id, src_ref)
    made = _collect(task_id, d, "edges", skip=[path],
                    parent_uid=src_uid, inputs=[src_uid] if src_uid else [])
    kind = "Canny 黑线白底" if mode == "canny" else ("灰度" if mode == "gray" else "Canny+灰度")
    bits = [f"{path.name}: {w0}×{h0} → {nw}×{nh}", kind]
    if ink is not None:
        bits.append(f"墨线 {ink}%")
    return {"ok": True, "seconds": 0,
            "data": {"from": [w0, h0], "width": nw, "height": nh, "mode": mode,
                     "long_edge": long_edge, "ink_pct": ink,
                     "canny": {"blur": blur, "low": lo, "high": hi,
                               "dilate": dilate, "invert": invert}},
            "text": " · ".join(bits) + " → " + (", ".join(a["id"] for a in made) or "(无)"),
            "artifacts": made}



def _refine_blue(base, mask, radius=7, hue=(170, 285), sat=0.12, close=3):
    """把云掩版邻域里的蓝色像素并进来，补回模型漏掉的细线。

    云分色对细弦/绳子几乎必漏；比 grow 对症的做法是「只并进掩版附近 N px 的蓝色像素」，
    再闭运算接上断口。H 用角度 0–360（cv2 的 H 0–179 乘 2）。
    """
    import cv2
    import numpy as np
    from PIL import Image as Im
    rgb = np.array(base.convert("RGB"))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    h = hsv[..., 0].astype(np.int32) * 2
    sat_arr = hsv[..., 1].astype(np.float32) / 255.0
    blue = ((h >= hue[0]) & (h <= hue[1]) & (sat_arr >= sat)).astype(np.uint8)
    m = (np.array(mask) > 127).astype(np.uint8)
    k = max(1, 2 * int(radius) + 1)
    near = cv2.dilate(m, np.ones((k, k), np.uint8)) > 0
    union = ((m > 0) | ((blue > 0) & near)).astype(np.uint8)
    if close and int(close) > 1:
        union = cv2.morphologyEx(union, cv2.MORPH_CLOSE,
                                 np.ones((int(close), int(close)), np.uint8))
    return Im.fromarray(union * 255, "L")


def cloud_edit(task_id, args):
    """云端图生图 / 指令编辑（DashScope 百炼同步接口）：bailian_image_edit.py。

    src=@P04；prompt=对画面的指令；model 默认 wan2.7-image（本账号实测可用；
    qwen-image-edit-max 在这账号 404，不要用）；refs=[...] 额外的内容参考图；
    negative / prompt_extend 可选（prompt_extend 默认关：分色/掩版指令要逐字执行，且便宜一半）。
    输出是模型重画的 PNG，没有 alpha，尺寸会被模型改（实测 969×454 → 2990×1401）；
    红线内容会被服务端审核拒（DataInspectionFailed）。一次约 9–50 s、约 ¥0.10。
    产物 parent=@src、inputs=[@src,...refs]。
    """
    src_ref = args.get("src", "")
    src = _resolve(task_id, src_ref)
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        raise ToolError("cloud_edit 需要 prompt（对画面的指令）")
    model = str(args.get("model") or "wan2.7-image")
    refs = args.get("refs") or []
    if isinstance(refs, str):
        refs = [refs]
    ref_paths = [_resolve(task_id, r) for r in refs]

    d = _workdir(task_id, "cloud_edit")
    out = d / "cloud_edit.png"
    cmd = [SCRIPTS / "bailian_image_edit.py", "edit", str(src), str(out), prompt, "--model", model]
    for r in ref_paths:
        cmd += ["--ref", str(r)]
    if args.get("negative"):
        cmd += ["--negative", str(args["negative"])]
    if args.get("prompt_extend"):
        cmd += ["--prompt-extend"]
    if args.get("use_oss_upload"):
        cmd += ["--use-oss-upload"]
    res = _run(cmd, timeout=300)
    if res["code"] != 0 or not out.is_file():
        detail = (res["out"] + "\n" + res["err"]).strip()[-900:]
        raise ToolError(f"云端编辑失败（exit {res['code']}）：{detail}")

    from PIL import Image as Im
    w, h = Im.open(out).size
    src_uid = _resolve_uid(task_id, src_ref)
    inputs = ([src_uid] if src_uid else []) + [u for u in (_resolve_uid(task_id, r) for r in refs) if u]
    made = _collect(task_id, d, "cloud_edit", skip=[src], parent_uid=src_uid, inputs=inputs)
    return {"ok": True, "seconds": res["seconds"],
            "data": {"model": model, "width": w, "height": h},
            "text": f"{model} 重画 → {w}×{h}（{res['seconds']}s，约 ¥0.10）；" +
                    (", ".join(a["id"] for a in made) or "无产物"),
            "artifacts": made}


def cloud_cutout(task_id, args):
    """云端分色 → 本地掩版 → 抠图（透明底 + 黑底）。

    src=@P04；target 例如 蓝色弓；model 默认 wan2.7-image。
    refine=blue：把云掩版 7 px 邻域里的蓝色像素并进来，补模型漏掉的细弦
    （hue 170–285、sat≥0.12、3×3 闭运算；邻域别给大，25 px 会吃进邻近蓝色物体）。
    产物：mask_cloud（云端掩版）、mask_cutout（最终掩版）、cutout_rgba（透明底）、
    cutout_black（黑底），都 parent=@src。一次约 10–30 s、约 ¥0.10。
    """
    src_ref = args.get("src", "")
    src = _resolve(task_id, src_ref)
    target = str(args.get("target") or "").strip()
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        if not target:
            raise ToolError("cloud_cutout 需要 target（例如 蓝色弓）或 prompt（自定义分色指令）")
        prompt = (f"把图中{target}的像素全部涂成纯红色 #FF0000；其余全部涂成纯黑色 #000000。"
                  "输出纯色块分割图：不要细节、不要阴影、不要渐变、不要文字。")
    model = str(args.get("model") or "wan2.7-image")
    grow = int(args.get("grow", 2))
    tol = int(args.get("tol", 90))
    refine = str(args.get("refine") or "none").lower()
    if refine not in ("none", "blue"):
        raise ToolError("refine 只能是 none / blue")

    d = _workdir(task_id, "cloud_cutout")
    colorblock = d / "colorblock.png"
    t0 = time.time()
    res = _run([SCRIPTS / "bailian_image_edit.py", "edit", str(src), str(colorblock), prompt,
                "--model", model], timeout=300)
    if res["code"] != 0 or not colorblock.is_file():
        detail = (res["out"] + "\n" + res["err"]).strip()[-900:]
        raise ToolError(f"云端分色失败（exit {res['code']}）：{detail}")

    mk = d / "_mask"
    res2 = _run([TOOLS_PY / "mask_from_colors.py", str(colorblock), "--out-dir", str(mk),
                 "--colors", "red=#FF0000", "--rgba-base", str(src),
                 "--grow", str(grow), "--tol", str(tol)], timeout=120)
    mask_path = mk / "red.png"
    if res2["code"] != 0 or not mask_path.is_file():
        detail = (res2["out"] + "\n" + res2["err"]).strip()[-700:]
        raise ToolError(f"掩版转换失败（exit {res2['code']}）：{detail}")

    from PIL import Image as Im
    import numpy as np
    base = Im.open(src).convert("RGBA")
    m = Im.open(mask_path).convert("L")
    if m.size != base.size:
        m = m.resize(base.size, Im.NEAREST)
    mask_cloud = m.copy()
    cov0 = round(100.0 * float(np.array(m).mean()) / 255.0, 2)
    if refine == "blue":
        hue_text = str(args.get("refine_hue") or "170,285")
        hue = tuple(int(x) for x in hue_text.split(","))[:2]
        m = _refine_blue(base, m,
                         radius=int(args.get("refine_radius", 7)),
                         hue=hue,
                         sat=float(args.get("refine_sat", 0.12)),
                         close=int(args.get("refine_close", 3)))
    cov1 = round(100.0 * float(np.array(m).mean()) / 255.0, 2)

    mask_cloud.save(d / "mask_cloud.png")
    m.save(d / "mask_cutout.png")
    cut = base.copy()
    cut.putalpha(m)
    cut.save(d / "cutout_rgba.png")
    black = Im.new("RGBA", cut.size, (0, 0, 0, 255))
    # 黑底版是给 ComfyUI 当底图用的，存 RGB 就够（RGBA 多一条恒 255 的 alpha 通道，白占体积）
    Im.alpha_composite(black, cut).convert("RGB").save(d / "cutout_black.png")

    import shutil
    shutil.rmtree(mk, ignore_errors=True)
    colorblock.unlink(missing_ok=True)

    src_uid = _resolve_uid(task_id, src_ref)
    made = _collect(task_id, d, "cloud_cutout", skip=[src],
                    parent_uid=src_uid, inputs=[src_uid] if src_uid else [])
    used = round(time.time() - t0, 1)
    return {"ok": True, "seconds": used,
            "data": {"model": model, "target": target or prompt, "coverage_pct": cov1,
                     "cloud_coverage_pct": cov0, "refine": refine,
                     "grow": grow, "tol": tol},
            "text": (f"{model} 分色覆盖 {cov0}%" +
                     (f" → 蓝边补到 {cov1}%" if refine == "blue" else "") +
                     " → " + (", ".join(a["id"] for a in made) or "无产物") +
                     f"（{used}s，约 ¥0.10）"),
            "artifacts": made}


REGISTRY = {
    "pose": {
        "fn": pose,
        "desc": "本地二次元骨骼识别（anime_detection_suite M1 ViTPose）：src=@P04 [+detect=largest|all, person=N] → "
                "Canvas 标注 A##（可再改）+ 骨架图 P##；也支持 anno=@A08：不跑检测器，直接按（手改过的）标注重渲染骨架图",
    },
    "parts": {
        "fn": parts,
        "desc": "检查人/手/脚/指趾/口塞/掩版：src=@P0004，可选 masks / person_masks / feature_masks / recipe=prod|rec / ignore_cls=[...]",
    },
    "matte": {
        "fn": matte,
        "desc": "抠掉纯色背景：src=@P0004，可选 tol（默认 10）",
    },
    "mask": {
        "fn": mask,
        "desc": "合成蒙版：like=@P0004 或 size=WxH，图元 boxes/ellipses/circles，并 union=[]、差 sub=[]，shrink/grow/feather；"
                "from_layer=@D01/@M06 把画布图层（彩色/带 alpha）先转二值蒙版——repaint 只吃红通道，深色/蓝色笔刷图层会静默空蒙版",
    },
    "composite": {
        "fn": composite,
        "desc": "叠加两张图：base=@P0002，over=@P0007（或 D 涂鸦层），mode=over|add|screen|multiply|diff，可给 mask=@M0001 限定区域",
    },
    "diff": {
        "fn": diff,
        "desc": "两图求差：a=@P0002，b=@P0007，threshold=12（每通道），grow=14（膨胀像素）；产出 diff 图 + 变化区蒙版",
    },
    "resize": {
        "fn": resize,
        "desc": "尺寸规整（纯重采样，Lanczos）：src=@P0004，long_side=1200 或 width/height，multiple_of=8。放大要细节请用 wb_run template=upscale（4x-AnimeSharp），不要用这个",
    },
    "stats": {
        "fn": stats,
        "desc": "画质体检：src=@P0004 → mean/p99/laplacian_var/verdict(ok|flat|broken)；给 ref=@P0003 则对比边缘能量与对比度是否掉出预期（degraded=疑似重绘崩画）",
    },
    "export": {
        "fn": export,
        "desc": "交付导出：src=@P0004，format=jpeg, quality=95（4:4:4），可给 long_side；自动处理 RGBA→RGB",
    },
    "mask_people": {
        "fn": mask_people,
        "desc": "多人蒙版去重叠：masks=['@M01','@M02']，可选 priority=[0,1]（靠前的优先占重叠区）；输出每人一份不重叠蒙版 + overlap 统计",
    },
    "harmonize": {
        "fn": harmonize,
        "desc": "把贴图融进底图（调色调/锐度/颗粒/接缝）：base=@P0004，patch=@P0005，mask=@M0001，可选 match=lab|luma|chroma|hist、feather、shrink、ao、ao_dir、ao_width、no_sharp、report",
    },
    "delete": {
        "fn": delete,
        "desc": "定向软删除废版（进回收站，可还原）：uids=[\"@P32\",\"P33\"] 或字符串 \"P32,P33\"；可给 reason",
    },
    "maskview": {
        "fn": maskview,
        "desc": "把蒙版叠到原图上看：base=@P0004，masks=[\"@M0001\"]，可选 alpha",
    },
    "edges": {
        "fn": edges,
        "desc": "边缘控制图（LLLite any 风格迁移第一步）：src=@P0004，long_edge=1600（原生尺度，8 的倍数；"
                "本机实测 ≤1600 才稳），mode=xdog（默认，XDoG 墨线 + 1px 骨架；零模型 CPU 0.2–0.4s）| "
                "valley | valley_skel | canny | gray | both（后三者是旧 r27 Canny/灰度实现，保留回退）。"
                "xdog 参数 sigma=0.8, k=1.9, gamma=0.995, thr=0.85, skeleton=true, dilate=0（1px 对 LLLite 偏细时 dilate=1），"
                "thr 是 Lab L 绝对差、对比度不同要调；valley 只覆盖约 62% Canny 边，别当默认。"
                "产物黑线白底、parent=@src、inputs=[@src]，可直接当 anima_lllite_any 的 init_image（控制图）。",
    },
    "cloud_edit": {
        "fn": cloud_edit,
        "desc": "云端图生图/指令编辑（DashScope 百炼，同步 9–50s，约 ¥0.10/次）：src=@P04，prompt=指令，"
                "model=wan2.7-image（本账号实测；qwen-image-edit-max 404），可选 refs=[...]、negative、"
                "prompt_extend。输出 PNG 无 alpha、尺寸会被模型放大；产物 parent=@src、inputs=[@src,...refs]。"
                "红线内容会被服务端审核拒（DataInspectionFailed）。",
    },
    "cloud_cutout": {
        "fn": cloud_cutout,
        "desc": "云端分色 → 本地掩版 → 抠图（透明底 + 黑底）：src=@P04，target=蓝色弓，model=wan2.7-image，"
                "grow=2、tol=90；refine=blue 时并进掩版 7px 邻域的蓝色像素（hue 170–285、sat≥0.12、3×3 闭运算），"
                "补细弦比 grow 对症。产物 mask_cloud / mask_cutout（M）、cutout_rgba、cutout_black（P），parent=@src。",
    },
    "censor": {
        "fn": censor,
        "desc": "按掩版打码/平涂（R-18 投稿前）：src=@P13，mask=@M01（或 box=x0,y0,x1,y1），"
                "cell=32（马赛克网格，默认 32；实测区间 16–64，允许 8–128），"
                "fill=black|white|grey|r,g,b（给了就平涂，忽略 cell），dilate=0 外扩像素，"
                "cells=[16,32,64] 一次出多档挑颗粒度，gate_after=true 对副本跑 WD14 看关键点词汇是否消失。"
                "硬校验：掩版空 / 掩版外像素变化 / cell 越界 → 拒绝出图。产物 parent=@src、inputs=[@src,@mask]",
    },
}


def list_tools():
    return [{"name": k, "desc": v["desc"]} for k, v in REGISTRY.items()]


def run_tool(task_id, name, args):
    if name not in REGISTRY:
        raise ToolError(f"没有这个工具：{name}（可用：{', '.join(REGISTRY)}）")
    return REGISTRY[name]["fn"](task_id, args or {})
