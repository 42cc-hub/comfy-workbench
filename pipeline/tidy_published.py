#!/usr/bin/env python3
"""已发布期次的归档清理：只留「成稿图片 ＋ wf/*.json ＋ README.md ＋ job.json」。

为什么要工具而不是手删：已发布的期有 11 个、1200+ MB，而"哪些是成稿"只有 job.json 知道
（`files[]` 就是投稿清单）。靠通配删一定会误伤（根 README 坑 9 的原始事故）。

保留（白名单，相对期目录）：
  · `README.md`
  · `job.json` 里 `files[].filename` 点名的图（在期目录下按名字找）+ `final/**`
  · `wf/**/*.json`（复现路径：提示词与采样参数都在里面）
  · `upload/job.json`、`upload/description.txt`、`upload/job.json.log`
  · 人做的东西：`ps/**`、`ps_edit/**`、`user_work/**`、`user_candidates/**`、`canvas_*/**`、`masks*/**`
  · 作者源文件：`blender/**/*.blend|*.json|*.py`、`refs/**/*.txt|*.json|*.py`
  · 期目录根的 `*.md|*.txt|*.json|*.py`（几百 KB 的链路脚本/提示词，删了 README 就断链）

其余（candidates / preview / 被取代的 `*_2x.png` / mask 图 / blender 渲染图 / 放大中间件）→ 删。

用法：
    python tidy_published.py --dry-run          # 只打印计划
    python tidy_published.py --apply            # 真删（不可恢复，先用 dry-run 核对）
    python tidy_published.py --dry-run --strict # 连人改稿/源文件也列进删除（默认保留）
    python tidy_published.py --standard --dry-run   # **新标准**（2026-09-30）：只留
                                                # README.md + job.json + status.json +
                                                # description.txt/job.json.log + wf/** + upload/** 的图，
                                                # 外加人做的（ps*/user*/canvas_*/masks*/final）与 novel/、
                                                # blender·refs 源件 —— **辅助脚本与中间件一律列入删除**
    python tidy_published.py --standard --apply
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from datetime import datetime
from fnmatch import fnmatchcase as fnmatch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import console  # noqa: E402  中文控制台（GBK）里 ✓/✗ 会让脚本崩
console.setup()
import list_staged  # noqa: E402  复用它的"已发布"判据，避免两套逻辑漂移

# 旧默认指向已删除的 pixiv 工作区（pixiv_publishing）；改成 task_manage 根，可用 --root 覆盖
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HUMAN_DIRS = ('ps', 'ps_edit', 'user_work', 'user_candidates')
# 期内容/复现路径（不是中间件）：小说形态的 `novel/` 里有 body.txt（作品的正文，`{{IMGN}}` 占位符版）
# 与 make_body.py（从作者原稿生成正文的脚本）—— 删了"还原"就断了，等同作者源文件。
CONTENT_DIRS = ('novel',)
SRC_EXT = ('.blend', '.json', '.py', '.txt')
ROOT_TEXT_EXT = ('.md', '.txt', '.json', '.py')
IMG_EXT = ('.png', '.jpg', '.jpeg', '.webp')


def keep_matches(rel: str, keep) -> bool:
    """`rel`（相对**任务目录**、`/` 分隔）是否命中 `status.json` 的 `keep` 条目。

    条目语义（`collect_keep` 已把它们解析成相对任务目录）：
      · 普通路径 = 精确匹配；`*.txt` 之类 = `fnmatch` 通配
      · 以 `/` 结尾 = 整个目录（含其下所有文件）
    """
    for pat in keep:
        if pat.endswith('/'):
            if rel == pat.rstrip('/') or rel.startswith(pat):
                return True
        elif fnmatch(rel, pat):
            return True
    return False


def collect_keep(period: str, root: str):
    """把任务目录下**每个** `status.json` 的 `keep` 解析成"相对任务目录"的条目。

    条目本身写在 `status.json` 里、是**相对该 status.json 所在目录**的路径（用户 2026-10-01 定）：
    每期自己的源件（如 `poem_source.md`）不必挤进通用白名单，写在这儿就永远不会被清理。
    越界条目（绝对路径、`..`）在这里忽略，由 `check_tasks.py` 报出来。
    """
    out = []
    for here, _dirs, files in os.walk(period):
        if 'status.json' not in files:
            continue
        try:
            with open(os.path.join(here, 'status.json'), encoding='utf-8') as fh:
                st = json.load(fh)
        except Exception:
            continue
        unit_rel = os.path.relpath(here, period).replace(os.sep, '/')
        prefix = '' if unit_rel == '.' else unit_rel + '/'
        for e in (st.get('keep') or []):
            s = str(e).strip().replace('\\', '/').lstrip('./')
            if not s or s.startswith('/') or '..' in s.split('/'):
                continue
            out.append(prefix + s)
    return out


def standard_keep(rel: str, keep=()) -> bool:
    """新标准（2026-09-30 用户定）下"发布后该留的东西"。rel 用 `/` 分隔、相对任务目录。

    `check_tasks.py` 也 import 这一份，保证"校验"与"清理"用同一条判据。
    `keep` = `collect_keep()` 的结果，**优先级最高**（本期源件永远优先于清理规则）。

    ⚠ 只接受**任务目录内的相对路径**：`\\` 会归一成 `/`；绝对路径、`..`、空串直接抛
    ValueError —— 因为 False 在这套语义里等于"标准外、可删"，静默返回 False 会让白名单失效
    （2026-11-12 peer 拿 `G:\\…\\publish\\g1\\tags_evidence.json` 调，5 条全 False，差点误判）。
    """
    rel = str(rel).replace("\\", "/")
    if (not rel or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel)
            or any(part == ".." for part in rel.split("/"))):
        raise ValueError("standard_keep 只接受任务目录内的相对路径（别传绝对路径）：%r" % rel)
    if keep_matches(rel, keep):
        return True
    parts = rel.split('/')
    # `.runtime/` 是 **agent 工作台**（scratch/cache/logs/trash），不属于项目空间 ⇒ 清理一律不碰。
    # 里面的东西（含 trash）由显式的 GC 处理，不是"发布后归档"的事。
    # 不排除的话，第二次 --apply 会把 trash 再往 trash 里搬，审计也会把 trash 内容报成危险命中
    # （2026-10-06 实测到）。
    if parts[0] == '.runtime':
        return True
    name = parts[-1]
    dirs = parts[:-1]
    ext = os.path.splitext(name)[1].lower()
    if name in ('README.md', 'job.json', 'status.json', 'description.txt', 'job.json.log',
                'status.json.bak', 'tags_evidence.json'):
        # `status.json.bak` = 升级 v3 时留的原文件备份（1-2 KB），是那次 schema 变更的安全网，留。
        # `tags_evidence.json` = `tm.py tags probe --task/--group` 落的定名证据（谁/何时/计数/样例），
        # 2026-11-12 起新产物；不白名单的话第一次 `tidy --apply` 就会把它当标准外文件删掉。
        return True
    # ⚠ 必须看**所有**目录层级，不能只看第一段：多投稿任务的成稿在 `p1_*/upload/`、`post/upload/`、
    #   `novel/upload/` 里（2026-10-01 dry-run 实测：只判第一段会把 recovered 的 34 MB 成稿列进删除）。
    # `ps/`、`ps_edit/`、`canvas_*/`、`masks*/`（人的 PS 手改稿与画布蒙版）**2026-10-01 起也清**
    # —— 用户明示"这些也可以清理"；`user_work/`、`user_candidates/`、`final/`、`novel/` 仍保留。
    #
    # 2026-10-06 增设：新标准的 `uploads_img/ uploads_wf/ uploads_job/` 与 `references/ evidence/`
    # **必须一并保留** —— 否则会把刚发布的期的交付图当成"标准外文件"删掉（实测隐患，未等出事就先修）。
    # 2026-10-24 增设：`uploads_img_png_src/` = `to_jpeg.py`（README §⑦-c）挪走的 PNG 原件，
    # 与 `uploads_img/` 同级的第二份成片源，**不按中间件删**。
    if any(p in ('upload', 'uploads_img', 'uploads_img_png_src', 'uploads_wf', 'uploads_job', 'wf',
                 'references', 'evidence',
                 'user_work', 'user_candidates', 'novel', 'final')
           for p in dirs):
        return True
    if 'blender' in dirs and ext in SRC_EXT:
        return True
    if 'refs' in dirs and ext in SRC_EXT:
        return True
    # 任务根/单元根的**笔记类文档**留：它们是"结论落在文件里"的那部分（`CLEANUP.md`、`HANDOVER_original.md`、
    # `PROMPT_STYLE_GUIDE.md`、`COMPOSITION_REVIEW.md`…），而不是中间件。脚本/JSON/日志/图照删。
    if not dirs and ext in ('.md', '.txt'):
        return True
    return False



def declared_img_dirs(period: str):
    """该期"成稿图像目录"的候选**目录名**：以 `status.json.dirs.img` 为准（期根与各单元都读），
    再回退到经典 `upload` 与新约定 `uploads_img`。

    为什么必须读 `status.json` 而不是写死 `upload`（2026-10-13 修）：
    原来这段安全网只认字面的 `upload/`，而 2026-10-06 起成稿改放 `uploads_img/`（`dirs.img` 声明），
    于是它误判"成稿不在交付目录" ⇒ 把全期**所有同名副本**都保护起来
    （实测：`art/final_prelock/**` 8 张**被取代的旧放大版**因此赖着不走，`check_tasks.py` 报 warn）。
    交付目录是每期自己声明的事实，判据就该从 `status.json` 取 —— 不再随约定变更而漂移。
    """
    names = []
    for here, _dirs, files in os.walk(period):
        if 'status.json' not in files:
            continue
        try:
            with open(os.path.join(here, 'status.json'), encoding='utf-8') as fh:
                st = json.load(fh)
        except Exception:
            continue
        img = str(((st.get('dirs') or {}).get('img') or '')).strip().strip('/\\')
        if img and img not in names:
            names.append(img)
    for d in ('upload', 'uploads_img'):          # status.json 没声明（手工期）时的兜底
        if d not in names:
            names.append(d)
    return names


def periods_and_finals(root):
    """返回 [(任务目录, {成稿文件名}, job.json 路径)]，只含已发布的期。**同一期只出现一次**（成稿名取并集）。

    清理的**作用域是任务目录**（`task/<期>/`，多投稿任务的 3 个单元会去重成一次处理，
    这样任务根的辅助脚本也清得到）；成稿图按"单元根 → 单元/upload/"找（2026-09-30 标准化后
    job.json 在单元根、图在 `upload/`，`post/`、`novel/` 这些单元也一样）。
    2026-10-06：`uploads_job/g{n}/` 改造后，期根不再有 job.json，同一期会同时命中"有 job 的循环"
    与"手工期的循环" ⇒ 这里直接按 period 合并，调用方不必再去重。
    """
    out = []
    task_root = os.path.join(root, 'task')
    # 已发布判据：**只认 status.json**（2026-10-06 起）。老的 `list_staged.resolve()` 已被删除
    # —— 它靠"往上层找邻近链接"猜，被 description.txt 里引用往期作品的链接骗到过。
    # 先一次性建索引（别在循环里逐 job 重扫全库：31×32 次全树 walk 会慢到不可用）。
    published_jobs = {}
    try:
        import status_lib as sl
        for t in sl.walk_tasks(task_root):
            for g in sl.from_disk(t, sl.load(t))['groups']:
                if g.get('artwork_ids'):
                    # ⚠ 键必须是**相对 task/**：`g['job']` 是相对**期目录**的，
                    #   直接比会全部落空（2026-10-06 实测：只处理到 3 期就是这么来的）。
                    key = '%s/%s' % (os.path.basename(t), g.get('job', '').replace('\\', '/'))
                    published_jobs[key] = g['artwork_ids']
    except Exception as e:
        print('⚠ 读 status.json 失败（%s），本轮不清理任何期' % e)
        return []
    for here, _dirs, files in os.walk(root):
        if 'job.json' not in files:
            continue
        import json
        try:
            j = json.load(open(os.path.join(here, 'job.json'), encoding='utf-8'))
        except Exception:
            continue
        rel_job = os.path.relpath(os.path.join(here, 'job.json'), task_root).replace('\\', '/')
        if rel_job not in published_jobs:
            continue                                    # 未发布：不动
        rel = os.path.relpath(here, task_root)
        period = os.path.join(task_root, rel.split(os.sep)[0]) \
            if not rel.startswith('..') else here
        finals = {f.get('filename') for f in (j.get('files') or []) if f.get('filename')}
        out.append((period, finals, os.path.join(here, 'job.json')))
    # 没有 job.json 的**手工投稿期**（`theme20260913`/`theme20260916`，油猴脚本之前投的）：
    # 只看 `status.json` 声明 published。成稿按 `upload/` 全留（standard_keep 已经保证），
    # 所以这里不需要 job.json 也能正确清理候选图/脚本/手改稿。
    for here, _dirs, files in os.walk(root):
        if 'status.json' not in files or 'job.json' in files:
            continue
        import json
        try:
            st = json.load(open(os.path.join(here, 'status.json'), encoding='utf-8'))
        except Exception:
            continue
        if st.get('status') != 'published':
            continue
        rel = os.path.relpath(here, task_root)
        if rel.startswith('..'):
            continue
        out.append((os.path.join(task_root, rel.split(os.sep)[0]), set(), None))
    # 按 period 合并（成稿名取并集，job.json 路径留第一个非空的）
    merged = {}
    for period, finals, jobp in out:
        p = os.path.normpath(period)
        if p not in merged:
            merged[p] = [set(finals), jobp]
        else:
            merged[p][0] |= set(finals)
            if merged[p][1] is None:
                merged[p][1] = jobp
    return [(p, v[0], v[1]) for p, v in merged.items()]


def keep_or_delete(period, rel, finals, strict, keep=()):
    top = rel.split(os.sep)[0]
    name = os.path.basename(rel)
    ext = os.path.splitext(name)[1].lower()
    if keep_matches(rel.replace(os.sep, '/'), keep):   # status.json 的 keep：优先级最高
        return True
    if rel == 'README.md' or name == 'README.md' and os.sep not in rel:
        return True
    if name in ('job.json', 'description.txt', 'job.json.log', 'status.json'):
        return True
    if top == 'upload' and name in finals:          # 成稿图片：只认 upload/ 里同名的那份
        return True
    if 'upload' in rel.split(os.sep) and name in finals:   # 单元的 upload/（`post/upload/`、`novel/upload/`）
        return True
    if top == 'final':                              # 导出的成品集（skill 里点名的"永不删"目录）
        return True
    if top == 'wf' and ext == '.json':
        return True
    if not strict:
        if top in HUMAN_DIRS or top in CONTENT_DIRS or top.startswith('canvas_') or top.startswith('masks'):
            return True
        if top == 'blender' and ext in SRC_EXT:
            return True
        if top == 'refs' and ext in SRC_EXT:
            return True
        if os.sep not in rel and ext in ROOT_TEXT_EXT:
            return True
    return False


DANGER_TOP = ("uploads_img", "uploads_img_png_src", "uploads_wf", "uploads_job", "upload", "wf",
              "references", "evidence", "user_work", "user_candidates", "final", "novel",
              ".runtime")
DANGER_NAMES = ("README.md", "job.json", "status.json", "description.txt", "job.json.log",
                "status.json.bak")


def audit(root):
    """清理前审计：① 待删文件按顶层目录归类；② 危险类别是否被误命中；
    ③ **可还原性**——每期删除后是否仍留有 `job.json` 点名的全部交付图。

    删 1 GB 之前先跑这个，比只看 dry-run 的 top-6 可靠（README「归档指标」里的告诫）。"""
    from collections import defaultdict
    by_top = defaultdict(lambda: [0, 0])
    hits, rows, bad = [], [], 0
    seen = set()
    for period, finals, _jobp in sorted(periods_and_finals(root)):
        if period in seen:
            continue
        seen.add(period)
        kp = collect_keep(period, root)
        kept = set()
        for here, _dirs, files in os.walk(period):
            for f in files:
                fp = os.path.join(here, f)
                rel = os.path.relpath(fp, period).replace("\\", "/")
                if standard_keep(rel, kp):
                    if f in finals:
                        kept.add(f)
                    continue
                top = rel.split("/")[0]
                by_top[top][0] += 1
                by_top[top][1] += os.path.getsize(fp)
                if top in DANGER_TOP or f in DANGER_NAMES:
                    hits.append("%s :: %s" % (os.path.relpath(period, root), rel))
        ok = (kept == set(finals)) if finals else True
        if not ok:
            bad += 1
        rows.append((os.path.relpath(period, root), len(finals), len(kept), ok))

    print("=== 待删文件按顶层目录（全部）===")
    for top, (n, b) in sorted(by_top.items(), key=lambda kv: -kv[1][1]):
        print("  %-28s %4d 个  %8.1f MB" % (top, n, b / 1e6))
    tot = sum(v[1] for v in by_top.values())
    print("  合计 %.1f MB / %d 个" % (tot / 1e6, sum(v[0] for v in by_top.values())))
    print("\n=== 危险类别命中（应为空）===")
    print("  ✓ 无" if not hits else "\n".join("  ✗ " + h for h in hits[:40]))
    print("\n=== 可还原性：每期交付图是否全留 ===")
    for rel, nf, nk, ok in sorted(rows):
        print("  %-42s 交付 %2s → 留 %2d  %s" % (rel, nf or "-", nk, "OK" if ok else "✗ 缺失"))
    print("\n结论：%s" % ("可以清理：危险类别 0 命中，全部期交付图全留 ✓" if not hits and bad == 0
                        else "⚠ 有问题，先别清"))
    return 0 if (not hits and bad == 0) else 2


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', default=ROOT)
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--apply', action='store_true')
    ap.add_argument('--strict', action='store_true', help='连人改稿/作者源文件也删（默认保留）')
    ap.add_argument('--standard', action='store_true',
                    help='按 2026-09-30 新标准清理：只留 README/job.json/status.json/wf/upload 的图'
                         '＋人改稿/novel/blender·refs 源件，辅助脚本与中间件一律删')
    ap.add_argument('--only', help='只处理路径里含这些子串的期（逗号分隔，例如 feeding_play,toilet_care）')
    ap.add_argument('--hard', action='store_true',
                    help='真删（旧行为）。默认是**移进 <期>/.runtime/trash/<日期>_tidy/**，可反悔**')
    ap.add_argument('--audit', action='store_true',
                    help='清理前审计（只读）：待删文件归类 + 危险类别命中 + 可还原性检查')
    a = ap.parse_args()
    if a.audit:
        return audit(a.root)
    if not (a.dry_run or a.apply):
        ap.error('要么 --dry-run，要么 --apply')

    total_keep = total_del = 0.0
    trash_tag = datetime.now().strftime('%Y%m%d_%H%M%S') + '_tidy'
    wanted = [s for s in (a.only or '').split(',') if s.strip()]
    seen_periods = set()
    for period, finals, jobp in sorted(periods_and_finals(a.root)):
        if wanted and not any(w.strip() in period for w in wanted):
            continue
        # 同一期可能有不止一个 job.json（例：toilet_care 的插画 post/job.json 与小说 novel/job.json）
        # 两个都指向同期目录，合并成一次处理，避免互相把对方要留的东西删掉。
        if period in seen_periods:
            continue
        seen_periods.add(period)
        keep_pats = collect_keep(period, a.root)   # ⚠ 别叫 keep：下面 keep/dele 是"留下来的文件"清单
        if keep_pats:
            print('        keep（status.json，优先级最高）: %s' % ', '.join(keep_pats))
        # 安全网（坑 9 那一类事故）：job.json 点名的成稿若**不在它该在的交付目录**里，就在全期里找同名
        # 文件，找到的**一律保留**，并在报告里点名——防止"最后一次副本躺在 candidates/ 里被一起删掉"。
        # 交付目录由 `status.json.dirs.img` 决定（期根与各单元），见 `declared_img_dirs()`。
        img_dirs = declared_img_dirs(period)

        def in_delivery_dir(n):
            for d in img_dirs:
                if os.path.exists(os.path.join(period, d, n)):
                    return True
                for here2, _dd, _ff in os.walk(period):
                    if os.path.basename(here2) == d:      # 别在 `upload/` 里再找一层 `upload/`
                        continue
                    if os.path.exists(os.path.join(here2, d, n)):
                        return True
            return False

        rescued = {}
        for n in sorted(finals):
            if in_delivery_dir(n):
                continue
            for here, _dirs, files in os.walk(period):
                if n in files:
                    rescued[os.path.join(here, n)] = n
        if rescued:
            print('  ⚠ %s：成稿不在交付目录（%s）里，改从别处保留 %s'
                  % (os.path.relpath(period, a.root), '/'.join(img_dirs), sorted(rescued.values())))
        keep, dele = [], []
        for here, _dirs, files in os.walk(period):
            for f in files:
                fp = os.path.join(here, f)
                rel = os.path.relpath(fp, period)
                keepit = fp in rescued or (
                    standard_keep(rel.replace(os.sep, '/'), keep_pats) if a.standard
                    else keep_or_delete(period, rel, finals, a.strict, keep_pats))
                (keep if keepit else dele).append((rel, os.path.getsize(fp)))
        ks = sum(s for _r, s in keep) / 1e6
        ds = sum(s for _r, s in dele) / 1e6
        total_keep += ks
        total_del += ds
        print('%-42s 留 %6.1f MB / %3d 个   删 %7.1f MB / %3d 个'
              % (os.path.relpath(period, a.root), ks, len(keep), ds, len(dele)))
        if a.dry_run:
            for r, s in sorted(dele, key=lambda t: -t[1])[:6]:
                print('        删 → %-52s %7.2f MB' % (r, s / 1e6))
            for r, s in sorted(keep, key=lambda t: -t[1])[:4]:
                print('        留 → %-52s %7.2f MB' % (r, s / 1e6))
        if a.apply:
            log_path = os.path.join(a.root, 'cleanup_log_%s.txt' % datetime.now().strftime('%Y%m%d'))
            with open(log_path, 'a', encoding='utf-8', newline='\n') as lf:
                lf.write('## %s  (%d 个 / %.1f MB)\n'
                         % (os.path.relpath(period, a.root), len(dele), ds))
                for r, s in sorted(dele):
                    lf.write('   %-72s %9d\n' % (r, s))
            for r, _s in dele:
                fp = os.path.join(period, r)
                try:
                    if a.hard:
                        os.remove(fp)
                    else:
                        # 2026-10-06 起默认**移进 `.runtime/trash/`**（可反悔），不再直接 os.remove。
                        # `--hard` 保留旧行为（真删）。trash 按 `<日期>_tidy` 分目录，保持相对结构。
                        dst = os.path.join(period, '.runtime', 'trash', trash_tag, r)
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        if os.path.exists(dst):
                            os.remove(dst)
                        shutil.move(fp, dst)
                except OSError as e:
                    print('   删除失败', fp, e)
            for here, dirs, _files in os.walk(period, topdown=False):
                # 标准结构目录清空后也要留着（否则下一轮校验报"缺目录"）
                if not os.listdir(here) and here != period \
                        and os.path.basename(here) not in ('upload', 'uploads_img', 'uploads_wf',
                                                           'uploads_job', 'wf', 'references',
                                                           'evidence', '.runtime'):
                    os.rmdir(here)

    print('\n合计：留 %.1f MB，删 %.1f MB（%s）'
          % (total_keep, total_del, '已执行' if a.apply else 'DRY-RUN，未删任何东西'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
