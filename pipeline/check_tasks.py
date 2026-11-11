#!/usr/bin/env python3
"""task 目录标准化校验（默认只读；`--fix` 才搬家）。

## 标准（2026-09-30 用户定）

**任务根**（`task/<名字>/`）
    README.md     这一期干什么、怎么做的、结论与未完成事项
    wf/           本期工作流 JSON（复现路径；没收工作流也留目录并在 README 说明）

**投稿单元**（单投稿任务 = 任务根；多投稿任务 = 任务根下的子目录，如 `p1_*`/`post`/`novel`）
    job.json        上传信息（标题/说明/设定/标签/files/submit）
    status.json     当前状态（design·producing·ready·submitting·published）+ 作品 id + **keep 清单**
    upload/         **只放最终要上传的图**
    description.txt job.json 的 descriptionFile 指向它（可选）
    job.json.log    投稿回执（可选）

**v3 布局（2026-10-06 用户定；唯一出处是任务级 `status.json` 的 `dirs`）**
    uploads_wf/        工作流 JSON（`dirs.wf`）
    uploads_img/       最终要上传的图（`dirs.img`；由每组 job.json 的 `imgDir` 指过去）
    uploads_job/g<N>/  **投稿单元**：job.json / description.txt / job.json.log
    任务根 status.json  只有一份，用 `groups[]` 描述每个组（artwork_ids / status / published_at / url）
校验器一律按 `status.json.dirs` 认这些目录，**不再写死 `upload/`、`wf/`**
（2026-10-13：写死的那半让每个 v3 期吃 3~4 条误报，把真问题淹掉）；
同时会报 `dirs` 与实际目录、`keep` 条目与 `dirs` 键名的不一致。`--fix` 不搬 v3 的任何东西。

`status.json` 的 `keep` 是**这一期自己的保留清单**（用户 2026-10-01 定）：条目为**相对该 status.json
所在目录**的路径，`*.txt` 这类通配与以 `/` 结尾的目录都支持，**优先级高于一切清理白名单** ——
像 `poem_source.md`（原诗存档）这种"这一期特有、删了不可再生"的源件写在这里就永远不会被清理。
`check_tasks.py` 会检查条目：越界（绝对路径 / `..`）报 error，指向不存在的路径报 warn。
`job.json` 在 `design`/`producing` 阶段可以还没有（到 `ready` 之前必须写好）。

单元里 `job.json` 的 `files[].name` / `files[].filename` 写**文件名**即可 ——
`pixiv_upload_bridge.py` 与校验器都按「单元根 → `upload/`」的次序去找。

**发布之后**只留上面这些（外加人做的东西 `ps*/user*/canvas_*/masks*`、`novel/` 与 blender/refs 源件），
其余辅助脚本、中间图、遮罩、放大件都由 `tidy_published.py --standard --apply` 清掉。

## 用法（在 `pipeline/` 下跑；CJK 输出加 `-X utf8`，见根 README 坑 23）

    python -X utf8 check_tasks.py                    # 只读校验（error 决定退出码，warn 只提示）
    python -X utf8 check_tasks.py --fix              # 就地标准化：job.json 提到单元根、图归 upload/、
                                                     #   wf_*.json 收进 wf/、缺 status.json 就建（**不删东西**）
    python -X utf8 check_tasks.py --tasks theme20260926,ink20260928   # 只查某几期
    python -X utf8 check_tasks.py --set-status post published --artwork 150161252 --note "…"
                                                     # 改状态：路径可以是任务目录或单元目录
    python -X utf8 check_tasks.py --json             # 机器可读
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# ⚠ 2026-10-11 修：原来 `from list_staged import LINK, links_near`，但 `list_staged.py` 在 2026-10-06 重写后
#   只剩 `collect()/main()`（实现搬进 `status_lib.py`），于是本脚本 ImportError 跑不起来。
#   现在统一走 `status_lib`（唯一权威），并在这里补一个与它同口径的 `links_near`。
import status_lib as sl  # noqa: E402

LINK = sl.PIXIV_RE


def links_near(where, keys, window=1500):
    """目录（或单个文件）里，与任一 key 相邻 window 字符内的 pixiv 作品链接。

    口径与 `status_lib.from_disk` 第 2 级一致：**只认 `README.md` / `status.json` / `job.json`**，
    不扫 `description.txt`（那是给人读的文案，会引用往期作品的链接 ⇒ 2026-10-07 因此误判过一次）。
    """
    if not keys or not where:
        return [], None
    if os.path.isfile(where):
        files = [where]
    else:
        files = []
        for here, dirs, fs in os.walk(where):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for f in sorted(fs):
                if f in ("README.md", "status.json", "job.json"):
                    files.append(os.path.join(here, f))
    for p in files:
        got = []
        for k in keys:
            got += sl.ids_near(p, k, window)
        if got:
            return list(dict.fromkeys(got)), p
    return [], None


from tidy_published import collect_keep, standard_keep  # noqa: E402  删除白名单的唯一定义处

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
from paths import TASKS_ROOT  # noqa: E402  迁移后：任务目录由 paths.py 解析
import console  # noqa: E402  中文控制台（GBK）里 ✓/✗ 会让脚本崩
console.setup()
TASK_DIR = TASKS_ROOT
SKIP = ("_template",)
IMG_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif")
UNIT_CONF = ("job.json", "status.json", "description.txt", "job.json.log")
STATUSES = ("design", "producing", "ready", "submitting", "published")
STATUS_ZH = {"design": "设计", "producing": "制作", "ready": "待投稿",
             "submitting": "投稿中", "published": "已发布"}
WF_NAME = re.compile(r"^(wf|prompt)[0-9a-z]*[-_].*\.json$", re.I)  # wf_a.json / wf3_x2_43103.json / prompt_shot1_patch.json


def rel(p, base=ROOT):
    return os.path.relpath(p, base).replace(os.sep, "/")


def load_json(p):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        return {"__error__": "%s: %s" % (type(e).__name__, e)}


def job_at(d):
    p = os.path.join(d, "job.json")
    return p if os.path.isfile(p) else None


# ------------------------------------------------ v3 布局（2026-10-06 起）的唯一出处
# v3 把交付物集中到**任务级**：`uploads_img/ uploads_wf/ uploads_job/g<N>/`，布局写在任务级
# `status.json.dirs` 里；投稿单元 = `uploads_job/g<N>/`（job.json + description.txt + job.json.log），
# `status.json` 只有任务级一份、用 `groups[]` 描述每个组。
# ⚠ 2026-10-13：上一轮升级只同步了 `tidy_published.standard_keep()`，校验器仍按旧约定
#   （单元根放 job.json ＋ `<单元>/upload/` ＋ 任务根 `wf/`）判，于是**每个 v3 期都吃 3~4 条误报**
#   （`缺 upload/`、`job.json 不在单元根`、`任务根缺 wf/`、`缺 status.json`），把真问题淹掉。
#   现在布局一律从 `status.json.dirs` 取，别再写死目录名。
V3_JOB_SLOT = "uploads_job"


def task_dirs(task_dir):
    """任务级 `status.json` 声明的目录布局（v3）；没有就返回 `{}`（旧约定）。"""
    st = load_json(os.path.join(task_dir, "status.json")) or {}
    d = st.get("dirs") or {}
    return {k: str(v).strip().strip("/\\") for k, v in d.items() if str(v).strip()}


def status_for_unit(task_dir, unit, job_path):
    """返回 `(status.json 所在目录, status 字典)`：**单元自己的优先**，否则用**覆盖该单元**的任务级那份。

    v3 的 `status.json` 只有任务级一份，单元目录里没有 ⇒ 不能再按 `unit/status.json` 硬找
    （否则 `keep` 检查整段失效，还会误报"缺 status.json"）。
    "覆盖"的判据：任务级 `groups[]` 里有一条的 `job` 正指这个 job.json；没有 `groups[]` 的老 status.json
    视为覆盖本期唯一的单元。
    """
    p = os.path.join(unit, "status.json")
    if os.path.isfile(p):
        return unit, (load_json(p) or {})
    tp = os.path.join(task_dir, "status.json")
    if not os.path.isfile(tp):
        return None, {}
    st = load_json(tp) or {}
    groups = st.get("groups") or []
    if not groups:
        return task_dir, st
    want = rel(job_path, task_dir) if job_path else None
    for g in groups:
        if want and str(g.get("job") or "").replace("\\", "/") == want:
            return task_dir, st
    return None, {}


def img_dir_for(task_dir, unit, job, job_path, dirs):
    """交付图目录（绝对路径，可能不存在）：先问 job.json 点名的成稿**实际解析到哪**
    （与发布桥同口径 `sl.resolve_for_job`，认 `imgDir`），问不到再退回 `dirs.img` 与旧约定 `<单元>/upload`。

    为什么不写死 `<单元>/upload/`：v3 的图在**任务级** `uploads_img/`，由 job.json 的 `imgDir` 指过去。
    """
    job_dir = os.path.dirname(job_path) if job_path else unit
    if job and not job.get("__error__"):
        for f in (job.get("files") or []):
            name = os.path.basename(f.get("name") or f.get("filename") or "")
            if not name:
                continue
            hit = sl.resolve_for_job(job_dir, name, job.get("imgDir"))
            if hit:
                return os.path.dirname(hit)
    for c in ([os.path.join(task_dir, dirs["img"])] if dirs.get("img") else []) + \
             [os.path.join(unit, "upload")]:
        if os.path.isdir(c):
            return c
    return None


def group_entry_for(st, task_dir, job_path):
    """从**任务级** `status.json` 的 `groups[]` 里取出覆盖本单元的那一条（按 `job` 路径匹配）；没有返回 None。

    v3 的组状态就在这儿（`staged`/`published`/…），与 `status_lib.from_disk` 的判据同源。
    """
    if not job_path or not (st or {}).get("groups"):
        return None
    want = rel(job_path, task_dir).replace("\\", "/")
    for g in st["groups"]:
        if str(g.get("job") or "").replace("\\", "/") == want:
            return g
    return None


def keep_problems(st, base, dirs):
    """检查一份 `status.json` 的 `keep` 条目；条目是**相对该 `status.json` 所在目录 `base`** 的路径。

    返回 `[(severity, message)]`：越界=error，指向不存在的路径 / 通配没命中=warn。
    首段若正好是 `dirs` 里的**键**、却与该键声明的目录名不等，就点名提示（实测 `keep: ["ps/"]`
    而 `dirs.ps = "ps_edit"` —— 这种条目**保护不了任何东西**，真目录反而裸奔）。
    """
    out = []
    for e in (st.get("keep") or []):
        sp = str(e).strip().replace("\\", "/")
        if sp.startswith("/") or ".." in sp.split("/"):
            out.append(("error", "status.json 的 keep 条目 `%s` 越界（必须是相对本目录的相对路径）" % e))
            continue
        target = os.path.join(base, sp.rstrip("/"))
        if any(ch in sp for ch in "*?["):          # 通配条目：看有没有匹配到东西
            if not glob.glob(target):
                out.append(("warn", "status.json 的 keep 通配 `%s` 没匹配到任何文件" % e))
        elif not os.path.exists(target):
            head = sp.rstrip("/").split("/")[0]
            hint = ""
            if head in dirs and dirs[head] and dirs[head].split("/")[0] != head:
                hint = "；`dirs.%s` 声明的是 `%s/` —— 是不是把目录名写错了？" % (head, dirs[head])
            out.append(("warn",
                        "status.json 的 keep 条目 `%s` 不存在（写了就该留住，别指向空路径）%s" % (e, hint)))
    return out


def find_units(task_dir):
    """返回 [(单元目录, 现在 job.json 在哪 或 None)]。

    - **v3**（任务级 `status.json` 声明了 `dirs`）：`uploads_job/g<N>/` 自己就是投稿单元
      —— 它装着 job.json／description.txt／job.json.log，图在任务级 `uploads_img/`（`imgDir` 指过去）。
    - 旧约定：一个任务只有一份 job.json → 单元就是**任务根**（`post/`、`upload/` 里的都要提上来）；
      有多份 → 每个 job.json 自己那一层是单元（`post/`、`novel/`、`p1_*`），`upload/` 里的话再往上一层。
    """
    jobs = []
    for here, _dirs, files in os.walk(task_dir):
        if "job.json" in files:
            jobs.append(os.path.join(here, "job.json"))
    jobs.sort()
    if not jobs:
        return [(task_dir, None)]
    dirs = task_dirs(task_dir)
    # v3 槽位名：**以实际存在为准** —— `dirs.job` 本身可能是旧的（实测 lumine 的 dirs.job 写着 `post`，
    # 而 job.json 早已在 `uploads_job/g1/`）；只认 dirs.job 会让 find_units 判错单元、
    # 进而让 `--fix` 把 job.json 搬去错误的位置。
    slots = {V3_JOB_SLOT}
    if dirs.get("job"):
        slots.add(os.path.basename(dirs["job"].rstrip("/")))

    def in_slot(p):
        r = rel(p, task_dir)
        return any(r == s or r.startswith(s + "/") for s in slots)

    if len(jobs) == 1 and not in_slot(os.path.dirname(jobs[0])):
        return [(task_dir, jobs[0])]
    units = []
    for j in jobs:
        parent = os.path.dirname(j)
        if in_slot(parent):                         # v3 槽位：`uploads_job/g<N>/` 自己就是单元
            unit = parent
        elif os.path.basename(parent) == "upload":
            unit = os.path.dirname(parent)
        else:
            unit = parent
        if (unit, j) not in units:
            units.append((unit, j))
    return units


def images_in(d):
    if not os.path.isdir(d):
        return []
    return [f for f in sorted(os.listdir(d)) if os.path.splitext(f)[1].lower() in IMG_EXT]


def unit_dir_for_job(unit, job_path):
    """判据（list_staged.resolve）要的是"单元目录"：job.json 在单元根时就是 unit，
    还在 `upload/` 里时才是它的上一层。**没有 job.json 时必须传 unit**（传 dirname(unit)
    会退到 `task/` 甚至仓库根，兜底扫描会把全仓的作品 id 都收进来）。"""
    return os.path.dirname(job_path) if job_path else unit


def derive_status(unit, job_path, job, task_dir=None):
    """没写 status.json 时按**本期自己的证据**推定（不外借、不做全仓兜底）：

    1. `job.json` 的 `published` 字段（油猴脚本投稿期就是这么回填的）
    2. 期自己的 `id`/`title` 与作品链接**同行或 ±3 行**出现（`list_staged.links_near`；多投稿任务
       还会看任务根 README —— `recovered_*` 的 3 期就是在一张表里列的）
    3. 连 `job.json` 都没有的**手工投稿期**：本期 README 里「已发布」提示与链接同窗出现
    都找不到 → `ready`（图与配置齐、等发布时机）。

    ⚠ **不要**用 `list_staged.resolve()` 来推导新状态：它的"独苗兜底"会把本期目录（乃至整个 `task/`）
    里出现的任何作品链接都算成本期的 —— 2026-10-01 实测待发布的 `duo_bedroom_bondage_20260930`
    因此被写成 20 个作品 id。resolve 仍然用于"哪几期没发"与核对既有状态。
    """
    job = job or {}
    raw = str(job.get("published") or "").strip()
    ids = set(LINK.findall(raw)) or ({raw} if raw.isdigit() else set())
    if ids:
        return "published", sorted(ids)
    keys = [k for k in (job.get("id"), job.get("title")) if k]
    if keys:
        for where in [unit] + ([task_dir] if task_dir and task_dir != unit else []):
            got, _src = links_near(where, keys)
            if got:
                return "published", sorted(got)
    # 本期 README 里「已发布/已投稿」提示与作品链接同窗出现 —— 手工投稿期（无 job.json）只有这条，
    # 油猴期的老 README（`theme20260919`~`theme20260925`）也常常只写了这句话、没把 id/标题写在旁边。
    # 注意这是**单元自己目录内**的判据，不会把别的期或全仓的链接算进来。
    from build_task_index import readme_published_ids
    got, _src = readme_published_ids(unit)
    return ("published", sorted(got)) if got else ("ready", [])


def read_status(unit):
    p = os.path.join(unit, "status.json")
    return load_json(p) if os.path.isfile(p) else None


def write_status(unit, status, artwork_ids=None, note=None, legacy=False, novel=False, gaps=None):
    """写 status.json。`artwork_ids=None` = 沿用原值；传 `[]` = 显式清空（自动推定时必须显式传，
    否则旧的错值会被"沿用"固化下来 —— 2026-10-01 踩过：`duo_bedroom` 的 status.json 被写进 20 个 id）。"""
    p = os.path.join(unit, "status.json")
    old = read_status(unit) or {}
    ids = sorted(set(artwork_ids if artwork_ids is not None else (old.get("artwork_ids") or [])))
    fmt = "https://www.pixiv.net/novel/show.php?id=%s" if novel else "https://www.pixiv.net/artworks/%s"
    doc = dict(old)  # 保留手写的额外字段（known_gaps / published_at …）
    doc.update({
        "schema": 1,
        "status": status,
        "artwork_ids": ids,
        "urls": [fmt % i for i in ids],
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "note": note if note is not None else old.get("note", ""),
    })
    if legacy or old.get("legacy"):
        doc["legacy"] = True
    if gaps:
        doc["known_gaps"] = sorted(set(old.get("known_gaps") or []) | set(gaps))
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    return p


# ---------------------------------------------------------------- 校验

def check_unit(task, unit, job_path, fix, problems, actions):
    tag = rel(unit) if unit != task else rel(task)
    errs = []

    def err(msg):
        errs.append((tag, "error", msg))

    def warn(msg):
        errs.append((tag, "warn", msg))

    # --- job.json：位置与内容
    job = load_json(job_path) if job_path else None
    old_dir = os.path.dirname(job_path) if job_path else None
    dirs = task_dirs(task)                      # v3 布局（{} = 旧约定）
    st_base, st0 = status_for_unit(task, unit, job_path)   # 单元自己的 status.json 优先，否则任务级那份
    known_gaps = [str(g) for g in (st0.get("known_gaps") or [])]
    # "手工投稿期"（油猴脚本之前没有 job.json）：README 里写了已发布+作品链接就算合法
    legacy_now = bool(st0.get("legacy")) or (job_path is None and _readme_says_published(unit))
    if job_path and old_dir != unit:
        warn("job.json 不在单元根（在 %s/）" % rel(old_dir, unit))
        if fix:
            for name in UNIT_CONF:
                src = os.path.join(old_dir, name)
                if os.path.isfile(src) and not os.path.exists(os.path.join(unit, name)):
                    shutil.move(src, os.path.join(unit, name))
                    actions.append("搬 %s/%s → %s/" % (rel(old_dir, unit), name,
                                                       "." if unit == task else os.path.basename(unit)))
            job_path = job_at(unit)
            job = load_json(job_path) if job_path else None
    if job is None and not legacy_now:
        # `design`/`producing` 阶段本来就没有投稿配置（还在构思/出图），不算不合标准；
        # 到了 `ready`（图与配置该齐了）还没有 job.json 才是 error。
        s_now = st0.get("status")
        if s_now in ("design", "producing"):
            warn("还没有 job.json（状态 %s，正常；到 ready 之前要写好）" % STATUS_ZH[s_now])
        else:
            err("缺 job.json（单元里没有投稿配置）")

    # --- status.json（v3 在任务级、由 groups[] 覆盖本单元；见 status_for_unit）
    st = st0 if st_base else None
    if st is None:
        warn("缺 status.json")
        if fix:
            status, ids = derive_status(unit, job_path, job, task)
            legacy = job_path is None and _readme_says_published(unit)
            novel = bool(job) and str(job.get("type") or "") == "novel"
            p = write_status(unit, status, ids, novel=novel, legacy=legacy,
                             note="（check_tasks --fix 建：状态按证据推定，请人工复核）")
            actions.append("建 %s（%s%s）" % (rel(p), STATUS_ZH[status], "·legacy" if legacy else ""))
            st = read_status(unit)
    if st:
        # --fix 建的状态是"按证据推定"的：判据（list_staged）修好之后要能自我纠正
        if fix and str(st.get("note") or "").startswith("（check_tasks --fix 建"):
            new_status, new_ids = derive_status(unit, job_path, job, task)
            if new_status != st.get("status") or sorted(new_ids) != sorted(st.get("artwork_ids") or []):
                p = write_status(unit, new_status, new_ids,
                                 note="（check_tasks --fix 建：状态按证据推定，请人工复核）",
                                 legacy=legacy_now or bool(st.get("legacy")),
                                 novel=bool(job) and str(job.get("type") or "") == "novel")
                actions.append("改 %s（%s → %s）" % (rel(p), st.get("status"), STATUS_ZH[new_status]))
                st = read_status(unit)
        if st.get("__error__"):
            err("status.json 解析失败：%s" % st["__error__"])
        else:
            g_entry = group_entry_for(st, task, job_path)
            if g_entry is not None:
                # v3：**组的**已发布状态由 `status_lib.from_disk` 统一裁定（list_staged / publish /
                # build_task_index 同源）。任务级 status.json 的 `status` 是**期**的状态 ——
                # 多组期里 g5 发了、期还是 `ready`，拿它逐组判"状态没回填"会连报 4 条误报
                # （2026-10-13 实测 loose_pieces_20261013）。
                gs = g_entry.get("status")
                gids = [str(i) for i in (g_entry.get("artwork_ids") or [])]
                lbl = g_entry.get("label") or "?"
                if gs == "published" and not gids:
                    err("组 %s 声明已发布，但没有作品 id" % lbl)
                if gs not in ("published", "unknown") and gids:
                    err("组 %s 状态是 %s，却已经记了作品 id %s —— 状态没回填" % (lbl, gs, gids))
            else:
                s = st.get("status")
                if s is None and st.get("wb"):
                    # p73 起 workbench 只写 `wb` 块、不再写顶层 status：纯投影文件没有期状态是正常的，
                    # 报 error 会让每期「只做过图、还没进 tm 排期」的任务天天飘红
                    warn("没有期状态（只有 workbench 投影 `wb`；要进排期就 status_set --status design/ready）")
                elif s not in STATUSES:
                    err("status.json 的 status=%r 不在 %s 里" % (s, "/".join(STATUSES)))
                ids = [str(i) for i in (st.get("artwork_ids") or [])]
                ev = set(derive_status(unit, job_path, job, task)[1])  # 本期自己的证据（不含全仓兜底）
                if s == "published" and not ids and not ev:
                    err("声明已发布，但 status.json 与 job.json 里都没有作品 id")
                if s and s != "published" and (ids or ev):
                    err("status.json 说 %s，但已有作品 id %s —— 状态没回填"
                        % (STATUS_ZH.get(s, s), sorted(set(ids) | set(ev))))
                if s == "published" and job and not ev and not st.get("legacy"):
                    warn("job.json 里没有 published 字段（status.json 有 id 也行）")
            # `keep`：条目**相对 status.json 自己所在目录**（v3 的在任务根 ⇒ 相对任务根）。
            # v3 的任务级 status.json 由 check_task 统一查一次 —— 否则每个组都会重复报同一条。
            if st_base == unit:
                for lvl, msg in keep_problems(st, st_base or unit, dirs):
                    (err if lvl == "error" else warn)(msg)

    # --- 交付图目录：v3 是任务级 `uploads_img/`（job.json 的 `imgDir` 指过去），旧约定是 `<单元>/upload`
    up = img_dir_for(task, unit, job, job_path, dirs)
    if up is None:
        warn("缺 upload/（也没找到 job.json 的 imgDir 或 status.json.dirs.img 指向的交付目录）")
        if fix and not dirs:
            os.makedirs(os.path.join(unit, "upload"), exist_ok=True)
            actions.append("建 %s/upload/" % tag)
    nonimg = [f for f in sorted(os.listdir(up))
              if os.path.isfile(os.path.join(up, f)) and os.path.splitext(f)[1].lower() not in IMG_EXT] \
        if up and os.path.isdir(up) else []
    if nonimg:
        err("%s 里混了非图片：%s" % (rel(up, task) + "/", ", ".join(nonimg[:6])))
        if fix and not dirs:
            for f in nonimg:
                src = os.path.join(up, f)
                dst = os.path.join(unit, f)
                if not os.path.exists(dst):
                    shutil.move(src, dst)
                    actions.append("搬 upload/%s → %s/" % (f, tag))

    # --- 成稿图归位（**旧约定专用**）：图还躺在旧的 job 目录里（`post/`、单元根）就提进 `upload/`。
    #     v3 的图按设计就在任务级 `uploads_img/`，这里一律不动（否则 --fix 会把交付图搬错地方）。
    #     ⚠ 判据用**规范目标** `<单元>/upload`，不能用 `img_dir_for()` 的解析结果 ——
    #       后者会把"图就躺在 job 目录里"也解析成命中，于是归位提示与 --fix 都失效。
    if job and not job.get("__error__") and not dirs and old_dir and old_dir != os.path.join(unit, "upload"):
        up_legacy = os.path.join(unit, "upload")
        to_move = []
        for f in (job.get("files") or []):
            name = os.path.basename(f.get("name") or f.get("filename") or "")
            if not name:
                continue
            if os.path.isfile(os.path.join(old_dir, name)) and not os.path.isfile(os.path.join(up_legacy, name)):
                to_move.append(name)
        if to_move:
            warn("成稿图不在 upload/（在 %s/）：%s…" % (rel(old_dir, unit) + "/", ", ".join(to_move[:4])))
            if fix:
                os.makedirs(up_legacy, exist_ok=True)
                for n in to_move:
                    shutil.move(os.path.join(old_dir, n), os.path.join(up_legacy, n))
                actions.append("搬 %d 张成稿图 %s/ → %s/upload/"
                               % (len(to_move), rel(old_dir, unit), tag))

    # --- 图是否齐（job.json 点名）
    # ⚠ 2026-10-11 修：原来只查「单元根 → upload/」两处，不认 v3 的标准布局
    #   （图放任务级 `uploads_img/`，job.json 用 `imgDir` 指过去）⇒ 于是对**每一个** v3 期都误报
    #   "点名的图找不到"（连刚投完的 tail_utility/g1 也被报），把真正的问题淹掉了。
    #   现在与发布桥同口径：`status_lib.resolve_for_job(job_dir, name, job.imgDir)`。
    if job and not job.get("__error__"):
        job_dir = os.path.dirname(job_path) if job_path else unit
        missing = []
        for f in (job.get("files") or []):
            name = os.path.basename(f.get("name") or f.get("filename") or "")
            if not name:
                continue
            hit = sl.resolve_for_job(job_dir, name, job.get("imgDir"))
            if not hit:
                missing.append(name)
        if missing:
            msg = "job.json 点名的图找不到：%s" % ", ".join(missing[:6])
            # 成稿图历史上被清掉、本地确实没有的（status.json 里记了 known_gaps）→ 降为提示，
            # 因为这不是"结构没标准化"，而是"缺件"，得靠重新下载或补图来解（见 status.json 的 note）。
            (warn if "finals_missing" in known_gaps else err)(msg)
        # job.json 在单元根、图在 upload/ 时，顺手提示 bridge 已支持（无需改 job.json）
        if job_path and os.path.dirname(job_path) == unit and not images_in(unit):
            pass

    # --- 单元根不该留的裸工作流（--fix 收进 wf/）
    strays = [f for f in sorted(os.listdir(unit))
              if os.path.isfile(os.path.join(unit, f)) and WF_NAME.match(f)]
    if strays:
        warn("裸工作流 JSON 在单元根：%s…（标准是 `wf/`）" % ", ".join(strays[:4]))
        if fix:
            os.makedirs(os.path.join(task, "wf"), exist_ok=True)
            for f in strays:
                dst = os.path.join(task, "wf", f)
                if not os.path.exists(dst):
                    shutil.move(os.path.join(unit, f), dst)
                    actions.append("搬 %s/%s → wf/" % (tag, f))
    return errs


def _readme_says_published(unit):
    p = os.path.join(unit if os.path.isfile(os.path.join(unit, "README.md")) else os.path.dirname(unit),
                     "README.md")
    if not os.path.isfile(p):
        return False
    txt = open(p, encoding="utf-8", errors="replace").read()
    return bool(re.search(r"已发布|已投稿|published", txt, re.I) and LINK.search(txt))


def check_task(task_dir, fix, problems, actions):
    name = os.path.basename(task_dir)
    errs = []
    dirs = task_dirs(task_dir)                  # v3 布局（{} = 旧约定）
    if not os.path.isfile(os.path.join(task_dir, "README.md")):
        errs.append((rel(task_dir), "warn", "任务根缺 README.md（这期的思路/结论没落文件）"))
    # 工作流目录：v3 是任务级 `uploads_wf/`（`dirs.wf` 声明），旧约定是 `wf/`
    wf_cands = [d for d in ("wf", dirs.get("wf"), "uploads_wf") if d]
    if not any(os.path.isdir(os.path.join(task_dir, d)) for d in wf_cands):
        errs.append((rel(task_dir), "warn", "任务根缺 %s/（工作流目录）" % "/".join(sorted(set(wf_cands)))))
        if fix and not dirs:
            os.makedirs(os.path.join(task_dir, "wf"), exist_ok=True)
            actions.append("建 %s/wf/" % rel(task_dir))

    # v3 槽位 = 任务根真有 uploads_* 目录（"这期用了 v3 布局"的硬证据；不能只看 dirs.job，
    # 它本身可能就是旧的 —— 实测 toilet_care 的 dirs.job='post'、lumine 的 dirs.job='post'）。
    v3 = any(os.path.isdir(os.path.join(task_dir, d))
             for d in ("uploads_img", "uploads_wf", V3_JOB_SLOT))
    if v3:
        # `dirs` 是布局的**权威声明**（清理的安全网、发布桥、校验器都读它）⇒ 声明与实际不符必须报。
        # 只查结构化三件（img/job/wf）：`art`/`ps`/`preview` 发布后本来就会被清理，报出来是噪声。
        for k, slotv in (("img", "uploads_img"), ("job", V3_JOB_SLOT), ("wf", "uploads_wf")):
            dv = dirs.get(k)
            if not dv or dv == slotv:
                continue
            if os.path.isdir(os.path.join(task_dir, dv)):
                continue                        # 声明的目录真的在（例如同时留了 `wf/`）⇒ 不算错
            if not os.path.isdir(os.path.join(task_dir, slotv)):
                continue
            extra = ""
            if k == "img":                      # 交付目录错了会让清理的安全网判错，把实际位置一并报出来
                for jp in glob.glob(os.path.join(task_dir, "**", "job.json"), recursive=True):
                    j = load_json(jp) or {}
                    for f in (j.get("files") or []):
                        nm = os.path.basename(f.get("name") or f.get("filename") or "")
                        hit = sl.resolve_for_job(os.path.dirname(jp), nm, j.get("imgDir")) if nm else None
                        if hit:
                            extra = "（成稿实际在 `%s`）" % (rel(os.path.dirname(hit), task_dir) + "/")
                            break
                    if extra:
                        break
            errs.append((rel(task_dir), "warn",
                         "status.json 的 `dirs.%s`＝`%s/` 不存在，实际用的是 `%s/`%s —— 声明错了会让"
                         "清理的安全网/发布桥判错" % (k, dv, slotv, extra)))

    # v3 的任务级 status.json 只有一份、用 groups[] 描述每个组 ⇒ 它的 `keep` 在这里查**一次**
    # （条目相对任务根；放进 check_unit 会按组重复报同一条）。
    tst_path = os.path.join(task_dir, "status.json")
    if os.path.isfile(tst_path):
        tst = load_json(tst_path) or {}
        if tst.get("groups"):
            for lvl, msg in keep_problems(tst, task_dir, dirs):
                errs.append((rel(task_dir), lvl, msg))

    units = find_units(task_dir)
    for unit, job_path in units:
        errs += check_unit(task_dir, unit, job_path, fix, problems, actions)

    # 任务根上的裸工作流（多投稿任务的根不是单元，单独收一遍）
    strays = [f for f in sorted(os.listdir(task_dir))
              if os.path.isfile(os.path.join(task_dir, f)) and WF_NAME.match(f)]
    if strays:
        errs.append((rel(task_dir), "warn",
                     "任务根有裸工作流 JSON：%s…（标准是 `wf/`）" % ", ".join(strays[:4])))
        if fix:
            os.makedirs(os.path.join(task_dir, "wf"), exist_ok=True)
            for f in strays:
                dst = os.path.join(task_dir, "wf", f)
                if not os.path.exists(dst):
                    shutil.move(os.path.join(task_dir, f), dst)
                    actions.append("搬 %s/%s → wf/" % (os.path.basename(task_dir), f))

    # 任务根（非单元、非 wf/）的裸 .py/.log/中间图 → 已发布期属"该清的"，未发布期只提示
    published = any((read_status(u) or {}).get("status") == "published" for u, _ in units)
    if published:
        keep = collect_keep(task_dir, ROOT)
        leftovers = []
        for here, dirs, files in os.walk(task_dir):
            dirs[:] = [d for d in dirs if not _skip_dir(d)]
            for f in files:
                r = os.path.relpath(os.path.join(here, f), task_dir)
                if not standard_keep(r.replace(os.sep, "/"), keep):
                    leftovers.append(r)
        if leftovers:
            errs.append((rel(task_dir), "warn",
                         "已发布期还留着 %d 个标准外的文件（如 %s）→ 跑 `tidy_published.py --standard --dry-run` 看清单"
                         % (len(leftovers), ", ".join(sorted(leftovers)[:3]))))
    return errs


def _skip_dir(d):
    return (d in ("upload", "uploads_img", "uploads_wf", "uploads_job", "wf", "ps", "ps_edit",
                  "user_work", "user_candidates", "novel", "blender", "refs", "final", ".runtime")
            or d.startswith("canvas_") or d.startswith("masks"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fix", action="store_true", help="就地标准化（搬家/建文件，不删内容）")
    ap.add_argument("--tasks", help="只查这些（逗号分隔的子串）")
    ap.add_argument("--json", dest="as_json", action="store_true")
    ap.add_argument("--set-status", nargs=2, metavar=("路径", "状态"),
                    help="改状态：路径是任务目录或单元目录，状态 ∈ %s" % "/".join(STATUSES))
    ap.add_argument("--artwork", action="append", default=[], help="配合 --set-status：作品 id（可多次）")
    ap.add_argument("--note", help="配合 --set-status：一句话说明当前卡在哪/下一步")
    ap.add_argument("--gap", action="append", default=[],
                    help="配合 --set-status：记录一个已知缺口（如 finals_missing），写进 status.json 的 known_gaps，"
                         "校验时相应问题降为提示")
    a = ap.parse_args()

    if a.set_status:
        target, status = a.set_status
        if status not in STATUSES:
            ap.error("状态只能是 %s" % "/".join(STATUSES))
        target = os.path.abspath(os.path.join(ROOT, target)) if not os.path.isabs(target) else target
        if not os.path.isdir(target):
            ap.error("找不到目录 %s" % target)
        p = write_status(target, status, a.artwork or None, note=a.note, gaps=a.gap)
        print("写入 %s：status=%s artwork_ids=%s known_gaps=%s"
              % (rel(p), status, a.artwork or "（沿用原值）", a.gap or "（无）"))
        return 0

    wanted = [s.strip() for s in (a.tasks or "").split(",") if s.strip()]
    problems, actions = [], []
    checked = 0
    for name in sorted(os.listdir(TASK_DIR)):
        d = os.path.join(TASK_DIR, name)
        if not os.path.isdir(d) or name in SKIP:
            continue
        if wanted and not any(w in name for w in wanted):
            continue
        checked += 1
        problems += check_task(d, a.fix, problems, actions)

    if a.fix and actions:
        print("=== --fix 动作 ===")
        for x in actions:
            print("  " + x)
        print()

    errors = [x for x in problems if x[1] == "error"]
    warns = [x for x in problems if x[1] == "warn"]
    if a.as_json:
        print(json.dumps({"checked": checked, "errors": errors, "warnings": warns,
                          "actions": actions}, ensure_ascii=False, indent=2))
        return 1 if errors else 0

    print("=== 校验 %d 个任务：error %d / warn %d ===" % (checked, len(errors), len(warns)))
    for tag, _lvl, msg in errors:
        print("  ✗ %-38s %s" % (tag, msg))
    for tag, _lvl, msg in warns:
        print("  · %-38s %s" % (tag, msg))
    if not problems:
        print("  全部符合标准 ✓")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
