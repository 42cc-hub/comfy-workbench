#!/usr/bin/env python3
"""status.json 的读写与对账 —— 全工作区唯一的元数据入口实现。

为什么要有这个文件：`status.json` 是机器入口，但历史上有三种形态
（v1：task 级 artwork_ids；v2/v3：groups[]/scenes[]）。所有脚本都必须**用同一套解析**，
否则每加一个脚本就多一套"谁说了算"的口径。

设计口径（写进 STANDARD.md）：
  · **磁盘是真相，status.json 是可重建的索引**；
  · 缺字段一律补默认值，不抛异常（历史期要能读）；
  · `dirs` 里的路径按"实际存在"写，认历史别名（candidates/upload/ps_edit/refs）。

用法（作为库）：
    import status_lib as sl
    st = sl.load(task_dir)            # 永远返回一个 dict（哪怕文件不存在）
    st = sl.from_disk(task_dir, st)   # 把磁盘实况扫进 st（groups 等）
    issues = sl.reconcile(task_dir, st)
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time

SCHEMA = 3

STATUSES = ["design", "producing", "ready", "publishing", "published", "dropped"]
GROUP_STATUSES = ["staged", "publishing", "published", "aborted"]

# 标准目录 → 历史别名（第一个存在的即采用）
DIR_ALIASES = {
    "art": ["art", "candidates"],
    "img": ["uploads_img", "upload"],
    "wf": ["uploads_wf", "wf"],
    "job": ["uploads_job", "post"],
    "ps": ["ps", "ps_edit"],
    "references": ["references", "refs"],
    "evidence": ["evidence"],
    "preview": ["preview"],
    "runtime": [".runtime"],
}

DEFAULT_STANDARDS = {
    "delivery_width": 2000,
    "dims_multiple_of": 8,
    "tag_budget": 10,
    "tag_budget_note": "含 pixiv 自动 R-18 ⇒ 自定义上限 9",
    "engine": "waiANIMA_v10Base10",
    "upscale": "4x-AnimeSharp → Lanczos",
    "bridge_port": 8790,
    "one_render_at_a_time": True,
}

JUNK_SUFFIX = (".log",)
JUNK_NAMES = ("__pycache__",)
JUNK_PREFIX = ("bridge.", "job.json.log")

PIXIV_RE = re.compile("pixiv[.]net/(?:artworks/|novel/show[.]php[?]id=)([0-9]+)")
# 说明：artworks 分支里那个 `/` 是必须的（`pixiv.net/artworks/<id>`）；novel 的 id 紧跟 `?id=`。
# 这个正则**必须**用真实 URL 测一次再改 —— 我第一版就是漏了这个斜杠，导致所有已发布归属都扫不到。


def extract_ids(value) -> list:
    """job.json 的 published 字段可能是 id、URL 或它们的列表。"""
    out = []
    if not value:
        return out
    items = value if isinstance(value, (list, tuple)) else [value]
    for it in items:
        m = PIXIV_RE.search(str(it))
        if m:
            out.append(m.group(1))
        elif str(it).strip().isdigit():
            out.append(str(it).strip())
    return out


def text_ids(path: str) -> list:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return PIXIV_RE.findall(fh.read())
    except Exception:
        return []


def ids_near(path: str, needle: str, window: int = 1500, line_only: bool = False) -> list:
    """在文本里找 needle（组的 id 或标题）附近 window 字符内的 pixiv 链接。

    `line_only=True`：**只认与 needle 同一行**的链接（2026-10-13 为多组期加的）。
    为什么必须有这一档：多组期的 README 通常是一张表（每行一组：标题 + 作品链接），
    5 行标题彼此相距不到 1500 字符 ⇒ ±window 的字符窗口会把**别人的**链接算到本组头上
    （实测 `loose_pieces_20261013`：g5 发布后，g1–g4 全被判成已发布、各带 g5 的 id）。
    单组期不能改成按行 —— 那些 README 常写成"作品页：<链接> —— 已发布"，
    needle（标题/id）与链接不同行，按行会**漏判**（漏判会让已发布的期退回"待发布"，更危险）。
    所以由调用方按"本期有几组"选择。
    README 里"标题……链接"这种写法就是这么记的（`line_only=False` 时的窗口语义）。
    """
    if not needle:
        return []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            t = fh.read()
    except Exception:
        return []
    out = []
    if line_only:
        for line in t.splitlines():
            if needle in line:
                out += PIXIV_RE.findall(line)
        return out
    start = 0
    while True:
        i = t.find(needle, start)
        if i < 0:
            break
        seg = t[max(0, i - window): i + len(needle) + window]
        out += PIXIV_RE.findall(seg)
        start = i + len(needle)
    return out


def _p(*a):
    return os.path.join(*a)


def resolve_dirs(task_dir: str) -> dict:
    """按别名规则给出实际目录名（不存在则返回标准名）。"""
    out = {}
    for key, names in DIR_ALIASES.items():
        hit = None
        for n in names:
            if os.path.isdir(_p(task_dir, n)):
                hit = n
                break
        out[key] = hit or names[0]
    return out


def _disk_task_id(task_dir: str) -> str:
    """status.json 缺 task 时的兜底：优先 task.json 的 id（workbench 整目录任务的目录名是 workbench，
    直接用 basename 会丢掉真实任务 id），再退回目录名。"""
    try:
        with open(os.path.join(task_dir, "task.json"), encoding="utf-8") as fh:
            payload = json.load(fh)
        tid = str((payload or {}).get("id") or "").strip()
        if tid:
            return tid
    except Exception:
        pass
    return os.path.basename(str(task_dir).rstrip("\\/"))


def blank(task_dir: str) -> dict:
    name = _disk_task_id(task_dir)
    return {
        "schema": SCHEMA,
        "task": name,
        "title": "",
        "created": time.strftime("%Y-%m-%d"),
        "status": "design",
        "phase": "",
        "dirs": resolve_dirs(task_dir),
        "characters": [],
        "scenes": [],
        "groups": [],
        "standards": dict(DEFAULT_STANDARDS),
        "keep": [],
        "known_gaps": [],
        "log": [],
        "note": "",
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
    }


def normalize(task_dir: str, raw: dict) -> dict:
    """任何版本的 status.json → v3 形状（缺的补默认，多的保留）。"""
    st = blank(task_dir)
    if raw:
        st.update({k: v for k, v in raw.items() if k != "schema"})
    st["schema"] = SCHEMA
    st["task"] = (raw.get("task") or _disk_task_id(task_dir)) if raw else st["task"]

    # dirs：用户写的优先，缺的按磁盘补
    d = resolve_dirs(task_dir)
    d.update({k: v for k, v in (raw.get("dirs") or {}).items() if v})
    st["dirs"] = d

    std = dict(DEFAULT_STANDARDS)
    std.update(raw.get("standards") or {})
    st["standards"] = std

    for k, dv in (("characters", []), ("scenes", []), ("groups", []), ("keep", []),
                  ("known_gaps", []), ("log", [])):
        if not isinstance(st.get(k), list):
            st[k] = dv

    # v1 的 task 级 artwork_ids / urls：没有 groups 时挂到唯一的那个组上
    legacy_ids = raw.get("artwork_ids") or []
    legacy_urls = raw.get("urls") or []
    if legacy_ids and not any(g.get("artwork_ids") for g in st["groups"]):
        st["_legacy_ids"] = legacy_ids
        st["_legacy_urls"] = legacy_urls
    return st


def load(task_dir: str) -> dict:
    p = _p(task_dir, "status.json")
    raw = {}
    if os.path.isfile(p):
        try:
            with open(p, encoding="utf-8") as fh:
                raw = json.load(fh)
        except Exception as e:  # 坏 JSON 也要能继续跑对账
            raw = {"_parse_error": repr(e)}
    return normalize(task_dir, raw)


def save(task_dir: str, st: dict, backup: bool = True) -> str:
    """写 status.json。备份用**复制**（不是移动）—— 移动的话写失败就两头空。

    ⚠ `newline="\\n"` 必须显式给：不给的话 Windows 上 Python 会把 `\\n` 翻成 `\\r\\n`，
    而本仓其它写入器（`check_tasks.write_status`、`status_set`、tidy 的日志）都写 LF ⇒
    同一批 `status.json` 的换行符会取决于"最后是谁写的"（2026-10-13 实测：35 个文件全是 CRLF，
    正是本函数写的）。统一 LF。
    """
    p = _p(task_dir, "status.json")
    if backup and os.path.isfile(p) and not os.path.exists(p + ".bak"):
        shutil.copy2(p, p + ".bak")
    st = dict(st)
    st.pop("_legacy_ids", None)
    st.pop("_legacy_urls", None)
    st["schema"] = SCHEMA
    st["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    with open(p, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(st, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return p


# ---------------- 磁盘扫描 ----------------

def find_jobs(task_dir: str) -> list:
    """所有 job.json（含子目录）→ [(相对目录, 绝对路径)]，期根排最前。"""
    out = []
    for here, dirs, files in os.walk(task_dir):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        if "job.json" in files:
            rel = os.path.relpath(here, task_dir).replace("\\", "/")
            out.append((rel, _p(here, "job.json")))
    out.sort(key=lambda t: (t[0] != ".", t[0]))
    return out


def task_root_of(job_dir: str) -> str | None:
    """任务根 = 从 job 目录往上第一个含 `status.json` 的目录（最多 5 级）。
    **不能假设"上两级"** —— `task/X/post2/` 只比任务根深一级。"""
    d = os.path.abspath(job_dir)
    for _ in range(5):
        if os.path.isfile(_p(d, "status.json")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return None


def resolve_for_job(job_dir: str, name: str, img_dir: str | None = None) -> str | None:
    """**与发布桥 `_safe_path()` 完全同一口径**的解析：
    `job_dir` → `job_dir/upload` → `job_dir/uploads_img`，另外认 `imgDir`（相对 job_dir，
    且必须仍在任务根之内）。预检与对账都必须走这个函数，否则会出现"预检过了桥却 404"
    或者"桥能发预检却拦下"的分裂。"""
    base = os.path.basename(name or "")
    if not base:
        return None
    dirs = [_p(job_dir, ""), _p(job_dir, "upload"), _p(job_dir, "uploads_img")]
    if img_dir:
        root = task_root_of(job_dir)
        d = os.path.abspath(_p(job_dir, img_dir))
        if root and (d == root or d.startswith(root + os.sep)):
            dirs.insert(0, d)
    for c in dirs:
        p = _p(c, base)
        if os.path.isfile(p):
            return p
    return None


def resolve_file(job_dir: str, name: str) -> str | None:
    """不带 imgDir 的简版（给"期根 vs 文件名"这种简单场景用）。"""
    return resolve_for_job(job_dir, name, None)


def from_disk(task_dir: str, st: dict) -> dict:
    """把磁盘实况扫进 st：groups（每个 job.json 一个）、已发布 id、debris 统计。

    ⚠ 已发布归属的三级来源，**宁可标 unknown 也不标 staged**（把已发布误报成待发布会导致重复投稿）：
      1. 组自己的 `job.json.published`；
      2. 组目录内的文本文件里的 pixiv 链接；
      3. task 根 README/status 里**靠近该组 id 或标题**的 pixiv 链接。
    都没有、但本期别处有已发布证据 ⇒ `unknown`；本期毫无已发布证据 ⇒ `staged`。

    ⚠ 第 3 级（README）的**输入约束**：README 里**只能出现"我们自己的作品"的 pixiv 链接**。
      参考/研究用的别人的作品链接必须留在 `references/refs.json`，不能写进 README ——
      否则会被当成本组的已发布证据（2026-10-07 实测：参考构图表里的 4 个别人的作品 id 被记到新组上，
      组状态被误判成 `published`，而那个组其实还没投稿）。
    """
    readme = _p(task_dir, "README.md")
    # ⚠ 已记录在 status.json 里的 id 必须**优先于磁盘推断**（status.json 是已发布状态的真相）。
    #   否则 publish.py record 刚写进去的 id，下次扫描就被降级成 unknown（2026-10-06 实测到的 bug）。
    recorded = {}
    for g0 in st.get("groups") or []:
        if g0.get("artwork_ids"):
            recorded[os.path.normpath(g0.get("job") or "").replace("\\", "/")] = g0
    groups = []
    for i, (rel, jobp) in enumerate(find_jobs(task_dir), 1):
        job_dir = os.path.dirname(jobp)
        rel_job = os.path.relpath(jobp, task_dir).replace("\\", "/")
        try:
            with open(jobp, encoding="utf-8") as fh:
                job = json.load(fh)
        except Exception as e:
            groups.append({"key": rel, "job": os.path.relpath(jobp, task_dir).replace("\\", "/"),
                           "status": "unknown", "known_gaps": ["job.json 解析失败：%s" % e]})
            continue
        files, missing = [], []
        for f in job.get("files") or []:
            nm = f.get("filename") or f.get("name")
            hit = resolve_for_job(job_dir, nm, job.get("imgDir"))
            (files if hit else missing).append(nm)

        ids = extract_ids(job.get("published"))
        src = "job.json:published" if ids else ""
        if not ids:  # 2. 组目录内的文本（⚠ 排除 description：那是给人读的文案，会引用往期作品的链接）
            for here, dirs, fs in os.walk(job_dir):
                dirs[:] = [d for d in dirs if d != "__pycache__"]
                for f in sorted(fs):
                    if f in ("status.json", "README.md", "job.json"):
                        got = text_ids(_p(here, f))
                        if got:
                            ids = got
                            src = os.path.relpath(_p(here, f), task_dir)
                            break
                if ids:
                    break
        if not ids and os.path.isfile(readme):  # 3. README 里靠近本组标题/id
            multi = len(list(find_jobs(task_dir))) > 1     # 多组期 ⇒ 按行归属，见 ids_near 的 docstring
            for needle in (job.get("id"), job.get("title")):
                got = ids_near(readme, needle or "", line_only=multi)
                if got:
                    ids, src = got, "README（靠近 %s%s）" % (needle, "·同行" if multi else "")
                    break

        if not ids and rel_job in recorded:   # 0. 已经记录在 status.json 里的（最高优先级）
            ids = list(recorded[rel_job]["artwork_ids"])
            src = "status.json（已记录）"

        g = {
            "key": rel,
            "job": os.path.relpath(jobp, task_dir).replace("\\", "/"),
            "id": job.get("id"),
            "title": job.get("title"),
            "images": files,
            "n": len(job.get("files") or []),
            "submit": job.get("submit"),
            "tags_n": len((job.get("tags") or {}).get("recommended") or []) +
                      len((job.get("tags") or {}).get("custom") or []),
            "artwork_ids": list(dict.fromkeys(ids)),
            "urls": ["https://www.pixiv.net/artworks/%s" % x for x in dict.fromkeys(ids)],
            "published_src": src,
        }
        if missing:
            g["missing"] = missing
        groups.append(g)

    # v1 的 task 级 id（status.json 的 artwork_ids）：**只有本期仅一个组**时才敢挂上去
    legacy = list(st.get("_legacy_ids") or [])
    if legacy and len(groups) == 1 and not groups[0]["artwork_ids"]:
        groups[0]["artwork_ids"] = legacy
        groups[0]["urls"] = list(st.get("_legacy_urls") or
                                 ["https://www.pixiv.net/artworks/%s" % x for x in legacy])
        groups[0]["published_src"] = "status.json（task 级 artwork_ids）"

    # 本期别处是否还有已发布证据（task 级 id、其它组的 id、README 文本）
    # ⚠ **不要扫 `status.json` 自己**：它是本函数的输出，扫自己会把上一轮写进去的 task 级 id
    #   当成"证据"再写回去 —— 于是"清掉组里的 id → 下一轮又被挂回"形成自我循环
    #   （2026-10-07 实测：参考作品的 4 个 id 因此把新建的组反复标成 published）。
    any_ids = [x for g in groups for x in g["artwork_ids"]] + legacy
    for f in ("README.md",):
        p = _p(task_dir, f)
        if os.path.isfile(p):
            any_ids += text_ids(p)
    any_ids = list(dict.fromkeys(any_ids))
    # ⚠ 2026-10-11 修：上面这条"本期别处有已发布证据 ⇒ 不敢说 staged"的保守规则，
    #   原来把**已经归属给别的组**的 id 也算成"无法归属的证据" ⇒ 一期多组时，
    #   只要发过其中一组，**其余待发布组会被误标 unknown、从待发布清单里消失**
    #   （实测：tail_utility 发完 g1 后，g2 从 staged 变 unknown）。
    #   注意 only：只有**归属不明**的 id 才该触发 unknown；已归属的不算证据。
    attributed = {i for g in groups for i in g["artwork_ids"]}
    unattributed = [x for x in any_ids if x not in attributed]

    for i, g in enumerate(groups):
        g["label"] = "g%d" % (i + 1)
        if g.get("status") == "unknown":
            continue
        if g["artwork_ids"]:
            g["status"] = "published"
        elif unattributed:
            # 本期有**归属不明**的已发布证据，但归不到这个组 ⇒ 不敢说它 staged
            g["status"] = "unknown"
            g.setdefault("known_gaps", []).append(
                "本期有归属不明的已发布 id（%s）⇒ 本组状态待确认" % ",".join(unattributed)[:60])
        else:
            g["status"] = "staged"
    st["groups"] = groups
    st["artwork_ids"] = list(dict.fromkeys(any_ids))

    # debris：非标准文件统计
    # ⚠ `uploads_job/**/*.log` 是**投稿回执**，属于标准件（STANDARD §2），不算残留。
    debris = {"py": 0, "log": 0, "pycache": 0, "samples": []}
    for here, dirs, files in os.walk(task_dir):
        dirs[:] = [d for d in dirs if d != ".git"]
        for d in list(dirs):
            if d in JUNK_NAMES:
                debris["pycache"] += 1
        for f in files:
            if f.endswith(".py") and not f.startswith("_"):
                debris["py"] += 1
                if len(debris["samples"]) < 5:
                    debris["samples"].append(os.path.relpath(_p(here, f), task_dir))
            if f.endswith(JUNK_SUFFIX) or f.startswith(JUNK_PREFIX):
                rel_f = os.path.relpath(_p(here, f), task_dir).replace("\\", "/")
                if rel_f.startswith(("uploads_job/", ".runtime/")):
                    continue          # 回执与工作台里的日志不算垃圾
                debris["log"] += 1
    st["_debris"] = debris
    return st


def reconcile(task_dir: str, st: dict) -> list:
    """元数据 ↔ 磁盘 对账，返回问题串列表（不改任何东西）。"""
    bad = []
    if st.get("_parse_error"):
        bad.append("status.json 解析失败：%s" % st["_parse_error"])
    if st.get("schema") != SCHEMA:
        bad.append("schema=%s（目标 %d）" % (st.get("schema"), SCHEMA))

    for g in st.get("groups") or []:
        jp = _p(task_dir, g["job"])
        if not os.path.isfile(jp):
            bad.append("组 %s：job.json 不存在（%s）" % (g.get("label"), g.get("job")))
            continue
        if g.get("missing"):
            bad.append("组 %s：缺图 %s" % (g.get("label"), ", ".join(g["missing"])))
        if g.get("status") == "published" and not g.get("artwork_ids"):
            bad.append("组 %s：status=published 但没有 artwork_ids" % g.get("label"))
        if g.get("status") == "staged" and g.get("artwork_ids"):
            bad.append("组 %s：有 artwork_ids 却还是 staged" % g.get("label"))

    for sc in st.get("scenes") or []:
        for im in sc.get("images") or []:
            for a in im.get("artifacts") or []:
                if a.get("path") and not os.path.exists(_p(task_dir, a["path"])):
                    bad.append("%s：artifact 路径不存在（%s）" % (im.get("id"), a["path"]))

    for k in st.get("keep") or []:
        if not any(c in k for c in "*?["):
            if not os.path.exists(_p(task_dir, k)):
                bad.append("keep 指向不存在的路径：%s" % k)

    d = st.get("_debris") or {}
    if d.get("py"):
        bad.append("非标准脚本 %d 个（例：%s）" % (d["py"], ", ".join(d.get("samples", [])[:3])))
    if d.get("log"):
        bad.append("残留日志 %d 个" % d["log"])
    if d.get("pycache"):
        bad.append("__pycache__ %d 个" % d["pycache"])
    return bad


def walk_tasks(root: str) -> list:
    """返回 root 下所有"期目录"（含 job.json 或 status.json 的一级/二级目录）。"""
    out = []
    for name in sorted(os.listdir(root)):
        p = _p(root, name)
        if not os.path.isdir(p) or name.startswith("_"):
            continue
        if any(os.path.isfile(_p(p, f)) for f in ("job.json", "status.json", "README.md")):
            out.append(p)
    return out
