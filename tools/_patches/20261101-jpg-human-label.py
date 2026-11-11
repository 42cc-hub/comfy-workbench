# -*- coding: utf-8 -*-
"""补正：预检表头不要说成 "JPG 共 X MB"（那不是实际格式）。"""
import io

TM = r"G:\task_manage\tm.py"
s = io.open(TM, encoding="utf-8").read()
old = '''                 f"图片 {local['images']} 张 / 标签 {local['tags']} 个 / "
                 f"{local.get('format', 'jpg').upper()} 共 {local.get('total_mb', 0)} MB",'''
new = '''                 f"图片 {local['images']} 张 / 标签 {local['tags']} 个 / "
                 f"共 {local.get('total_mb', 0)} MB（投稿要求 {local.get('format', 'jpg').upper()}）",'''
assert s.count(old) == 2, "human 锚点 %d" % s.count(old)
s = s.replace(old, new)
io.open(TM, "w", encoding="utf-8", newline="").write(s)
print("预检表头已改")
