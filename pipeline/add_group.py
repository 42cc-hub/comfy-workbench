#!/usr/bin/env python3
"""给一个期加一个投稿组（publication group）：`uploads_job/g{n}/` + `job.json` + 登记进 status.json。

    python add_group.py task/tail_utility --title "【鲸鱼娘】…" \
        --files 01_walk_base_2000.png 02_walk_coat_2000.png

规矩（见 STANDARD.md）：
  · 一组一份 `job.json`，图放在期的 `uploads_img/`（或组的 `upload/`），**组间不共享图**；
  · `submit` 永远写 false；`imgDir` 默认写 `../../uploads_img`；
  · 只在 `status.json.groups[]` 里登记归属 —— 不再往别的 job.json 的 note 里塞。
"""
import argparse
import io
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import status_lib as sl  # noqa: E402

TPL = os.path.join(HERE, "..", "templates", "job.template.json")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("task", help="期目录（task/<name>_<date>）")
    ap.add_argument("--title", required=True)
    ap.add_argument("--files", nargs="+", required=True, help="交付图文件名（相对 uploads_img/ 或本组 upload/）")
    ap.add_argument("--id", dest="job_id", default=None)
    ap.add_argument("--img-dir", default="../../uploads_img")
    a = ap.parse_args()

    task = os.path.abspath(a.task)
    if not os.path.isfile(os.path.join(task, "status.json")):
        print("不是期目录（没有 status.json）：%s" % task)
        return 1
    st = sl.from_disk(task, sl.load(task))
    n = len(st["groups"]) + 1
    gdir = os.path.join(task, "uploads_job", "g%d" % n)
    if os.path.exists(os.path.join(gdir, "job.json")):
        print("已存在：%s" % gdir)
        return 1
    os.makedirs(gdir, exist_ok=True)

    # 图必须在（uploads_img/ 或期的 upload/ 里）
    missing = [f for f in a.files if sl.resolve_file(task, f) is None
               and sl.resolve_file(gdir, f) is None
               and sl.resolve_file(os.path.join(task, "uploads_job"), f) is None]
    if missing:
        print("这些图找不到（应先在 uploads_img/ 里）：%s" % ", ".join(missing))
        return 1

    tpl = json.load(io.open(TPL, encoding="utf-8"))
    tpl.update({
        "id": a.job_id or "%s-g%d-v1" % (os.path.basename(task), n),
        "title": a.title,
        "files": [{"name": f, "filename": f} for f in a.files],
        "imgDir": a.img_dir,
        "descriptionFile": "description.txt",
        "submit": False,
    })
    io.open(os.path.join(gdir, "job.json"), "w", encoding="utf-8").write(
        json.dumps(tpl, ensure_ascii=False, indent=2) + "\n")
    open(os.path.join(gdir, "description.txt"), "w", encoding="utf-8").close()

    st = sl.from_disk(task, sl.load(task))   # 重扫：新组已在磁盘上
    sl.save(task, st)
    g = [x for x in st["groups"] if x["key"].replace("\\", "/").endswith("g%d" % n)]
    print("已加组 g%d：%s" % (n, os.path.join("uploads_job", "g%d" % n, "job.json")))
    print("   id=%s  图 %d 张  状态=%s" % (a.job_id or "(自动)", len(a.files),
                                        (g[0]["status"] if g else "?")))
    print("\n⚠ 别忘了：填标题/标签/note（含闸门结论），跑 publish.py check 过一遍。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
