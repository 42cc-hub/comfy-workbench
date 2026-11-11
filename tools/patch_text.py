#!/usr/bin/env python
"""通用补丁器：按 JSON 规格给文件做**带断言的文本替换**。

背景：agent_work/scripts 里出现过 20 多个形状完全一样的补丁脚本
（读文件 → assert count → replace → 写回 → 打印一行），差别只有
「文件 / old 文本 / new 文本」。这个工具把那类脚本收成一个命令。

规格（放在 agent_work/requests/ 下，文件名 `*.patch.json`）：

    {
      "name": "record-status",
      "note": "为什么改",
      "edits": [
        {"file": "G:\\task_manage\\tm.py",
         "find": "            write_json_file(finals_path(...), fin)",
         "replace": "...新文本...",
         "count": 1,          # 期望出现次数，默认 1
         "required": true}    # false 表示"文件里没有就跳过"（默认 true）
      ]
    }

用法：
    python tools\\patch_text.py spec.patch.json --dry-run
    python tools\\patch_text.py spec.patch.json
    python tools\\patch_text.py spec.patch.json --json

行为约定：
- 只做**字面量**替换，不解释正则/转义（find/replace 按 JSON 原样）；
- 一个文件的全部 edit 先在内存里改，全部成功后**只写一次**；任一 edit 失败则该文件整体不写；
- `--dry-run` 只报告会改什么；
- 默认写前备份到 `tools/_backups/<文件名>.<时间戳>`（--no-backup 关闭）；
- 有任何失败退出码非 0，失败信息写清「哪个文件、哪条 find、实际出现几次」。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKUP_DIR = HERE / "_backups"


def load_spec(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    edits = data.get("edits") or []
    if not isinstance(edits, list) or not edits:
        raise SystemExit(f"规格里没有 edits：{path}")
    for idx, edit in enumerate(edits, 1):
        if not edit.get("file") or edit.get("find") is None or edit.get("replace") is None:
            raise SystemExit(f"第 {idx} 条 edit 缺 file/find/replace")
    return data


def apply_spec(spec: dict, dry_run: bool, backup: bool) -> dict:
    by_file: dict[Path, list[dict]] = {}
    for edit in spec["edits"]:
        by_file.setdefault(Path(edit["file"]), []).append(edit)

    results = []
    for path, edits in by_file.items():
        item = {"file": str(path), "ok": True, "changes": [], "errors": []}
        if not path.is_file():
            item["ok"] = False
            item["errors"].append(f"文件不存在：{path}")
            results.append(item)
            continue
        original = path.read_text(encoding="utf-8")
        text = original
        for edit in edits:
            find = edit["find"]
            replace = edit["replace"]
            want = int(edit.get("count", 1))
            required = bool(edit.get("required", True))
            found = text.count(find)
            if found != want:
                if not required and found == 0:
                    item["changes"].append({"skip": True, "find": find[:60],
                                            "note": "required=false，未出现，跳过"})
                    continue
                item["ok"] = False
                item["errors"].append(
                    f"期望出现 {want} 次，实际 {found} 次：{find.strip().splitlines()[0][:80]!r}"
                    + (f"（{edit.get('note')}）" if edit.get("note") else ""))
                continue
            text = text.replace(find, replace, want)
            item["changes"].append({"find": find[:60], "count": want,
                                    "delta": len(replace) - len(find) * want})
        if item["ok"] and text != original:
            if not dry_run:
                if backup:
                    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
                    stamp = time.strftime("%Y%m%d-%H%M%S")
                    (BACKUP_DIR / f"{path.name}.{stamp}").write_text(original, encoding="utf-8")
                path.write_text(text, encoding="utf-8")
            item["written"] = not dry_run
        results.append(item)
    ok = all(item["ok"] for item in results)
    return {"schema": 1, "ok": ok, "dry_run": dry_run, "files": results}


def main() -> int:
    ap = argparse.ArgumentParser(description="按 JSON 规格做带断言的文本替换")
    ap.add_argument("spec", help="*.patch.json 路径")
    ap.add_argument("--dry-run", action="store_true", help="只报告，不写文件")
    ap.add_argument("--no-backup", action="store_true", help="不写备份")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()

    spec = load_spec(Path(args.spec))
    result = apply_spec(spec, args.dry_run, not args.no_backup)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print(f"补丁：{spec.get('name') or Path(args.spec).stem}"
              + ("（dry-run）" if args.dry_run else ""))
        for item in result["files"]:
            status = "✓" if item["ok"] else "✗"
            print(f"  {status} {item['file']}")
            for change in item["changes"]:
                if change.get("skip"):
                    print(f"      - 跳过：{change['find']!r}（{change['note']}）")
                else:
                    print(f"      - 替换 {change['count']} 处：{change['find']!r}  ({change['delta']:+d} 字符)")
            for err in item["errors"]:
                print(f"      ! {err}")
            if item.get("written") is False and item["ok"]:
                print("      （dry-run，未写）")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
