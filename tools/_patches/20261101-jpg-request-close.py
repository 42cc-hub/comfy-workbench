# -*- coding: utf-8 -*-
"""把需求单 20261101-job-write-jpg-format 标为已实现并附回执。"""
import io

P = r"G:\task_manage\agent_work\requests\20261101-job-write-jpg-format.md"
s = io.open(P, encoding="utf-8").read()
s = s.replace("状态：未实现", "状态：已实现（2026-11-01）", 1)
s += """
---

## 实现（维护者回执）

- `tm.py job write --format jpg|png`（默认 jpg）：导出阶段按 `wb_tool export` 同口径转码（PIL、q95、`subsampling=0` 4:4:4、RGBA/LA/P 铺白底），`files[].name` 写 `.jpg`、补 `"type": "image/jpeg"`，job.json 加 `"format"`；同一张图以前导过的旧 `.png` 自动删掉。
- `tm.py export --format auto|jpg|png`（默认 auto = 跟随已有 job.json 的扩展名）。
- `publish check`：投稿图必须是 JPG（job.json 里 `format=png` 本身也算错）；单张 >3MB 警告、>8MB 报错；表头报总体积。
- 桥确认：用 g1 的真 job 起桥 8791，`GET /file?name=p01_cand_comfyui_temp_bqria.jpg` → 200 / 752219 bytes，缺文件 404（`_safe_path` 只看 basename，不认扩展名）。
- 油猴脚本：`pixiv_uploader.user.js` 加 `mimeOf()`，`File` 的 type 按扩展名兜底（`.jpg → image/jpeg`）；`job write` 已写 `type`，旧的脚本副本也能工作。
- 文档：`README.md`（命令一览 + 「投稿图一律 JPG」硬规矩）、`agent_work/README.md` ⑤⑥、`DESIGN.md` 示例、`docs/pixiv_README.md §⑦` 标注 `to_jpeg.py` 只适用于旧 `uploads_job/` 结构。
- 现存的 ready 组（如 `dance_studio_bondage_20261031`）重跑一次 `job write` 即可转 JPG；已发布组不必回头改。
- 实测：PNG 1.94MB → JPG 0.72MB；`--format png` 的 job 被 check 拦下；4MB 警告 / 9MB 报错通过。
"""
io.open(P, "w", encoding="utf-8", newline="").write(s)
print("需求单已标已实现")
