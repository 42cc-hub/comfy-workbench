#!/usr/bin/env python
"""task_manage —— 跨工作区的任务 / 发布事项管理器（CLI 是唯一接口，agent 不直接读写 JSON）。

定位：workbench 的单任务资产组织 + ①多任务检索 ②发布相关操作。
  * 权威数据在各自工作区：pixiv 用 task/*/status.json（schema 3，只读）；workbench 用它的只读 API。
  * 本程序只读扫描，写操作只做子进程代理（publish.py record / status_set.py），绝不手改 status.json。
  * 读取 pixiv 一律用现成机器产物 `build_task_index.py --print`（不 import 其内部模块）。
  * 每条命令都支持 `--json`（给 agent 解析），默认是人读的表格/摘要。

常用：
  python tm.py scan
  python tm.py list [--status staged|published|producing|ready]
  python tm.py search --q 茶会 [--has-artwork] [--since 20261001]
  python tm.py show <key>
  python tm.py staged [--json]
  python tm.py publish plan
  python tm.py publish check <task> <group>
  python tm.py publish bridge <task> <group>     # 打印起桥命令（点投稿仍由人做）
  python tm.py publish record <task> <group> <artwork_id>
  python tm.py queue add|remove|list
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
MANAGER = HERE / "manager.json"
INDEX = HERE / "index.json"
QUEUE = HERE / "publish_queue.json"
CHAR_TAGS = Path(os.environ.get("TM_CHAR_TAGS") or (HERE / "characters" / "char_tags.json"))  # 测试可用 TM_CHAR_TAGS 指到副本

# 控制台/管道编码卫生：中文 Windows 控制台是 GBK，✓/✗ 会 UnicodeEncodeError 直接崩（2026-11-11 实测）；
# 管道输出还要改 UTF-8，否则 agent harness 按 UTF-8 解码全是乱码。逻辑统一在 pipeline/console.py。
sys.path.insert(0, str(HERE / "pipeline"))
import console  # noqa: E402

console.setup()

PRODUCING = {"design", "producing"}
# 合法**期**状态词（与 pipeline/status_lib.STATUSES + 历史在用的 submitting 对齐）；`active` 这类旧值不在其中
PERIOD_STATUSES = {"design", "producing", "ready", "publishing", "submitting", "published", "dropped"}


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def manager():
    m = load_json(MANAGER, {})
    if not m:
        sys.exit("manager.json 不存在或坏了")
    return m


def roots():
    return manager().get("roots") or []


def py_exe():
    return manager().get("python") or sys.executable


def out(obj, as_json, human=None):
    if as_json:
        print(json.dumps(obj, ensure_ascii=False, indent=1))
    else:
        print(console.safe(human if human is not None else json.dumps(obj, ensure_ascii=False, indent=1)))


def load_index():
    idx = load_json(INDEX, {})
    if not idx.get("tasks"):
        sys.exit("还没有 index.json，先跑：python tm.py scan")
    return idx


def find_task(idx, key):
    """按 key（root:task）或任务名找；同名时优先 local > workbench > pixiv（local 是新格式权威）。"""
    exact = [t for t in idx["tasks"] if t["key"] == key]
    if exact:
        return exact[0]
    matches = [t for t in idx["tasks"] if t["task"] == key]
    if not matches:
        # 也接受目录名（tasks/<name>）；workbench 任务的 task 字段是它自己的 id，和目录名常不一致
        matches = [t for t in idx["tasks"] if Path(t.get("abs_dir") or "").name == key]
    if not matches:
        sys.exit(f"没找到任务：{key}")
    order = {"local": 0, "workbench": 1, "pixiv": 2}
    matches.sort(key=lambda t: order.get(t.get("source"), 9))
    return matches[0]


# ---------------------------------------------------------------- 扫描
def scan_pixiv(root: dict):
    ws = Path(root["path"])
    script = ws / "pipeline" / "build_task_index.py"
    if not script.is_file():
        return {"ok": False, "error": f"没有 {script}", "tasks": []}
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    try:
        p = subprocess.run([py_exe(), "-X", "utf8", str(script), "--print"],
                           cwd=str(ws), capture_output=True, timeout=180, env=env)
    except Exception as exc:
        return {"ok": False, "error": f"跑不动 build_task_index：{exc}", "tasks": []}
    text = (p.stdout or b"").decode("utf-8", "replace").strip()
    if not text:
        err = (p.stderr or b"").decode("utf-8", "replace")[:400]
        return {"ok": False, "error": f"没有输出：{err}", "tasks": []}
    try:
        idx = json.loads(text)
    except Exception as exc:
        return {"ok": False, "error": f"输出不是 JSON：{exc}", "tasks": []}

    tasks_root = str(ws / "task")
    try:
        sys.path.insert(0, str(ws / "pipeline"))
        import paths as pixiv_paths  # 只读：取 TASKS_ROOT 做绝对路径换算
        tasks_root = pixiv_paths.TASKS_ROOT
    except Exception:
        pass

    tasks = []
    for per in (idx.get("periods") or []):
        rel = str(per.get("dir") or "")
        name = per.get("name") or Path(rel).name
        jobs = []
        for j in (per.get("jobs") or []):
            jpath = str(j.get("path") or "").replace("/", os.sep)
            # 迁移后 build_task_index 可能给出 "task/..."、"..\..\..\task_manage\..." 或绝对路径，
            # 逐个候选挑第一个真实存在的（都不在时保留最后一个做错误提示）。
            candidates = []
            if jpath:
                if os.path.isabs(jpath):
                    candidates.append(jpath)
                if jpath.startswith("task" + os.sep):
                    candidates.append(os.path.join(tasks_root, jpath[len("task" + os.sep):]))
                candidates.append(os.path.normpath(os.path.join(str(ws), jpath)))
                candidates.append(os.path.normpath(os.path.join(tasks_root, name, jpath)))
            abs_p = ""
            for cand in candidates:
                if os.path.isfile(cand):
                    abs_p = cand
                    break
            if not abs_p and candidates:
                abs_p = candidates[-1]
            images = j.get("images")
            jobs.append({
                "path": jpath,
                "job_abs": abs_p,
                "id": j.get("id") or "",
                "title": j.get("title") or "",
                "n": images if isinstance(images, int) else len(images or []),
                "submit": bool(j.get("submit")),
                "declared_status": j.get("declared_status") or "",
                "published_ids": j.get("published_ids") or [],
                "published_urls": j.get("published_urls") or [],
                "published_evidence": j.get("published_evidence") or "",
                "missing": j.get("files_missing") or [],
                "tags": j.get("tags") or [],
            })
        tasks.append({
            "key": f"{root['id']}:{name}", "source": "pixiv", "root": str(ws),
            "root_id": root["id"], "dir": rel,
            "abs_dir": str(Path(tasks_root) / name),
            "task": name, "title": (per.get("readme_headline") or "").strip(),
            "status": per.get("status") or "unknown", "date": per.get("date") or "",
            "flags": per.get("flags") or [], "artwork_ids": per.get("artwork_ids") or [],
            "artworks": per.get("artworks") or [], "groups": jobs,
        })
    return {"ok": True, "tasks": tasks, "summary": idx.get("summary") or {},
            "generated_at": idx.get("generated_at") or "", "tasks_root": tasks_root}



def scan_local(root: dict):
    """扫描 G:\task_manage\tasks 这类"新格式任务"目录：task.json + final.json + publish/gN/job.json。"""
    base = Path(root["path"])
    if not base.is_dir():
        return {"ok": False, "error": f"目录不存在：{base}", "tasks": []}
    tasks = []
    for d in sorted(base.iterdir()):
        tj = d / "task.json"
        if not d.is_dir() or not tj.is_file():
            continue
        meta = read_json_file(tj, {}) or {}
        # 期状态的权威是 status.json（pipeline 口径）；task.json.status 只是 workbench 侧的注册元数据。
        # 早年在 workbench 注册过的期，task.json.status 会冻结在 "producing"，把 status.json 的 ready 盖掉
        # —— 于是 `tm.py list` 显示 producing、`build_task_index.py --print` 显示 ready（2026-11-10 修）。
        st_json = read_json_file(d / "status.json", {}) or {}
        declared = str(st_json.get("status") or "")
        st_group_status = {}
        for g in (st_json.get("groups") or []):
            k = str(g.get("job") or g.get("key") or "").replace("\\", "/")
            if k:
                st_group_status[k] = str(g.get("status") or "")
        finals = (read_json_file(d / "final.json", {}) or {}).get("finals") or []
        groups = []
        pdir = d / "publish"
        if pdir.is_dir():
            for gdir in sorted(pdir.iterdir()):
                jf = gdir / "job.json"
                if not gdir.is_dir() or not jf.is_file():
                    continue
                job = read_json_file(jf, {}) or {}
                rel = str(jf.relative_to(d)).replace("\\", "/")
                imgs = job.get("images") or [f.get("name") for f in (job.get("files") or [])]
                groups.append({
                    "path": rel,
                    "job_abs": str(jf),
                    "id": job.get("id") or gdir.name,
                    "title": job.get("title") or "",
                    "n": len([x for x in imgs if x]),
                    "submit": bool(job.get("submit")),
                    "declared_status": (st_group_status.get(rel)
                                        or ("published" if job.get("published_ids")
                                            else ("staged" if (d / "final.json").is_file() else "design"))),
                    "published_ids": job.get("published_ids") or [],
                    "published_urls": job.get("published_urls") or [],
                    "published_evidence": ("job.json" if job.get("published_ids") else ""),
                    "missing": [],
                    "tags": job.get("tags") or [],
                })
        pending = [g for g in groups if not g.get("published_ids")]
        if groups and not pending:
            status = "published"        # 所有组都有 published_ids：磁盘事实优先于任何声明
        elif declared in PERIOD_STATUSES:
            status = declared           # 期声明优先（部分发布也保持 ready —— 用户 2026-10-13 定的）
        else:
            fallback = str(meta.get("status") or "")
            if groups:
                status = "ready" if fallback in ("", "published") else fallback
            else:
                status = fallback or "producing"
        flags = []
        if declared and declared not in PERIOD_STATUSES:
            flags.append("legacy_status")   # status.json 用了合法词表外的旧值（如 active），回填工具要认这个
        tasks.append({
            "key": f"{root['id']}:{d.name}", "source": "local", "root": str(base),
            "root_id": root["id"], "dir": d.name, "abs_dir": str(d),
            "task": meta.get("id") or d.name, "title": meta.get("title") or "",
            "status": status, "declared_status": declared,
            "date": meta.get("created") or "", "flags": flags,
            "artwork_ids": [i for g in groups for i in (g.get("published_ids") or [])],
            "artworks": [], "groups": groups,
            "finals": [f.get("asset") for f in finals if f.get("asset")],
            "kind": meta.get("kind") or "local",
        })
    return {"ok": True, "tasks": tasks}

def scan_workbench(root: dict):
    import urllib.request
    base = (root.get("base") or "").rstrip("/")
    if not base:
        return {"ok": False, "error": "root 里没有 base", "tasks": []}
    try:
        with urllib.request.urlopen(base + "/api/meta/tasks", timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        return {"ok": False, "error": f"workbench 连不上：{exc}", "tasks": [], "stale": True}
    tasks = []
    for t in (data.get("tasks") or []):
        abs_dir = t.get("root_path") or ""
        d = Path(abs_dir) if abs_dir else None
        groups = []
        st_json = {}
        if d and d.is_dir():
            # workbench 的整目录任务（root=workbench）index 里没有 groups，
            # 但 publish/gN/job.json 是 tm.py job write 写的 —— 从磁盘补；
            # status.json 里登记过组时 _groups_from_disk 也会一并读到。
            try:
                groups = _groups_from_disk(d)
            except Exception:
                groups = []
            st_json = read_json_file(d / "status.json", {}) or {}
        # 组声明状态以 status.json 为准（job.json 里的 status 只是写入时的快照）
        st_group = {}
        for g in (st_json.get("groups") or []):
            k = str(g.get("job") or g.get("key") or "").replace("\\", "/")
            if k:
                st_group[k] = str(g.get("status") or "")
        for g in groups:
            k = str(g.get("path") or "").replace("\\", "/")
            if st_group.get(k):
                g["declared_status"] = st_group[k]
        declared = str(st_json.get("status") or "")
        pending = [g for g in groups if not g.get("published_ids")]
        # 与 local 同一条优先级：磁盘上全组已发布 > status.json 期声明 > 按生产迹象推导
        if groups and not pending:
            status = "published"
        elif declared in PERIOD_STATUSES:
            status = declared
        else:
            status = ("producing" if (t.get("n_jobs") or 0) and not (t.get("n_artifacts") or 0)
                      else "artwork")
        flags = ["legacy_status"] if declared and declared not in PERIOD_STATUSES else []
        tasks.append({
            "key": f"{root['id']}:{t['id']}", "source": "workbench", "root": base,
            "root_id": root["id"], "dir": "", "abs_dir": abs_dir,
            "task": t.get("id") or "", "title": t.get("title") or "",
            "status": status, "declared_status": declared,
            "date": "", "flags": flags, "gate": t.get("gate") or {},
            "n_artifacts": t.get("n_artifacts") or 0, "n_jobs": t.get("n_jobs") or 0,
            "latest": t.get("latest"), "groups": groups,
            "artwork_ids": [i for g in groups for i in (g.get("published_ids") or [])],
        })
    return {"ok": True, "tasks": tasks, "workbench": data.get("workbench") or {}}


def _groups_from_disk(d):
    """从任务目录读发布组（workbench-root 任务 index 里没有 groups 时用）。

    与 local scan 的组结构保持一致，至少要有 id/path/job_abs/n/submit/published_*。
    """
    d = Path(d)
    out, seen = [], set()

    def add(jf):
        try:
            job = read_json_file(jf, {}) or {}
        except Exception:
            job = {}
        rel = str(jf.relative_to(d)).replace(chr(92), "/")
        imgs = job.get("images") or [f.get("name") for f in (job.get("files") or [])]
        out.append({
            "path": rel, "job_abs": str(jf), "id": job.get("id") or jf.parent.name,
            "title": job.get("title") or "", "n": len([x for x in imgs if x]),
            "submit": bool(job.get("submit")),
            "declared_status": job.get("status") or "",
            "published_ids": job.get("published_ids") or [],
            "published_urls": job.get("published_urls") or [],
            "published_evidence": "job.json" if job.get("published_ids") else "",
            "missing": [], "tags": job.get("tags") or [],
        })
        seen.add(str(jf))

    st = load_json(d / "status.json", {}) or {}
    for g in st.get("groups") or []:
        jf = d / str(g.get("job") or "")
        if jf.is_file() and str(jf) not in seen:
            add(jf)
    for sub in ("publish", "uploads_job"):
        base = d / sub
        if base.is_dir():
            for jf in sorted(base.glob("*/job.json")):
                if str(jf) not in seen:
                    add(jf)
    return out


SCANNERS = {"pixiv": scan_pixiv, "workbench": scan_workbench, "local": scan_local}


def do_scan():
    notes, all_tasks = {}, []
    for root in roots():
        fn = SCANNERS.get(root.get("kind"))
        if not fn:
            notes[root["id"]] = {"ok": False, "error": f"未知 kind {root.get('kind')}", "n": 0}
            continue
        res = fn(root)
        notes[root["id"]] = {"ok": res.get("ok"), "error": res.get("error", ""),
                             "n": len(res.get("tasks") or [])}
        all_tasks.extend(res.get("tasks") or [])
    index = {
        "schema": 1, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "roots": [{"id": r.get("id"), "kind": r.get("kind"), "path": r.get("path") or r.get("base")}
                  for r in roots()],
        "roots_status": notes,
        "summary": {"tasks": len(all_tasks),
                    "pixiv": sum(1 for t in all_tasks if t["source"] == "pixiv"),
                    "workbench": sum(1 for t in all_tasks if t["source"] == "workbench")},
        "tasks": all_tasks,
    }
    save_json(INDEX, index)
    return index


def cmd_scan(args):
    idx = do_scan()
    out(idx, args.json,
        human=f"index.json ← {idx['summary']['tasks']} 个任务\n" +
              "\n".join(f"  {k}: {v}" for k, v in idx["roots_status"].items()))
    return 0


# ---------------------------------------------------------------- 检索
def _local_copy_sets(tasks):
    """workbench 扫描会把它注册过的 local 期也列一遍（同一目录、同一 task id）。

    索引里留着这些行（find_task 按 workbench: 前缀还能查到），但 list / staged 展示时
    要按 local 行去重，否则每个待投期会出现两条。
    """
    ids, dirs = set(), set()
    for t in tasks:
        if t.get("source") != "local":
            continue
        ids.add(t.get("task") or "")
        d = t.get("abs_dir")
        if d:
            try:
                dirs.add(str(Path(d).resolve()).lower())
            except Exception:
                pass
    return ids, dirs


def _is_local_copy(t, ids, dirs):
    if t.get("source") != "workbench":
        return False
    if (t.get("task") or "") in ids:
        return True
    d = t.get("abs_dir")
    if not d:
        return False
    try:
        return str(Path(d).resolve()).lower() in dirs
    except Exception:
        return False


def filter_tasks(tasks, a):
    rows = tasks
    if getattr(a, "root", None):
        rows = [t for t in rows if t["root_id"] == a.root]
    if getattr(a, "status", None):
        rows = [t for t in rows if t["status"] == a.status]
    if getattr(a, "q", None):
        q = a.q.lower()

        def hit(t):
            blob = " ".join([
                t.get("task", ""), t.get("title", ""), str(t.get("date", "")),
                " ".join((g.get("id", "") + " " + g.get("title", "")) for g in (t.get("groups") or [])),
                " ".join(map(str, t.get("artwork_ids") or [])),
            ]).lower()
            return q in blob

        rows = [t for t in rows if hit(t)]
    if getattr(a, "has_artwork", False):
        rows = [t for t in rows if t.get("artwork_ids")]
    if getattr(a, "staged", False):
        rows = [t for t in rows if any(
            not g.get("published_ids") and not g.get("published_evidence") and not g.get("missing")
            for g in (t.get("groups") or []))]
    if getattr(a, "since", None):
        rows = [t for t in rows if (t.get("date") or "") >= a.since]
    if getattr(a, "until", None):
        rows = [t for t in rows if (t.get("date") or "") and (t.get("date") or "") <= a.until]
    return rows


def cmd_list(args):
    tasks = load_index()["tasks"]
    ids, dirs = _local_copy_sets(tasks)
    tasks = [t for t in tasks if not _is_local_copy(t, ids, dirs)]
    rows = filter_tasks(tasks, args)
    if args.json:
        out([{k: t.get(k) for k in ("key", "source", "status", "title", "date",
                                    "artwork_ids", "n_artifacts", "n_jobs", "gate")} for t in rows], True)
        return 0
    for t in rows:
        flag = ("!" + ",".join(t.get("flags") or [])) if t.get("flags") else ""
        extra = ""
        if t.get("source") == "workbench":
            extra = f" arts={t.get('n_artifacts')} jobs={t.get('n_jobs')}"
        print(f"{t['key']:<44} {t['status']:<10} groups={len(t.get('groups') or []):<3}{extra} {t['title'][:34]} {flag}")
    print(f"-- {len(rows)} 条")
    return 0


def cmd_show(args):
    out(find_task(load_index(), args.key), args.json)
    return 0


def cmd_staged(args):
    idx = load_index()
    pending, unknown = [], []
    local_names = {t["task"] for t in idx["tasks"] if t.get("source") == "local"}
    copy_ids, copy_dirs = _local_copy_sets(idx["tasks"])
    for t in idx["tasks"]:
        if t["source"] not in ("local", "pixiv", "workbench") or t["status"] in PRODUCING:
            continue
        if t["source"] == "pixiv" and t["task"] in local_names:
            continue                      # 老快照不参与（权威在 local）
        if _is_local_copy(t, copy_ids, copy_dirs):
            continue                      # workbench 里的 local 镜像不重复列；权威在 local
        if t["source"] == "pixiv":
            for g in t.get("groups") or []:
                if g.get("published_ids"):
                    continue
                if g.get("published_evidence") or g.get("missing"):
                    if not g.get("published_ids"):
                        unknown.append({"task": t["key"], "group": g.get("id") or g.get("path")})
                    continue
                pending.append({"task": t["key"], "task_dir": t["task"], "group": g.get("id"),
                                "n": g.get("n"), "submit": g.get("submit"), "job_abs": g.get("job_abs")})
            continue
        for g in t.get("groups") or []:
            if g.get("published_ids"):
                continue
            if g.get("published_evidence") or g.get("missing"):
                if not g.get("published_ids"):
                    unknown.append({"task": t["key"], "group": g.get("id") or g.get("path")})
                continue
            pending.append({"task": t["key"], "task_dir": t["task"], "group": g.get("id"),
                            "n": g.get("n"), "submit": g.get("submit"), "job_abs": g.get("job_abs")})
    res = {"schema": 1, "staged": pending, "unknown": unknown}
    if args.json:
        out(res, True)
        return 0
    print("可发布（staged）:")
    for it in pending:
        print(f"  {it['task']}  {it['group']}  n={it['n']}  submit={it['submit']}")
    if not pending:
        print("  （空）")
    if unknown:
        print("归属不明（有发布证据但没记 id，需要人确认）:")
        for it in unknown:
            print(f"  {it['task']}  {it['group']}")
    return 0


# ---------------------------------------------------------------- 发布
def _pixiv_ws():
    for r in roots():
        if r.get("kind") == "pixiv":
            return Path(r["path"])
    here = Path(__file__).resolve().parent
    if (here / "pipeline").is_dir():
        return here                     # pixiv 工作区已收编：pipeline/ 就在 task_manage 下
    sys.exit("manager.json 里没有 kind=pixiv 的 root，且本目录下没有 pipeline/")


def _group_of(idx, task_key, group):
    t = find_task(idx, task_key)
    groups = list(t.get("groups") or [])
    if not groups and t.get("abs_dir") and Path(t["abs_dir"]).is_dir():
        groups = _groups_from_disk(t["abs_dir"])       # 旧索引/整目录任务：回退读磁盘
    for g in groups:
        path = (g.get("path") or "").replace(chr(92), "/")
        if (g.get("id") == group or path == group or path.endswith("/" + str(group) + "/job.json")
                or path.rsplit("/", 2)[-2:-1] == [str(group)]):
            return t, g
    sys.exit(f"{task_key} 里没有组 {group}（现有：{', '.join(g.get('id', '') for g in groups)}）")


ECHO_PROXY = True  # --json 时关掉：stdout 要留给 JSON


def _proxy(cmd, cwd):
    # 回显只说明"我调了谁"，不是错误：必须走 stdout。写 stderr 会让 PowerShell 报
    # NativeCommandError、让抓 stderr 的调用方把成功当失败（2026-11-11 peer 实测 record 成功被当成 exit 1）。
    if ECHO_PROXY:
        print("$", " ".join(cmd))
    p = subprocess.run(cmd, cwd=str(cwd), capture_output=True)
    return (p.returncode, (p.stdout or b"").decode("utf-8", "replace"),
            (p.stderr or b"").decode("utf-8", "replace"))



# ---------------------------------------------------------------- 人工放行/拦下
def cmd_gate(args):
    t = find_task(load_index(), args.task)
    task_id = t["task"]
    asset = args.asset.upper().lstrip("@")
    release = {"ok": "human_ok", "pass": "human_ok", "clear": "none", "none": "none",
               "block": "human_block", "human_ok": "human_ok", "human_block": "human_block"}.get(args.release)
    if not release:
        sys.exit("release 只能是 human_ok / human_block / none")
    res = http_json("POST", f"{wb_base()}/api/art/{task_id}:{asset}/gate",
                    {"release": release, "note": args.note or ""})
    if not res.get("ok"):
        sys.exit(f"标记失败：{res.get('error')}")
    art = res.get("artifact") or {}
    wb_log(task_id, f"人工 gate：{asset} → {release}" + (f"（{args.note}）" if args.note else ""))
    info = {"schema": 1, "task": task_id, "asset": asset, "release": release,
            "gate_verdict": art.get("gate_verdict"), "gate_release": art.get("gate_release")}
    out(info, args.json, human=f"{asset}: verdict={info['gate_verdict']} release={info['gate_release']}")
    return 0


# ---------------------------------------------------------------- 新格式任务的发布预检
def _char_lib_index():
    """角色标签库索引：known（jp/en/cn 已收录写法）、alt_ok（别名）、alt_bad（alt 里 ✗ 标的反例写法）、ips（作品名）。"""
    data = load_json(CHAR_TAGS, None) or {}
    rows = data.get("rows") or []
    known, alt_ok, alt_bad, ips = {}, {}, {}, set()

    def put(target, key, row):
        k = _char_norm(key)
        if k:
            target.setdefault(k, row)

    for row in rows:
        if not isinstance(row, dict):
            continue
        for field in ("jp", "en", "cn"):
            if row.get(field):
                put(known, row[field], row)
        ip = _char_norm(row.get("ip"))
        if ip and "?" not in ip:
            ips.add(ip)
        for seg in re.split(r"[/,，;；|]+", str(row.get("alt") or "")):
            seg = seg.strip()
            if not seg:
                continue
            bad = ("✗" in seg) or ("✘" in seg)
            token = seg.replace("✗", "").replace("✘", "").replace("✓", "").strip()
            token = re.sub(r"\s+[\d,（(].*$", "", token).strip()   # 去掉尾部计数/备注
            if not token or len(token) > 40:
                continue
            put(alt_bad if bad else alt_ok, token, row)
    return known, alt_ok, alt_bad, ips


def _char_tag_warnings(tags):
    """publish check 用的**非阻断**提示，返回 [{kind: wrong|pending|unknown, tag, message, …}]。

    身份/错词条两类逐条报；unknown（库里查不到）只作为明细，由人读输出折叠成一行 notice——
    真实期里未收录几乎全是场景/技法词，逐条报会把真正危险的错词条淹掉。
    作品名（row.ip，含 ? 的跳过）不算角色名。
    """
    known, alt_ok, alt_bad, ips = _char_lib_index()
    out, unknown = [], []
    for tag in tags or []:
        key = _char_norm(tag)
        row_bad = alt_bad.get(key)
        if row_bad:
            out.append({"kind": "wrong", "tag": str(tag), "suggest": row_bad.get("jp"),
                        "message": "%s 疑似错词条，建议 %s" % (tag, row_bad.get("jp"))})
            continue
        if key in ips:
            continue
        row = known.get(key) or alt_ok.get(key)
        if row:
            if row.get("status") == "待核":
                out.append({"kind": "pending", "tag": str(tag),
                            "cn": row.get("cn") or row.get("jp"),
                            "message": "%s 命中待核条目（%s），身份未确认"
                                       % (tag, row.get("cn") or row.get("jp"))})
            continue
        if str(tag) not in unknown:
            unknown.append(str(tag))
    for tag in unknown:
        out.append({"kind": "unknown", "tag": tag, "message": "%s 未收录，正在用的写法未经验证" % tag})
    return out


def _char_warn_lines(check):
    """人读输出：wrong/pending 逐条，unknown 折叠成一行 notice；--json 保留明细。"""
    rows = check.get("char_tag_warnings") or []
    lines = ["warn: " + (r.get("message") or "") for r in rows if r.get("kind") != "unknown"]
    unknown = [str(r.get("tag")) for r in rows if r.get("kind") == "unknown"]
    if unknown:
        lines.append("notice: %d 个写法库中未收录（%s）——多为场景/技法词；若含角色名请补库"
                     % (len(unknown), " / ".join(unknown)))
    return [line for line in lines if line]


def publish_check_local(task_dir: Path, group: str, task_id: str = ""):
    job_file = task_dir / "publish" / group / "job.json"
    errors, warnings = [], []
    if not job_file.is_file():
        return None
    job = read_json_file(job_file, {}) or {}
    if not job.get("title"):
        errors.append("缺 title")
    if job.get("submit"):
        warnings.append("submit=true：这个字段应当恒为 false（点投稿由人做）")
    images = job.get("images") or [f.get("name") for f in (job.get("files") or [])]
    if not images:
        errors.append("没有图（images/files 都空）")
    desc = job.get("descriptionFile") or ""
    if desc and not (job_file.parent / desc).is_file():
        errors.append(f"简介文件不存在：{desc}")
    tags = (job.get("tags") or {})
    user_tags = list(tags.get("recommended") or []) + list(tags.get("custom") or [])
    # 排列规则（2026-11-01）：拘束类必须排在最前
    seen_other = False
    for tag in user_tags:
        if _is_bondage(tag):
            if seen_other:
                warnings.append("标签顺序不符合规则（拘束 → 人名 → 场景 → IP）："
                                f"拘束类 {tag} 排在非拘束标签之后")
                break
        else:
            seen_other = True
    if len(user_tags) > 9:
        errors.append(f"标签 {len(user_tags)} 个，超过自定上限 9（+R-18 共 10）")
    # 逐张核对文件存在（workbench 资产 → assets/ → 桥的解析链）
    assets_dir = task_dir / "assets"
    job_dir = task_dir / "publish" / group
    img_dir_value = job.get("imgDir") or ""
    for img in images:
        name = str(img)
        asset = name.upper().lstrip("@")
        found = False
        uid_prefix = task_id or task_dir.name
        path_res = http_json("GET", f"{wb_base()}/api/art/{uid_prefix}:{asset}/path")
        if path_res.get("ok") and path_res.get("exists"):
            found = True
        if not found:
            for cand in (assets_dir / name, task_dir / name, assets_dir / Path(name).name):
                if cand.is_file():
                    found = True
                    break
        # 资产被清掉的老期只剩导出文件：按桥自己的口径再找一次（imgDir/uploads_img/…）
        if not found and _bridge_resolve(job_dir, name, img_dir_value) is not None:
            found = True
        if not found:
            errors.append(f"{name}: 文件不存在（workbench 资产、assets/、桥解析链都没有）")
    # 硬校验：桥必须能按它的解析规则找到每个 filename；同时核格式与体积
    # 投稿图恒定 JPG（2026-11-01 用户的规矩）：job.json 里写 png 本身就当错误
    fmt_expect = "jpg"
    declared = str(job.get("format") or "jpg").lower()
    if declared not in ("jpg", "jpeg"):
        errors.append(f"job.json 里 format={declared}：投稿图必须是 JPG"
                      "（tm.py job write --format jpg 重导一遍）")
    LIMIT_WARN, LIMIT_ERR = 3 * 1024 * 1024, 8 * 1024 * 1024
    total_bytes = 0
    for f in (job.get("files") or []):
        fetch = f.get("name")
        disp = f.get("filename")
        if not fetch:
            errors.append("files[].name 为空（投稿脚本按 name 取图，必然 404）")
            continue
        path = _bridge_resolve(job_dir, fetch, img_dir_value)
        if path is None:
            hint = _locate_pub_file(task_dir, fetch)
            if hint is not None:
                rel = os.path.relpath(hint.parent, job_dir).replace("\\", "/")
                errors.append(f"{fetch}: 文件在 {hint.parent.name}/，job.json 的 imgDir={img_dir_value or '(空)'} 指不到那里"
                              f"（桥会 404）→ python tm.py job imgdir {task_id or task_dir.name} --group {group} --apply")
            else:
                errors.append(f"{fetch}: 投稿脚本 GET /file?name={fetch} 会 404"
                              "（job_dir/upload/uploads_img/imgDir/assets 都没有）")
        else:
            ext = Path(path).suffix.lower().lstrip(".")
            if fmt_expect == "jpg" and ext not in ("jpg", "jpeg"):
                errors.append(f"{fetch}: 投稿图必须是 JPG（这张是 {ext or '无扩展名'}）；"
                              "PNG 单张 6–7MB 会让多图上传超时 → tm.py job write --format jpg 重导")
            size = Path(path).stat().st_size
            total_bytes += size
            if size > LIMIT_ERR:
                errors.append(f"{fetch}: {size / 1048576:.1f} MB，超过单张上限 8 MB")
            elif size > LIMIT_WARN:
                warnings.append(f"{fetch}: {size / 1048576:.1f} MB，超过 3 MB（可降质量或长边）")
        if not disp:
            warnings.append(f"{fetch}: 没有 filename，pixiv 上就用这个名字")
        elif disp != fetch and _bridge_resolve(job_dir, disp, img_dir_value) is None:
            # filename 只是展示名，不要求能取到；但若它恰好也是文件名就顺手核一下
            pass
    ok = not errors
    return {"schema": 1, "job": str(job_file), "ok": ok, "errors": errors,
            "warnings": warnings, "char_tag_warnings": _char_tag_warnings(user_tags),
            "images": len(images), "tags": len(user_tags) + 1,
            "format": fmt_expect, "total_mb": round(total_bytes / 1048576, 2)}


def cmd_publish(args):
    ws = _pixiv_ws()
    idx = load_index()
    if args.action == "plan":
        rows = []
        local_names = {x["task"] for x in idx["tasks"] if x.get("source") == "local"}
        for t in idx["tasks"]:
            if t["source"] not in ("local", "pixiv") or t["status"] in PRODUCING:
                continue
            if t["source"] == "pixiv" and t["task"] in local_names:
                continue                      # 老快照不参与（权威在 local）
            for g in t.get("groups") or []:
                if g.get("published_ids") or g.get("published_evidence") or g.get("missing"):
                    continue
                rows.append({"task": t["key"], "task_dir": t["task"], "group": g.get("id"),
                             "job_abs": g.get("job_abs"), "n": g.get("n"),
                             "next_check": f"python tm.py publish check {t['task']} {g.get('id')}"})
        out({"schema": 1, "plan": rows}, args.json,
            human="\n".join(f"{r['task']}  {r['group']}  n={r['n']}\n    → {r['next_check']}" for r in rows)
                  or "（没有待发布组）")
        return 0

    t = find_task(idx, args.task)
    task_dir = Path(t["abs_dir"])
    local_job = task_dir / "publish" / (args.group or "g1") / "job.json"
    if local_job.is_file() and args.action in ("check",):
        local = publish_check_local(task_dir, args.group or "g1", t["task"])
        out(local, args.json,
            human=("\n".join(
                [f"job: {local['job']}",
                 f"图片 {local['images']} 张 / 标签 {local['tags']} 个 / "
                 f"共 {local.get('total_mb', 0)} MB（投稿要求 {local.get('format', 'jpg').upper()}）",
                 *(["✓ 通过"] if local["ok"] else ["✗ 有问题"]),
                 *[f"  - {e}" for e in local["errors"]],
                 *[f"  ! {w}" for w in local["warnings"]],
                     *[f"  {line}" for line in _char_warn_lines(local)],
            ])))
        return 0 if local["ok"] else 1
    tc, g = _group_of(idx, args.task, args.group)
    job_abs = g.get("job_abs") or ""
    if not job_abs or not os.path.isfile(job_abs):
        sys.exit(f"job.json 不存在：{job_abs}")

    if args.action == "check":
        local = publish_check_local(Path(t["abs_dir"]), args.group, t["task"])
        if local is not None:
            out(local, args.json,
                human=("\n".join(
                    [f"job: {local['job']}",
                 f"图片 {local['images']} 张 / 标签 {local['tags']} 个 / "
                 f"共 {local.get('total_mb', 0)} MB（投稿要求 {local.get('format', 'jpg').upper()}）",
                     *(["✓ 通过"] if local["ok"] else ["✗ 有问题"]),
                     *[f"  - {e}" for e in local["errors"]],
                     *[f"  ! {w}" for w in local["warnings"]],
                     *[f"  {line}" for line in _char_warn_lines(local)],
                ])))
            return 0 if local["ok"] else 1
        rc, so, se = _proxy([py_exe(), "-X", "utf8", str(ws / "pipeline" / "publish.py"), "check", job_abs], ws)
        sys.stdout.write(so)
        sys.stderr.write(se)
        return rc

    if args.action == "bridge":
        cmd = [py_exe(), "-X", "utf8", str(ws / "pipeline" / "pixiv_upload_bridge.py"),
               "--job", job_abs, "--port", "8790"]
        info = {"schema": 1, "command": " ".join(cmd), "job": job_abs,
                "note": "起桥后由人在浏览器点『投稿』；投完立刻停桥。tm.py 不代跑。"}
        out(info, args.json, human="$ " + info["command"] + "\n" + info["note"])
        return 0

    if args.action == "record":
        raw_ids = args.ids or args.artwork or ""
        artwork_ids = [x.strip() for x in str(raw_ids).replace("，", ",").split(",") if x.strip()]
        if not artwork_ids:
            sys.exit("record 需要 artwork_id（可写 111,222 或 --ids \"111,222\"）")
        urls_in = [x.strip() for x in str(args.url or "").replace("，", ",").split(",") if x.strip()]
        pairs = []
        for pos, aid in enumerate(artwork_ids):
            url = urls_in[pos] if pos < len(urls_in) else f"https://www.pixiv.net/artworks/{aid}"
            pairs.append((aid, url))
        # 统一走 pipeline/publish.py record（唯一写者：status.json + job.json + final.json）。
        # 2026-11-10 合并：local 期以前在这里自写 job.json/final.json 并改 task.json.status，
        # 与 publish.py 的记账路径分叉；现在只做参数整理 + 代理，task.json 一个字都不写了。
        group = args.group or "g1"
        if t["source"] == "local":
            if not (Path(t["abs_dir"]) / "publish" / group / "job.json").is_file():
                sys.exit(f"没有 {Path(t['abs_dir']) / 'publish' / group / 'job.json'}")
            target = t["abs_dir"]
        else:
            target = t["abs_dir"] or t["task"]
        raw_ids = ",".join(aid for aid, _ in pairs)
        cmd = [py_exe(), "-X", "utf8", str(ws / "pipeline" / "publish.py"),
               "record", target, group, raw_ids]
        if args.url:
            cmd += ["--url", ",".join(url for _, url in pairs)]
        cmd += ["--json"] if args.json else []
        rc, so, se = _proxy(cmd, ws)
        sys.stderr.write(se)
        if rc != 0:
            sys.stdout.write(so)
            return rc
        do_scan()
        if args.json:
            # --json 时 stdout 只能有一份 JSON：把 index 刷新结果并进记录本身，别再追一行中文
            try:
                data = json.loads(so)
            except Exception:
                sys.stdout.write(so)
            else:
                data["index_refreshed"] = True
                print(json.dumps(data, ensure_ascii=False, indent=1))
        else:
            sys.stdout.write(so)
            print("index 已刷新")
        return rc

    sys.exit(f"未知 action：{args.action}")


# ---------------------------------------------------------------- 队列
def cmd_queue(args):
    q = load_json(QUEUE, {"schema": 1, "items": []})
    if args.action == "add":
        item = {"root": args.root, "task_dir": args.task_dir, "group_key": args.group_key}
        if item not in q["items"]:
            q["items"].append(item)
            save_json(QUEUE, q)
        out({"schema": 1, "added": item, "items": len(q["items"])}, args.json, human=f"已加入发布队列：{item}")
    elif args.action == "remove":
        before = len(q["items"])
        q["items"] = [it for it in q["items"]
                      if not (it.get("root") == args.root and it.get("task_dir") == args.task_dir
                              and it.get("group_key") == args.group_key)]
        save_json(QUEUE, q)
        out({"schema": 1, "removed": before - len(q["items"]), "items": len(q["items"])},
            args.json, human=f"已移除 {before - len(q['items'])} 条")
    else:
        out(q, args.json, human="\n".join("  " + str(it) for it in q["items"]) or "  （空）")
    return 0



# ---------------------------------------------------------------- workbench 交互
def wb_base():
    for r in roots():
        if r.get("kind") == "workbench":
            return (r.get("base") or "").rstrip("/")
    sys.exit("manager.json 里没有 kind=workbench 的 root")


def http_json(method, url, body=None, timeout=15):
    import urllib.error
    import urllib.request
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode("utf-8"))
            return {"ok": False, "error": payload.get("error") or f"HTTP {exc.code}"}
        except Exception:
            return {"ok": False, "error": f"HTTP {exc.code}"}
    except Exception as exc:
        return {"ok": False, "error": f"连不上 workbench：{exc}"}


def read_json_file(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json_file(path, data):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def resolve_task_dir(key):
    """索引里有就用索引的 abs_dir；也允许直接给绝对路径。"""
    p = Path(key)
    if p.is_absolute() and p.is_dir():
        return p.resolve()
    idx = load_index()
    t = find_task(idx, key)
    d = t.get("abs_dir") or ""
    if not d or not Path(d).is_dir():
        sys.exit(f"任务目录不存在：{d or key}")
    return Path(d)


def wb_log(task_id, text, level="normal"):
    return http_json("POST", f"{wb_base()}/api/tasks/{task_id}/log",
                     {"who": "sys", "text": text, "level": level})



# ---------------------------------------------------------------- 导入外部图片
def _multipart(files, fields):
    """构造 multipart/form-data 字节流（urllib 用）。files: [(path, fieldname)]"""
    boundary = "----tm" + uuid.uuid4().hex
    out = bytearray()
    for name, value in (fields or {}).items():
        out += f"--{boundary}\r\n".encode()
        out += f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
        out += str(value).encode("utf-8") + b"\r\n"
    for path in files:
        p = Path(path)
        data = p.read_bytes()
        out += f"--{boundary}\r\n".encode()
        out += (f'Content-Disposition: form-data; name="file"; filename="{p.name}"\r\n').encode()
        out += b"Content-Type: application/octet-stream\r\n\r\n"
        out += data + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


def cmd_import(args):
    t = find_task(load_index(), args.task)
    task_id = t["task"]
    paths = [Path(p) for p in args.paths]
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        sys.exit("这些文件不存在：" + ", ".join(missing))
    fields = {}
    if args.parent:
        fields["parent"] = args.parent
    if args.label:
        fields["label"] = args.label
    body, ctype = _multipart([str(p) for p in paths], fields)
    import urllib.request
    req = urllib.request.Request(f"{wb_base()}/api/tasks/{task_id}/import", data=body,
                                 headers={"Content-Type": ctype}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        sys.exit(f"导入失败：{exc}")
    made = data.get("artifacts") or []
    if args.inputs and made:
        relink = {"uid": made[0].get("uid"), "inputs": parse_assets(args.inputs)}
        http_json("POST", f"{wb_base()}/api/tasks/{task_id}/artifacts/relink", relink)
    ids = [a.get("id") for a in made]
    info = {"schema": 1, "task": task_id, "imported": ids,
            "artifacts": [{k: a.get(k) for k in ("id", "uid", "w", "h", "gate_verdict")} for a in made]}
    out(info, args.json, human="已导入：" + ", ".join(f"{i}（{a.get('w')}x{a.get('h')}）" for i, a in zip(ids, made)))
    return 0


# ---------------------------------------------------------------- 资产导出（给桥用）
def _safe_stem(text, limit=64):
    import re as _re
    t = _re.sub(r"[^0-9a-zA-Z]+", "_", str(text or "")).strip("_").lower()
    return (t[:limit] or "x")


def _asset_file(task_dir: Path, task_id: str, token: str):
    """把 asset id（P01）或文件名解析成真实文件：workbench 资产 → 任务 assets/ → 任务 art/。"""
    tok = str(token).strip()
    if "." in tok:                        # 已经是文件名
        for cand in (task_dir / "assets" / tok, task_dir / "uploads_img" / tok,
                     task_dir / "art" / Path(tok).name):
            if cand.is_file():
                return cand
        return None
    asset = tok.upper().lstrip("@")
    res = http_json("GET", f"{wb_base()}/api/art/{task_id}:{asset}/path")
    if res.get("ok") and res.get("exists") and res.get("path"):
        p = Path(res["path"])
        if p.is_file():
            return p
    for base in (task_dir / "assets", task_dir / "art"):
        if base.is_dir():
            for p in base.glob(f"{asset}_*"):
                return p
    return None


def _write_jpg(src: Path, dst: Path, quality=95):
    """按 wb_tool export 的口径转 JPG：RGBA/LA/P 铺白底、quality 95、subsampling 0（4:4:4）。"""
    from PIL import Image as Im
    im = Im.open(src)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Im.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])
        im = bg
    else:
        im = im.convert("RGB")
    im.save(dst, "JPEG", quality=quality, subsampling=0)
    return dst.stat().st_size


def normalize_format(fmt):
    f = str(fmt or "jpg").strip().lower()
    if f in ("jpg", "jpeg"):
        return "jpg"
    if f == "png":
        return "png"
    sys.exit(f"不支持的格式：{fmt}（只能是 jpg / png）")


def export_assets(task_dir: Path, task_id: str, tokens, fmt="jpg"):
    """把 tokens 指的文件导出到 <task>/uploads_img/<id>_<stem>.<ext>，返回 {token: filename}。

    fmt=jpg（默认，投稿用）：统一转 JPEG q95 4:4:4，单张从 6–7MB 降到 1–2MB；
    fmt=png：原样复制（只当工作资产，投稿不走这条）。"""
    fmt = normalize_format(fmt)
    outdir = task_dir / "uploads_img"
    outdir.mkdir(parents=True, exist_ok=True)
    mapping, missing = {}, []
    for tok in tokens:
        src = _asset_file(task_dir, task_id, tok)
        if src is None:
            missing.append(str(tok))
            continue
        tag = str(tok).upper().lstrip("@") if "." not in str(tok) else src.stem
        raw_stem = src.stem
        tag_low = _safe_stem(tag)
        if raw_stem.lower().startswith(tag_low + "_"):
            raw_stem = raw_stem[len(tag_low) + 1:]          # 去掉 `p15_` 这种自带编号
        raw_stem = re.sub(r"^[a-z]{1,2}\d{2,}_", "", raw_stem, flags=re.I)
        name = f"{tag_low}_{_safe_stem(raw_stem)}.{fmt}"
        dst = outdir / name
        if fmt == "jpg":
            # 源比产物新就重转，避免拿旧文件去投稿
            if not dst.is_file() or dst.stat().st_mtime < src.stat().st_mtime:
                _write_jpg(src, dst)
            stale = dst.with_suffix(".png")
            if stale.is_file():
                stale.unlink()          # 同一张图以前导过 PNG，留着只会混淆投稿材料
        elif not dst.is_file() or dst.stat().st_size != src.stat().st_size:
            dst.write_bytes(src.read_bytes())
        mapping[str(tok)] = name
    return mapping, missing


def cmd_export(args):
    t = find_task(load_index(), args.task)
    task_dir = Path(t["abs_dir"])
    group = args.group or "g1"
    jf = task_dir / "publish" / group / "job.json"
    job = read_json_file(jf, {}) or {}
    if jf.is_file():
        tokens = list(job.get("images") or [f.get("name") for f in (job.get("files") or [])])
    else:
        tokens = list(load_finals(task_dir)["finals"])
        tokens = [f["asset"] for f in tokens] if tokens and isinstance(tokens[0], dict) else tokens
    tokens = args.assets.split(",") if args.assets else tokens
    fmt = str(getattr(args, "format", "auto") or "auto").lower()
    if fmt == "auto":
        # 跟随已有 job.json 的扩展名：别把已经填好的投稿材料悄悄换成另一种格式
        names = [str(f.get("name") or "") for f in (job.get("files") or [])]
        fmt = "png" if any(n.lower().endswith(".png") for n in names) else "jpg"
    mapping, missing = export_assets(task_dir, t["task"], tokens, fmt)
    info = {"schema": 1, "task": t["task"], "dir": str(task_dir / "uploads_img"),
            "format": normalize_format(fmt), "exported": mapping, "missing": missing}
    out(info, args.json, human=f"已导出 {len(mapping)} 张 {info['format'].upper()} 到 {task_dir / 'uploads_img'}"
                               + (f"；缺 {len(missing)}：" + ", ".join(missing) if missing else ""))
    return 0


# ---------------------------------------------------------------- 标签排列
# 用户 2026-11-01 定的规则：拘束类 → 人名 → 场景描述 → IP 名
# 2026-11-03 补：打屁股/惩戒类也算「拘束类」（这一题材的检索主词，词频 お尻 20751 / お仕置き 1745 / スパンキング 1168）
TAG_BONDAGE = (
    "拘束", "緊縛", "束縛", "縛", "縄", "亀甲", "手錠", "鎖", "首輪", "猿轡",
    "目隠し", "ボンデージ", "拘束具", "吊縛", "放置", "固定",
    "お尻", "スパンキング", "スパンク", "お仕置き", "折檻", "spanking",
)


def _is_bondage(tag):
    text = str(tag).lower()      # 英文 tag（Spanking）大小写不敏感
    return any(word.lower() in text for word in TAG_BONDAGE)


def order_tags(tags, names=(), ips=()):
    """稳定排序：拘束(0) → 人名(1) → 场景(2) → IP(3)。"""
    name_set, ip_set = set(names or ()), set(ips or ())
    indexed = list(enumerate(str(t).strip() for t in tags))
    def bucket(text):
        if _is_bondage(text):
            return 0
        if text in name_set:
            return 1
        if text in ip_set:
            return 3
        return 2
    indexed.sort(key=lambda pair: (bucket(pair[1]), pair[0]))
    return [text for _, text in indexed]


def tag_groups_of(task_dir):
    meta = read_json_file(Path(task_dir) / "task.json", {}) or {}
    groups = meta.get("tag_groups") or {}
    return ([str(x) for x in (groups.get("names") or [])],
            [str(x) for x in (groups.get("ips") or [])])


def remember_tag_groups(task_dir, names, ips):
    path = Path(task_dir) / "task.json"
    meta = read_json_file(path, {}) or {}
    groups = dict(meta.get("tag_groups") or {})
    if names:
        groups["names"] = list(names)
    if ips:
        groups["ips"] = list(ips)
    meta["tag_groups"] = groups
    write_json_file(path, meta)


def _locate_pub_file(task_dir: Path, filename: str):
    """投稿文件到底躺在任务目录的哪个子目录里（assets/、uploads_img/、art/、根）。"""
    base = os.path.basename(str(filename).replace("\\", "/"))
    for sub in ("assets", "uploads_img", "art"):
        p = task_dir / sub / base
        if p.is_file():
            return p
    p = task_dir / base
    return p if p.is_file() else None


def cmd_job_imgdir(task_dir, group, args):
    """把 job.json 的 imgDir 改成文件实际所在目录（桥按它找图，写错就是 404）。默认 dry-run。"""
    groups = ([group] if group and group != "all"
              else sorted(p.name for p in (task_dir / "publish").glob("g*")
                          if (p / "job.json").is_file()))
    rows, changed, planned = [], 0, 0
    for g in groups:
        gdir = task_dir / "publish" / g
        job_file = gdir / "job.json"
        if not job_file.is_file():
            rows.append({"group": g, "error": "没有 job.json"})
            continue
        job = read_json_file(job_file, {}) or {}
        names = [f.get("name") for f in (job.get("files") or []) if f.get("name")]
        if not names:
            rows.append({"group": g, "error": "files[] 为空"})
            continue
        # 先看现在的 imgDir 是否已经能解析全部文件（两个目录都有同名文件时别乱改）
        if all(_bridge_resolve(gdir, n, job.get("imgDir") or "") is not None for n in names):
            rows.append({"group": g, "files": len(names), "img_dir": job.get("imgDir") or "",
                         "action": "ok"})
            continue
        found, missing = {}, []
        for n in names:
            p = _locate_pub_file(task_dir, n)
            if p is None:
                missing.append(n)
            else:
                found[n] = p.parent
        dirs = {str(p) for p in found.values()}
        row = {"group": g, "files": len(names), "img_dir": job.get("imgDir") or "",
               "found_in": sorted(dirs), "missing": missing}
        if missing or len(dirs) != 1:
            row["action"] = "skip"
            row["why"] = "有文件找不到" if missing else "文件分散在多个目录"
            rows.append(row)
            continue
        target = os.path.relpath(dirs.pop(), gdir).replace("\\", "/")
        row["target"] = target
        if os.path.normpath(target) == os.path.normpath(job.get("imgDir") or ".") or target == job.get("imgDir"):
            row["action"] = "ok"
        elif args.apply:
            job["imgDir"] = target
            (gdir / "job.json.bak-imgdir").write_bytes(job_file.read_bytes())
            write_json_file(job_file, job)
            row["action"] = "fixed"
            changed += 1
        else:
            row["action"] = "would-fix"
            planned += 1
        rows.append(row)
    info = {"schema": 1, "task": task_dir.name, "applied": bool(args.apply), "changed": changed,
            "groups": rows}
    if args.json:
        out(info, True)
        return 0
    for r in rows:
        if r.get("error"):
            print(f"  {r['group']}: {r['error']}")
        elif r["action"] == "ok":
            print(f"  {r['group']}: 已正确（imgDir={r['img_dir']}）")
        elif r["action"] in ("would-fix", "fixed"):
            print(f"  {r['group']}: imgDir {r['img_dir'] or '(空)'} → {r['target']}"
                  f"（文件在 {Path(r['found_in'][0]).name}/）" + ("" if r["action"] == "fixed" else "  [dry-run]"))
        else:
            print(f"  {r['group']}: 跳过 —— {r['why']}" + (f"；缺 {', '.join(r['missing'][:3])}" if r["missing"] else ""))
    if args.apply:
        print(f"已修 {changed} 组" if changed else "没有需要改的（全部已正确）")
    else:
        print(f"预览：{planned} 组会被改" + ("；加 --apply 才写 job.json" if planned else "；无需修改"))
    return 0


def _bridge_resolve(job_dir: Path, filename: str, img_dir: str = ""):
    """复刻 pixiv 桥的 _safe_path 解析顺序。"""
    base = os.path.basename(str(filename).replace("\\", "/"))
    cands = []
    if img_dir:
        cands.append((job_dir / img_dir / base).resolve())
    cands += [job_dir / base, job_dir / "upload" / base, job_dir / "uploads_img" / base]
    for c in cands:
        if c.is_file():
            return c
    return None



# ---------------------------------------------------------------- 标签实测
# ---------------------------------------------------------------- PNG 元数据
def _png_text_chunks(path):
    """读 PNG 的 tEXt/iTXt 块（ComfyUI 会把 prompt/workflow 写在这里）。"""
    import struct

    data = Path(path).read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return {}
    i, out = 8, {}
    while i + 8 <= len(data):
        ln = struct.unpack(">I", data[i:i + 4])[0]
        typ = data[i + 4:i + 8]
        body = data[i + 8:i + 8 + ln]
        if typ in (b"tEXt", b"iTXt"):
            try:
                if typ == b"tEXt":
                    k, _, v = body.partition(b"\x00")
                    out[k.decode("latin-1")] = v.decode("utf-8", "replace")
                else:
                    parts = body.split(b"\x00", 3)
                    if len(parts) == 4:
                        out[parts[0].decode("latin-1")] = parts[3].decode("utf-8", "replace")
            except Exception:
                pass
        if typ == b"IEND":
            break
        i += 12 + ln
    return out


def png_size(path):
    """PNG 的 IHDR 宽高（真实像素）；读不到返回 None。"""
    import struct

    try:
        with open(path, "rb") as fh:
            head = fh.read(33)
    except OSError:
        return None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    if head[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", head[16:24])


def summarize_png(path):
    """把一张 ComfyUI PNG 的生成参数抽成扁平字段（不看像素）。"""
    info = {"file": str(path), "name": Path(path).name, "keys": [], "model": "", "loras": [],
            "sampler": {}, "size": "", "latent": "", "kind": "", "upscale_model": "",
            "target": "", "prompt": "", "negative": "", "error": ""}
    pixels = png_size(path)
    if pixels:
        info["size"] = f"{pixels[0]}x{pixels[1]}"
    try:
        chunks = _png_text_chunks(path)
    except Exception as exc:
        info["error"] = f"读不了文件：{exc}"
        return info
    info["keys"] = sorted(chunks)
    raw = chunks.get("prompt")
    if not raw:
        info["error"] = "没有 prompt 元数据（不是 ComfyUI 出的图，或被剥了元数据）"
        return info
    try:
        graph = json.loads(raw)
    except Exception:
        info["error"] = "prompt 元数据不是合法 JSON"
        return info
    loras = []
    kinds = set()
    for node in graph.values():
        if not isinstance(node, dict):
            continue
        ct = node.get("class_type", "")
        inp = node.get("inputs", {}) or {}
        if ct in ("UNETLoader", "CheckpointLoaderSimple", "CheckpointLoader"):
            info["model"] = inp.get("unet_name") or inp.get("ckpt_name") or info["model"]
        if ct in ("LoraLoader", "LoraLoaderModelOnly"):
            loras.append({"name": inp.get("lora_name"), "model": inp.get("strength_model"),
                          "clip": inp.get("strength_clip")})
        if "KSampler" in ct:
            kinds.add("sample")
            info["sampler"] = {k: inp.get(k) for k in
                               ("seed", "steps", "cfg", "denoise", "sampler_name", "scheduler")}
        if ct in ("EmptyLatentImage", "EmptySD3LatentImage"):
            info["latent"] = f'{inp.get("width")}x{inp.get("height")}'
        if ct in ("UpscaleModelLoader",):
            kinds.add("upscale")
            info["upscale_model"] = inp.get("model_name") or info["upscale_model"]
        if ct in ("ImageScale", "ImageScaleBy"):
            if inp.get("width") and inp.get("height"):
                info["target"] = f'{inp.get("width")}x{inp.get("height")}'
        if ct in ("CLIPTextEncode", "BNK_CLIPTextEncodeAdvanced"):
            text = inp.get("text")
            if isinstance(text, str):
                low = text.strip().lower()
                if low.startswith(("worst", "lowres", "bad", "low quality")):
                    info["negative"] = text if not info["negative"] else info["negative"]
                elif not info["prompt"]:
                    info["prompt"] = text
    info["loras"] = loras
    info["kind"] = "upscale" if "upscale" in kinds and "sample" not in kinds else (
        "sample" if "sample" in kinds else "other")
    # 用 KSampler 的 positive/negative 连线兜底：比"文本以 worst 开头"可靠
    for node in graph.values():
        if not isinstance(node, dict) or "KSampler" not in node.get("class_type", ""):
            continue
        inp = node.get("inputs", {}) or {}
        for slot, key in (("positive", "prompt"), ("negative", "negative")):
            link = inp.get(slot)
            if isinstance(link, list) and link and str(link[0]) in graph:
                text = (graph[str(link[0])].get("inputs") or {}).get("text")
                if isinstance(text, str):
                    info[key] = text
        break
    return info


def cmd_png_meta(args):
    """读 PNG 里的 ComfyUI 生成参数：模型 / seed / 尺寸 / LoRA / 提示词摘要。"""
    paths = []
    for raw in args.paths:
        text = str(raw)
        if any(ch in text for ch in "*?["):
            hits = sorted(Path().glob(text))
        else:
            hits = [Path(text)]
        paths.extend(p for p in hits if p.is_file())
    if not paths:
        sys.exit("没找到图片（支持通配符，如 assets\\*.png）")
    rows = [summarize_png(p) for p in paths]
    payload = rows[0] if len(rows) == 1 else rows
    lines = []
    for r in rows:
        if r["error"]:
            lines.append(f"{r['name']}: {r['error']}")
            continue
        if r["kind"] == "upscale":
            lines.append(f"{r['name']}\n"
                         f"  放大产物（无采样参数）| 源模型 {r['upscale_model'] or '?'}"
                         f" → 目标 {r['target'] or r['size'] or '?'} | 实际 {r['size'] or '?'}")
            continue
        sampler = r["sampler"] or {}
        lora = ", ".join(f"{x.get('name')}({x.get('model')})" for x in r["loras"]) or "-"
        lines.append(f"{r['name']}\n"
                     f"  模型 {r['model'] or '?'} | 尺寸 {r['size'] or '?'} | "
                     f"seed {sampler.get('seed', '?')} steps {sampler.get('steps', '?')} "
                     f"cfg {sampler.get('cfg', '?')} denoise {sampler.get('denoise', '?')}\n"
                     f"  LoRA {lora}\n"
                     f"  正向 {r['prompt'][:160]}...")
    out(payload, args.json, human="\n".join(lines) if args.json is False else "")
    return 0


# ---------------------------------------------------------------- 角色 tag
def cmd_char_tags(args):
    """查某角色在 safebooru 的共现 tag（发色/瞳色等外观特征 + 高频 tag）。"""
    import collections
    import re
    import time
    import urllib.parse
    import urllib.request

    base = "https://safebooru.org/index.php?page=dapi&s=post&q=index&"
    row_re = re.compile(r'<post [^>]*tags="([^"]*)"', re.S)
    feature_words = ("hair", "eyes", "skin", "ears", "tail", "band", "bell", "glove",
                     "horn", "wing", "hat", "ribbon", "uniform", "dress")

    def fetch(tag):
        url = base + urllib.parse.urlencode({"tags": tag, "limit": int(args.limit), "pid": 0})
        last = ""
        for attempt in range(3):
            try:
                with urllib.request.urlopen(url, timeout=40) as resp:
                    return resp.read().decode("utf-8", "replace")
            except Exception as exc:      # 代理时有时无，重试
                last = str(exc)
                time.sleep(1.2 * (attempt + 1))
        return f"ERR {last}"

    results = []
    for tag in args.names:
        xml = fetch(tag)
        if xml.startswith("ERR"):
            results.append({"character": tag, "error": xml})
            continue
        rows = row_re.findall(xml)
        counter = collections.Counter()
        for raw in rows:
            for token in raw.split():
                if token != tag:
                    counter[token] += 1
        features = [(t, c) for t, c in counter.items() if any(w in t for w in feature_words)]
        results.append({
            "character": tag,
            "posts": len(rows),
            "appearance": [{"tag": t, "count": c} for t, c in sorted(features, key=lambda x: -x[1])[:14]],
            "top": [{"tag": t, "count": c} for t, c in counter.most_common(int(args.top))],
        })
        time.sleep(0.8)
    payload = results[0] if len(results) == 1 else results
    human = []
    for r in results if isinstance(results, list) else [results]:
        if r.get("error"):
            human.append(f"{r['character']}: {r['error']}")
            continue
        human.append(f"== {r['character']}: {r['posts']} 张参考")
        human.append("   外观：" + "，".join(f"{x['tag']}({x['count']})" for x in r["appearance"]))
        human.append("   高频：" + "，".join(f"{x['tag']}({x['count']})" for x in r["top"]))
    out(payload, args.json, human="\n".join(human))
    return 0


def _job_tag_list(tags):
    """job.json 的 tags 有 list / dict（recommended+custom）/ 逗号串三种历史写法，统一成 list。"""
    if isinstance(tags, dict):
        out = []
        for value in tags.values():
            if isinstance(value, (list, tuple)):
                out.extend(str(x) for x in value if str(x).strip())
            elif str(value).strip():
                out.append(str(value))
        return out
    if isinstance(tags, (list, tuple)):
        return [str(x) for x in tags if str(x).strip()]
    if isinstance(tags, str) and tags.strip():
        return [t.strip() for t in tags.split(",") if t.strip()]
    return []


PLATFORM_TAG_WORDS = ("deepseek", "deepseekharness", "dsh", "comfyui", "waianima", "anima",
                      "ai生成", "aiイラスト", "aiillust", "novelai")


def _tag_key(tag):
    """归一化：去空格/下划线/连字符/中点并 casefold —— 用来抓「whale_girl / whale girl」这类同物变体。"""
    return re.sub(r"[\s_\-・]+", "", str(tag)).casefold()


def _cjk_variant_key(tag):
    """简繁/日文异体归一（只收常见异体字）：用来抓「宵宮 / 宵宫」这类同一词条的两种写法。

    故意不用"差 1 个字符"的通用启发式 —— 那个会把 `緊縛/束縛`、`尻/熊` 全报出来，噪音压过信号。
    """
    table = str.maketrans("宮龍竜澤樹絲縄學樂戰車東見雲風鳥鶴藍蘭綺織邊澤", "宫龙龙泽树丝绳学乐战车东见云风鸟鹤蓝兰绮织边泽")
    return str(tag).translate(table)


def _lint_tags(tags):
    """机械 lint：只报结构问题（格数/同名变体/空格/工具词/简繁异体），**不判断身份**。

    身份对不对必须按 docs/pixiv_STANDARD.md §3.1 五步（0–4）人工核；这里只列"不看样例就能看出的毛病"。
    """
    warns = []
    if len(tags) > 9:
        warns.append("标签 %d 个，超过自定义上限 9（R-18 自动占 1 格）" % len(tags))
    seen = {}
    for t in tags:
        key = _tag_key(t)
        if key and key in seen and seen[key] != t:
            warns.append("疑似同物变体并列：%r / %r" % (seen[key], t))
        seen.setdefault(key, t)
    seen_cjk = {}
    for t in tags:
        key = _cjk_variant_key(_tag_key(t))
        if key and key in seen_cjk and seen_cjk[key] != t:
            warns.append("疑似简繁/异体并列：%r / %r" % (seen_cjk[key], t))
        seen_cjk.setdefault(key, t)
    for t in tags:
        text = str(t)
        if re.search(r"[A-Za-z]", text) and " " in text.strip():
            warns.append("英文标签带空格（pixiv 命中差）：%r" % text)
        low = re.sub(r"[\s_\-]", "", text).casefold()
        for word in PLATFORM_TAG_WORDS:
            if low.startswith(word):
                warns.append("工具/平台词不该当标签：%r" % text)
                break
    return list(dict.fromkeys(warns))


CHAR_STATUSES = ("已核-用户", "已核-证据", "待核")
CHAR_STATUS_MEANING = {
    "已核-用户": "用户明确确认过",
    "已核-证据": "按 docs/pixiv_STANDARD.md §3.1 交叉核过，但未经用户逐条确认",
    "待核": "只有计数，身份未确认——search 默认不返回",
}


def _char_tags_load():
    data = load_json(CHAR_TAGS, None)
    if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
        data = {"schema": 1, "rows": []}
    data.setdefault("schema", 1)
    data.setdefault("status_meaning", dict(CHAR_STATUS_MEANING))
    return data


def _char_row_id(row):
    return str(row.get("jp") or "").strip()


def _char_norm(value):
    return str(value or "").strip().casefold()


def _char_match(row, term):
    needle = _char_norm(term)
    if not needle:
        return True
    return any(needle in _char_norm(row.get(key)) for key in ("cn", "en", "jp", "alt", "ip"))


def _char_resolve(rows, key):
    """按 jp 精确 → 任一字段唯一命中 解析；歧义时报候选，避免误改。"""
    exact = [r for r in rows if _char_norm(_char_row_id(r)) == _char_norm(key)]
    if len(exact) == 1:
        return exact[0]
    hits = [r for r in rows if _char_match(r, key)]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        sys.exit(f"角色标签库里没有 %r（先 search 确认写法）" % key)
    sys.exit("%r 匹配到 %d 条（%s）；用 jp 精确指定"
             % (key, len(hits), ", ".join(_char_row_id(h) for h in hits[:6])))


def _char_tags_save(data):
    data["schema"] = 1
    data["updated_at"] = date.today().isoformat()
    data.setdefault("status_meaning", dict(CHAR_STATUS_MEANING))
    CHAR_TAGS.parent.mkdir(parents=True, exist_ok=True)
    if CHAR_TAGS.is_file():
        (CHAR_TAGS.parent / (CHAR_TAGS.name + ".bak")).write_text(
            CHAR_TAGS.read_text(encoding="utf-8"), encoding="utf-8")
    tmp = CHAR_TAGS.parent / (CHAR_TAGS.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, CHAR_TAGS)


def _char_public(row):
    keys = ("cn", "en", "jp", "alt", "ip", "count", "count_at", "evidence", "status",
            "verified_at", "added_at")
    return {k: row.get(k) for k in keys if row.get(k) not in (None, "")}


def _char_status_warn(status):
    """add/update 不允许直接把状态抬到「已核-用户」——那是 verify 的动作。"""
    if status == "已核-用户":
        sys.exit("不能直接写 已核-用户：先用 status=已核-证据 add，用户确认后用 `char-tag verify <jp>` 升级")


def cmd_char_tag(args):
    """角色标签固定资产（characters/char_tags.json）：search/get/list/add/update/verify/import。

    只由本接口读写；agent 不手改 JSON。状态语义见 CHAR_STATUS_MEANING：
    `已核-用户` > `已核-证据` > `待核`；search 默认只返回 `已核-*`。
    """
    action = args.action
    data = _char_tags_load()
    rows = data["rows"]

    if action == "import":
        seed_path = Path(args.seed or "").expanduser()
        if not seed_path.is_file():
            sys.exit(f"没有种子文件：{seed_path}")
        seed = load_json(seed_path, {}) or {}
        incoming = seed.get("rows") if isinstance(seed, dict) else None
        if not isinstance(incoming, list) or not incoming:
            sys.exit("种子文件里没有 rows[]")
        existing = {_char_norm(_char_row_id(r)) for r in rows}
        added, skipped, bad = [], [], []
        for raw in incoming:
            if not isinstance(raw, dict) or not _char_row_id(raw):
                bad.append(raw)
                continue
            status = raw.get("status") or "待核"
            if status not in CHAR_STATUSES:
                bad.append(raw)
                continue
            if _char_norm(_char_row_id(raw)) in existing:
                skipped.append(_char_row_id(raw))
                continue
            row = dict(raw)
            row.setdefault("count_at", date.today().isoformat())
            row.setdefault("added_at", date.today().isoformat())
            rows.append(row)
            existing.add(_char_norm(_char_row_id(row)))
            added.append(_char_row_id(row))
        info = {"action": "import", "schema": 1, "seed": str(seed_path), "added": added, "skipped": skipped,
                "bad": len(bad), "rows": len(rows), "dry_run": not args.apply}
        if args.apply:
            _char_tags_save(data)
        elif not args.apply:
            info["note"] = "dry-run；确认无误加 --apply 才写库"
        human = ["种子 %s：新增 %d / 跳过已存在 %d / 无效 %d（共 %d 行%s）"
                 % (seed_path, len(added), len(skipped), len(bad), len(rows),
                    "，已写库" if args.apply else "，dry-run 未写库")]
        out(info, args.json, human="\n".join(human))
        return 0 if not bad else 2

    if action == "search":
        term = args.term or ""
        hits = [r for r in rows if _char_match(r, term)]
        if not args.include_pending:
            hits = [r for r in hits if r.get("status") != "待核"]
        rank = {"已核-用户": 0, "已核-证据": 1, "待核": 2}
        hits.sort(key=lambda r: (rank.get(r.get("status"), 9), _char_norm(_char_row_id(r))))
        public = [_char_public(r) for r in hits]
        info = {"action": "search", "query": term, "include_pending": bool(args.include_pending), "hits": public}
        human = ["%s：%d 条" % (term or "(空)", len(public))]
        for r in public:
            human.append("  %-6s %-22s %-26s %-10s %s"
                         % (r.get("status"), r.get("cn") or "-", r.get("jp") or "-",
                            r.get("ip") or "-", (r.get("en") or "")))
        if not public:
            human.append("  （没有已核命中：走 §3.1 五步核过再 add%s）"
                         % ("" if args.include_pending else "；待核条目要 --include-pending 才显示"))
        out(info, args.json, human="\n".join(human))
        if args.require and not public:
            return 1
        return 0

    if action == "get":
        row = _char_resolve(rows, args.term or args.key)
        out({"action": "get", "row": _char_public(row)}, args.json,
            human=json.dumps(_char_public(row), ensure_ascii=False, indent=1))
        return 0

    if action == "list":
        shown = rows
        if args.status:
            shown = [r for r in shown if r.get("status") == args.status]
        if args.ip:
            shown = [r for r in shown if _char_norm(args.ip) in _char_norm(r.get("ip"))]
        rank = {"已核-用户": 0, "已核-证据": 1, "待核": 2}
        shown = sorted(shown, key=lambda r: (rank.get(r.get("status"), 9), _char_norm(_char_row_id(r))))
        payload = {"action": "list", "count": len(shown), "rows": [_char_public(r) for r in shown]}
        human = ["%d 条" % len(shown)]
        for r in shown:
            human.append("  %-6s %-22s %-30s %-12s %s"
                         % (r.get("status"), r.get("cn") or "-", r.get("jp") or "-",
                            r.get("ip") or "-", r.get("count") if r.get("count") is not None else ""))
        out(payload, args.json, human="\n".join(human))
        return 0

    if action == "add":
        jp = str(args.jp or "").strip()
        if not jp:
            sys.exit("add 至少要 --jp（pixiv 标签本身就是主键）")
        if any(_char_norm(_char_row_id(r)) == _char_norm(jp) for r in rows):
            sys.exit(f"{jp} 已经在库里（用 update / verify）")
        status = args.status or "待核"
        if status not in CHAR_STATUSES:
            sys.exit("status 只能是：" + " / ".join(CHAR_STATUSES))
        _char_status_warn(status)
        if status != "待核" and not (args.evidence or "").strip():
            sys.exit("除了 待核，add 必须带 --evidence（哪来的：百科外文名 / pixiv 推荐行 / 样例共现）")
        row = {"cn": args.cn or "", "en": args.en or "", "jp": jp, "alt": args.alt or "",
               "ip": args.ip or "", "count": args.count, "count_at": args.count_at or date.today().isoformat(),
               "evidence": args.evidence or "", "status": status,
               "added_at": date.today().isoformat()}
        rows.append(row)
        _char_tags_save(data)
        out({"action": "add", "row": _char_public(row)}, args.json, human="已 add：%s（%s）" % (jp, status))
        return 0

    if action == "update":
        row = _char_resolve(rows, args.term or args.key)
        changes = {}
        for key in ("cn", "en", "jp", "alt", "ip", "ip", "evidence"):
            value = getattr(args, key, None)
            if value is not None:
                changes[key] = value
        if args.count is not None:
            changes["count"] = args.count
            changes["count_at"] = date.today().isoformat()
        if args.status is not None:
            if args.status not in CHAR_STATUSES:
                sys.exit("status 只能是：" + " / ".join(CHAR_STATUSES))
            _char_status_warn(args.status)
            changes["status"] = args.status
        if not changes:
            sys.exit("没有要改的字段")
        old_jp = _char_row_id(row)
        new_jp = changes.get("jp", old_jp)
        if new_jp != old_jp and any(_char_norm(_char_row_id(r)) == _char_norm(new_jp) for r in rows):
            sys.exit(f"{new_jp} 已在库里，不能改名撞车")
        row.update(changes)
        _char_tags_save(data)
        out({"action": "update", "row": _char_public(row)}, args.json,
            human="已 update：%s → %s" % (old_jp, json.dumps(_char_public(row), ensure_ascii=False)))
        return 0

    if action == "verify":
        row = _char_resolve(rows, args.term or args.key)
        if row.get("status") != "已核-证据":
            sys.exit("verify 只接受 已核-证据（用户确认把证据级升为 已核-用户；现在是 %r）"
                     % row.get("status"))
        row["status"] = "已核-用户"
        row["verified_at"] = date.today().isoformat()
        if args.note:
            row["evidence"] = ((row.get("evidence") or "") + "；用户核验：" + args.note).strip("；")
        _char_tags_save(data)
        out({"action": "verify", "row": _char_public(row)}, args.json,
            human="已 verify：%s → 已核-用户" % _char_row_id(row))
        return 0

    sys.exit("未知 action：%s" % action)


def cmd_tags_audit(args):
    """已发/待发期的标签体检清单：列出每个组的标签、是否留过 tags_evidence.json。

    只做"有据可查"这一层：**不判断标签对错**（身份要按 §3.1 五步（0–4）人工核）。
    `--strict` 时有已发布组缺证据 → 退出码 1，可挂到发布前检查。
    """
    idx = load_index()
    want = (args.status or "").strip()
    if want == "all":
        want = ""
    rows = []
    for t in idx.get("tasks") or []:
        if want and t.get("status") != want:
            continue
        for g in t.get("groups") or []:
            job_abs = g.get("job_abs") or ""
            tags = _job_tag_list(g.get("tags"))
            evidence = ""
            if job_abs:
                p = Path(job_abs).parent / "tags_evidence.json"
                if p.is_file():
                    evidence = str(p)
            rows.append({"task": t.get("task"), "key": t.get("key"), "status": t.get("status"),
                         "group": g.get("id") or "", "n_tags": len(tags), "tags": tags,
                         "evidence": evidence, "published_ids": g.get("published_ids") or [],
                         "published": bool(g.get("published_ids"))})
    rows.sort(key=lambda r: (bool(r["evidence"]), r["task"] or "", r["group"]))
    if args.lint:
        for r in rows:
            r["lint"] = _lint_tags(r["tags"])
    missing = [r for r in rows if not r["evidence"]]
    lint_total = sum(len(r.get("lint") or []) for r in rows)
    info = {"schema": 1, "status": want or "all", "groups": len(rows),
            "with_evidence": len(rows) - len(missing), "missing_evidence": len(missing),
            "lint_warnings": lint_total if args.lint else 0,
            "rows": rows,
            "note": "只报证据有无与机械 lint，不判断标签对错；定名流程见 docs/pixiv_STANDARD.md §3.1"}

    lines = []
    for r in rows:
        mark = "有证据" if r["evidence"] else "缺证据"
        tags = ", ".join(r["tags"][:8]) + (" …" if len(r["tags"]) > 8 else "")
        lines.append("  %-34s %-4s %-6s %2d 个  %s" % (r["task"], r["group"], mark, r["n_tags"], tags))
        for w in r.get("lint") or []:
            # 已发布组的机械问题只能去 pixiv 手删/手改，和待发期"改 job.json"不是一个成本量级
            lines.append("        ! %s%s" % (w, "（已发布：只能手改 pixiv）" if r.get("published") else ""))
    tail = "；缺证据的组要么没按 §3.1 核过、要么没带 --task/--group" if missing else ""
    if args.lint:
        tail += "；lint 警告 %d 条（只报结构问题，身份仍需人工核）" % lint_total
    lines.append("合计 %d 组：有证据 %d / 缺证据 %d（status=%s%s）"
                 % (len(rows), len(rows) - len(missing), len(missing), want or "all", tail))
    out(info, args.json, human="\n".join(lines))
    if args.strict and missing:
        return 1
    return 0


def cmd_tags(args):
    """标签：`probe` 词频实测（带样例/证据），`audit` 已发期标签体检清单。"""
    if args.action == "audit":
        return cmd_tags_audit(args)
    if args.action != "probe":
        sys.exit("支持的 action：probe / audit")
    ws = _pixiv_ws()
    script = ws / "pipeline" / "probe_tag_count.py"
    if not script.is_file():
        sys.exit(f"没有 {script}")
    words = [w.strip() for w in (args.words or "").replace("，", ",").replace(" ", ",").split(",") if w.strip()]
    if not words:
        sys.exit("给几个词，用逗号分隔")
    base = [py_exe(), "-X", "utf8", str(script), "--json"]
    if args.samples:
        base += ["--samples", str(int(args.samples))]

    def probe_once(batch):
        rc, so, se = _proxy([*base, *batch], ws)
        try:
            payload = json.loads(so)
        except Exception:
            return {}, list(batch), {"_parse": (se or so or "")[:300]}
        got, bad, errs = {}, [], {}
        for r in payload.get("results") or []:
            tag = r.get("tag")
            if r.get("count") is None:
                bad.append(tag)
                errs[tag] = r.get("error") or "未知错误"
            else:
                got[tag] = {"count": int(r["count"]), "samples": r.get("samples") or []}
        return got, bad, errs

    results, pending, errors = {}, list(words), {}
    for attempt in range(3):
        if not pending:
            break
        got, bad, errs = probe_once(pending)
        results.update(got)
        errors.update({k: v for k, v in errs.items() if k in bad})
        pending = bad
        if pending and attempt < 2:
            time.sleep(1.2)

    rows = [{"tag": k, "count": v["count"], "samples": v.get("samples") or []} for k, v in results.items()]
    for w in pending:
        rows.append({"tag": w, "count": None,
                     "error": errors.get(w) or "重试 3 次仍失败（pixiv 接口抖动，稍后再试）"})
    rows.sort(key=lambda r: (r.get("count") is None, -(r.get("count") or 0)))
    budget = 9                      # pixiv 上限 10，R-18 自动占 1
    suggest = [r["tag"] for r in rows if r.get("count") is not None][:budget]
    info = {"schema": 1, "results": rows, "budget": budget,
            "sample_checked": bool(args.samples),
            "suggest": suggest,
            "note": "计数只用于排序；人名/角色标签未看样例不许定名（--samples N）；判据见 docs/pixiv_STANDARD.md §3",
            "count_method": "pixiv ajax /ajax/search/artworks/<tag>?s_mode=s_tag 的 illustManga.total；"
                            "与 tag 页 HTML 的「illustrations」口径不同，不可跨口径比较绝对值"}

    evidence_path = None
    if args.save or args.task:
        if args.save:
            evidence_path = Path(args.save).expanduser()
        else:
            group = args.group or "g1"
            evidence_path = resolve_task_dir(args.task) / "publish" / group / "tags_evidence.json"
        evidence_path.parent.mkdir(parents=True, exist_ok=True)
        evidence = {"schema": 1, "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "task": args.task, "group": (args.group or "g1") if args.task else None,
                    "words": words, "sample_checked": bool(args.samples), "budget": budget,
                    "count_method": info["count_method"], "note": info["note"], "results": rows}
        evidence_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        info["evidence_path"] = str(evidence_path)

    lines = []
    for r in rows:
        head = "  %-28s %s" % (r.get("tag"), r.get("count") if r.get("count") is not None else "n/a")
        if r.get("error"):
            head += "  （%s）" % r["error"]
        lines.append(head)
        for smp in r.get("samples") or []:
            lines.append("      - %s" % smp.get("title", ""))
            lines.append("        [%s]" % ", ".join(smp.get("tags") or []))
    lines.append("建议取前 %d 个%s：%s" % (budget, "（已带样例，仍需核对身份）" if args.samples
                                          else "（只有计数，定名必须先 --samples 看样例）",
                                          ", ".join(suggest)))
    if evidence_path:
        lines.append("证据已存 %s" % evidence_path)
    out(info, args.json, human="\n".join(lines))
    return 0

def cmd_task(args):
    if args.action == "delete":
        return cmd_task_delete(args)
    if args.action == "title":
        task_dir = resolve_task_dir(args.name)
        tj = task_dir / "task.json"
        meta = read_json_file(tj, {}) or {}
        if not meta:
            sys.exit(f"{tj} 不存在")
        if not args.title:
            sys.exit("用法：tm.py task title <task> \"<标题>\"")
        meta["title"] = args.title
        write_json_file(tj, meta)
        if meta.get("id"):
            wb_log(meta["id"], f"标题改为：{args.title}")
        do_scan()
        out({"schema": 1, "task": meta.get("id"), "title": args.title}, args.json,
            human=f"标题已改为：{args.title}")
        return 0
    if args.action != "new":
        sys.exit("支持：task new / task title")
    name = args.name.strip().lower()
    import re as _re
    if not _re.fullmatch(r"[a-z0-9_-]{2,40}", name or ""):
        sys.exit("任务名要小写字母/数字/_/-，2-40 字")
    local_root = next((str(r.get("path")) for r in roots() if r.get("kind") == "local"),
                      r"G:\task_manage\tasks")
    root_arg = (args.root or "").strip()
    if not root_arg or root_arg.lower() in ("local", "default"):
        root = str(Path(local_root) / f"{name}_{time.strftime('%Y%m%d')}")
    elif Path(root_arg).is_absolute():
        root = root_arg
    else:
        sys.exit(f"--root 要给绝对路径，或 local（默认本地任务根 {local_root}）；收到：{root_arg!r}")
    title = args.title or name
    wb = wb_base()
    created_via = "workbench"
    res = http_json("POST", f"{wb}/api/tasks", {"slug": name, "title": title, "root": root})
    if not res.get("ok"):
        if "连不上" not in str(res.get("error", "")):
            sys.exit(f"workbench 建任务失败：{res.get('error')}")
        created_via = "local"
        d = Path(root)
        d.mkdir(parents=True, exist_ok=True)
        for sub in ("art", "wf", "publish", "doc"):
            (d / sub).mkdir(exist_ok=True)
        write_json_file(d / "task.json", {
            "schema": 1, "id": name, "slug": name, "title": title,
            "created_at": time.time(),
            "dirs": {"art": "art", "canvas": "canvas", "wf": "wf", "doc": "doc"},
        })
        res = {"ok": True, "task": {"id": name, "root_path": root}}
    task = res.get("task") or {}
    d = Path(task.get("root_path") or root)
    # doc/：纯文本资料（选题原文/构思/考据），与素材目录分开；workbench 已建 art/canvas/wf
    for sub in ("publish", "doc"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    info = {"schema": 1, "task": task.get("id"), "root": str(d), "created_via": created_via}
    out(info, args.json, human=f"已新建任务 {info['task']} → {d}（{created_via}）")
    return 0



def cmd_task_delete(args):
    """删任务：workbench 清 DB 行 + 目录移进 _archive（可还原）。默认 dry-run。"""
    import shutil

    idx = load_index()
    t = find_task(idx, args.name)
    task_dir = Path(t["abs_dir"])
    archive = HERE / "_archive" / "deleted_tasks" / f"{task_dir.name}-{time.strftime('%Y%m%d-%H%M%S')}"
    boot = http_json("GET", f"{wb_base()}/api/bootstrap")
    wb_id = None
    if boot.get("ok"):
        target = Path(task_dir).resolve()
        for item in boot.get("tasks") or []:
            root_path = item.get("root_path") or item.get("root") or ""
            try:
                if root_path and Path(root_path).resolve() == target:
                    wb_id = item.get("id")
                    break
            except OSError:
                continue
        if wb_id is None:
            ids = [item.get("id") for item in boot.get("tasks") or []]
            if task_dir.name in ids:
                wb_id = task_dir.name
    in_wb = bool(wb_id)

    plan = {"task": task_dir.name, "dir": str(task_dir), "archive": str(archive),
            "workbench": wb_id or "", "dry_run": not args.apply}
    if not args.apply:
        out(plan, args.json,
            human="\n".join([
                f"将删除任务 {task_dir.name}",
                f"  目录：{task_dir}  →  {archive}",
                f"  workbench：{'会删 DB 行（jobs/artifacts/requests/events/canvas）' if in_wb else '未注册' }",
                "  加 --apply 才真的执行（目录是移动，可还原）",
            ]))
        return 0

    removed = {}
    if in_wb:
        res = http_json("DELETE", f"{wb_base()}/api/tasks/{wb_id}")
        if not res.get("ok"):
            sys.exit(f"workbench 删任务失败：{res.get('error')}")
        removed = res.get("deleted_rows") or {}
    archive.parent.mkdir(parents=True, exist_ok=True)
    if task_dir.is_dir():
        shutil.move(str(task_dir), str(archive))
    do_scan()
    info = {**plan, "dry_run": False, "deleted_rows": removed, "moved_to": str(archive)}
    out(info, args.json,
        human=f"已删除 {task_dir.name}\n  目录 → {archive}\n"
              + (f"  workbench 行：{removed}\n" if removed else "")
              + "  索引已刷新（要还原：把目录搬回 tasks/ 再 scan）")
    return 0


# ---------------------------------------------------------------- 回收站
def _wb_task_id(t):
    """tm 任务 → workbench 的 task_id（两者可能不同：目录名 vs <slug>_<日期>）。"""
    candidates = [t.get("task") or "", Path(t.get("abs_dir") or "").name]
    last_error = ""
    for cand in candidates:
        if not cand:
            continue
        res = http_json("GET", f"{wb_base()}/api/tasks/{cand}/trash")
        if res.get("ok"):
            return cand, res.get("artifacts") or []
        last_error = res.get("error") or ""
    # 区分"任务不存在"和"workbench 连不上"：后者不该报成找不到任务
    health = http_json("GET", f"{wb_base()}/health")
    if not health.get("ok"):
        sys.exit(f"workbench 连不上（{wb_base()}）：{health.get('error') or last_error}")
    return None, None


def cmd_trash(args):
    """回收站：list 看有什么、purge 永久删除（默认 dry-run）。"""
    t = find_task(load_index(), args.task)
    wb_task, artifacts = _wb_task_id(t)
    if wb_task is None:
        sys.exit(f"workbench 里找不到这个任务：{t.get('task')}")
    rows = [{"uid": a.get("uid"), "id": a.get("id"), "bytes": a.get("bytes") or 0,
             "dir": a.get("trash_dir") or ""} for a in (artifacts or [])]

    if args.action == "list":
        total = sum(r["bytes"] for r in rows)
        payload = {"schema": 1, "task": wb_task, "count": len(rows), "bytes": total, "items": rows}
        human = f"回收站 {wb_task}：{len(rows)} 个资产，合计 {total/1e6:.1f} MB"
        for r in rows:
            human += f"\n  {r['id']:6s} {r['bytes']/1e6:7.2f} MB  {r['uid']}"
        if rows:
            human += "\n\n彻底删除：python tm.py trash purge <task> --all --apply"
        out(payload, args.json, human=human)
        return 0

    if not args.all and not args.ids:
        sys.exit("purge 需要指定范围：--all（清空）或 --ids \"P32,P33\"")

    if args.ids:
        want = {x.strip().lstrip("@").upper() for x in args.ids.replace("，", ",").split(",") if x.strip()}
        picked = [r for r in rows if (r["id"] or "").upper() in want]
        missing = sorted(want - {(r["id"] or "").upper() for r in picked})
        if missing:
            print(f"回收站里没有这些编号：{', '.join(missing)}", file=sys.stderr)
    else:
        picked = list(rows)

    total = sum(r["bytes"] for r in picked)
    if not picked:
        out({"schema": 1, "task": wb_task, "count": 0, "bytes": 0}, args.json,
            human="没有可清空的资产（回收站是空的或不匹配）")
        return 0
    if not args.apply:
        out({"schema": 1, "task": wb_task, "dry_run": True, "count": len(picked),
             "bytes": total, "ids": [r["id"] for r in picked]}, args.json,
            human=(f"将永久删除 {len(picked)} 个（{total/1e6:.1f} MB）："
                   + ", ".join(r["id"] for r in picked)
                   + "\n加 --apply 才执行（不可恢复）"))
        return 0

    removed = []
    for start in range(0, len(picked), 100):
        chunk = [r["uid"] for r in picked[start:start + 100]]
        res = http_json("POST", f"{wb_base()}/api/tasks/{wb_task}/trash/purge", {"uids": chunk})
        if not res.get("ok"):
            sys.exit(f"清空失败：{res.get('error')}")
        removed.extend(res.get("ids") or [])
    left = (_wb_task_id(t)[1] or [])
    out({"schema": 1, "task": wb_task, "removed": len(removed),
         "ids": removed, "remaining": len(left)}, args.json,
        human=f"已永久删除 {len(removed)} 个（{total/1e6:.1f} MB）；回收站剩余 {len(left)} 个")
    return 0


def cmd_wb_open(args):
    idx = load_index()
    t = find_task(idx, args.task)
    d = Path(t.get("abs_dir") or "")
    if not d.is_dir():
        sys.exit(f"任务目录不存在：{d}")
    wb = wb_base()
    res = http_json("POST", f"{wb}/api/tasks/open", {"path": str(d)})
    created = False
    if not res.get("ok"):
        slug = t["task"].rsplit("_", 1)[0] if "_" in t["task"] else t["task"]
        res = http_json("POST", f"{wb}/api/tasks", {"slug": slug, "title": t.get("title") or t["task"],
                                                    "root": str(d)})
        created = True
    if not res.get("ok"):
        sys.exit(f"workbench 打不开：{res.get('error')}")
    task = res.get("task") or {}
    if task.get("id"):
        wb_log(task["id"], f"manager 打开任务 {task['id']}（{'新建登记' if created else '已存在'}）")
    info = {"schema": 1, "opened": task.get("id"), "root": str(d), "created": created}
    out(info, args.json, human=f"workbench 已打开任务 {info['opened']}（{d}）")
    return 0


# ---------------------------------------------------------------- 定稿
def finals_path(task_dir: Path) -> Path:
    return task_dir / "final.json"


def load_finals(task_dir: Path):
    data = read_json_file(finals_path(task_dir), None)
    if not data:
        data = {"schema": 1, "task": task_dir.name, "finals": [], "groups": {}}
    data.setdefault("finals", [])
    data.setdefault("groups", {})
    return data


def parse_assets(raw):
    items = []
    for chunk in str(raw or "").replace(" ", ",").split(","):
        chunk = chunk.strip().upper().lstrip("@")
        if chunk:
            items.append(chunk)
    return items


def cmd_final(args):
    task_dir = resolve_task_dir(args.task)
    data = load_finals(task_dir)
    task_id = None
    if task_dir.joinpath("task.json").is_file():
        task_id = (read_json_file(task_dir / "task.json", {}) or {}).get("id")

    if args.action == "mark":
        assets = parse_assets(args.assets)
        use_locked = bool(getattr(args, "locked", False))
        locked_ids = []
        known = None
        summ = {}
        if task_id and (use_locked or assets):
            summ = http_json("GET", f"{wb_base()}/api/meta/tasks/{task_id}/summary")
            if summ.get("ok"):
                known = {a["id"] for a in summ.get("artifacts") or []}
                locked_ids = [a["id"] for a in summ.get("artifacts") or [] if a.get("locked")]
        if use_locked:
            if not locked_ids:
                sys.exit("这个任务里还没有锁定的资产（页面上勾选后点「锁定」，或按 L）")
            assets = sorted(set(assets) | set(locked_ids))   # 显式给的编号 + 所有锁定的
        if not assets:
            sys.exit("要给成品编号，如 P07,P09（或用 --locked 把页面上锁定的资产全部定稿）")
        missing = [a for a in assets if known is not None and a not in known]
        if missing:
            sys.exit(f"这些编号在 workbench 里不存在：{', '.join(missing)}")
        existing = {f["asset"]: f for f in data["finals"]}
        for a in assets:
            existing[a] = {"asset": a, "uid": f"{task_id or task_dir.name}:{a}",
                           "marked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                           "note": args.note or ("页面锁定" if a in locked_ids else "")}
        data["finals"] = [existing[k] for k in sorted(existing)]
        write_json_file(finals_path(task_dir), data)
        if task_id:
            wb_log(task_id, f"定稿标记：{', '.join(assets)}（共 {len(data['finals'])} 张）"
                            + ("（含页面锁定）" if locked_ids else ""), "highlight")
        out({"schema": 1, "task": data["task"], "finals": data["finals"],
             "from_locked": locked_ids}, args.json,
            human=f"定稿已记录：{', '.join(a['asset'] for a in data['finals'])}"
                  + (f"（其中 {len(locked_ids)} 张来自页面锁定）" if use_locked else ""))
        return 0

    if args.action == "clear":
        assets = parse_assets(args.assets)
        if assets:
            data["finals"] = [f for f in data["finals"] if f["asset"] not in assets]
        else:
            data["finals"] = []
        write_json_file(finals_path(task_dir), data)
        out({"schema": 1, "finals": data["finals"]}, args.json,
            human=f"已清空定稿（剩 {len(data['finals'])} 张）")
        return 0

    out(data, args.json,
        human="\n".join(f"  {f['asset']}  {f.get('note') or ''}  {f.get('marked_at')}" for f in data["finals"])
              or "（还没有定稿）")
    return 0


def _resolve_description_file(value, task_dir, gdir):
    """--description-file 的查找顺序：绝对路径 → 任务目录 → 组目录 → 当前工作目录。

    以前只按 CWD 解析，而 `publish check` 校验的是 `job_dir/descriptionFile`，两处口径不一致。
    写回时统一存成组目录下的 `description.txt`（相对名），所以这里只需把"输入"找得到。
    """
    p = Path(str(value)).expanduser()
    cands = [p] if p.is_absolute() else [task_dir / p, gdir / p, Path.cwd() / p]
    for c in cands:
        if c.is_file():
            return c
    tried = "、".join(str(c) for c in cands)
    sys.exit(f"简介文件不存在：{value}（找过：{tried}）")


# ---------------------------------------------------------------- 投稿材料
def cmd_job_retag(task_dir, group, args):
    """只重排 job.json 的标签顺序（可选改人名/IP 分组），不动图、标题、简介。默认预览。"""
    gdir = task_dir / "publish" / group
    job_file = gdir / "job.json"
    if not job_file.is_file():
        sys.exit(f"还没有 {job_file}")
    job = read_json_file(job_file, {}) or {}
    tags = job.get("tags") or {}
    current = ([str(t) for t in (tags.get("recommended") or [])]
               + [str(t) for t in (tags.get("custom") or [])])
    raw = [t.strip() for t in (args.tags or "").split(",") if t.strip()] or current
    if not raw:
        sys.exit("job.json 里没有标签，也没有 --tags")
    stored_names, stored_ips = tag_groups_of(task_dir)
    names = [x.strip() for x in (args.names or "").split(",") if x.strip()] or stored_names
    ips = [x.strip() for x in (args.ips or "").split(",") if x.strip()] or stored_ips
    ordered = order_tags(raw, names, ips)
    info = {"schema": 1, "task": task_dir.name, "group": group, "applied": False,
            "before": current, "after": ordered, "names": names, "ips": ips}
    if not args.apply:
        out(info, args.json,
            human=f"  before: {', '.join(current)}\n  after : {', '.join(ordered)}\n"
                  + (f"  names={names} ips={ips}\n" if names or ips else "")
                  + "加 --apply 才写回 job.json")
        return 0
    (gdir / "job.json.bak-retag").write_bytes(job_file.read_bytes())
    job["tags"] = {"recommended": ordered, "custom": []}
    write_json_file(job_file, job)
    if args.names or args.ips:
        remember_tag_groups(task_dir, names, ips)
    task_id = (read_json_file(task_dir / "task.json", {}) or {}).get("id")
    if task_id:
        wb_log(task_id, f"标签重排（{group}）：{', '.join(ordered)}")
    info["applied"] = True
    out(info, args.json, human=f"已重排 {len(ordered)} 个标签：{', '.join(ordered)}")
    return 0


def cmd_job(args):
    t = find_task(load_index(), args.task)
    task_dir = resolve_task_dir(args.task)
    group = args.group or "g1"
    gdir = task_dir / "publish" / group
    job_file = gdir / "job.json"

    if args.action == "show":
        data = read_json_file(job_file, None)
        if data is None:
            sys.exit(f"还没有 {job_file}")
        out(data, args.json)
        return 0

    if args.action == "imgdir":
        return cmd_job_imgdir(task_dir, group, args)

    if args.action == "retag":
        return cmd_job_retag(task_dir, group, args)

    if args.action != "write":
        sys.exit("job 支持 write / show / imgdir / retag")

    finals = [f["asset"] for f in load_finals(task_dir)["finals"]]
    images = parse_assets(args.images) or finals
    if not images:
        sys.exit("没有图：先 --images 指定，或先 final mark 定稿")

    # 先把资产导出成真实文件，files[].filename 用真实文件名（桥按 basename 找）
    fmt = normalize_format(getattr(args, "format", "jpg"))
    mapping, missing = export_assets(task_dir, t["task"], images, fmt)
    if missing:
        sys.exit("这些图找不到源文件，无法导出：" + ", ".join(missing))
    img_dir_value = args.img_dir or "../../uploads_img"
    # 语义（以 pixiv_uploader.user.js 为准）：name = 取图的本地文件名，filename = 上传后的展示名
    display = [d.strip() for d in (args.display_names or "").split(",") if d.strip()]
    if display and len(display) != len(images):
        sys.exit(f"--display-names 给了 {len(display)} 个，图片 {len(images)} 张，数量不一致")
    file_entries = []
    for i, img in enumerate(images):
        real = mapping[str(img)]
        file_entries.append({"name": real,
                             "filename": display[i] if display else real,
                             "asset": str(img),
                             "type": "image/jpeg" if fmt == "jpg" else "image/png"})
    gdir.mkdir(parents=True, exist_ok=True)
    desc_name = ""
    if args.description:
        desc_name = "description.txt"
        (gdir / desc_name).write_text(args.description, encoding="utf-8")
    elif args.description_file:
        src = _resolve_description_file(args.description_file, task_dir, gdir)
        desc_name = "description.txt"
        (gdir / desc_name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    stored_names, stored_ips = tag_groups_of(task_dir)
    names = [x.strip() for x in (args.names or "").split(",") if x.strip()] or stored_names
    ips = [x.strip() for x in (args.ips or "").split(",") if x.strip()] or stored_ips
    raw_tags = [t.strip() for t in (args.tags or "").split(",") if t.strip()]
    tag_list = order_tags(raw_tags, names, ips)
    if names or ips:
        remember_tag_groups(task_dir, names, ips)

    job = {
        "schema": 1,
        "id": args.id or f"{task_dir.name}-{group}-v1",
        "type": "illust",
        "title": args.title or "",
        "note": args.note or "",
        "files": file_entries,
        "imgDir": img_dir_value,
        "format": fmt,
        "descriptionFile": desc_name,
        "images": images,
        "tags": {"recommended": tag_list, "custom": []},
        "settings": {"ageLimit": "r18", "sexualContent": True, "aiGenerated": True,
                     "visibility": "public", "comments": True, "allowBookmark": True, "original": False},
        "submit": bool(args.submit),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    write_json_file(job_file, job)
    out({"schema": 1, "job": str(job_file), "job_data": job}, args.json,
        human=f"已写 {job_file}（{len(images)} 张）")
    return 0


# ---------------------------------------------------------------- 三档清理
def cmd_clean(args):
    """L1 组件 / L2 直系 / L3 只留成品。默认 dry-run；--apply 走 workbench 软删除。

    只动 workbench 里登记的资产（图）；`doc/`、`wf/` 等目录里的文件从不清理。
    """
    idx = load_index()
    t = find_task(idx, args.task)
    task_id = t["task"]
    summ = http_json("GET", f"{wb_base()}/api/meta/tasks/{task_id}/summary")
    if not summ.get("ok"):
        sys.exit(f"workbench 读不到任务 {task_id}：{summ.get('error')}")
    arts = summ.get("artifacts") or []
    if not arts:
        sys.exit("这个任务没有资产")

    finals = [f["asset"] for f in load_finals(Path(t["abs_dir"]))["finals"]]
    finals = finals or [a["id"] for a in arts if (a.get("gate_release") or "") == "human_ok"]
    if not finals:
        sys.exit("没有定稿标记（先 tm.py final mark），也没有人工放行的资产")

    parent = {a["id"]: a.get("parent_uid") for a in arts}
    inputs = {a["id"]: [str(u).split(":")[-1] for u in (a.get("inputs") or [])] for a in arts}
    ups = {a["id"]: [p for p in [parent.get(a["id"])] if p] for a in arts}
    for a in arts:
        ups[a["id"]] = sorted(set(ups[a["id"]] + [u for u in inputs[a["id"]] if u in parent]))

    def ancestors(ids):
        seen, stack = set(), list(ids)
        while stack:
            cur = stack.pop()
            for p in ups.get(cur, []):
                if p not in seen:
                    seen.add(p)
                    stack.append(p)
        return seen

    def component(ids):
        # 无向连通分量：先向上，再向下（含兄弟姐妹/子孙）
        up = ancestors(ids)
        keep = set(ids) | up
        kids = {}
        for a in arts:
            for p in ups.get(a["id"], []):
                kids.setdefault(p, []).append(a["id"])
        stack = list(keep)
        while stack:
            cur = stack.pop()
            for k in kids.get(cur, []):
                if k not in keep:
                    keep.add(k)
                    stack.append(k)
        return keep

    if args.level == 1:
        keep = component(finals)
    elif args.level == 2:
        keep = set(finals) | ancestors(finals)
    elif args.level == 3:
        keep = set(finals)
    else:
        sys.exit("--level 只能是 1/2/3")

    drop = [a for a in arts if a["id"] not in keep]
    info = {"schema": 1, "task": task_id, "level": args.level, "finals": finals,
            "keep": sorted(keep), "drop": [a["id"] for a in drop], "applied": False}
    if not args.apply:
        out(info, args.json,
            human=f"L{args.level} 清理预览：保留 {len(keep)} / 移走 {len(drop)}"
                  + (f"\n  保留：{', '.join(sorted(keep))}" if args.verbose else "")
                  + f"\n  移走：{', '.join(a['id'] for a in drop)}")
        return 0

    if not drop:
        out(info, args.json, human="没有需要移走的资产")
        return 0
    res = http_json("POST", f"{wb_base()}/api/tasks/{task_id}/artifacts/delete",
                    {"uids": [a["uid"] for a in drop]}, timeout=60)
    info["applied"] = bool(res.get("ok"))
    info["workbench"] = res
    if res.get("ok"):
        wb_log(task_id, f"清理 L{args.level}：移走 {len(drop)} 个资产（保留 {len(keep)}）")
    out(info, args.json, human=f"已移走 {len(drop)} 个（进回收站）：{res.get('error') or 'ok'}")
    return 0



# ---------------------------------------------------------------- 资产视图（免 agent 自己发 HTTP）
def cmd_assets(args):
    t = find_task(load_index(), args.task)
    summ = http_json("GET", f"{wb_base()}/api/meta/tasks/{t['task']}/summary")
    if not summ.get("ok"):
        sys.exit(f"workbench 读不到 {t['task']}：{summ.get('error')}")
    rows = summ.get("artifacts") or []
    if args.gate:
        rows = [a for a in rows if (a.get("gate_verdict") or "").lower() == args.gate.lower()]
    if args.kind:
        rows = [a for a in rows if (a.get("kind") or "") == args.kind]
    data = {"schema": 1, "task": t["task"], "gate": summ.get("gate"),
            "n_locked": summ.get("n_locked", 0),
            "workbench": summ.get("workbench"), "artifacts": rows}
    if args.json:
        out(data, True)
        return 0
    print(f"{t['task']}  资产 {len(rows)}  gate={summ.get('gate')}  锁定={summ.get('n_locked', 0)}")
    for a in rows:
        ups = ",".join(a.get("inputs") or []) or "-"
        parent = (a.get("parent_uid") or "").split(":")[-1] or "-"
        lock = "🔒" if a.get("locked") else "  "
        print(f"{lock} {a['id']:<5} {str(a.get('w'))+'x'+str(a.get('h')):<10} {a.get('kind',''):<11} "
              f"gate={a.get('gate_verdict',''):<6} release={a.get('gate_release',''):<9} parent={parent:<5} inputs={ups}")
    return 0


def cmd_asset(args):
    t = find_task(load_index(), args.task)
    summ = http_json("GET", f"{wb_base()}/api/meta/tasks/{t['task']}/summary")
    if not summ.get("ok"):
        sys.exit(f"workbench 读不到 {t['task']}：{summ.get('error')}")
    want = args.asset.upper().lstrip("@")
    for a in summ.get("artifacts") or []:
        if a["id"] == want:
            out(a, args.json)
            return 0
    sys.exit(f"{t['task']} 里没有资产 {want}")


# ---------------------------------------------------------------- 备注 / 日志
def cmd_rm(args):
    """定向软删除：把指定资产移进 workbench 回收站（可还原）。"""
    t = find_task(load_index(), args.task)
    ids = [x.strip().lstrip("@").upper() for x in (args.assets or "").replace("，", ",").split(",") if x.strip()]
    if not ids:
        sys.exit("给资产编号：P32,P33")
    summ = http_json("GET", f"{wb_base()}/api/meta/tasks/{t['task']}/summary")
    if not summ.get("ok"):
        sys.exit(f"workbench 读不到 {t['task']}：{summ.get('error')}")
    have = {a["id"] for a in (summ.get("artifacts") or [])}
    missing = [i for i in ids if i not in have]
    if missing:
        sys.exit(f"这些资产不存在：{', '.join(missing)}")
    uids = [f"{t['task']}:{i}" for i in ids]
    res = http_json("POST", f"{wb_base()}/api/tasks/{t['task']}/artifacts/delete", {"uids": uids})
    if not res.get("ok"):
        sys.exit(f"删除失败：{res.get('error')}")
    out({"schema": 1, "task": t["task"], "moved": res.get("moved"),
         "ids": res.get("ids"), "trash_dir": res.get("trash_dir")}, args.json,
        human=f"已移入回收站 {res.get('moved')} 个：{', '.join(res.get('ids') or [])}\n"
              f"  位置：{res.get('trash_dir')}（页面「回收站」可还原）")
    return 0


def cmd_note(args):
    task_dir = resolve_task_dir(args.task)
    path = task_dir / "NOTES.md"
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with path.open("a", encoding="utf-8") as fh:
        fh.write(f"\n## {stamp}\n{args.text}\n")
    task_json = read_json_file(task_dir / "task.json", {}) or {}
    task_id = task_json.get("id")
    if task_id:
        wb_log(task_id, f"备注：{args.text[:120]}")
    out({"schema": 1, "file": str(path), "appended": args.text}, args.json,
        human=f"已追加到 {path}")
    return 0


# ---------------------------------------------------------------- 自检
def cmd_doctor(args):
    problems = []
    stale = []
    hints = []
    idx = load_json(INDEX, {})
    if not idx.get("tasks"):
        problems.append("index.json 缺失或为空（先 tm.py scan）")
    for t in idx.get("tasks") or []:
        if t.get("task") == "_template":
            continue
        if t["source"] == "pixiv":
            d = Path(t.get("abs_dir") or "")
            if not d.is_dir():
                problems.append(f"{t['key']} 目录不存在：{d}")
            elif not (d / "status.json").is_file():
                problems.append(f"{t['key']} 缺 status.json")
            for g in t.get("groups") or []:
                if g.get("missing"):
                    problems.append(f"{t['key']} {g.get('id')} 缺图 {len(g['missing'])} 个")
        elif t["source"] == "workbench":
            d = Path(t.get("abs_dir") or "")
            if not d.is_dir():
                stale.append(f"{t['key']} 目录已不存在（workbench 里还可以删掉这条记录）：{d}")
        elif t["source"] == "local":
            d = Path(t.get("abs_dir") or "")
            if d.is_dir():
                tj_st = str((read_json_file(d / "task.json", {}) or {}).get("status") or "")
                sj_st = str((read_json_file(d / "status.json", {}) or {}).get("status") or "")
                # 只在"会改变渲染结果"时报：status.json 用的是合法期状态词、且这一期还没全发完。
                # 老期的 "active"/空值、以及已发布的期（task.json 停在 published）都只是历史元数据，不报。
                if (sj_st in ("design", "producing", "ready", "publishing", "submitting", "published")
                        and tj_st and tj_st != sj_st and t.get("status") != "published"):
                    hints.append(f"{t['key']} task.json.status={tj_st} 与 status.json.status={sj_st} 不一致"
                                 f"（期状态以 status.json 为准；task.json 只是 workbench 注册元数据）")
    wb = http_json("GET", f"{wb_base()}/health")
    wb_ok = bool(wb.get("ok"))
    info = {"schema": 1, "index": {"generated_at": idx.get("generated_at"), "tasks": len(idx.get("tasks") or [])},
            "workbench": {"ok": wb_ok, "version": wb.get("version")},
            "problems": problems, "stale": stale, "hints": hints, "agent_work": str(HERE / "agent_work")}
    if args.json:
        out(info, True)
        return 0 if not problems else 1
    print(f"index: {info['index']['tasks']} 个任务（{info['index']['generated_at']}）")
    print(f"workbench: {'OK ' + str(wb.get('version')) if wb_ok else '连不上'}")
    print(f"agent_work: {info['agent_work']}")
    if stale:
        print(f"提示：{len(stale)} 个 workbench 任务目录已被清理（不影响其它任务）")
    if hints:
        print(f"提示：{len(hints)} 期 task.json 与 status.json 的期状态不一致（以 status.json 为准）：")
        for h in hints[:20]:
            print("  ·", h)
    if problems:
        print("问题：")
        for p in problems[:40]:
            print("  -", p)
        print(f"  …共 {len(problems)} 条")
        return 1
    print("没有发现问题")
    return 0


# ---------------------------------------------------------------- 清理委托
# ---------------------------------------------------------------- agent 草稿区
def cmd_agent_work(args):
    base = HERE / "agent_work"
    for sub in ("scripts", "logs", "tmp"):
        (base / sub).mkdir(parents=True, exist_ok=True)
    info = {"schema": 1, "path": str(base),
            "scripts": str(base / "scripts"), "logs": str(base / "logs"), "tmp": str(base / "tmp"),
            "rule": "agent 的临时脚本/中间产物一律放这里，不要写到其它工作区或任务目录"}
    out(info, args.json, human="\n".join([info["path"], info["rule"]]))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="task_manage：多任务检索 + 发布操作（CLI 唯一接口）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("roots").set_defaults(
        fn=lambda a: (print(json.dumps(roots(), ensure_ascii=False, indent=1)), 0)[1])

    sp = sub.add_parser("scan"); sp.add_argument("--json", action="store_true"); sp.set_defaults(fn=cmd_scan)

    for name in ("list", "search"):
        sp = sub.add_parser(name)
        sp.add_argument("--json", action="store_true")
        sp.add_argument("--root"); sp.add_argument("--status"); sp.add_argument("--q")
        sp.add_argument("--since"); sp.add_argument("--until")
        sp.add_argument("--has-artwork", action="store_true", dest="has_artwork")
        sp.add_argument("--staged", action="store_true")
        sp.set_defaults(fn=cmd_list, has_artwork=False, staged=False)

    sp = sub.add_parser("show"); sp.add_argument("key"); sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_show)

    sp = sub.add_parser("staged"); sp.add_argument("--json", action="store_true"); sp.set_defaults(fn=cmd_staged)

    sp = sub.add_parser("publish")
    sp.add_argument("action", choices=["plan", "check", "bridge", "record"])
    sp.add_argument("task", nargs="?"); sp.add_argument("group", nargs="?"); sp.add_argument("artwork", nargs="?")
    sp.add_argument("--url", help="可逗号分隔，按顺序与作品 ID 配对")
    sp.add_argument("--ids", help='一次写多个作品 ID："111,222"')
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_publish)



    sp = sub.add_parser("png-meta")
    sp.add_argument("paths", nargs="+", help="png 路径或通配符")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_png_meta)

    sp = sub.add_parser("char-tags")
    sp.add_argument("names", nargs="+", help="角色 tag，如 hu_tao_(genshin_impact)")
    sp.add_argument("--limit", type=int, default=40, help="每个角色取多少张参考（默认 40）")
    sp.add_argument("--top", type=int, default=12, help="输出高频 tag 条数（默认 12）")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_char_tags)

    sp = sub.add_parser("char-tag", help="角色标签固定资产：search/get/list/add/update/verify/import")
    sp.add_argument("action", choices=["search", "get", "list", "add", "update", "verify", "import"])
    sp.add_argument("term", nargs="?", help="search/get/update/verify 用：任一语种/别名（get/update/verify 找不到再用 --key）")
    sp.add_argument("--key", help="get/update/verify 的显式主键（jp 精确匹配优先）")
    sp.add_argument("--include-pending", action="store_true", help="search 时连 待核 一起返回（默认只回 已核）")
    sp.add_argument("--require", action="store_true", help="search 无已核命中时退出码 1（可挂发布前检查）")
    sp.add_argument("--status", choices=list(CHAR_STATUSES), help="list 过滤 / add/update 新状态（add/update 不能直接写 已核-用户）")
    sp.add_argument("--ip", help="list 过滤 / add·update 的所属 IP")
    sp.add_argument("--cn"); sp.add_argument("--en"); sp.add_argument("--jp")
    sp.add_argument("--alt", help="其他写法（自由文本，建议带计数）")
    sp.add_argument("--count", type=int, help="pixiv 计数（s_mode=s_tag 口径，仅同一次运行内可比）")
    sp.add_argument("--count-at", help="计数日期（默认今天）")
    sp.add_argument("--evidence", help="证据（百科外文名 / pixiv 推荐行 / 样例共现）；除 待核 外必填")
    sp.add_argument("--note", help="verify 时追加到 evidence")
    sp.add_argument("--seed", help="import 用：种子 JSON 路径")
    sp.add_argument("--apply", action="store_true", help="import 时真正写库（默认 dry-run）")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_char_tag)

    sp = sub.add_parser("trash")
    sp.add_argument("action", choices=["list", "purge"])
    sp.add_argument("task")
    sp.add_argument("--all", action="store_true", help="purge 时清空整个回收站")
    sp.add_argument("--ids", help="purge 指定资产：P32,P33")
    sp.add_argument("--apply", action="store_true", help="purge 时真的删（默认 dry-run）")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_trash)

    sp = sub.add_parser("queue")
    sp.add_argument("action", choices=["add", "remove", "list"])
    sp.add_argument("root", nargs="?"); sp.add_argument("task_dir", nargs="?"); sp.add_argument("group_key", nargs="?")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_queue)

    sp = sub.add_parser("tags")
    sp.add_argument("action", choices=["probe", "audit"])
    sp.add_argument("words", nargs="?", help="probe 用：逗号分隔的标签")
    sp.add_argument("--samples", type=int, default=0,
                    help="每个标签带几条 pixiv 最新样例（title+共现标签）；人名/角色标签必须看样例")
    sp.add_argument("--task", help="连同 --group 把本次探测结果存成 <task>/publish/<g>/tags_evidence.json（可追溯）")
    sp.add_argument("--group", default="g1", help="证据文件存放的组（默认 g1）")
    sp.add_argument("--save", help="直接指定证据文件路径（覆盖 --task）")
    sp.add_argument("--status", default="published", help="audit 用：只看这个状态的期（默认 published；all=全部）")
    sp.add_argument("--strict", action="store_true", help="audit 用：有组缺标签证据则退出码 1")
    sp.add_argument("--lint", action="store_true",
                    help="audit 用：机械检查（>9 格 / 同物变体并列 / 英文带空格 / 工具词 / 疑似异体），不判断身份")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_tags)

    sp = sub.add_parser("export")
    sp.add_argument("task"); sp.add_argument("--group", default="g1"); sp.add_argument("--assets")
    sp.add_argument("--format", default="auto", choices=["auto", "jpg", "png"],
                    help="导出格式：auto=跟随已有 job.json（默认），jpg=投稿用（q95 4:4:4）")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_export)

    sp = sub.add_parser("import")
    sp.add_argument("task")
    sp.add_argument("paths", nargs="+")
    sp.add_argument("--parent")
    sp.add_argument("--label")
    sp.add_argument("--inputs")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_import)

    sp = sub.add_parser("task")
    sp.add_argument("action", choices=["new", "title", "delete"])
    sp.add_argument("name")
    sp.add_argument("title", nargs="?")
    sp.add_argument("--root")
    sp.add_argument("--title")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--apply", action="store_true", help="delete 时才真的动（默认 dry-run）")
    sp.set_defaults(fn=cmd_task)

    sp = sub.add_parser("workbench")
    sp.add_argument("action", choices=["open"])
    sp.add_argument("task")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_wb_open)

    sp = sub.add_parser("final")
    sp.add_argument("action", choices=["mark", "list", "clear"])
    sp.add_argument("task")
    sp.add_argument("assets", nargs="?")
    sp.add_argument("--locked", action="store_true",
                    help="mark：把页面上锁定的资产全部记为定稿（并与显式给的编号合并）")
    sp.add_argument("--note")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_final)

    sp = sub.add_parser("job")
    sp.add_argument("action", choices=["write", "show", "imgdir", "retag"])
    sp.add_argument("task")
    sp.add_argument("--group", default="g1")
    sp.add_argument("--title"); sp.add_argument("--note")
    sp.add_argument("--description"); sp.add_argument("--description-file", dest="description_file")
    sp.add_argument("--images"); sp.add_argument("--tags")
    sp.add_argument("--names", help="人名标签（逗号分隔），用于排序：拘束→人名→场景→IP")
    sp.add_argument("--ips", help="IP/作品名标签（逗号分隔），排在最后")
    sp.add_argument("--id"); sp.add_argument("--img-dir", dest="img_dir")
    sp.add_argument("--format", default="jpg", choices=["jpg", "png"],
                    help="投稿图格式：jpg（默认，q95 4:4:4，体积小）/ png（仅工作资产）")
    sp.add_argument("--display-names", dest="display_names",
                    help="pixiv 上的展示名，逗号分隔、顺序同 --images/定稿顺序；不填则用真实文件名")
    sp.add_argument("--submit", action="store_true")
    sp.add_argument("--apply", action="store_true", help="job imgdir：真的写回 job.json（默认预览）")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_job)

    sp = sub.add_parser("clean")
    sp.add_argument("task")
    sp.add_argument("--level", type=int, default=2)
    sp.add_argument("--apply", action="store_true")
    sp.add_argument("--verbose", action="store_true")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_clean)

    sp = sub.add_parser("assets")
    sp.add_argument("task"); sp.add_argument("--gate"); sp.add_argument("--kind")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_assets)

    sp = sub.add_parser("rm")
    sp.add_argument("task"); sp.add_argument("assets", help="逗号分隔：P32,P33")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_rm)

    sp = sub.add_parser("asset")
    sp.add_argument("task"); sp.add_argument("asset"); sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_asset)

    sp = sub.add_parser("note")
    sp.add_argument("task"); sp.add_argument("text")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_note)

    sp = sub.add_parser("gate")
    sp.add_argument("task"); sp.add_argument("asset"); sp.add_argument("release")
    sp.add_argument("--note"); sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_gate)

    sp = sub.add_parser("doctor"); sp.add_argument("--json", action="store_true"); sp.set_defaults(fn=cmd_doctor)


    sp = sub.add_parser("agent-work"); sp.add_argument("--json", action="store_true"); sp.set_defaults(fn=cmd_agent_work)

    args = ap.parse_args(argv)
    global ECHO_PROXY
    ECHO_PROXY = not getattr(args, "json", False)
    return args.fn(args) or 0


if __name__ == "__main__":
    raise SystemExit(main())
