#!/usr/bin/env python3
"""待发布清单 —— 全部读 `status.json.groups[]`（唯一真相），不再自己猜。

**为什么重写**（2026-10-06）：老版本靠"往上层目录找邻近的 pixiv 链接"来判断已发布，
于是被 `description.txt` 里**引用往期作品的链接**骗到过一次 —— 它把实际未发布的
`lumine_hospital_20261004` 报成已发布。口径改成：

  · 已发布与否**只认 `status.json`**（历史期由 `check_status --upgrade` 从磁盘扫出并写进去）；
  · 归属不明的组标 `unknown`，**既不进待发布清单、也不进已发布清单**，单独列出来要人确认；
  · 图是否存在按**与发布桥同一口径**解析（`status_lib.resolve_file`）；
  · **任务状态是 `design`/`producing` 的期单列「制作中」**（2026-10-13 加）：那种期的组虽也是 `staged`
    （`GROUP_STATUSES` 里没有"还没出图"这个值），但离能投稿还差渲染/定稿 ——
    混进"待发布"会让人以为可以直接发（实测：新建期先把 5 个组建好、图还没跑，就会这样）。

用法：
    python list_staged.py          # 只列待发布
    python list_staged.py --all    # 全部（含已发布与 unknown）
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import status_lib as sl  # noqa: E402

from paths import TASKS_ROOT  # noqa: E402
DEFAULT_ROOT = TASKS_ROOT


def collect(root):
    rows = []
    for t in sl.walk_tasks(root):
        st = sl.from_disk(t, sl.load(t))
        if not st["groups"]:
            rows.append({"task": os.path.basename(t), "status": st.get("status"),
                         "groups": [], "has_job": False})
            continue
        rows.append({"task": os.path.basename(t), "status": st.get("status"),
                     "groups": st["groups"], "has_job": True})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=DEFAULT_ROOT)
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()

    rows = collect(a.root)
    staged, published, unknown, building = [], [], [], []
    for r in rows:
        tstatus = str(r.get("status") or "").lower()
        for g in r["groups"]:
            item = (r["task"], g)
            st = g.get("status")
            if st == "published":
                published.append(item)
            elif st == "unknown":
                unknown.append(item)
            elif tstatus in ("design", "producing"):
                building.append(item)          # 期还没做完（渲染/定稿），先别当"待发布"
            else:
                staged.append(item)

    def line(task, g):
        miss = ("  MISSING:" + ",".join(g["missing"])) if g.get("missing") else ""
        return "%-30s %-26s %-30s %2d 张  %s%s" % (
            task + ("/" + g["key"] if g["key"] != "." else ""),
            g.get("id") or "?", (g.get("title") or "")[:30], g.get("n") or 0,
            ("已发布 " + ",".join(g.get("artwork_ids") or [])) if g.get("status") == "published"
            else (g.get("status") or "?"), miss)

    print("=== 待发布 %d 组 ===" % len(staged))
    for task, g in sorted(staged, key=lambda x: (x[0], x[1].get("label") or "")):
        print("  " + line(task, g))
    if building:
        print("\n=== 制作中 %d 组（任务状态 design/producing，还没到能投稿的地步）===" % len(building))
        for task, g in sorted(building, key=lambda x: (x[0], x[1].get("label") or "")):
            print("  " + line(task, g))
    if unknown:
        print("\n=== ⚠ 归属不明 %d 组（需人确认，勿直接发）===" % len(unknown))
        for task, g in sorted(unknown, key=lambda x: (x[0], x[1].get("label") or "")):
            print("  " + line(task, g))
    if a.all:
        print("\n=== 已发布 %d 组 ===" % len(published))
        for task, g in sorted(published, key=lambda x: (x[0], x[1].get("label") or "")):
            print("  " + line(task, g))
    nj = [r["task"] for r in rows if not r["has_job"]]
    if nj:
        print("\n无 job.json 的期（不是投稿单元）：%s" % ", ".join(nj))
    print("\n共 %d 期 / %d 组：待发布 %d、制作中 %d、已发布 %d、归属不明 %d"
          % (len(rows), len(staged) + len(published) + len(unknown) + len(building),
             len(staged), len(building), len(published), len(unknown)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
