# -*- coding: utf-8 -*-
"""补丁：文档口径同步「投稿图一律 JPG」+ job write --format。"""
import io

ROOT = r"G:\task_manage"


def patch(rel, pairs):
    p = ROOT + "\\" + rel
    s = io.open(p, encoding="utf-8").read()
    for old, new in pairs:
        assert s.count(old) == 1, f"{rel}: 锚点 {old[:40]!r} 命中 {s.count(old)} 次"
        s = s.replace(old, new, 1)
    io.open(p, "w", encoding="utf-8", newline="").write(s)
    print("已更新", rel)


# README.md：命令一览 + 一条硬规矩
patch("README.md", [
    ("投稿      job write|show <task> --group g1 ...\n",
     "投稿      job write|show <task> --group g1 [--format jpg|png] ...   # 默认 jpg\n"),
    ("- publish check 对新格式任务（publish/gN/job.json）走 manager 自有预检：标题/图存在/标签≤9/submit=false\n",
     "- publish check 对新格式任务（publish/gN/job.json）走 manager 自有预检："
     "标题/图存在/标签≤9/submit=false/**投稿图必须是 JPG**（>3MB 警告、>8MB 报错）\n"
     "- **投稿图一律 JPG**（`job write` 默认 q95 / 4:4:4 / RGBA→白底）：PNG 单张 6–7MB，"
     "多图上传会超时；PNG 只当工作资产，`--format png` 写了也会被 `publish check` 拦下\n"),
])

# agent_work/README.md：⑤ 投稿材料 + 规矩
patch("agent_work/README.md", [
    ("python tm.py job write portrait_20261101 --group g1 --title \"…\" \\\n"
     "    --description-file desc.md --images P07,P09\n",
     "python tm.py job write portrait_20261101 --group g1 --title \"…\" \\\n"
     "    --description-file desc.md --images P07,P09      # 默认 --format jpg（投稿图一律 JPG）\n"),
    ("# ⑥ 预检 + 起桥（桥只填表，点投稿永远由人做）\n",
     "#    投稿图统一 JPG（q95 4:4:4）：job write 导出阶段就转好，files[].name 是 .jpg、带 type；\n"
     "#    PNG 只当工作资产（要留 PNG 用 --format png，但 publish check 会报错拦下）\n"
     "# ⑥ 预检 + 起桥（桥只填表，点投稿永远由人做；check 会核 JPG 格式与单张体积 >3MB 警告 / >8MB 报错）\n"),
])

# DESIGN.md：命令示例
patch("DESIGN.md", [
    ("tm.py job write <task> --group g1 --title \"…\" --description-file desc.md \\\n",
     "tm.py job write <task> --group g1 --title \"…\" --description-file desc.md --format jpg \\\n"),
])

# docs/pixiv_README.md：老的手工转 JPG 一节加"已自动化"指引
patch("docs/pixiv_README.md", [
    ("它做四件事（`--quality` 默认 95）：\n",
     "> **新格式任务（`tasks/<name>/`）已经不用这个脚本了**（2026-11-01）：\n"
     "> `tm.py job write` 默认 `--format jpg`，导出阶段直接按 q95 / 4:4:4 / RGBA→白底 转好并写 `files[].type`；\n"
     "> `tm.py publish check` 会拦下 PNG 与 >8MB 的单张。下面这套是旧 `uploads_job/` 结构的手工补救路径，留着备查。\n\n"
     "它做四件事（`--quality` 默认 95）：\n"),
    ("**必须补 `type` 字段**（真踩过的坑）：油猴脚本里是\n"
     "`new File([buf], f.filename || f.name, { type: f.type || 'image/png' })` ——\n"
     "`job.json` 不写 `type` 时会把 JPEG 字节流贴成 `image/png` 发出去，pixiv 可能直接拒收。\n"
     "`to_jpeg.py` 会自动补，手工改 job.json 时别忘了。\n",
     "**必须补 `type` 字段**（真踩过的坑）：`job.json` 不写 `type` 时，旧脚本会把 JPEG 字节流贴成 `image/png` 发出去，pixiv 可能直接拒收。\n"
     "现在两头都堵住了：`job write` 自己写 `type`；油猴脚本 `mimeOf()` 也会按扩展名兜底（`.jpg → image/jpeg`）。\n"),
])
