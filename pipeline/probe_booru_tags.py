#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""probe_booru_tags.py -- "先查字典再出图"：量一组 tag 在 booru 里的真实用量。

为什么要有它：提示词里的 tag **只有 booru 真的收录才会生效**；写错写法（`back to back` 应为
`back-to-back`、`prone` 应为 `on stomach`、`kiss on cheek` 应为 `cheek kiss`）模型只当成散文，
构图就会"**看起来对、其实是靠猜**"。本脚本把"这个词存不存在、多少人用过"变成一组数字。

  python probe_booru_tags.py back-to-back singing "microphone stand" halo
  python probe_booru_tags.py --file tags.txt
  python probe_booru_tags.py --alias back-to-back=back to back   # 同时量两种写法，便于取舍

数据源（2026-10-16 实测）：`safebooru.org` 的 dapi 可用；danbooru / safebooru.donmai.us 403、
gelbooru 401、rule34 需要 key。只走 Python urllib（走系统代理），不要用 curl / Invoke-WebRequest。

输出：每行 `tag  数量  实际命中的 canonical 名`。数量 0 表示**没收录，别指望它生效**。
"""
import argparse
import re
import sys
import time
import urllib.parse
import urllib.request

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "https://safebooru.org/index.php?page=dapi&s=tag&q=index&"
ROW = re.compile(r'count="(\d+)" name="([^"]*)"')


def probe(tag, sleep=0.15):
    """-> (count, canonical)。dapi 的 name= 是**精确匹配**，而 canonical 名用下划线
    （`open_mouth` / `from_below` / `bound_wrists`），所以空格写法要先试一次、0 再换下划线试一次。"""
    def once(t):
        url = BASE + urllib.parse.urlencode({"name": t})
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:                       # 代理时有时无：重试一次再下结论
            time.sleep(1.0)
            try:
                with urllib.request.urlopen(url, timeout=30) as r:
                    return r.read().decode("utf-8", "replace")
            except Exception as e2:
                return "ERR %s" % e2
        finally:
            time.sleep(sleep)

    for cand in dict.fromkeys([tag, tag.replace(" ", "_")]):
        xml = once(cand)
        if xml.startswith("ERR"):
            return None, xml
        rows = [(int(c), n) for c, n in ROW.findall(xml)]
        if rows:
            c, n = max(rows)
            return c, n
    return 0, ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tags", nargs="*")
    ap.add_argument("--file", help="每行一个 tag（# 开头忽略）")
    ap.add_argument("--alias", nargs="*", default=[],
                    help='形如 "主写法=另一种写法"，两种都量')
    ap.add_argument("--min", type=int, default=1, help="低于这个数量就标红（默认 >=1 才算收录）")
    a = ap.parse_args()

    items = list(a.tags)
    if a.file:
        with open(a.file, encoding="utf-8-sig") as f:
            items += [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
    alias_of = {}
    for pair in a.alias:
        if "=" in pair:
            k, v = pair.split("=", 1)
            alias_of.setdefault(k, []).append(v)
            items.append(v)

    seen = set()
    bad = 0
    for t in items:
        if t in seen:
            continue
        seen.add(t)
        n, canon = probe(t)
        if n is None:
            print("%-38s %10s  %s" % (t, "-", canon))
            continue
        flag = "" if n >= a.min else "   <-- 没收录/太少，别指望生效"
        note = "" if canon == t else "   (canonical: %s)" % canon
        print("%-38s %10d%s%s" % (t, n, note, flag))
        if n < a.min:
            bad += 1
    if alias_of:
        print("\n-- 同一事物的多种写法，按数量取 --")
        for k, alts in alias_of.items():
            print("  %s:" % k)
            for t in [k] + alts:
                n, canon = probe(t)
                print("    %-34s %10s" % (t, n))
    print("\n%d 个 tag 里 %d 个达不到 --min=%d" % (len(seen), bad, a.min))


if __name__ == "__main__":
    main()
