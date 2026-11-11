#!/usr/bin/env python3
r"""**二次元姿态自动定位**（pipeline 工具）：用本机 ComfyUI 的 `OpenposePreprocessor` 估关节点，
再按关节算出"部位外接框" ⇒ 直接生成蒙版，**不需要人工画**。

背景（2026-10-02 实测）：本机 ComfyUI 已装 `OpenposePreprocessor`（controlnet_aux 的 OpenPose 检测），
在**我们自己生成的二次元图**上能正确估出肩/肘/腕/髋/膝/踝等身体关节（脸与手未出点）；
另有 `SAMPreprocessor` / `SAM3_Detect`（出 MASK+BOUNDING_BOX）可用于按框做精细分割。

用法：
    python pose_keypoints.py IMAGE.png [--json out.json] [--boxes feet,face,hands]
输出：打印每个人的关节坐标表；`--boxes` 会打印按关节算出的部位框（供 canvas_mask / 蒙版使用）。

实现：直接走 ComfyUI HTTP API（`/upload/image` → `/prompt` → `/history`），
因为 `POSE_KEYPOINT` 这类自定义输出只能从 history 里拿到，`comfy_run.py` 只保存图片。
"""
import argparse
import json
import os
import sys
import time
import urllib.request as urlreq
import uuid

BASE = "http://127.0.0.1:7187"
OUTPUT_DIR = os.path.join("G:\\", "ComfyUI_new", "output")   # SaveImage 的落盘根；用完立刻搬走
# COCO-18 的关节名（controlnet_aux / OpenPose 顺序）
KP_NAMES = ["nose", "neck", "r_shoulder", "r_elbow", "r_wrist", "l_shoulder", "l_elbow", "l_wrist",
            "r_hip", "r_knee", "r_ankle", "l_hip", "l_knee", "l_ankle",
            "r_eye", "l_eye", "r_ear", "l_ear"]
GROUPS = {
    "feet": ["r_ankle", "l_ankle"],
    "legs": ["r_hip", "l_hip", "r_knee", "l_knee", "r_ankle", "l_ankle"],
    "face": ["nose", "r_eye", "l_eye", "r_ear", "l_ear"],
    "arms": ["r_shoulder", "l_shoulder", "r_elbow", "l_elbow", "r_wrist", "l_wrist"],
    "hands": ["r_wrist", "l_wrist"],
    "torso": ["neck", "r_shoulder", "l_shoulder", "r_hip", "l_hip"],
}


def upload(path, name, sub="dsh_edit"):
    data = open(path, "rb").read()
    bd = uuid.uuid4().hex
    parts = []
    for k, v in (("subfolder", sub), ("type", "input"), ("overwrite", "true")):
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                      % (bd, k, v)).encode())
    parts.append(("--%s\r\nContent-Disposition: form-data; name=\"image\"; filename=\"%s\"\r\n"
                  "Content-Type: image/png\r\n\r\n" % (bd, name)).encode() + data + b"\r\n")
    parts.append(("--%s--\r\n" % bd).encode())
    req = urlreq.Request(BASE + "/upload/image", data=b"".join(parts),
                         headers={"Content-Type": "multipart/form-data; boundary=" + bd})
    with urlreq.urlopen(req, timeout=180) as r:
        return json.loads(r.read().decode("utf-8"))


