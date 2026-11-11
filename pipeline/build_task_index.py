#!/usr/bin/env python3
"""扫描 `task/*/` 生成期清单 `task_index.json` —— 清单不进 README，README 只留框架说明。

每期只读**标准化文件**，不读人写的散文：

  - `**/job.json` → 投稿配置：`id` / `title` / `type` / 张数 / `submit` / 点名的图是否都在
  - `README.md`   → 标题行（`readme_headline`）＋"已发布"证据链接
  - 子目录名      → 缺口标记（`no_readme` / `missing_upload_files` …）

"已发布还是待发"**不另写一套判据**，直接复用 `list_staged.py` 的 `resolve()`（三层：
`job.json` 的 `published` 字段 → 同行/邻近行配对 → 一期一目录的独苗兜底）。
没有 `job.json` 的期（油猴脚本之前手动投的 `theme20260913/16`）改看 README 里
"已发布提示 + 作品链接"同窗（±2 行）出现，仍找不到就是 `unknown`。

用法（在 `pipeline/` 下跑；CJK 输出建议加 `-X utf8`，见根 README 坑 23）：

    python -X utf8 build_task_index.py            # 重新生成 ../task_index.json
    python -X utf8 build_task_index.py --check    # 只校验清单是否最新（收尾体检，过期退出码 1）
    python -X utf8 build_task_index.py --md       # 打印给人看的 markdown 表（不写文件）
    python -X utf8 build_task_index.py --print    # 打印 JSON（不写文件）

`generated_at` 每次都会变，`--check` 按内容比对时忽略它 —— 时间戳只用来回答"清单多久没更新"。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# ⚠ 2026-10-11 修：原来 `from list_staged import LINK, resolve`，但 `list_staged.py` 已在 2026-10-06 重写成
#   "只读 status.json.groups[]"的薄壳（实现搬进 `status_lib.py`），于是这里 ImportError、索引一直没再生成。
#   现在**直接复用唯一权威实现 `status_lib`**：`sl.from_disk()` 就是"磁盘 → groups/已发布 id"的那套判据，
#   与 `list_staged.py` / `publish.py` 同源，不再有第二套口径。
import status_lib as sl  # noqa: E402

LINK = sl.PIXIV_RE   # 旧代码用它扫 README 里的作品链接（同一个正则，捕获组就是作品 id）

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INDEX = os.path.join(ROOT, "task_index.json")
from paths import TASKS_ROOT  # noqa: E402  迁移后：任务目录由 paths.py 解析
TASK_DIR = TASKS_ROOT
SCHEMA = 1

THEME = re.compile(r"^theme(\d{8})$")
DATE8 = re.compile(r"(\d{8})")
DATE4 = re.compile(r"(\d{4})$")
PUB_HINT = re.compile(r"已发布|已投稿|投稿済|published", re.I)
KIND_ORDER = {"theme": 0, "other": 1, "template": 2}
# 合法**期**状态词（status_lib.STATUSES + 历史在用的 submitting）；`active` 这类迁移前旧值不在其中
PERIOD_STATUSES = set(getattr(sl, "STATUSES", []) or []) | {"submitting"}


def _fallback_status(period_dir: str, jobs: list) -> str:
    """没声明/声明非法时的兜底链，与 `tm.py scan_local` 保持同一套：task.json.status → 有组 ready，否则 producing。"""
    tj = os.path.join(period_dir, "task.json")
    tj_status = ""
    if os.path.isfile(tj):
        tj_status = str((read_json(tj, {}) or {}).get("status") or "")
    if tj_status in PERIOD_STATUSES:
        return tj_status
    return "ready" if jobs else "producing"


def rel(p: str) -> str:
    return os.path.relpath(p, ROOT).replace(os.sep, "/")


def read_lines(p: str) -> list[str]:
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()
    except OSError:
        return []


def read_json(p: str, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def text_files(where: str, depth: int = 1):
    """where 下 depth 层内的 .md/.txt/.json（够读期目录顶层的 README 与文案）。"""
    base = where.rstrip(os.sep).count(os.sep)
    for here, dirs, files in os.walk(where):
        if here.count(os.sep) - base >= depth:
            dirs[:] = []
        for f in files:
            if f.lower().endswith((".md", ".txt", ".json")):
                yield os.path.join(here, f)


def readme_published_ids(period_dir: str):
    """无 job.json 的期：README 里"已发布"提示与作品链接同窗出现才算（避免抓到参考图链接）。"""
    found, src = [], None
    for p in sorted(text_files(period_dir, 1)):
        lines = read_lines(p)
        for i, line in enumerate(lines):
            window = "\n".join(lines[max(0, i - 2):i + 3])
            if PUB_HINT.search(window) and LINK.search(window):
                for one in LINK.findall(window):
                    if one not in found:
                        found.append(one)
                src = src or p
    return found, src


def url_for(art_id: str, raw: str) -> str:
    if "novel" in raw:
        return "https://www.pixiv.net/novel/show.php?id=%s" % art_id
    return "https://www.pixiv.net/artworks/%s" % art_id


def scan_period(period_dir: str) -> dict:
    name = os.path.basename(period_dir)
    theme = THEME.match(name)
    kind = "template" if name.startswith("_") else ("theme" if theme else "other")
    d8, d4 = DATE8.search(name), DATE4.search(name)

    entry = {
        "dir": rel(period_dir),
        "name": name,
        "kind": kind,
        "date": ("%s-%s-%s" % (d8.group(1)[:4], d8.group(1)[4:6], d8.group(1)[6:])) if d8 else None,
        "date_partial": None if d8 else (("%s-%s" % (d4.group(1)[:2], d4.group(1)[2:])) if d4 else None),
        "subdirs": sorted(d for d in os.listdir(period_dir)
                          if os.path.isdir(os.path.join(period_dir, d))),
        "readme": None,
        "readme_headline": None,
        "jobs": [],
        "status": None,
        "evidence": None,
        "artwork_ids": [],
        "artworks": [],
        "flags": [],
    }

    rp = os.path.join(period_dir, "README.md")
    if os.path.isfile(rp):
        entry["readme"] = rel(rp)
        lines = read_lines(rp)
        entry["readme_headline"] = (lines[0].lstrip("# ").strip() or None) if lines else None
    else:
        entry["flags"].append("no_readme")

    job_paths = []
    for here, _dirs, files in os.walk(period_dir):
        if "job.json" in files:
            job_paths.append(os.path.join(here, "job.json"))
    job_paths.sort(key=rel)

    # 本期状态：**唯一权威**是 status_lib（status.json.groups[] + 磁盘对账），与 list_staged/publish 同源
    try:
        st_lib = sl.from_disk(period_dir, sl.load(period_dir))
    except Exception as e:
        st_lib = {"groups": [], "status": None, "artwork_ids": [], "keep": [],
                  "_error": "%s: %s" % (type(e).__name__, e)}
        entry["flags"].append("status_scan_failed")
    groups_by_key = {}
    for g in st_lib.get("groups") or []:
        groups_by_key[(g.get("key") or ".").replace("\\", "/")] = g

    urls = {}  # 作品 id -> URL（id 与 URL 必须成对，不能各排各的）
    for p in job_paths:
        jobdir = os.path.dirname(p)
        try:
            with open(p, encoding="utf-8") as f:
                j = json.load(f)
        except Exception as e:  # 坏 json 是缺口，记录但不中断整轮
            entry["jobs"].append({"path": rel(p), "error": "%s: %s" % (type(e).__name__, e)})
            entry["flags"].append("bad_job_json")
            continue
        files = j.get("files") or []
        rel_dir = os.path.relpath(jobdir, period_dir).replace("\\", "/")
        g = groups_by_key.get(rel_dir) or {}
        # 图是否存在：优先用 status_lib 的判据（与发布桥同一口径，认 upload/ 与 uploads_img/ 和 imgDir），
        # 拿不到组信息时退回旧的存在性检查
        missing = sorted(g.get("missing") or []) if g else sorted(
            f.get("filename") for f in files
            if f.get("filename")
            and not os.path.exists(os.path.join(jobdir, f["filename"]))
            and not os.path.exists(os.path.join(jobdir, "upload", f["filename"]))
        )
        ids = sl.extract_ids(j.get("published"))
        src = "job.json:published" if ids else ""
        raw = str(j.get("published") or "")
        st_ids = [str(i) for i in (g.get("artwork_ids") or [])]
        st_urls = list(g.get("urls") or [])
        entry["jobs"].append({
            "path": rel(p),
            "id": j.get("id"),
            "title": j.get("title"),
            "type": j.get("type") or "illust",
            "images": len(files),
            "submit": bool(j.get("submit")),
            "declared_status": g.get("status") or st_lib.get("status"),
            "status_file": rel(os.path.join(period_dir, "status.json"))
            if os.path.isfile(os.path.join(period_dir, "status.json")) else None,
            "keep": list(st_lib.get("keep") or []),
            "published_ids": sorted(set(ids) | set(st_ids)),
            "published_evidence": src or g.get("published_src"),
            "published_urls": st_urls + [url_for(i, raw) for i in sorted(ids) if i not in st_ids],
            "files_missing": missing,
        })
        urls.update({i: url_for(i, raw) for i in sorted(ids)})
        for u, i in zip(st_urls, st_ids):
            urls[i] = u
        if missing:
            entry["flags"].append("missing_upload_files")

    if kind == "template":
        entry["status"] = "template"
    elif entry["jobs"]:
        pending = [x for x in entry["jobs"] if not x.get("published_ids")]
        done = [x for x in entry["jobs"] if x.get("published_ids")]
        entry["status"] = "ready" if pending else "published"
        # 期自己声明的**任务级**状态优先（2026-10-13 用户定：没全部发完就保持 `ready`，
        # 全投完由 `publish.py record` 改成 `published`）。
        # 两套词表要分清：`staged` 是**组**状态，不该当作**期**状态 —— 部分发布的期
        # 之前被记成 staged，既不是合法期状态、又让人误以为"全发完了"。
        # 2026-11-10 再修：期级兜底也改回 `ready`（没声明的待投期以前给的是 `staged`，
        # 与 `tm.py list` 的期状态词表对不上；summary 的 staged 计数从此恒为 0，留给组级用）。
        # 读**原始文件**的 status（status_lib.normalize 缺省会填 "design"，那会假报"声明了设计阶段"）
        _raw = read_json(os.path.join(period_dir, "status.json"), {}) or {}
        declared = str(_raw.get("status") or "") if isinstance(_raw, dict) else ""
        if declared and declared not in PERIOD_STATUSES:
            if "legacy_status" not in entry["flags"]:
                entry["flags"].append("legacy_status")
        if pending and declared in PERIOD_STATUSES and declared != "published":
            entry["status"] = declared
        if pending and done:
            entry["flags"].append("partially_published")
        entry["evidence"] = (done or pending)[0].get("published_evidence")
        # 声明状态与证据不一致时不在这里判死：交给 `check_tasks.py` 报（它会指到具体哪个单元）
        entry["declared"] = [x.get("declared_status") for x in entry["jobs"]]
    else:
        entry["flags"].append("no_job_json")   # 结构事实：这个单元还没有 job.json（设计阶段 / 手工投稿期）
        # 有 status.json 就以它为准（设计阶段的期、手工投稿期都在这一类）—— 同样走 status_lib
        stp = os.path.join(period_dir, "status.json")
        # ⚠ 读**原始文件**的 status，别用 st_lib：status_lib.normalize 在缺省时会填 "design"，
        #   那是它自己的默认值，不是"这一期声明了设计阶段"（2026-11-10 实测：11 期无 status 字段的
        #   期被渲染成 design，与 tm.py 的 producing/ready 又分叉了）。
        raw_st = read_json(stp, {}) or {}
        raw_status = str(raw_st.get("status") or "") if isinstance(raw_st, dict) else ""
        if os.path.isfile(stp):
            # ⚠ 词表校验（2026-11-10）：status.json 里可能有迁移前的 legacy 值（实测 "active"）。
            #   不在合法词表里就走与 tm.py scan_local 同一套兜底链，并记 `legacy_status` 供回填工具识别。
            if raw_status in PERIOD_STATUSES:
                entry["status"] = raw_status
                entry["declared"] = [raw_status]
            else:
                if raw_status:
                    entry["flags"].append("legacy_status")
                # 没声明/无效声明：先看 README 有没有已发布证据（手工投稿期），否则走兜底链
                ids, src = readme_published_ids(period_dir)
                if ids and not entry["jobs"]:
                    entry["status"] = "published"
                    entry["evidence"] = rel(src) if src else None
                    urls.update({i: url_for(i, "artworks") for i in sorted(ids)})
                else:
                    entry["status"] = _fallback_status(period_dir, entry["jobs"])
            entry["evidence"] = entry["evidence"] or rel(stp)
            urls.update({str(i): url_for(str(i), "artworks")
                         for i in (st_lib.get("artwork_ids") or [])})
        else:
            ids, src = readme_published_ids(period_dir)
            if ids:
                entry["status"] = "published"
                entry["evidence"] = rel(src) if src else None
                urls.update({i: url_for(i, "artworks") for i in sorted(ids)})
            else:
                entry["status"] = "unknown"

    entry["artwork_ids"] = sorted(urls)
    entry["artworks"] = [{"id": i, "url": urls[i]} for i in entry["artwork_ids"]]
    entry["flags"] = list(dict.fromkeys(entry["flags"]))  # 去重且保持出现顺序
    return entry


def sort_key(p: dict):
    """按 形态 → 月日 → 名字 排。月日取 4 位，所以 `xiaogong_locker0929`（缺年份）也落在 09-29 该在的位置。"""
    full, part = p.get("date"), p.get("date_partial")
    if full:
        monthday = full[5:7] + full[8:10]
    elif part:
        monthday = part.replace("-", "")
    else:
        monthday = "9999"
    return (KIND_ORDER.get(p["kind"], 9), monthday, p["name"])


def build(root: str = ROOT) -> dict:
    periods = []
    if os.path.isdir(TASK_DIR):
        for name in sorted(os.listdir(TASK_DIR)):
            d = os.path.join(TASK_DIR, name)
            if os.path.isdir(d):
                periods.append(scan_period(d))
    periods.sort(key=sort_key)

    def count(cond):
        return sum(1 for p in periods if cond(p))

    summary = {
        "periods": len(periods),
        "published": count(lambda p: p["status"] == "published"),
        "ready": count(lambda p: p["status"] == "ready"),          # 待投稿（含"发了一半、状态保持 ready"）
        "staged": count(lambda p: p["status"] == "staged"),
        "design": count(lambda p: p["status"] == "design"),
        "producing": count(lambda p: p["status"] == "producing"),
        "unknown": count(lambda p: p["status"] == "unknown"),
        "partially_published": count(lambda p: "partially_published" in p["flags"]),
        "no_readme": count(lambda p: "no_readme" in p["flags"]),
        "no_job_json": count(lambda p: "no_job_json" in p["flags"]),
    }
    return {
        "schema": SCHEMA,
        "generated_by": "pipeline/build_task_index.py",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "scan_root": rel(TASK_DIR),
        "note": "机器生成，勿手改；'已发布'判据与 list_staged.py 同源，--check 可校验是否最新",
        "summary": summary,
        "periods": periods,
    }


def dump(index: dict) -> str:
    return json.dumps(index, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


def strip_volatile(index: dict) -> dict:
    return {k: v for k, v in index.items() if k != "generated_at"}


def print_md(index: dict) -> None:
    print("| 期 | 形态 | 标题 | 张数 | 状态 | 作品 | 缺口 |")
    print("|---|---|---|---|---|---|---|")
    for p in index["periods"]:
        if p["kind"] == "template":
            continue
        title = " / ".join(x.get("title") or "(无标题)" for x in p["jobs"]) or "—"
        images = str(sum(x.get("images", 0) for x in p["jobs"])) if p["jobs"] else "—"
        state = {"published": "已发布", "staged": "待发布", "design": "设计",
                 "producing": "制作", "submitting": "投稿中", "ready": "待投稿",
                 "unknown": "未知"}.get(p["status"], p["status"])
        arts = " ".join("[%s](%s)" % (x["id"], x["url"]) for x in p["artworks"]) or "—"
        flags = ", ".join(p["flags"]) or ""
        print("| `%s` | %s | %s | %s | %s | %s | %s |"
              % (p["name"], p["kind"], title, images, state, arts, flags))
    s = index["summary"]
    print("\n共 %d 期：已发布 %d / 待投稿 %d / 待发布 %d / 设计 %d / 制作 %d / 未知 %d；缺 README %d 期%s"
          % (s["periods"], s["published"], s.get("ready", 0), s["staged"], s["design"], s["producing"],
             s["unknown"], s["no_readme"],
             "，其中 %d 期是部分发布" % s["partially_published"] if s["partially_published"] else ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只校验 task_index.json 是否最新，过期退出码 1")
    ap.add_argument("--md", action="store_true", help="打印 markdown 表（不写文件）")
    ap.add_argument("--print", dest="do_print", action="store_true", help="打印 JSON（不写文件）")
    a = ap.parse_args()

    fresh = build()
    if a.md:
        print_md(fresh)
        return 0
    if a.do_print:
        sys.stdout.write(dump(fresh))
        return 0

    if a.check:
        if not os.path.isfile(INDEX):
            print("task_index.json 不存在 —— 跑一次 `python -X utf8 build_task_index.py`")
            return 1
        try:
            with open(INDEX, encoding="utf-8") as f:
                disk = json.load(f)
        except Exception as e:
            print("task_index.json 读不出来（%s）——重新生成" % e)
            return 1
        if strip_volatile(disk) == strip_volatile(fresh):
            s = fresh["summary"]
            print("task_index.json 已是最新（%d 期：已发布 %d / 待投稿 %d / 待发布 %d / 设计 %d / 制作 %d / 未知 %d）"
                  % (s["periods"], s["published"], s.get("ready", 0), s["staged"], s["design"],
                     s["producing"], s["unknown"]))
            return 0
        print("task_index.json 与磁盘不一致 —— 重新生成")
        for key in ("summary", "periods"):
            if disk.get(key) != fresh.get(key):
                print("  差异在 `%s`" % key)
        return 1

    with open(INDEX, "w", encoding="utf-8", newline="\n") as f:
        f.write(dump(fresh))
    s = fresh["summary"]
    print("写出 %s：%d 期（已发布 %d / 待投稿 %d / 待发布 %d / 设计 %d / 制作 %d / 未知 %d；缺 README %d、无 job.json %d）"
          % (rel(INDEX), s["periods"], s["published"], s.get("ready", 0), s["staged"], s["design"],
             s["producing"], s["unknown"], s["no_readme"], s["no_job_json"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
