#!/usr/bin/env python3
"""把**未发布**的期迁到标准布局（用户 2026-10-06 定：未发布的必改；已发布的只保证 dirs 指向实际目录）。

对每个"有 staged 组"的期：
  1. `upload/`            → `uploads_img/`     （桥与预检读这个）
  2. `candidates/`        → `art/`
  3. `ps_edit/`           → `ps/`（已存在则合并）
  4. `refs/`              → `references/`
  5. 建 `uploads_wf/`、`evidence/`、`.runtime/{scratch,cache,logs,trash}`
  6. 投稿单元归一：期根 `job.json`+`description.txt` → `uploads_job/g1/`；
     已有的子目录单元（`post2/` 等）→ `uploads_job/g{n}/`，它自己的 `upload/` 并入期 `uploads_img/`
  7. 每个 `job.json` 写 `imgDir = "../../uploads_img"`
  8. README.md / status.json 文本里的旧目录名替换成新名
  9. 重扫 status.json（dirs/keep/groups）并落盘

`wf/` **保留原名**（它是"工作流仓库"，含试错；`uploads_wf/` 只放定稿最终那份，定稿时复制进去）。

用法：python migrate_tasks.py [--dry-run]
"""
import argparse
import io
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import status_lib as sl  # noqa: E402

from paths import TASKS_ROOT  # noqa: E402  迁移后
TASK_ROOT = TASKS_ROOT
RENAMES = [("upload", "uploads_img"), ("candidates", "art"), ("ps_edit", "ps"), ("refs", "references")]
TEXT_SUBS = [("upload/", "uploads_img/"), ("candidates/", "art/"),
             ("ps_edit/", "ps/"), ("refs/", "references/")]

ap = argparse.ArgumentParser()
ap.add_argument("--dry-run", action="store_true")
A = ap.parse_args()
plan, done = [], []


def log(s):
    (plan if A.dry_run else done).append(s)
    print(("  [计划] " if A.dry_run else "  " ) + s)


def merge_dir(src, dst):
    """把 src 里的东西并进 dst（同名文件保留 dst，冲突记一行）。"""
    os.makedirs(dst, exist_ok=True)
    for item in os.listdir(src):
        s, d = os.path.join(src, item), os.path.join(dst, item)
        if os.path.exists(d):
            if os.path.isdir(s) and os.path.isdir(d):
                merge_dir(s, d)
            else:
                log("! 冲突，保留目标：%s（源 %s 未动）" % (d, s))
        else:
            os.rename(s, d)
    try:
        os.rmdir(src)
    except OSError:
        pass


def rewrite_text(p):
    """只替换"目录名/…"这种路径写法，且逐条幂等。"""
    try:
        t = io.open(p, encoding="utf-8").read()
    except Exception:
        return 0
    n = 0
    for a, b in TEXT_SUBS:
        if a in t:
            n += t.count(a)
            t = t.replace(a, b)
    if n and not A.dry_run:
        io.open(p, "w", encoding="utf-8").write(t)
    return n


def migrate(task):
    name = os.path.basename(task)
    st = sl.from_disk(task, sl.load(task))
    staged = [g for g in st["groups"] if g.get("status") == "staged"]
    if not staged:
        return False
    print("\n### %s（staged 组 %d）" % (name, len(staged)))

    # 1-4 目录改名/合并
    for old, new in RENAMES:
        o, nwd = os.path.join(task, old), os.path.join(task, new)
        if not os.path.isdir(o):
            continue
        if os.path.isdir(nwd):
            log("%s/ 并入 %s/" % (old, new)); 
            if not A.dry_run:
                merge_dir(o, nwd)
        else:
            log("%s/ → %s/" % (old, new))
            if not A.dry_run:
                os.rename(o, nwd)

    # 5 标准目录
    for d in ("uploads_img", "uploads_wf", "uploads_job", "art", "references", "evidence",
              ".runtime/scratch", ".runtime/cache", ".runtime/logs", ".runtime/trash"):
        if not os.path.isdir(os.path.join(task, d)):
            log("建 %s/" % d)
            if not A.dry_run:
                os.makedirs(os.path.join(task, d), exist_ok=True)

    # 6 单元归一
    units = []
    if os.path.isfile(os.path.join(task, "job.json")):
        units.append((None, task))                       # 期根
    for sub in sorted(os.listdir(task)):
        p = os.path.join(task, sub)
        if os.path.isdir(p) and sub not in ("uploads_job", ".runtime") \
                and os.path.isfile(os.path.join(p, "job.json")):
            units.append((sub, p))
    for i, (sub, udir) in enumerate(units, 1):
        gdir = os.path.join(task, "uploads_job", "g%d" % i)
        log("单元 %s → uploads_job/g%d/" % (sub or "(期根)", i))
        if A.dry_run:
            continue
        os.makedirs(gdir, exist_ok=True)
        # 该单元自己的 upload/ 并入期 uploads_img/
        u = os.path.join(udir, "upload")
        if os.path.isdir(u):
            log("   %s/upload/ 并入 uploads_img/" % (sub or "."))
            merge_dir(u, os.path.join(task, "uploads_img"))
        for f in ("job.json", "description.txt"):
            sp = os.path.join(udir, f)
            if os.path.isfile(sp):
                dp = os.path.join(gdir, f)
                if os.path.exists(dp):
                    os.remove(dp)
                shutil.move(sp, dp)
        # 写 imgDir
        jp = os.path.join(gdir, "job.json")
        job = json.load(io.open(jp, encoding="utf-8"))
        job["imgDir"] = "../../uploads_img"
        io.open(jp, "w", encoding="utf-8").write(json.dumps(job, ensure_ascii=False, indent=2) + "\n")
        if sub:
            rest = [x for x in os.listdir(udir) if x not in ("job.json", "description.txt")]
            if not rest:
                os.rmdir(udir)
            else:
                log("   ! %s/ 还有其它内容，保留：%s" % (sub, ", ".join(rest[:5])))

    # 8 文本替换
    for f in ("README.md", "status.json"):
        p = os.path.join(task, f)
        if os.path.isfile(p):
            n = rewrite_text(p)
            if n:
                log("%s 里替换了 %d 处旧目录名" % (f, n))

    # 9 重扫并落盘
    if not A.dry_run:
        st2 = sl.from_disk(task, sl.load(task))
        st2.setdefault("known_gaps", [])
        sl.save(task, st2)
        log("status.json 重扫落盘（groups=%d, dirs.img=%s）"
            % (len(st2["groups"]), st2["dirs"]["img"]))
    return True


def main():
    subs = [t for t in sl.walk_tasks(TASK_ROOT) if migrate(t)]
    print("\n=== %s：%d 个未发布期%s ===" % ("dry-run" if A.dry_run else "已迁移", len(subs),
                                          "" if A.dry_run else "（status.json 已重写，原文件有 .bak 则保留）"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
