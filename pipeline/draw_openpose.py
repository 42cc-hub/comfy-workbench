#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""draw_openpose.py -- 把关键点画成 OpenPose 风格的骨架图（纯计算，不经过任何模型）。

输入是 `pipeline/pose_keypoints.py --json` 的产物，结构是：
    [<person>][<joint>] = {"id": <COCO-18 index>, "x": px, "y": px, "score": 0..1}
（也兼容 controlnet_aux 原生的 `pose_keypoints_2d` 扁平数组 / `{"people": [...]}`。）

为什么要有它：
  * 有**内容敏感**的底图时，agent 不能看原图，但**姿态**是纯几何信息。抽出关键点、
    画成一根火柴人，既能让 agent 看到"姿态对不对"，也能当 **ControlNet / LLLite 的姿态模板**
    反复复用（同一个骨架换个角色、换个衣服）。
  * 骨架图里不含任何原图像素，所以过闸门必然是 OK。

  python draw_openpose.py kps.json out.png [--size 832x1216] [--thr 0.05] [--width 8] [--bg black]

COCO-18 的 id 顺序与 limbSeq / 18 色配色都照 OpenPose 官方（和 ControlNet 训练时一致），
所以画出来可以直接喂 `openpose_pre` / DWPose 那条线。
"""
import argparse
import json
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# OpenPose 官方 18 色（limb 与 joint 各一套，这里共用）
COLORS = [(255, 0, 0), (255, 85, 0), (255, 170, 0), (255, 255, 0), (170, 255, 0),
          (85, 255, 0), (0, 255, 0), (0, 255, 85), (0, 255, 170), (0, 255, 255),
          (0, 170, 255), (0, 85, 255), (0, 0, 255), (85, 0, 255), (170, 0, 255),
          (255, 0, 255), (255, 0, 170), (255, 0, 85)]
# COCO-18 上画哪些"骨头"（0 基下标，顺序与官方 limbSeq 一致）
LIMBS = [[1, 2], [1, 5], [2, 3], [3, 4], [5, 6], [6, 7], [1, 8], [8, 9], [9, 10],
         [1, 11], [11, 12], [12, 13], [1, 0], [0, 14], [14, 16], [0, 15], [15, 17],
         [2, 17], [5, 16]]
NAMES = ["nose", "neck", "r_shoulder", "r_elbow", "r_wrist", "l_shoulder", "l_elbow",
         "l_wrist", "r_hip", "r_knee", "r_ankle", "l_hip", "l_knee", "l_ankle",
         "r_eye", "l_eye", "r_ear", "l_ear"]


def normalize(data):
    """-> [[(id,x,y,score), ...], ...]（每人一条）"""
    people = data if isinstance(data, list) else (data.get("people") or [])
    out = []
    for p in people:
        joints = []
        if isinstance(p, dict) and "pose_keypoints_2d" in p:      # controlnet_aux 原生扁平数组
            flat = p["pose_keypoints_2d"]
            for i in range(0, len(flat) - 2, 3):
                joints.append((i // 3, flat[i], flat[i + 1], flat[i + 2]))
        elif isinstance(p, list):                                  # pose_keypoints.py：list of dict
            for j in p:
                joints.append((int(j["id"]), float(j["x"]), float(j["y"]),
                               float(j.get("score", 1.0))))
        if joints:
            out.append(joints)
    return out


def main():
    from PIL import Image, ImageDraw
    ap = argparse.ArgumentParser()
    ap.add_argument("kps")
    ap.add_argument("out")
    ap.add_argument("--size", default=None, help="WxH；不给就按关键点外接框算并留边")
    ap.add_argument("--thr", type=float, default=0.05, help="conf 低于此值不画（默认 0.05）")
    ap.add_argument("--width", type=int, default=9, help="骨头的线宽（默认 9）")
    ap.add_argument("--joint", type=int, default=4, help="关节点半径（默认 4）")
    ap.add_argument("--bg", default="black", choices=["black", "white", "gray"])
    a = ap.parse_args()

    data = json.load(open(a.kps, encoding="utf-8"))
    people = normalize(data)
    if not people:
        raise SystemExit("没有可用关键点：%s" % a.kps)

    # pose_keypoints.py 落盘的 JSON 是**归一化坐标 (0~1)**（本机 OpenPose 的输出就是这样），
    # 而 check_parts.py 的是像素。≤1.5 一律当归一化处理，按 --size 放大。
    flat = [v for p in people for j in p for v in (j[1], j[2])]
    normalized = bool(flat) and max(flat) <= 1.5
    if normalized:
        if not a.size:
            raise SystemExit("关键点是归一化坐标 (0~1)，必须给 --size WxH")
        W, H = (int(v) for v in a.size.lower().split("x"))
        people = [[(j[0], j[1] * W, j[2] * H, j[3]) for j in p] for p in people]

    if a.size:
        W, H = (int(v) for v in a.size.lower().split("x"))
    else:
        xs = [j[1] for p in people for j in p if j[3] >= a.thr]
        ys = [j[2] for p in people for j in p if j[3] >= a.thr]
        pad = 60
        W = int(max(xs) - min(xs) + 2 * pad)
        H = int(max(ys) - min(ys) + 2 * pad)

    bgs = {"black": (0, 0, 0), "white": (255, 255, 255), "gray": (127, 127, 127)}
    im = Image.new("RGB", (W, H), bgs[a.bg])
    d = ImageDraw.Draw(im)

    for pi, joints in enumerate(people):
        J = {j[0]: (j[1], j[2], j[3]) for j in joints}

        def ok(i):
            return i in J and J[i][2] >= a.thr

        for li, (i, j) in enumerate(LIMBS):
            if ok(i) and ok(j):
                c = COLORS[li % len(COLORS)]
                x1, y1, _ = J[i]
                x2, y2, _ = J[j]
                d.line([(x1, y1), (x2, y2)], fill=c, width=a.width)
                for (x, y) in ((x1, y1), (x2, y2)):     # 圆头，避免断口
                    r = a.width / 2.0
                    d.ellipse([x - r, y - r, x + r, y + r], fill=c)
        for i, (x, y, s) in J.items():
            if s >= a.thr:
                r = a.joint
                d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255),
                          outline=COLORS[i % len(COLORS)], width=2)
        # 每人的编号，便于对照
        vis = [(j[1], j[2]) for j in joints if j[3] >= a.thr]
        if vis:
            cx = sum(v[0] for v in vis) / len(vis)
            cy = min(v[1] for v in vis) - 18
            d.text((cx, cy), "p%d" % pi, fill=(255, 255, 255))

    im.save(a.out)
    print("wrote %s %dx%d people=%d  coords=%s  joints=%s"
          % (a.out, W, H, len(people), "normalized(0~1)" if normalized else "pixels",
             [sum(1 for j in p if j[3] >= a.thr) for p in people]))


if __name__ == "__main__":
    main()
