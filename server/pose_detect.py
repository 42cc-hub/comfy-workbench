"""本地二次元骨骼识别 → Canvas 标注（不新增格式）。

检测器就是 skill 里那套 `anime_detection_suite` 的 M1（在 COCO-17 上微调的 ViTPose，
`docs/pose_vitpose_result.md`）。这里只做三件事：
  1. 调 `scripts/locate.py` 拿关键点（绝对像素坐标）；
  2. 把点/边排成 Canvas 的 vector 结构（nodes/edges，label 用 COCO 名）；
  3. 画一张骨架图（黑底彩色棍），给 LLLite pose ControlNet 当输入。
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

SUITE = Path(os.environ.get("ANIME_DET_SUITE")
             or r"G:\ComfyUI_new\agent_work\experiments\anime_detection_suite")

# COCO-17（suite 的 M1 就是这个 schema）与骨架边，顺序与 suite/scripts/dualpose_viz.py 一致
COCO = ["nose", "left_eye", "right_eye", "left_ear", "right_ear",
        "left_shoulder", "right_shoulder", "left_elbow", "right_elbow",
        "left_wrist", "right_wrist", "left_hip", "right_hip",
        "left_knee", "right_knee", "left_ankle", "right_ankle"]
EDGES = [(0, 1), (0, 2), (1, 3), (2, 4), (5, 6), (5, 7), (7, 9), (6, 8), (8, 10),
         (5, 11), (6, 12), (11, 12), (11, 13), (13, 15), (12, 14), (14, 16)]
# 每条骨架一个颜色（最多 8 人），与 suite 的诊断图同一套
CHAIN_COL = [(60, 220, 60), (255, 90, 200), (80, 170, 255), (255, 190, 40),
             (180, 120, 255), (0, 230, 220), (255, 120, 60), (170, 255, 120)]

# ---- OpenPose-18：官方 draw_bodypose / controlnet_aux 用的同一套点序与配色 ----
# 点序（0 起）：0 nose, 1 neck, 2 r_shoulder, 3 r_elbow, 4 r_wrist, 5 l_shoulder,
#              6 l_elbow, 7 l_wrist, 8 r_hip, 9 r_knee, 10 r_ankle, 11 l_hip,
#              12 l_knee, 13 l_ankle, 14 r_eye, 15 l_eye, 16 r_ear, 17 l_ear
OPENPOSE_POINTS = ["nose", "neck", "right_shoulder", "right_elbow", "right_wrist",
                   "left_shoulder", "left_elbow", "left_wrist", "right_hip", "right_knee",
                   "right_ankle", "left_hip", "left_knee", "left_ankle",
                   "right_eye", "left_eye", "right_ear", "left_ear"]
POINT_COLORS = [(255, 0, 0), (255, 85, 0), (255, 170, 0), (255, 255, 0), (170, 255, 0),
                (85, 255, 0), (0, 255, 0), (0, 255, 85), (0, 255, 170), (0, 255, 255),
                (0, 170, 255), (0, 85, 255), (0, 0, 255), (85, 0, 255), (170, 0, 255),
                (255, 0, 255), (255, 0, 170), (255, 0, 85)]
# limbSeq（1 起 → 这里已换成 0 起），颜色与官方一致：第 i 条肢体用 POINT? 不，用 LIMB_COLORS[i]
OPENPOSE_LIMBS = [(1, 2), (1, 5), (2, 3), (3, 4), (5, 6), (6, 7), (1, 8), (8, 9), (9, 10),
                  (1, 11), (11, 12), (12, 13), (1, 0), (0, 14), (14, 16), (0, 15), (15, 17)]
LIMB_COLORS = POINT_COLORS[:len(OPENPOSE_LIMBS)]

# 手写 label 的别名（人可能写 r_shoulder / right_shoulder / 肩）
ALIAS = {"l_shoulder": "left_shoulder", "l_elbow": "left_elbow", "l_wrist": "left_wrist",
         "l_hip": "left_hip", "l_knee": "left_knee", "l_ankle": "left_ankle",
         "l_eye": "left_eye", "l_ear": "left_ear",
         "r_shoulder": "right_shoulder", "r_elbow": "right_elbow", "r_wrist": "right_wrist",
         "r_hip": "right_hip", "r_knee": "right_knee", "r_ankle": "right_ankle",
         "r_eye": "right_eye", "r_ear": "right_ear"}


class PoseError(Exception):
    pass


def detect(src, workdir, imgsz=1280, timeout=900):
    """跑 locate.py，返回 {size, chains:[{chain, points:{name:(x,y,vis,prob)}}], flags}。"""
    src = Path(src)
    if not src.is_file():
        raise PoseError(f"源图不存在：{src}")
    if not (SUITE / "scripts" / "locate.py").is_file():
        raise PoseError(f"找不到检测器：{SUITE / 'scripts' / 'locate.py'}"
                        "（用环境变量 ANIME_DET_SUITE 指向 anime_detection_suite 根目录）")
    out = Path(workdir) / "locate"
    out.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "scripts/locate.py", "--src", str(src), "--out", str(out),
           "--imgsz", str(int(imgsz))]
    proc = subprocess.run(cmd, cwd=str(SUITE), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip()[-800:]
        raise PoseError(f"检测器退出码 {proc.returncode}：{tail}")
    jf = out / (src.stem + ".json")
    if not jf.is_file():
        raise PoseError(f"检测器没有产出契约 JSON：{jf}")
    data = json.loads(jf.read_text(encoding="utf-8"))
    return _parse(data)


def _parse(data):
    pts_by_chain = {}
    for p in data.get("points") or []:
        if not str(p.get("layer", "")).upper().startswith("M1"):
            continue
        if p.get("cls") not in (None, "", "body"):
            continue
        name = str(p.get("name") or "").split(".")[-1]
        if name not in COCO:
            continue
        chain = p.get("chain") or "M1#0"
        pts_by_chain.setdefault(chain, {})[name] = (float(p["x"]), float(p["y"]),
                                                    int(p.get("vis", 2)), float(p.get("prob", 0)))
    chains = []
    for chain, pts in pts_by_chain.items():
        if not pts:
            continue
        xs = [v[0] for v in pts.values()]
        ys = [v[1] for v in pts.values()]
        bbox = [int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))]
        chains.append({"chain": chain, "points": pts, "bbox": bbox,
                       "area": max(1, (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])),
                       "n": len(pts)})
    chains.sort(key=lambda c: c["chain"])
    size = data.get("size") or ""
    if "x" in str(size):
        w, h = [int(v) for v in str(size).lower().split("x")[:2]]
    else:
        w = h = 0
    return {"size": [w, h], "chains": chains,
            "flags": [f.get("type") for f in (data.get("flags") or [])],
            "n_persons": data.get("n_persons"), "n_skeletons": data.get("n_skeletons")}


def select(chains, mode="largest", person=None):
    """多目标时选哪条骨架：largest（默认，面积最大）/ all / person=N（0 起，按面积降序）。"""
    if not chains:
        return [], None
    ranked = sorted(chains, key=lambda c: c["area"], reverse=True)
    mode = str(mode or "largest").lower()
    if person is not None:
        idx = int(person)
        if idx < 0 or idx >= len(ranked):
            raise PoseError(f"person={person} 越界：这张图只检测到 {len(ranked)} 个人"
                            f"（0..{len(ranked) - 1}，按面积从大到小）")
        return [ranked[idx]], idx
    if mode == "all":
        return ranked, None
    if mode != "largest":
        raise PoseError(f"detect 只支持 largest / all，收到 {mode}")
    return [ranked[0]], 0


def describe(chains):
    """给 agent 看的多目标摘要：每人 bbox + 点数，用来决定取谁。"""
    ranked = sorted(chains, key=lambda c: c["area"], reverse=True)
    return [{"index": i, "chain": c["chain"], "points": visible(c), "bbox": c["bbox"],
             "area": c["area"]} for i, c in enumerate(ranked)]


def to_vector(chains):
    """chains → Canvas vector：nodes=[{id,x,y,label}]，edges=[{id,a,b,label}]。"""
    nodes, edges = [], []
    for ci, c in enumerate(chains):
        ids = {}
        for name in COCO:
            p = c["points"].get(name)
            if not p or p[2] <= 0:          # vis=0 是"看不见"，不落点
                continue
            nid = f"p{ci}_{name}"
            ids[name] = nid
            nodes.append({"id": nid, "x": round(p[0], 1), "y": round(p[1], 1),
                          "label": name})
        for k, (i, j) in enumerate(EDGES):
            a, b = ids.get(COCO[i]), ids.get(COCO[j])
            if a and b:
                edges.append({"id": f"e{ci}_{k}", "a": a, "b": b, "label": ""})
        # neck（双肩中点）：OpenPose 的躯干连线靠它，缺了就断成两段
        nk = _neck({name: (p[0], p[1]) for name, p in c["points"].items() if p[2] > 0})
        if nk:
            nid = f"p{ci}_neck"
            ids["neck"] = nid
            nodes.append({"id": nid, "x": round(nk[0], 1), "y": round(nk[1], 1),
                          "label": "neck"})
            for k, other in enumerate(("left_shoulder", "right_shoulder",
                                       "left_hip", "right_hip", "nose")):
                if other in ids:
                    edges.append({"id": f"e{ci}_n{k}", "a": nid, "b": ids[other], "label": ""})
    return {"nodes": nodes, "edges": edges}


def canon(name):
    """把手写的 label 归一成 OpenPose 规范名（认不出来返回空串）。"""
    n = str(name or "").strip().lower().replace("-", "_").replace(" ", "_")
    n = re.sub(r"^p\d+_", "", n)          # p0_left_wrist → left_wrist
    n = ALIAS.get(n, n)
    return n if n in OPENPOSE_POINTS else ""


def _neck(pts):
    """neck = 双肩中点；只有一边肩时退回"单肩 + 鼻子"的中点。"""
    l, r = pts.get("left_shoulder"), pts.get("right_shoulder")
    if l and r:
        return ((l[0] + r[0]) / 2.0, (l[1] + r[1]) / 2.0)
    one = l or r
    nose = pts.get("nose")
    if one and nose:
        return ((one[0] + nose[0]) / 2.0, (one[1] + nose[1]) / 2.0)
    return None


def _draw_openpose(dr, pts, w, h):
    """pts: {规范关节名: (x, y)}。按官方 18 色画肢体 + 关节点。"""
    lw = max(3, int(round(min(w, h) / 180)))
    r = max(4, int(round(min(w, h) / 220)))
    for i, (a, b) in enumerate(OPENPOSE_LIMBS):
        pa, pb = pts.get(OPENPOSE_POINTS[a]), pts.get(OPENPOSE_POINTS[b])
        if not pa or not pb:
            continue
        dr.line([(pa[0], pa[1]), (pb[0], pb[1])], fill=LIMB_COLORS[i % len(LIMB_COLORS)],
                width=lw)
    for i, name in enumerate(OPENPOSE_POINTS):
        q = pts.get(name)
        if not q:
            continue
        dr.ellipse([q[0] - r, q[1] - r, q[0] + r, q[1] + r],
                   fill=POINT_COLORS[i % len(POINT_COLORS)], outline=(0, 0, 0))
    return lw


def render_skeleton(size, chains, path, palette="openpose"):
    """黑底骨架图（给 LLLite/ControlNet 当控制图）。

    palette="openpose"（默认）：OpenPose-18 配色，按关节/肢体分色，自动补 neck；
    palette="person"：旧行为，每人一种颜色（多人调试用）。
    """
    from PIL import Image as Im, ImageDraw as Dr
    mode = str(palette or "openpose").lower()
    if mode not in ("openpose", "person"):
        raise PoseError(f'palette 只支持 "openpose" / "person"，收到 {palette}')
    w, h = int(size[0] or 832), int(size[1] or 1216)
    im = Im.new("RGB", (w, h), (0, 0, 0))
    dr = Dr.Draw(im)
    if mode == "openpose":
        for c in chains:
            pts = {name: (v[0], v[1]) for name, v in c["points"].items() if v[2] > 0}
            pts = {canon(k): v for k, v in pts.items() if canon(k)}
            if "neck" not in pts:
                nk = _neck(pts)
                if nk:
                    pts["neck"] = nk
            _draw_openpose(dr, pts, w, h)
    else:
        lw = max(3, int(round(min(w, h) / 180)))
        r = max(4, int(round(min(w, h) / 220)))
        for ci, c in enumerate(chains):
            col = CHAIN_COL[ci % len(CHAIN_COL)]
            pts = c["points"]
            for i, j in EDGES:
                pa, pb = pts.get(COCO[i]), pts.get(COCO[j])
                if not pa or not pb or pa[2] <= 0 or pb[2] <= 0:
                    continue
                dr.line([(pa[0], pa[1]), (pb[0], pb[1])], fill=col, width=lw)
            for name in COCO:
                q = pts.get(name)
                if not q or q[2] <= 0:
                    continue
                dr.ellipse([q[0] - r, q[1] - r, q[0] + r, q[1] + r], fill=col)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    im.save(path)
    return path


def visible(chain):
    """真正落得下来的点数（vis>0；vis=0 是"看不见"，不会进标注也不画骨架）。"""
    return sum(1 for v in chain["points"].values() if v[2] > 0)


def render_vector(size, vector, path, palette="openpose"):
    """按标注里的 points/edges 画骨架（人手改过的点也能出控制图）。

    palette="openpose"：OpenPose-18 配色；人写的边只要两端能认成规范关节，就按官方肢体配色，
    认不出来的边画灰色；缺 neck 时自动补（双肩中点）并接回躯干。
    palette="person"：旧行为，一人一色。
    """
    from PIL import Image as Im, ImageDraw as Dr
    mode = str(palette or "openpose").lower()
    if mode not in ("openpose", "person"):
        raise PoseError(f'palette 只支持 "openpose" / "person"，收到 {palette}')
    w = int((size or [832, 1216])[0] or 832)
    h = int((size or [832, 1216])[1] or 1216)
    im = Im.new("RGB", (w, h), (0, 0, 0))
    dr = Dr.Draw(im)
    nodes = {str(n.get("id")): n for n in (vector.get("nodes") or [])}
    lw = max(3, int(round(min(w, h) / 180)))
    r = max(4, int(round(min(w, h) / 220)))

    if mode == "person":
        def color_of(nid):
            m = re.match(r"^p(\d+)_", str(nid))
            idx = int(m.group(1)) if m else 0
            return CHAIN_COL[idx % len(CHAIN_COL)]

        drawn_edges = 0
        for e in (vector.get("edges") or []):
            a, b = nodes.get(str(e.get("a"))), nodes.get(str(e.get("b")))
            if not a or not b:
                continue
            dr.line([(float(a["x"]), float(a["y"])), (float(b["x"]), float(b["y"]))],
                    fill=color_of(a.get("id")), width=lw)
            drawn_edges += 1
        for n in nodes.values():
            try:
                x, y = float(n["x"]), float(n["y"])
            except Exception:
                continue
            dr.ellipse([x - r, y - r, x + r, y + r], fill=color_of(n.get("id")))
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        im.save(path)
        return {"path": path, "nodes": len(nodes), "edges": drawn_edges, "palette": mode}

    # --- OpenPose 配色 ---
    name_of, xy = {}, {}
    for n in nodes.values():
        nm = canon(n.get("label")) or canon(n.get("id"))
        try:
            q = (float(n["x"]), float(n["y"]))
        except Exception:
            continue
        if nm and nm not in xy:
            xy[nm] = q
            name_of[str(n.get("id"))] = nm
    neck_added = False
    if "neck" not in xy:
        nk = _neck(xy)
        if nk:
            xy["neck"] = nk
            neck_added = True

    def limb_color(nm_a, nm_b):
        if not nm_a or not nm_b:
            return None
        for i, (a, b) in enumerate(OPENPOSE_LIMBS):
            pa, pb = OPENPOSE_POINTS[a], OPENPOSE_POINTS[b]
            if (pa, pb) in ((nm_a, nm_b), (nm_b, nm_a)):
                return LIMB_COLORS[i % len(LIMB_COLORS)]
        return None

    drawn, drawn_pairs = 0, set()
    for e in (vector.get("edges") or []):
        na, nb = name_of.get(str(e.get("a"))), name_of.get(str(e.get("b")))
        if na and nb and na in xy and nb in xy:
            col = limb_color(na, nb)
            if col is None:
                continue      # 认得但不是标准肢体（双肩/双髋/肩-髋直连）：躯干交给 neck
            dr.line([xy[na], xy[nb]], fill=col, width=lw)
            drawn_pairs.add(frozenset((na, nb)))
            drawn += 1
            continue
        # 名字认不出来的边（人手加的语义连线）照画灰色，别丢用户的标注
        a, b = nodes.get(str(e.get("a"))), nodes.get(str(e.get("b")))
        if not a or not b:
            continue
        try:
            pa = (float(a["x"]), float(a["y"]))
            pb = (float(b["x"]), float(b["y"]))
        except Exception:
            continue
        dr.line([pa, pb], fill=(150, 150, 150), width=lw)
        drawn += 1
    # 补了 neck 就把躯干/头部那几条接回去（人已经画过的跳过）
    if neck_added:
        for other in ("left_shoulder", "right_shoulder", "left_hip", "right_hip", "nose"):
            if other not in xy or frozenset(("neck", other)) in drawn_pairs:
                continue
            col = limb_color("neck", other) or (150, 150, 150)
            dr.line([xy["neck"], xy[other]], fill=col, width=lw)
            drawn += 1
    for i, name in enumerate(OPENPOSE_POINTS):
        q = xy.get(name)
        if not q:
            continue
        dr.ellipse([q[0] - r, q[1] - r, q[0] + r, q[1] + r],
                   fill=POINT_COLORS[i % len(POINT_COLORS)], outline=(0, 0, 0))
    # 认不出名字的点也照画（灰色），别丢用户的标注
    for n in nodes.values():
        nm = name_of.get(str(n.get("id")))
        if nm:
            continue
        try:
            x, y = float(n["x"]), float(n["y"])
        except Exception:
            continue
        dr.ellipse([x - r, y - r, x + r, y + r], fill=(200, 200, 200))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    im.save(path)
    return {"path": path, "nodes": len(nodes) + (1 if neck_added else 0), "edges": drawn,
            "palette": mode, "neck_added": neck_added}


def summary(det):
    parts = []
    chains = det.get("chains") or []
    for i, c in enumerate(sorted(chains, key=lambda x: x["area"], reverse=True)):
        parts.append(f"#{i} {c['chain']} {visible(c)}/{len(COCO)} 点 bbox={c['bbox']}")
    return "、".join(parts) or "没检测到骨架"


def missing(chains):
    """选中骨架里缺哪些关节（这些点人可以在 Canvas 上补）。"""
    have = set()
    for c in chains:
        have |= {k for k, v in c["points"].items() if v[2] > 0}
    return [name for name in COCO if name not in have]
