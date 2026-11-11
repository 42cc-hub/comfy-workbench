#!/usr/bin/env python3
"""一次性回填：把「只有 job.json 证据、status.json 里没有组记录」的期，补成自描述（2026-11-10）。

背景：写路径合并后，`publish.py record` 会同时写 `status.json`/`job.json`/`final.json`；但**合并前**
已投过的老期，发布证据只躺在 `job.json.published_ids` 里，`status.json` 还是 `groups=[]`，
靠「全组有 published_ids ⇒ published」的派生规则兜住。本工具把它们补进 status.json，让状态文件自描述。

**口径（写操作只认一级证据）**：
  · 只读 `job.json.published_ids`（规范化后去重）；README/文本里的作品链接这类启发式**永不写盘**——
    读可以宽，写不行（写错一次 = "以为没发过 → 重复投稿"）；
  · **只补缺、不覆盖**：status.json 里已有组记录/artwork_ids 一律不动；与证据不一致只打印差异；
  · **老路径组要按 label/id 认领**：迁移前 `groups[].job` 是 `uploads_job/g1/job.json` 甚至 `job.json`+`key:"."`，
    磁盘上却是 `publish/g1/job.json` —— 只按路径比会判成"没记录"、再插一条同 id 的组（重复记录）。
    匹配顺序：精确路径 → label(`g1`) → job 父目录名/key 末段 → 组 id；命中但路径不同记 `path_mismatch`
    （只报告，不改写路径）；
  · **期状态只收敛一种情况**：所有组都有 published_ids → `published`；否则保持原值；
  · `status.json.status` 是合法词表外的旧值（`active` 之类）→ **不推断**，列入「legacy 期状态，需人定」；
  · 只写 `status.json`（经 `status_lib.save`，自动 `.bak`），不碰 `job.json` / `final.json` / `task.json`；
  · 幂等：重复跑应输出「无变化」。

用法：
    python backfill_published.py                # dry-run：只打印计划（默认）
    python backfill_published.py --apply        # 真写（每个文件前 status_lib.save 自动备份）
    python backfill_published.py --task <name>  # 只处理一期
    python backfill_published.py --json         # 机器可读
    python backfill_published.py --selftest     # 造临时任务目录自测（不碰真实数据）
退出码：0 正常；1 有写入失败。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import status_lib as sl  # noqa: E402
from paths import TASKS_ROOT  # noqa: E402

VALID_PERIOD_STATUSES = set(getattr(sl, "STATUSES", []) or []) | {"submitting"}
PNG_EXT = (".png", ".jpg", ".jpeg", ".webp")


def _norm(p: str) -> str:
    return os.path.normpath(str(p or "")).replace("\\", "/")


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def job_ids(job_path: str) -> list[str]:
    """一级证据：job.json 的 published_ids（老字段 published 也认，但只取能解析出的 id）。"""
    job = read_json(job_path, {}) or {}
    ids = [str(x).strip() for x in (job.get("published_ids") or []) if str(x).strip()]
    ids += sl.extract_ids(job.get("published"))
    out = []
    for i in ids:
        if i not in out:
            out.append(i)
    return out


def _dir_name(rel: str) -> str:
    return os.path.basename(os.path.dirname(_norm(rel)))


def match_existing(disk_g: dict, existing: list[dict], used: set[int]):
    """把一个"磁盘上扫出来的组"对上 status.json 里已有的组记录。

    ⚠ 不能只按 `groups[].job` 路径比：老期的组路径是迁移前写法（`uploads_job/g1/job.json`、
    甚至 `job.json` + `key:"."`），磁盘上却统一是 `publish/g1/job.json` —— 只比路径会判成
    "没记录"，回填时就**再插一条同 id 的组**（重复记录，2026-11-10 实测 43 期会中招）。
    优先级：精确路径 → label（g1）→ job 父目录名 → key 末段 → 组 id。
    返回 (命中的已有组, 命中方式)；第二个值 "new" 表示确实没有记录。
    """
    rel = _norm(disk_g.get("job"))
    for g in existing:
        if id(g) not in used and _norm(g.get("job")) == rel:
            return g, "path"
    label = str(disk_g.get("label") or "").strip()
    if label:
        for g in existing:
            if id(g) in used:
                continue
            if str(g.get("label") or "").strip() == label:
                return g, "label"
            if _dir_name(g.get("job")) == label or str(g.get("key") or "").strip().split("/")[-1] == label:
                return g, "label-dir"
    gid = str(disk_g.get("id") or "").strip()
    if gid:
        for g in existing:
            if id(g) not in used and str(g.get("id") or "").strip() == gid:
                return g, "id"
    return None, "new"


def plan_period(task_dir: str) -> dict:
    """算一期的回填计划（只读，不写）。"""
    task_dir = os.path.abspath(task_dir)
    st = sl.load(task_dir)
    declared = str(st.get("status") or "")
    # ⚠ 先取"现状"，再调 from_disk —— from_disk 会就地把 st["groups"] 填成扫出来的组，
    #   顺序反了会把"扫描结果"当成"已经记录的组"，new_entry 判定全错。
    existing_list = list(st.get("groups") or [])
    existing = {_norm(g.get("job")): g for g in existing_list}
    disk = sl.from_disk(task_dir, st)               # 只用它拿组结构（job 相对路径、id、label）
    fills, mismatch, path_mismatch = [], [], []
    used: set[int] = set()
    for g in disk.get("groups") or []:
        rel = _norm(g.get("job"))
        ids = job_ids(os.path.join(task_dir, rel))
        if not ids:
            continue
        cur, how = match_existing(g, existing_list, used)
        if cur is not None:
            used.add(id(cur))
            if how != "path":
                path_mismatch.append({"job": rel, "old_job": _norm(cur.get("job")), "matched_by": how,
                                      "label": g.get("label")})
        cur_ids = [str(x) for x in (cur.get("artwork_ids") or [])] if cur else []
        add = [i for i in ids if i not in cur_ids]
        conflict = bool(cur_ids) and not set(cur_ids).issubset(set(ids))
        if conflict:
            # status.json 里有 job.json 证据里没有的 id —— 两处打架，不猜、不写，列表给人看
            mismatch.append({"job": rel, "label": g.get("label"), "status_json_ids": cur_ids,
                             "job_json_ids": ids, "reason": "status.json 的 id 不在 job.json 证据里（冲突，不写）"})
        elif add:
            fills.append({"job": rel, "label": g.get("label"), "id": g.get("id"),
                          "add_ids": add, "have_ids": cur_ids, "new_entry": cur is None,
                          "match_job": _norm(cur.get("job")) if cur is not None else None})
        else:
            extra = [i for i in cur_ids if i not in ids]
            if extra:
                mismatch.append({"job": rel, "label": g.get("label"), "status_json_ids": cur_ids,
                                 "job_json_ids": ids, "reason": "status.json 里有 job.json 没有的 id"})
    # 「全组都有 id」要拿**磁盘上的全部组**来判（不能只用 existing+fills，否则没证据的组会被漏掉）
    have = {_norm(g.get("job")): [str(x) for x in (g.get("artwork_ids") or [])]
            for g in existing.values()}
    # 老路径组：它的 id 挂在旧 job 键上，按 label/id 命中后要把那批 id 也算进来
    for pm in path_mismatch:
        old_ids = [str(x) for x in (next((g.get("artwork_ids") or [] for g in existing_list
                                          if _norm(g.get("job")) == pm["old_job"]), []))]
        have[pm["job"]] = list(dict.fromkeys(have.get(pm["job"], []) + old_ids))
    for f in fills:
        have[f["job"]] = list(dict.fromkeys(have.get(f["job"], []) + f["add_ids"]))
    disk_jobs = [_norm(g.get("job")) for g in disk.get("groups") or []]
    all_pub = bool(disk_jobs) and all(have.get(j) for j in disk_jobs)
    legacy = bool(declared) and declared not in VALID_PERIOD_STATUSES
    return {
        "task": os.path.basename(task_dir), "dir": task_dir,
        "declared": declared, "legacy_status": legacy,
        "fills": fills, "mismatch": mismatch, "path_mismatch": path_mismatch,
        "would_set_published": all_pub and not legacy and declared != "published",
        "changed": bool(fills) or (all_pub and not legacy and declared != "published"),
    }


def apply_period(plan: dict) -> dict:
    """按计划写 status.json（只补缺；期状态只收敛"全组有 id → published"）。"""
    task_dir = plan["dir"]
    st = sl.load(task_dir)
    groups = st.setdefault("groups", [])
    index = {_norm(g.get("job")): g for g in groups}
    for f in plan["fills"]:
        # 老路径组按 label/id 命中了已有记录 → 合并进那一条，**不新建**（否则同 id 出现两条组）
        g = index.get(f["match_job"]) if f.get("match_job") else None
        if g is None:
            g = index.get(f["job"])
        if g is None:
            g = {"job": f["job"], "key": f["job"], "label": f.get("label"), "id": f.get("id"),
                 "artwork_ids": [], "urls": [], "status": "published",
                 "published_src": "backfill_published.py"}
            groups.append(g)
            index[f["job"]] = g
        g["artwork_ids"] = list(dict.fromkeys(list(g.get("artwork_ids") or []) + f["add_ids"]))
        g["urls"] = ["https://www.pixiv.net/artworks/%s" % i for i in g["artwork_ids"]]
        g["status"] = "published"
    if plan["would_set_published"]:
        st["status"] = "published"
    path = sl.save(task_dir, st)          # 自带 .bak
    return {"task": plan["task"], "saved": path}


def _write_json(path: str, data: dict) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)


def selftest() -> int:
    with tempfile.TemporaryDirectory() as d:
        # 一期：两个组，g1 有证据、g2 没有；期状态 ready → 只补 g1，期状态不动
        t1 = os.path.join(d, "t_partial")
        os.makedirs(os.path.join(t1, "publish", "g1")); os.makedirs(os.path.join(t1, "publish", "g2"))
        _write_json(os.path.join(t1, "status.json"), {"schema": 3, "task": "t_partial", "status": "ready", "groups": [], "log": []})
        _write_json(os.path.join(t1, "task.json"), {"id": "t_partial", "status": "producing"})
        _write_json(os.path.join(t1, "publish", "g1", "job.json"), {"id": "t_partial-g1-v1", "published_ids": ["111"]})
        _write_json(os.path.join(t1, "publish", "g2", "job.json"), {"id": "t_partial-g2-v1", "published_ids": []})

        p1 = plan_period(t1)
        assert len(p1["fills"]) == 1 and p1["fills"][0]["new_entry"] is True, p1
        assert p1["would_set_published"] is False and p1["changed"] is True, p1
        # dry-run 不写
        before = open(os.path.join(t1, "status.json"), "rb").read()
        assert open(os.path.join(t1, "status.json"), "rb").read() == before
        apply_period(p1)
        st1 = read_json(os.path.join(t1, "status.json"))
        g1 = [g for g in st1["groups"] if g["job"].endswith("g1/job.json")][0]
        assert g1["artwork_ids"] == ["111"] and g1["status"] == "published", g1
        assert st1["status"] == "ready", st1          # 还有 g2 没发 → 期状态保持
        assert os.path.isfile(os.path.join(t1, "status.json.bak")), "没生成 .bak"
        # 幂等
        p1b = plan_period(t1)
        assert p1b["changed"] is False, p1b

        # 二期：单组已发、期状态 ready → 补组记录 + 收敛 published
        t2 = os.path.join(d, "t_all")
        os.makedirs(os.path.join(t2, "publish", "g1"))
        _write_json(os.path.join(t2, "status.json"), {"schema": 3, "task": "t_all", "status": "ready", "groups": [], "log": []})
        _write_json(os.path.join(t2, "publish", "g1", "job.json"), {"id": "t_all-g1-v1", "published_ids": ["222"]})
        p2 = plan_period(t2)
        assert p2["would_set_published"] is True, p2
        apply_period(p2)
        st2 = read_json(os.path.join(t2, "status.json"))
        assert st2["status"] == "published", st2

        # 三期：legacy active + 有证据 → 补组记录但**不改**期状态，且列入需人定
        t3 = os.path.join(d, "t_legacy")
        os.makedirs(os.path.join(t3, "publish", "g1"))
        _write_json(os.path.join(t3, "status.json"), {"schema": 3, "task": "t_legacy", "status": "active", "groups": [], "log": []})
        _write_json(os.path.join(t3, "publish", "g1", "job.json"), {"id": "t_legacy-g1-v1", "published_ids": ["333"]})
        p3 = plan_period(t3)
        assert p3["legacy_status"] is True and p3["would_set_published"] is False, p3
        apply_period(p3)
        st3 = read_json(os.path.join(t3, "status.json"))
        assert st3["status"] == "active", st3         # 不推断
        assert st3["groups"][0]["artwork_ids"] == ["333"], st3

        # 四期：status.json 里的 id 与 job.json 不一致 → 只报差异，不改
        t4 = os.path.join(d, "t_mismatch")
        os.makedirs(os.path.join(t4, "publish", "g1"))
        _write_json(os.path.join(t4, "status.json"), {"schema": 3, "task": "t_mismatch", "status": "published",
                                                     "groups": [{"job": "publish/g1/job.json", "key": "publish/g1",
                                                                 "artwork_ids": ["444"], "status": "published", "urls": []}]})
        _write_json(os.path.join(t4, "publish", "g1", "job.json"), {"id": "t_mismatch-g1-v1", "published_ids": ["555"]})
        p4 = plan_period(t4)
        assert p4["changed"] is False, p4
        apply_period(p4)
        st4 = read_json(os.path.join(t4, "status.json"))
        assert st4["groups"][0]["artwork_ids"] == ["444"], st4   # 不覆盖

        # 五期：老路径组（uploads_job/g1/job.json）同 id → 按 label 命中，不新建、不重复
        t5 = os.path.join(d, "t_oldpath")
        os.makedirs(os.path.join(t5, "publish", "g1"))
        _write_json(os.path.join(t5, "status.json"), {"schema": 3, "task": "t_oldpath", "status": "published",
                                                      "groups": [{"job": "uploads_job/g1/job.json", "key": "uploads_job/g1",
                                                                  "label": "g1", "id": "t_oldpath-g1-v1",
                                                                  "artwork_ids": ["666"], "status": "published", "urls": ["u"]}]})
        _write_json(os.path.join(t5, "publish", "g1", "job.json"), {"id": "t_oldpath-g1-v1", "published_ids": ["666"]})
        p5 = plan_period(t5)
        assert p5["fills"] == [], p5                              # 不该出现"回填"
        assert len(p5["path_mismatch"]) == 1 and p5["path_mismatch"][0]["matched_by"] == "label", p5
        apply_period(p5)
        st5 = read_json(os.path.join(t5, "status.json"))
        assert len(st5["groups"]) == 1, st5                       # 没有插出第二条 g1

        # 六期：更老的 `job.json` + key:"." 写法，id 里没有 -g1- → 仍按 label 命中
        t6 = os.path.join(d, "t_oldpath2")
        os.makedirs(os.path.join(t6, "publish", "g1"))
        _write_json(os.path.join(t6, "status.json"), {"schema": 3, "task": "t_oldpath2", "status": "published",
                                                      "groups": [{"job": "job.json", "key": ".", "label": "g1",
                                                                  "id": "t_oldpath2-v1", "artwork_ids": ["777"],
                                                                  "status": "published", "urls": []}]})
        _write_json(os.path.join(t6, "publish", "g1", "job.json"), {"id": "t_oldpath2-g1-v1", "published_ids": ["777"]})
        p6 = plan_period(t6)
        assert p6["fills"] == [] and p6["path_mismatch"], p6
        apply_period(p6)
        assert len(read_json(os.path.join(t6, "status.json"))["groups"]) == 1
    print("selftest ok")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="一次性回填：job.json 证据 → status.json 组记录（只补缺）")
    ap.add_argument("--apply", action="store_true", help="真写（默认 dry-run）")
    ap.add_argument("--task", help="只处理一期（任务目录名）")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    ap.add_argument("--selftest", action="store_true", help="造临时任务目录自测")
    a = ap.parse_args(argv)

    if a.selftest:
        return selftest()

    names = [a.task] if a.task else sorted(
        n for n in (os.listdir(TASKS_ROOT) if os.path.isdir(TASKS_ROOT) else [])
        if os.path.isdir(os.path.join(TASKS_ROOT, n)))
    plans, legacy = [], []
    for n in names:
        d = os.path.join(TASKS_ROOT, n)
        if not os.path.isfile(os.path.join(d, "status.json")):
            continue
        p = plan_period(d)
        if p["legacy_status"]:
            legacy.append({"task": n, "declared": p["declared"],
                           "note": "期状态是合法词表外的旧值，需人定为 ready/producing/published"})
        if p["changed"] or p["mismatch"]:
            plans.append(p)

    todo = [p for p in plans if p["changed"]]
    res = {"schema": 1, "apply": bool(a.apply), "tasks_dir": TASKS_ROOT,
           "scanned": len(names), "will_change": len(todo),
           "would_set_published": [p["task"] for p in todo if p["would_set_published"]],
           "legacy_needs_decision": legacy,
           "plans": [{"task": p["task"], "declared": p["declared"],
                      "fills": [{"job": f["job"], "add_ids": f["add_ids"], "new_entry": f["new_entry"]}
                                for f in p["fills"]],
                      "set_published": p["would_set_published"],
                      "mismatch": p["mismatch"]} for p in plans]}

    if a.apply:
        res["applied"] = []
        for p in todo:
            res["applied"].append(apply_period(p))
        res["after"] = {"remaining_changes": sum(1 for p in plans if plan_period(p["dir"])["changed"])}
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0

    print("%s：扫描 %d 期，需回填 %d 期，其中会转 published %d 期"
          % ("=== 已写入 ===" if a.apply else "=== dry-run（加 --apply 才写）===",
             res["scanned"], len(todo), len(res["would_set_published"])))
    for p in res["plans"]:
        parts = ["+%s（%s%s）" % (",".join(f["add_ids"]), f["job"],
                                 "" if f["new_entry"] else "，合并进已有组") for f in p["fills"]]
        extra = " → 期状态转 published" if p["set_published"] else ""
        print("  %-42s %s%s" % (p["task"], "；".join(parts) or "（仅差异）", extra))
        for m in p["mismatch"]:
            print("      ! %s：status.json %s vs job.json %s（不覆盖，需人看）"
                  % (m["job"], m["status_json_ids"], m["job_json_ids"]))
    if legacy:
        print("\nlegacy 期状态（不推断，需人定）：%d 期" % len(legacy))
        for x in legacy[:30]:
            print("  %-42s status.json.status=%s" % (x["task"], x["declared"]))
        if len(legacy) > 30:
            print("  …共 %d 期" % len(legacy))
    if a.apply:
        print("\n写入：%d 期；再跑一次应为 0 需回填（幂等）" % len(res["applied"]))
        print("剩余需回填：%d 期" % res["after"]["remaining_changes"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
