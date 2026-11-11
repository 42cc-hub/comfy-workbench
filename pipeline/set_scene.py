#!/usr/bin/env python3
"""登记场景与图（status.json 的 `scenes[]`）—— 对应标准里的 add_scene / add_image / set_state。

    python set_scene.py <task_dir> --scene s1 --name "鲸鱼娘・吊环拘束" \
        --image s1-01=art/s1/s1-01/final.png:final:canonical \
        --image s1-02=art/s1/s1-02/final.png:final:canonical

`--image` 的格式：`ID=相对路径[:状态[:保留等级[:来源名]]]`
  状态：`candidate|accepted|final|delivered|dropped`（默认 final）
  保留等级：`ephemeral|working|canonical|delivery`（默认 canonical）
  来源名：原始文件名之类，用来留provenance（可选）

写入一律走 `status_lib`（唯一实现），并保留 `status.json.bak`。
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import status_lib as sl  # noqa: E402

STATES = ("candidate", "accepted", "final", "delivered", "dropped")
LEVELS = ("ephemeral", "working", "canonical", "delivery")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("task")
    ap.add_argument("--scene", required=True, help="场景 key，如 s1")
    ap.add_argument("--name", default="", help="场景名")
    ap.add_argument("--image", action="append", default=[],
                    help="ID=相对路径[:状态[:保留等级[:来源名]]]，可多次")
    a = ap.parse_args()

    task = os.path.abspath(a.task)
    if not os.path.isfile(os.path.join(task, "status.json")):
        print("不是期目录（没有 status.json）：%s" % task)
        return 1

    st = sl.load(task)
    scenes = {s.get("key"): s for s in st.get("scenes") or []}
    sc = scenes.get(a.scene)
    if sc is None:
        sc = {"key": a.scene, "name": a.name or a.scene, "note": "", "images": []}
        st.setdefault("scenes", []).append(sc)
    elif a.name:
        sc["name"] = a.name
    by_id = {im.get("id"): im for im in sc["images"]}

    for spec in a.image:
        if "=" not in spec:
            print("--image 格式应为 ID=路径[:状态[:等级[:来源]]]：%s" % spec)
            return 1
        iid, rest = spec.split("=", 1)
        parts = rest.split(":")
        path = parts[0]
        state = parts[1] if len(parts) > 1 and parts[1] else "final"
        level = parts[2] if len(parts) > 2 and parts[2] else "canonical"
        source = parts[3] if len(parts) > 3 else ""
        if state not in STATES or level not in LEVELS:
            print("状态/等级不合法：%s / %s" % (state, level))
            return 1
        if not os.path.exists(os.path.join(task, path)):
            print("路径不存在（先拷文件再登记）：%s" % path)
            return 1
        im = by_id.get(iid) or {"id": iid, "state": state, "group": None, "artifacts": []}
        im["state"] = state
        if source:
            im["source_name"] = source
        im["artifacts"] = [{"id": "a1", "path": path.replace("\\", "/"), "retention": level}]
        if iid not in by_id:
            sc["images"].append(im)
            by_id[iid] = im
        print("  %-8s %-46s %s / %s" % (iid, path, state, level))

    sl.save(task, st)
    print("已写入 %s（场景 %s，共 %d 张）" % (os.path.relpath(task), a.scene, len(sc["images"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