def post(path, obj, timeout=120):
    req = urlreq.Request(BASE + path, data=json.dumps(obj).encode(),
                         headers={"Content-Type": "application/json"})
    with urlreq.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def get(path, timeout=120):
    with urlreq.urlopen(BASE + path, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def kp_of_history(hist, prompt_id):
    """从 history 里挖出姿态关键点。

    实测（2026-10-02）：`OpenposePreprocessor` 的输出键是 **`openpose_json`**（字符串），
    内容是标准 OpenPose 布局：`[{"people": [{"pose_keypoints_2d": [x, y, score, ...]}]}]`
    —— 每人 18 组 (x, y, score)，对应 COCO-18 顺序。
    """
    rec = hist.get(prompt_id, {})
    for node, val in rec.get("outputs", {}).items():
        raw = val.get("openpose_json")
        if raw:
            if isinstance(raw, list) and raw:      # 实测是 ["<json 字符串>"] 这种单元素列表
                raw = raw[0]
            data = json.loads(raw) if isinstance(raw, str) else raw
            if isinstance(data, dict):          # 有的是单个 {people:[...]}，有的是 [{...}]
                data = [data]
            out = []
            for frame in data:
                for person in frame.get("people", []):
                    flat = person.get("pose_keypoints_2d") or []
                    out.append([{"id": i, "x": flat[3 * i], "y": flat[3 * i + 1],
                                 "score": flat[3 * i + 2]}
                                for i in range(len(flat) // 3)])
            return out
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--json", default=None, help="把原始关节点存成 json")
    ap.add_argument("--boxes", default="feet,face,hands", help="要算框的部位组，逗号分隔；空串=不算")
    ap.add_argument("--mask", default=None,
                    help="把某个部位组直接写成蒙版 PNG，如 --mask feet=mask_feet.png"
                         "（按该组关节框生成：框内填充＋羽化，可直接喂 SetLatentNoiseMask）")
    ap.add_argument("--mask-pad", type=int, default=24, help="蒙版框外扩像素（默认 24）")
    ap.add_argument("--resolution", type=int, default=1024)
    a = ap.parse_args()

    # 上传名每次唯一：LoadImage 的输入一变，ComfyUI 的缓存就失效 —— 否则第二次跑会命中缓存，
    # `openpose_json` 不再出现在 /history 里（实测 2026-10-17），表现成"没检出关键点"。
    upname = "pose_kp_input_%s.png" % uuid.uuid4().hex[:8]
    up = upload(a.image, upname)
    print("  uploaded:", up.get("name"))
    from PIL import Image
    iw, ih = Image.open(a.image).size
    print("  原图 %dx%d（下面坐标已换算成像素）" % (iw, ih))
    g = {
        "1": {"class_type": "LoadImage", "inputs": {"image": "dsh_edit/" + upname}},
        "2": {"class_type": "OpenposePreprocessor",
              "inputs": {"image": ["1", 0], "detect_hand": "enable", "detect_body": "enable",
                         "detect_face": "enable", "resolution": a.resolution}},
        # SaveImage 是唯一能让 `openpose_json` 出现在 /history 里的终结点（实测：换成
        # PreviewImage 后 history 里就没有 openpose_json 了）。代价是 ComfyUI 会把渲染出的
        # 骨架图写进 output/ —— 所以下面取完关键点就把它**搬出 output/**，不在用户目录留东西。
        "3": {"class_type": "SaveImage",
              "inputs": {"filename_prefix": "dsh_pose_kp", "images": ["2", 0]}},
    }
    r = post("/prompt", {"prompt": g, "client_id": "dsh-pose-kp"})
    pid = r["prompt_id"]
    print("  prompt_id:", pid)
    for _ in range(120):
        time.sleep(2)
        h = get("/history/%s" % pid)
        if pid in h:
            break
    else:
        print("  超时：没等到 history")
        return 1
    kps = kp_of_history(h, pid)
    if kps is None:
        print("  history 里没有 pose_keypoint（可看渲染出的骨架图判断）")
        return 2
    if a.json:
        json.dump(kps, open(a.json, "w", encoding="utf-8", newline="\n"),
                  ensure_ascii=False, indent=2)
        print("  关节点写入", a.json)
        # 原生 OpenPose 渲染图（ControlNet 训练时的那个样式）：SaveImage 落在 output/，
        # 这里立刻**搬**到 json 旁边 —— 用户目录不留东西（生产形态硬规则）
        try:
            imgs = []
            for o in (h[pid].get("outputs") or {}).values():
                imgs += o.get("images") or []
            if imgs and a.json:
                im = imgs[0]
                src = os.path.join(OUTPUT_DIR, im.get("subfolder") or "", im["filename"])
                op = a.json.rsplit(".", 1)[0] + "_openpose.png"
                if os.path.isfile(src):
                    import shutil as _sh
                    _sh.move(src, op)
                    print("  原生骨架图 -> %s（已从 output/ 搬出）" % op)
                else:
                    print("  （output/ 里没找到 %s；可用 pipeline/draw_openpose.py 自己画）" % src)
        except Exception as e:
            print("  （搬骨架图失败：%s，可用 pipeline/draw_openpose.py 自己画）" % e)

    people = kps
    print("  检出 %d 个『身体』条目" % len(people))
    for pi, person in enumerate(people):
        pts = {}
        for kp in person:
            nm = KP_NAMES[kp.get("id", -1)] if isinstance(kp.get("id"), int) else None
            if nm and kp.get("score", 0) > 0.3:
                # 本机 OpenPose 输出的是**归一化坐标 (0~1)** ⇒ 换算成像素
                pts[nm] = (kp["x"] * iw, kp["y"] * ih, kp["score"])
        print("  #%d 有效关节 %d 个" % (pi + 1, len(pts)))
        if a.boxes:
            for grp in [x for x in a.boxes.split(",") if x]:
                names = GROUPS.get(grp, [])
                sel = [pts[n] for n in names if n in pts]
                if not sel:
                    print("     %-6s 无有效关键点" % grp)
                    continue
                xs = [p[0] for p in sel]; ys = [p[1] for p in sel]
                print("     %-6s bbox=(%d,%d,%d,%d)  用了 %d 个点"
                      % (grp, min(xs), min(ys), max(xs), max(ys), len(sel)))

    # --mask feet=out.png：直接把该部位写成蒙版（框内白＋羽化），可直接给 SetLatentNoiseMask
    if a.mask:
        from PIL import Image, ImageDraw, ImageFilter
        spec = a.mask
        grp, _, out = spec.partition("=")
        names = GROUPS.get(grp.strip(), [])
        flat = people[0] if people else []
        pts = {}
        for kp in flat:
            nm = KP_NAMES[kp.get("id", -1)] if isinstance(kp.get("id"), int) else None
            if nm and kp.get("score", 0) > 0.3:
                pts[nm] = (kp["x"] * iw, kp["y"] * ih)
        sel = [pts[n] for n in names if n in pts]
        if not sel:
            print("  --mask：%s 没有有效关键点，未写蒙版" % grp)
        else:
            xs = [p[0] for p in sel]; ys = [p[1] for p in sel]
            box = (max(0, int(min(xs)) - a.mask_pad), max(0, int(min(ys)) - a.mask_pad),
                   min(iw, int(max(xs)) + a.mask_pad), min(ih, int(max(ys)) + a.mask_pad))
            m = Image.new("L", (iw, ih), 0)
            ImageDraw.Draw(m).rectangle(box, fill=255)
            m = m.filter(ImageFilter.GaussianBlur(8))
            m.save(out if os.path.isabs(out) else os.path.join(os.getcwd(), out))
            print("  --mask %s -> %s  框=%s（框内填充＋羽化 8px；可直接喂 SetLatentNoiseMask）"
                  % (grp, out, box))
    return 0


if __name__ == "__main__":
    sys.exit(main())
