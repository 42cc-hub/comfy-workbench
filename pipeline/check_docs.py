"""Integrity check for this framework tree: encoding, BOMs, dead references.

Run it after every cleanup pass (root README 「收尾与固化」 §6).  It is deliberately
conservative: a checker that cries wolf gets ignored, so anything it cannot decide is
skipped and counted, never reported as a failure.

usage:
    python check_docs.py [--root <pixiv_publishing>] [--also <extra root>]...

Exit code 1 when a real problem is found.

What it checks
--------------
1. every text file decodes as UTF-8, with no U+FFFD and no mojibake signature
2. BOM policy: `.ps1` files REQUIRE a UTF-8 BOM (Windows PowerShell 5.1 reads a
   BOM-less .ps1 as ANSI/GBK and corrupts every Chinese literal -- root README 坑 11);
   everything else, in particular the workflow JSON that node parses, must NOT have one
3. markdown backtick-quoted paths actually resolve
4. a file/size summary

How paths are resolved
----------------------
Docs reference files from several different vantage points -- the file's own directory,
the tree root, a given period directory, or outside this tree entirely (skills, model
weights, the prompt plugin).  Resolution therefore tries all of: the .md's directory,
the root, the root's parent, `pipeline/`, `task/`, every `task/theme*`, and every
`--also` root.  `EXTRA_ROOTS` below lists the external ones that exist on this host;
they are added automatically so a bare `python check_docs.py` gives a clean run.

Deliberate exemptions (documented false positives, not holes)
-------------------------------------------------------------
* mojibake signature characters are expected on a line that also says 乱码 -- that is
  this repo documenting what to grep for.  This file itself is exempt for the same
  reason (it holds the pattern).
* a `\\r` that looks like a Windows path component (`\\references`) is not corruption;
  only a standalone `\\r` outside backticks is.
* references on a line that also says 已删除 / 已作废 / 已废弃 / 已撤 / 已移除 / 已清理 / 通用化 are
  describing files that were intentionally removed.
* a token containing a variable marker (`%LOCALAPPDATA%`, `$env:USERPROFILE`) is an
  environment path, not a file in this tree -- it can never resolve here.
* `task/theme20260913/HANDOVER_original.md` carries an explicit historical-archive
  warning and points at a directory layout that no longer exists.
* `output_deleted_names.md` is by construction a list of names of files that were
  deleted in the 2026-09-25 `output/` incident -- asking whether those paths resolve
  is a category error, so the file is exempt for the same reason as this one.
* `cleanup_log_<date>.md` is the same category: it is the **deletion manifest** written by
  `tidy_published.py --apply`, so every path in it is gone by construction (2026-10-13).
* a dead path that `tidy_published.standard_keep()` says is **not** kept (2026-10-13): those are
  exactly the intermediates the archive rule deletes after publish (`ps/`, `canvas_*`, `preview/`,
  `art/work/`, `.runtime/scratch/` …). A period README keeps narrating them, so their absence is
  expected; only paths under the **kept** set (`uploads_img/`, `uploads_wf/`, `uploads_job/`,
  `references/`, `evidence/`, `README.md`, `job.json`, …) are reported when missing.
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# 死引用的**归档豁免**复用清理白名单的唯一出处（2026-10-13 加）：
# 发布后按「归档指标」被清掉的中间件（`ps/`、`canvas_*`、`preview/`、`art/work/`、`.runtime/scratch/` …）
# 在期 README 的叙述里必然留下"已不存在的路径"，那是**预期行为**，不是死引用。
from tidy_published import standard_keep  # noqa: E402

# 清理日志**按构造就是被删文件的名字清单** —— 问它里面的路径存不存在是范畴错误（与 output_deleted_names.md 同理）。
DELETION_LOG = re.compile(r"cleanup_log_\d+\.md$", re.I)

TEXT_EXT = (".md", ".json", ".py", ".mjs", ".txt")
NEEDS_BOM = (".ps1",)

# Characters produced when UTF-8 Chinese/Japanese bytes are decoded as GBK.
MOJIBAKE = re.compile(
    "鈥|锛|銆|鏄|浣|鐨|涓|鍜|瀹|鐩|鏂|鏍|鍥|缁|鎴|鍙|绗|鏃|鏈|缂|閫|鐜|鎬|缃|鈧|鍏|鍑|鍦|鎵|鍚|鐗|瑙|鐐|鍒|绔"
)
EXEMPT_LINE = re.compile("乱码|已删除|已作废|已废弃|已撤|已移除|已清理|通用化|不要重新引入")
EXEMPT_FILES = ("handover_original.md", "check_docs.py", "output_deleted_names.md",
                "design_task_structure.md")   # 设计草案：示例路径是示意图，不是可解析的引用（2026-10-13）
HISTORICAL = os.path.join("task", "theme20260913")

EXTRA_ROOTS = (
    os.path.expanduser("~/.dsh"),
    os.path.expanduser("~/.dsh/skills"),
    # 稿件会以 `references/prompt_writing.md` 这种"skill 内相对路径"引用，锚在这里才解析得到
    os.path.expanduser("~/.dsh/skills/comfyui-image-generation"),
    r"G:\ComfyUI_new\models\loras",
    r"G:\ComfyUI_new\custom_nodes\comfyui_PromptManage",
    # 文档会引用 ComfyUI 自己的源码（如 comfy/samplers.py）来解释采样器行为
    r"G:\ComfyUI_new",
    # img2img / inpaint 源图放这里，稿件记录会引用 dsh_edit/<name>.png
    r"G:\ComfyUI_new\input",
)

PATH_TOKEN = re.compile(r"`([^`\n]{3,90})`")
PLACEHOLDER = re.compile(r"[{}<>$%]|\.\.|HERE|YYYYMMDD|a\.\.d|_\.png")
PROSE = re.compile(r"\s/\s")  # "rope / hemp / jute" is prose, not a path
PATH_CHAR = re.compile(r"[A-Za-z0-9_.\\/]")


def looks_like_path(s: str) -> bool:
    if s.startswith(("http://", "https://")) or "*" in s or PROSE.search(s):
        return False
    if PLACEHOLDER.search(s) or len(s) > 80:
        return False
    if re.search(r"\.(md|json|py|ps1|mjs|txt|png|jpe?g|safetensors|pth)$", s, re.I):
        return bool(re.search(r"[\\/]", s))
    return s.endswith("/") and "/" in s.rstrip("/")


def literal_cr(line: str):
    """Yield column numbers of `\\r` that are corruption rather than a path component."""
    for m in re.finditer(r"\\r", line):
        prev = line[m.start() - 1] if m.start() else ""
        nxt = line[m.end()] if m.end() < len(line) else ""
        if prev == "`" or nxt == "`":
            continue
        if PATH_CHAR.match(prev or " ") and re.match(r"[A-Za-z0-9_]", nxt or ""):
            continue  # e.g. `...\references\prompt_writing.md`
        yield m.start()


def mojibake_hits(line: str) -> int:
    """这一行算不算乱码。

    单看"出现特征字"会误报：`绗缝` 的 `绗` 是合法简体字，2026-10-01 实测在
    `puffy_binding20260925` 的 5 行正常中文里连续触发（每行只有 1 个特征字、占比 <10%）。
    真乱码的统计特征完全不同 —— 整行密布特征字。所以：**只有 1 种特征字、≤2 次、
    且占该行汉字比例 <25% 时不算乱码**；其余照报。
    """
    hits = MOJIBAKE.findall(line)
    if not hits:
        return 0
    cjk = sum(1 for c in line if "\u4e00" <= c <= "\u9fff")
    if len(set(hits)) == 1 and len(hits) <= 2 and (cjk == 0 or len(hits) / cjk < 0.25):
        return 0
    return len(hits)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--also", action="append", default=[], help="extra root to resolve paths against")
    args = ap.parse_args()
    root = os.path.abspath(args.root)

    bases = [
        root,
        os.path.dirname(root),
        # 工作区根（`G:\ComfyUI_new`）：文档里写 `output/把尿.txt`、`input/dsh_edit/…` 这种相对形式时
        # 指的就是它下面的目录（作者的 output/ 与 ComfyUI 的 input/），不加这一级会把**存在**的文件
        # 误报成死引用（2026-09-27 实测：`output/把尿.txt` 被报死引用）。
        os.path.dirname(os.path.dirname(root)),
        os.path.join(root, "pipeline"),
        os.path.join(root, "task"),
    ]
    task_dir = os.path.join(root, "task")
    if os.path.isdir(task_dir):
        bases += [os.path.join(task_dir, d) for d in os.listdir(task_dir)
                  if os.path.isdir(os.path.join(task_dir, d))]
    for extra in list(EXTRA_ROOTS) + args.also:
        if os.path.isdir(extra):
            bases.append(os.path.abspath(extra))

    problems: list[str] = []
    skipped = 0

    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, root)
            low = fn.lower()
            raw = open(path, "rb").read()
            has_bom = raw[:3] == b"\xef\xbb\xbf"

            if low.endswith(NEEDS_BOM):
                if not has_bom:
                    problems.append(f"missing BOM (PS 5.1 would read it as GBK): {rel}")
                try:
                    raw.decode("utf-8-sig")
                except UnicodeDecodeError as exc:
                    problems.append(f"not valid UTF-8: {rel} ({exc})")
                continue

            if not low.endswith(TEXT_EXT):
                continue

            if has_bom:
                problems.append(f"unexpected BOM: {rel}")
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                problems.append(f"not valid UTF-8: {rel} ({exc})")
                continue
            if "\ufffd" in text:
                problems.append(f"U+FFFD replacement char: {rel}")

            self_exempt = low in EXEMPT_FILES
            for lineno, line in enumerate(text.splitlines(), 1):
                if mojibake_hits(line):
                    if self_exempt or EXEMPT_LINE.search(line):
                        skipped += 1
                    else:
                        problems.append(f"mojibake signature: {rel}:{lineno}")
                if low.endswith(".md") and not self_exempt and not DELETION_LOG.search(low):
                    if next(literal_cr(line), None) is not None:
                        problems.append(f"literal backslash-r: {rel}:{lineno}")

            if not low.endswith(".md") or self_exempt or HISTORICAL in rel \
                    or DELETION_LOG.search(low):
                continue

            lines = text.splitlines()
            for token in PATH_TOKEN.findall(text):
                s = token.strip()
                if not looks_like_path(s):
                    continue
                # "列目录"的写法（`uploads_img/ uploads_wf/ uploads_job/`、`references/ evidence/`）
                # 是**一个反引号里塞了多个目录名**，不是路径 —— 2026-10-13 加，之前它们稳定误报 4 条。
                if " " in s and s.count("/") >= 2:
                    skipped += 1
                    continue
                owner = next((l for l in lines if f"`{token}`" in l), "")
                if EXEMPT_LINE.search(owner):
                    skipped += 1
                    continue
                # 绝对路径（`G:\...` / `\\server\...`）直接按原样判存在 —— 原先一律当相对路径拼，
                # 于是 `G:\ComfyUI_new\output\把尿.txt` 这种**确实存在**的引用被误报成死引用。
                if re.match(r"^[A-Za-z]:[\\/]", s) or s.startswith("\\\\"):
                    if not os.path.exists(s):
                        problems.append(f"dead reference: {rel} -> {s}")
                    continue
                norm = s.replace("\\", "/")
                # ⚠ 只剥**前缀** `./`，不能用 `lstrip("./")` —— 那是字符集剥离，会把 `.runtime/...`
                #   的前导点一起吃掉、变成 `runtime/...`，于是**每一条 `.runtime/**` 引用都被误报成死引用**
                #   （2026-10-13 修：实测多期 README 与 STANDARD.md 都在吃这条假阳性）。
                while norm.startswith("./"):
                    norm = norm[2:]
                tries = [os.path.normpath(os.path.join(dirpath, norm))]
                tries += [os.path.normpath(os.path.join(b, norm)) for b in bases]
                if not any(os.path.exists(c) for c in tries):
                    # 归档豁免：`standard_keep()` 为假 ⇒ 这是"标准外/发布后可清理"的路径，
                    # 它不存在是归档清理的**预期结果**（期 README 会一直引用它，作为过程叙述）。
                    # 为真（`uploads_img/`、`uploads_wf/`、`references/`、`README.md` …）才算真死引用。
                    if standard_keep(norm):
                        problems.append(f"dead reference: {rel} -> {s}")
                    else:
                        skipped += 1

    print("=== problems ===" if problems else "=== clean: no problems found ===")
    for p in problems:
        print("  " + p)
    if skipped:
        print(f"\n({skipped} deliberate exemptions skipped -- see module docstring)")

    total = 0
    total_bytes = 0
    per_top: dict[str, list[int]] = {}
    for dirpath, _d, filenames in os.walk(root):
        for fn in filenames:
            path = os.path.join(dirpath, fn)
            size = os.path.getsize(path)
            total += 1
            total_bytes += size
            top = os.path.relpath(dirpath, root).split(os.sep)[0]
            acc = per_top.setdefault(top, [0, 0])
            acc[0] += 1
            acc[1] += size

    print("\n=== tree ===")
    for top in sorted(per_top):
        n, b = per_top[top]
        print(f"  {top:20} {n:4} files  {b / 1048576:7.2f} MB")
    print(f"  {'TOTAL':20} {total:4} files  {total_bytes / 1048576:7.2f} MB")

    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
