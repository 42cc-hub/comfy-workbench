# docs/skills 索引

各主题的原文都在这里；`wb_help {topic:"..."}` 读的就是这些文件，也可以用文件读取工具看原文。

| topic | 文件 | 主题 |
|---|---|---|
| prompt | prompt_writing.md | 提示词结构与写法 |
| craft | prompt_craft.md | 提示词工坊 prompt-craft（外部引用：Luxvanyu/prompt-craft，MIT） |
| moss | ../MOSS.md | MOSS-Image：画风媒介句、bbox_canvas → Layout 实操、caption / Layout / Anima tag 取舍 |
| cheatsheet | prompt_cheatsheet.md | 标签速查 |
| tags | tag_review.md | 逐 tag 审稿 |
| styles | style_presets_wai_anima.md | waiANIMA / Anima 风格预设 |
| anima | anima_turbo_route.md | Anima 路线 |
| pipeline | production_pipeline.md | 生产流水线（抽卡/重绘/放大/交付） |
| trouble | troubleshooting.md | 排错 |
| gate | output_safety_gate.md | 输出安全闸门 |
| mask | localization_and_masks.md | 定位 + 掩版 + 云端分色抠图（§3/§3.1） |
| repaint | ../REPAINT.md | 局部重绘参数 |
| techniques | ../TECHNIQUES.md | 本机实测技巧合集 |

云端编辑/抠图：`localization_and_masks.md` §3（分色路线）和 §3.1（云掩版漏细线的颜色补边实测）；
工具是 `wb_tool cloud_edit`（通用图生图）和 `wb_tool cloud_cutout`（分色抠图，透明底 + 黑底）。
