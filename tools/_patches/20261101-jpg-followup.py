# -*- coding: utf-8 -*-
"""补正：投稿图恒定 JPG（job.json 写 png 也算错），并清掉同名的旧 PNG 产物。"""
import io

TM = r"G:\task_manage\tm.py"
s = io.open(TM, encoding="utf-8").read()

old = '''    fmt_expect = "jpg" if str(job.get("format") or "jpg").lower() in ("jpg", "jpeg") else "png"'''
new = '''    # 投稿图恒定 JPG（2026-11-01 用户的规矩）：job.json 里写 png 本身就当错误
    fmt_expect = "jpg"
    declared = str(job.get("format") or "jpg").lower()
    if declared not in ("jpg", "jpeg"):
        errors.append(f"job.json 里 format={declared}：投稿图必须是 JPG"
                      "（tm.py job write --format jpg 重导一遍）")'''
assert s.count(old) == 1, "fmt_expect 锚点"
s = s.replace(old, new, 1)

old2 = '''        if fmt == "jpg":
            # 源比产物新就重转，避免拿旧文件去投稿
            if not dst.is_file() or dst.stat().st_mtime < src.stat().st_mtime:
                _write_jpg(src, dst)'''
new2 = '''        if fmt == "jpg":
            # 源比产物新就重转，避免拿旧文件去投稿
            if not dst.is_file() or dst.stat().st_mtime < src.stat().st_mtime:
                _write_jpg(src, dst)
            stale = dst.with_suffix(".png")
            if stale.is_file():
                stale.unlink()          # 同一张图以前导过 PNG，留着只会混淆投稿材料'''
assert s.count(old2) == 1, "jpg 导出锚点"
s = s.replace(old2, new2, 1)

io.open(TM, "w", encoding="utf-8", newline="").write(s)
print("tm.py 补正完成")
