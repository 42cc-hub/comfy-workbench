#!/usr/bin/env python3
"""`check_status.py` —— 元数据 ↔ 磁盘 对账，并把 status.json 升级到 v3。

口径：**磁盘是真相，status.json 是可重建的索引。**
所以这个脚本只做两件事：① 报告两者不一致（默认，不改任何东西）；
② `--upgrade` 时**从磁盘扫描重建** v3（原文件备份成 `status.json.bak`）。

用法：
    python check_status.py                       # 全部期，只报告
    python check_status.py --tasks tail_utility  # 只看名字含这个子串的期
    python check_status.py --json                # 机器可读
    python check_status.py --upgrade --dry-run   # 出"将要写入什么"的清单
    python check_status.py --upgrade             # 真写（备份 + 只补字段，不动已有值）
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import status_lib as sl  # noqa: E402

from paths import TASKS_ROOT  # noqa: E402
DEFAULT_ROOT = TASKS_ROOT


def one(task_dir, upgrade=False, dry=False):
    st = sl.load(task_dir)
    st = sl.from_disk(task_dir, st)
    issues = sl.reconcile(task_dir, st)
    written = None
    if upgrade:
        if dry:
            written = "(dry-run) 将写入 status.json v3：schema/%s groups=%d keep=%d" % (
                st.get("schema"), len(st["groups"]), len(st.get("keep") or []))
        else:
            written = sl.save(task_dir, st)
    return st, issues, written


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=DEFAULT_ROOT)
    ap.add_argument("--tasks", help="只处理名字含该子串的期")
    ap.add_argument("--json", dest="as_json", action="store_true")
    ap.add_argument("--upgrade", action="store_true", help="写入 v3（原文件备份为 status.json.bak）")
    ap.add_argument("--dry-run", action="store_true", help="配合 --upgrade：只输出将写什么")
    a = ap.parse_args()

    tasks = sl.walk_tasks(a.root)
    if a.tasks:
        tasks = [t for t in tasks if a.tasks in os.path.basename(t)]

    rows, n_issue = [], 0
    for t in tasks:
        st, issues, written = one(t, a.upgrade, a.dry_run)
        n_issue += len(issues)
        rows.append({
            "task": os.path.basename(t),
            "status": st.get("status"),
            "groups": [{"label": g.get("label"), "id": g.get("id"), "n": g.get("n"),
                        "status": g.get("status"), "dir": g.get("key"),
                        "artwork_ids": g.get("artwork_ids") or [],
                        "published_src": g.get("published_src", ""),
                        "missing": g.get("missing") or []} for g in st["groups"]],
            "n_published": sum(1 for g in st["groups"] if g.get("status") == "published"),
            "debris": st.get("_debris"),
            "issues": issues,
            "written": written,
        })

    if a.as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    print("=== %d 个期；问题 %d 条 ===\n" % (len(rows), n_issue))
    for r in rows:
        flag = "✓" if not r["issues"] else "·"
        gs = " ".join("%s:%s/%s张%s" % (g["label"], g["status"], g["n"],
                                        "" if g["status"] != "published" else "(已发)")
                      for g in r["groups"]) or "（无 job.json）"
        print("%s %-34s %-10s %s" % (flag, r["task"], r["status"], gs))
        d = r["debris"] or {}
        if d.get("py") or d.get("log") or d.get("pycache"):
            print("     垃圾：.py %d / 日志 %d / pycache %d" % (d.get("py", 0), d.get("log", 0), d.get("pycache", 0)))
        for i in r["issues"]:
            print("     - %s" % i)
        if r["written"]:
            print("     → %s" % r["written"])
    return 0 if n_issue == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
