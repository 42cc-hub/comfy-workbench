#!/usr/bin/env python3
"""`status.json` 的**唯一参数化写入口**（2026-10-13 建，用户要求）。

为什么要有它：在此之前，任务级 `status.json` 的 `note/phase/known_gaps/log` 是
**agent 在一次性脚本里手工拼好值**再调 `status_lib.save()` 的 —— 写入器规范，但**值没经过任何校验**
（字段名写错、超长、编码问题、状态/作品 id 自相矛盾都可能溜进去）。
这个脚本把"改哪些值"变成**命令行参数**，先校验、再写、写完**读回复核**，不合规就**不写**。

用法（在 `pipeline/` 下跑，CJK 输出加 `-X utf8`）：

    python -X utf8 status_set.py task/<期> --status ready --phase "出图完成" \\
        --note "一句话：现在卡在哪／下一步" --gap "某个已知缺口" --log "2026-10-13 做了什么"
    python -X utf8 status_set.py task/<期> --artwork 150860549 --status published   # 只有全部组都发了才允许
    python -X utf8 status_set.py task/<期> --note "改这句" --dry-run               # 只看差异不写

校验（任何一条不过 → 退出码 1、**不动文件**）：
  · `--status` 必须是任务级状态之一（`design/producing/ready/submitting/published/dropped`）；
  · **`published` 只允许在本期所有组都已发布时使用**（部分发布 → 状态保持 `ready`，用户 2026-10-13 定），
    且必须有作品 id；反过来，给了 `--artwork` 却不写 `published` 会被拒（防"状态没回填"）；
  · 文本字段：不许含控制字符 / U+FFFD（乱码特征），`note` ≤ 2000 字，`gap`/`log` 逐条去重；
  · 写完**读回复核**：JSON 可解析、`schema` 未变、无 BOM、文件以换行结尾。
"""
import argparse
import io
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import status_lib as sl  # noqa: E402
from check_docs import MOJIBAKE as MOJI   # 乱码特征**只留一份定义**（check_docs 自带豁免；
                                          # 在别处照抄一遍会被它自己报 mojibake —— 2026-10-13 实测）

TASK_STATUSES = ["design", "producing", "ready", "submitting", "published", "dropped"]
CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def bad_text(s, field, limit=None):
    """返回拒绝原因，或 None。"""
    if s is None:
        return None
    if "\ufffd" in s:
        return "%s 含 U+FFFD（编码坏了）" % field
    if MOJI.search(s):
        return "%s 含乱码特征字（UTF-8 被当 GBK 读过）" % field
    if CTRL.search(s):
        return "%s 含控制字符" % field
    if limit and len(s) > limit:
        return "%s 超过 %d 字（现 %d）" % (field, limit, len(s))
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("task", help="期目录（task/<名字>）")
    ap.add_argument("--status")
    ap.add_argument("--phase")
    ap.add_argument("--note")
    ap.add_argument("--log", action="append", default=[], help="追加一条 log（可多次）")
    ap.add_argument("--gap", action="append", default=[], help="追加一条 known_gaps（可多次）")
    ap.add_argument("--artwork", action="append", default=[], help="作品 id（可多次）")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    task = a.task if os.path.isabs(a.task) else os.path.join(os.path.dirname(HERE), a.task)
    task = os.path.abspath(task)
    if not os.path.isfile(os.path.join(task, "status.json")):
        print("不是期目录（没有 status.json）：%s（相对路径按工作区根解析，写法如 task/<名字>）" % task)
        return 1
    st = sl.load(task)
    old = json.loads(json.dumps(st))
    problems = []

    for f in (a.phase, a.note):
        p = bad_text(f, "--phase/--note", 2000)
        if p:
            problems.append(p)
    for f in a.log + a.gap:
        p = bad_text(f, "--log/--gap", 500)
        if p:
            problems.append(p)
    if a.status and a.status not in TASK_STATUSES:
        problems.append("--status 只能是 %s" % "/".join(TASK_STATUSES))
    ids = [str(i) for i in a.artwork]
    for i in ids:
        if not i.isdigit():
            problems.append("--artwork 必须是纯数字 id：%r" % i)

    groups = st.get("groups") or []
    all_pub = bool(groups) and all(g.get("status") == "published" for g in groups)
    new_status = a.status or st.get("status")
    existing_ids = [str(i) for i in (st.get("artwork_ids") or [])]
    merged_ids = sorted(set(existing_ids) | set(ids)) or existing_ids

    if new_status == "published" and groups and not all_pub:
        done = [g.get("label") for g in groups if g.get("status") == "published"]
        problems.append("本期 %d 组只发了 %d 组（%s）⇒ 状态**必须保持 ready**，不能写 published"
                        % (len(groups), len(done), ",".join(done) or "无"))
    if ids and new_status != "published":
        # 单组期：直接把 id 写进任务级也允许，但那样状态就该是 published
        if len(groups) <= 1:
            problems.append("给了 --artwork 却没写 --status published —— 状态没回填（或用 publish.py record）")
    if new_status == "published" and not merged_ids:
        problems.append("状态写 published 但没有任何作品 id")

    if problems:
        print("拒绝写入（%d 条）：" % len(problems))
        for p in problems:
            print("  ✗ " + p)
        return 1

    if a.status:
        st["status"] = a.status
    if a.phase is not None:
        st["phase"] = a.phase
    if a.note is not None:
        st["note"] = a.note
    if a.log:
        st["log"] = (st.get("log") or []) + [{"at": time.strftime("%Y-%m-%d"), "what": x} for x in a.log]
    if a.gap:
        gaps = list(st.get("known_gaps") or [])
        for g in a.gap:
            if g not in gaps:
                gaps.append(g)
        st["known_gaps"] = gaps
    if ids:
        st["artwork_ids"] = merged_ids

    changed = [k for k in set(old) | set(st) if old.get(k) != st.get(k)]
    if not changed:
        print("没有任何改动（参数与现状相同）")
        return 0
    print("将改动：%s" % ", ".join(sorted(changed)))
    if a.dry_run:
        for k in sorted(changed):
            print("  · %s\n      旧：%s\n      新：%s" % (k, str(old.get(k))[:160], str(st.get(k))[:160]))
        print("（--dry-run，未写）")
        return 0

    p = sl.save(task, st)                       # 唯一实现：自带 status.json.bak
    raw = io.open(p, "rb").read()
    back = json.loads(raw.decode("utf-8"))
    checks = [
        (not raw.startswith(b"\xef\xbb\xbf"), "无 BOM"),
        (back.get("schema") == old.get("schema"), "schema 未变"),
        (back.get("status") == st.get("status"), "status 落盘一致"),
        (back.get("note") == st.get("note"), "note 落盘一致"),
        (bool(back.get("groups")) == bool(groups), "groups 未丢"),
        (raw.rstrip(b"\n").endswith(b"}"), "以 } 结尾（应是 LF 换行）"),
    ]
    bad = [name for ok, name in checks if not ok]
    try:
        shown = os.path.relpath(p).replace("\\", "/")
    except ValueError:
        shown = str(p).replace("\\", "/")      # 跨盘（CWD 在 G:、任务在 F:）时 relpath 抛 ValueError
    print("写入 %s" % shown)
    print("读回复核：%s" % ("全部通过 ✓" if not bad else "✗ " + ", ".join(bad)))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
