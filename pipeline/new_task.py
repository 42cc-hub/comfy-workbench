#!/usr/bin/env python3
"""新建一个期（task）：目录骨架 + `status.json` v3 + `README.md` 骨架。

    python new_task.py 尾巴的妙用 --date 20261007
    python new_task.py odette_xmas --date 20261224 --title "奥黛塔的圣诞"

建出来的骨架（标准见 `../STANDARD.md`）：
    task/{name}_{YYYYMMDD}/
      status.json  README.md
      art/  references/  evidence/
      uploads_img/  uploads_wf/  uploads_job/
      .runtime/{scratch,cache,logs,trash}
"""
import argparse
import io
import json
import os
import re
import sys
import time

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
import status_lib as sl  # noqa: E402

TPL = os.path.join(ROOT, "templates")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("name", help="人用来称呼这一期的叫法（建议英文/拼音，做目录名）")
    ap.add_argument("--date", default=time.strftime("%Y%m%d"))
    ap.add_argument("--title", default="", help="作品/这一期的中文叫法（进 status 与 README）")
    ap.add_argument("--dir-name", dest="dir_name", default=None,
                    help="直接用这个名字当目录名（用户点名的命名是权威，不再拼 _{日期}）")
    a = ap.parse_args()

    if not re.fullmatch(r"[A-Za-z0-9_\-]+", a.name):
        print("name 只允许字母数字下划线连字符（目录名）：%s" % a.name)
        return 1
    if a.dir_name is not None:
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", a.dir_name):
            print("--dir-name 只允许字母数字下划线连字符：%s" % a.dir_name)
            return 1
    elif not re.fullmatch(r"\d{8}", a.date):
        print("--date 必须是 YYYYMMDD：%s" % a.date)
        return 1

    dir_name = a.dir_name or "%s_%s" % (a.name, a.date)
    from paths import TASKS_ROOT  # 迁移后：任务目录由 paths.py 解析
    task = os.path.join(TASKS_ROOT, dir_name)
    if os.path.exists(task):
        print("已存在：%s" % task)
        return 1

    for d in ("art", "references", "evidence", "uploads_img", "uploads_wf", "uploads_job",
              ".runtime/scratch", ".runtime/cache", ".runtime/logs", ".runtime/trash"):
        os.makedirs(os.path.join(task, d), exist_ok=True)

    st = sl.blank(task)
    st["title"] = a.title or a.name
    st["note"] = "新建（%s）。下一步：把人物基础外观与服饰写进 characters[]（canon 必须带 evidence）。" % a.date
    sl.save(task, st, backup=False)

    tpl = os.path.join(TPL, "task_README.template.md")
    body = io.open(tpl, encoding="utf-8").read() if os.path.isfile(tpl) else "# {{NAME}}\n"
    body = body.replace("{{NAME}}_{{YYYYMMDD}}", dir_name)
    body = body.replace("{{一句话标题}}", a.title or a.name)
    io.open(os.path.join(task, "README.md"), "w", encoding="utf-8").write(body)

    print("建好：%s" % task)
    for d in sorted(os.listdir(task)):
        print("   ", d)
    print("\n下一步：① 填 characters[]（外观/服饰/LoRA/触发词/证据）；② 用 add_group.py 加投稿组。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
