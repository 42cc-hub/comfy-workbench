# 提示词工坊（prompt-craft）—— 外部技能引用

> **来源**：[Luxvanyu/prompt-craft](https://github.com/Luxvanyu/prompt-craft)（作者 Luxvanyu，MIT）
> **本机安装**：`C:\Users\Administrator\.dsh\skills\prompt-craft\`（git commit `721aaed`，v10.3，2026-12-18；`main` 完整版，`lite` 分支为轻量版）
> **许可**：MIT（见技能目录 `LICENSE`，Copyright (c) 2026 Luxvanyu）。本仓库只做引用与指路，不复制它的 `references/` / `scripts/`，真源在技能目录与 GitHub。

## 它是什么

把「想画的东西」变成能出图的提示词：先定七维（瞬间 → 明度 → 光 → 空间 → 色彩 → 材质 → 收尾），再按目标模型（MOSS / NAI / Anima / Krea 2 / SD / Flux / 即梦 / 可灵）翻译成可编译的写法，最后过十四道自检。规则来自 174 张出图实验（G1–G106，带实测数值）与 10958 条真实提示词。额外覆盖：

- 反推参考图：先量再写、默认出 Layout（bbox 可写数字，带 16 px 框对齐与叠框核验）；
- MOSS 分格页引擎：页面 JSON、bbox 分格、角色卡 base+variants、跨页一致性校验；
- 4:1 超长群像（G103–G106）、多格漫画、极端机位、双色温、介质光学、战损/机能装束；
- 24 个左右脚本：`crop.py`（切块看图）、`look.py`（二十问盲读）、`compile_prompt.py`、`lint.py`、`verify.py` 等。

## 什么时候用它

- 要写 / 改 / 升级提示词；觉得图「单调 / 平庸 / AI 味 / 没设计感」；问构图、打光、配色、电影感、平面设计、字体层级；贴参考图要「学这个风格 / 复刻这张」；或出图后「不对 / 不像 / 机位错了」要诊断。这些场景优先加载 `prompt-craft` 技能（DSH 技能目录里的 `prompt-craft`，根目录 `SKILL.md` 是唯一入口，按需跳 `references/`）。
- 本工作台自己的 `docs/skills/prompt_writing.md` 是本机实测补充（`[measured]` / `[corpus]` / `[plugin]` 来源级别），两者互补：**方法、审美、模型翻译看 prompt-craft；本机出图、工作台 API 与参数约束看本目录其他文档**（prompt_cheatsheet / tags / styles / repaint 等）。

## 怎么用

```powershell
# 技能入口（DSH 会话里也可直接加载 prompt-craft 技能）
Get-Content 'C:\Users\Administrator\.dsh\skills\prompt-craft\SKILL.md' -TotalCount 60
# 更新
git -C 'C:\Users\Administrator\.dsh\skills\prompt-craft' pull --ff-only
```

## 引用

```text
Luxvanyu. prompt-craft (v10.3) [Computer software]. GitHub.
https://github.com/Luxvanyu/prompt-craft (commit 721aaed, MIT License)
```
