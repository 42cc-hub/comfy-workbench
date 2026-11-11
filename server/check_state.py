"""DB ↔ 磁盘对账。启动时跑一次，也可以手动跑。

权威是 SQLite；这里只报告差异，--fix 才会动磁盘（默认不动）。
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config  # noqa: E402
import store  # noqa: E402


def run_check():
    report = {"missing": [], "unindexed": [], "stale_jobs": [], "tasks": []}
    for t in store.list_tasks():
        root = store.task_root(t)
        entry = {"task": t["id"], "root": str(root), "exists": root.exists()}
        report["tasks"].append(entry)
        if not root.exists():
            continue
        arts = store.list_artifacts(t["id"])
        indexed = set()
        for a in arts:
            indexed.add(a["rel_path"])
            if not (root / a["rel_path"]).exists():
                report["missing"].append({"task": t["id"], "uid": a["uid"],
                                          "rel": a["rel_path"]})
        art_dir = root / "art"
        if art_dir.exists():
            for f in sorted(art_dir.iterdir()):
                if f.is_file() and f.suffix.lower() != ".json":
                    rel = f"art/{f.name}"
                    if rel not in indexed:
                        report["unindexed"].append({"task": t["id"], "rel": rel,
                                                    "bytes": f.stat().st_size})
        for j in store.list_jobs(t["id"]):
            if j["status"] in ("running", "dispatching"):
                report["stale_jobs"].append({"task": t["id"], "uid": j["uid"],
                                             "status": j["status"],
                                             "comfy_prompt_id": j["comfy_prompt_id"]})
    report["clean"] = not (report["missing"] or report["unindexed"] or report["stale_jobs"])
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--rebuild-status", action="store_true",
                    help="按 DB 重写每个任务的 status.json 投影")
    args = ap.parse_args()

    if args.rebuild_status:
        for t in store.list_tasks():
            store.write_status(t["id"])
        print("status.json 已按 DB 重建")

    report = run_check()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["clean"] else 1
    print(f"任务 {len(report['tasks'])} 个")
    for key, title in (("missing", "DB 有、磁盘没有"),
                       ("unindexed", "磁盘有、DB 没有"),
                       ("stale_jobs", "卡在 running 的任务项")):
        rows = report[key]
        print(f"\n[{title}] {len(rows)}")
        for r in rows[:20]:
            print("  ", json.dumps(r, ensure_ascii=False))
        if len(rows) > 20:
            print(f"   …… 还有 {len(rows) - 20} 条")
    print("\n结论：", "干净" if report["clean"] else "有差异，见上")
    return 0 if report["clean"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
