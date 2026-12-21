# 工作台技巧速查（skills 提炼版）

工作台已经把 `comfyui-image-generation` skills 里**技术性**的部分做成了脚本/工具，所以 agent 不再加载整个 skill。
但 skill 里那些"经验性"的东西（提示词结构、tag 审阅、风格预设、坑）仍然有用，放在 `docs/skills/` 下按需翻阅。

`wb_help {topic:"…"}` 可以直接取：`prompt` / `cheatsheet` / `tags` / `styles` / `anima` / `moss` / `pipeline` / `trouble` / `gate` / `mask` / `repaint`。

## 按需翻阅表

| 想知道什么 | 读哪个文件 |
|---|---|
| 提示词怎么写（结构、权重、常见误区） | `docs/skills/prompt_writing.md`（29 KB） |
| 提示词速查表（tag 清单、风格词） | `docs/skills/prompt_cheatsheet.md`（24 KB） |
| tag 审阅 / 评级口径 / 怎么判断"画崩了" | `docs/skills/tag_review.md` |
| waiANIMA / anima 的风格预设与推荐参数 | `docs/skills/style_presets_wai_anima.md` |
| anima-turbo 这条路线怎么用（步数/cfg/采样器） | `docs/skills/anima_turbo_route.md` |
| 一条完整生产流程（从需求到交付） | `docs/skills/production_pipeline.md` |
| 报错与排查 | `docs/skills/troubleshooting.md` |
| 内容安全 gate 的判定细则 | `docs/skills/output_safety_gate.md` |
| 定位 / 蒙版 / 局部重绘（大画布） | `docs/skills/localization_and_masks.md`、`docs/skills/local_repaint_bigcanvas.md` |
| MOSS-Image：布局 bbox、画面内文字、参数与坑 | `docs/MOSS.md`（`wb_help {topic:"moss"}` 同源） |

## 本机实测的硬结论（直接可用，不必再试）

**提示词**
- 结构：`主体 + 关键 tag + 一句结构描述`，控制在十来词；描述越多，模型越容易把描述实体化成额外物体。
- 英文原词/术语比中文意译或自造句可靠（术语决定模型走哪一类）；复杂几何仍需要**一条**结构锚点，不是一段。
- `anima-turbo` 在 **CFG 1 时负向提示完全无效**（uncond 分支不算）。要压掉某个东西必须把 cfg 抬起来（实测 1.5 起有效）。

**MOSS-Image（本机实测，0.4.6-p74 接入）**

- **提示词是句子，不是 tag**（Qwen3.5-9B 编码器）；角色外观写具体（发色/瞳色/发饰/服装/配饰）能把设计钉住。
  本地 LoRA 的 `trainedWords` / `ss_tag_frequency` 可以当"人物特征清单"翻译成句子。
- 参数用官方 ComfyUI 模板口径：**25 步 / CFG 2.5 / `er_sde` / `simple`**，`SkipLayerGuidanceDiTSimple`（层 22，0→0.5）接 `KSampler.model`。
  diffusers 卡片的 50 步 / CFG 3 是另一套实现，只会慢 2–3 倍。
- **宽高必须是 16 的倍数**（工作台自动对齐）；latent 用 `EmptyFlux2LatentImage`（不是 `EmptyLatentImage`）。
- **不吃 Anima/Illustrious 的 LoRA**（工作台直接拒绝）；MOSS 自家的 Control-LoRA／蒸馏 adapter 本机未装。
- **JSON 布局**要的是编译后格式（`abs_centralized` + `yxyx`，原点画布中心）；草稿格式（`abs`/`xyxy`）工作台会 400 拦下。
  用 `moss-image-prompt-enhancer` 的 `compile_prompt.py` 编译（`PYTHONUTF8=1`，否则 GBK locale 下测试会挂）。
  `label` 只有 `object/character/text`；画面文字放 `text` 项的 `text` 字段。
- 实测收益：同一四人场景写成散文 → 四人姿势趋同；写成 JSON 布局 → 各自有动作/表情且座位顺序与框一致（布局是粗摆放，不是像素边缘）。
- **文字渲染**：27 字符英文标题逐字符正确；正文是模型自己编的合理排版纹理。中文长句未验证 → 仍走云端。
- 耗时（6 GB）：768²/10 步 27 s；1024²/25 步 43 s；1536×1024/25 步 75–81 s。2K 以上人体比例错误明显增多，甜点 **1024×1536**。
- 工作台实测（0.4.6-p74）：`moss_t2i` 文本提示 768²/10 步 → 27 s 出图、gate OK；
  编译后的布局 JSON（2 个 item：角色 + 「MOSS TEST」文字框）1024×768/25 步 → 出图，`_meta.prompt_format=json`；
  草稿格式提交 → 入队即 400 并给出编译提示。

**局部重绘（本机实测）**

| 目标 | denoise | cfg | 说明 |
|---|---|---|---|
| 只改材质/肤色/光影 | 0.55 | 1.0 | 五官基本不动（嘴角都改不动） |
| 改五官/表情/口部动作 | 0.70 | 1.5 | 本次实测在这一档才出现变化 |
| 整图重绘换风格 | 0.35（img2img） | 1.0 | 会重画 70%+ 像素，锐度可能下降 |

- **默认走全帧 `SetLatentNoiseMask`**（模板已改）：无 resample、无接缝；crop/stitch 只在"目标区相对整张图极小且需要更高像素密度"时才值得用。
- 蒙版宁可比目标区域**大一圈**再减（feather 32–96 起步）；画布导出的蒙版常常比实际改动区小。
- 重绘后先自检：`wb_tool {name:"stats", args:{src:"@新图", ref:"@旧图"}}`，`degraded`（边缘能量掉 >30% 或 p99 掉 >25%）就换 seed 重跑。
- **画布图层可以直接当 `mask_image`**（p64 起派发前归一：红通道白区 ≥0.5% 原样、否则 alpha→最大通道、全空直接 failed）。
  实测 `@M09`（画布图层，红通道 30.37%）直接喂 repaint → 产物与 init 逐像素比：蒙版内平均差 **43.6**、蒙版外 **1.27**、>8/255 只占 **0.995%** ⇒ 只改了蒙版内，不需要先 `from_layer` 转。
  要确定性/可复查就用 `wb_tool {name:"mask", args:{from_layer:"@M09"}}`（转换口径记进 job spec 的 `_meta.mask_check`）。

**姿势控制 / LLLite（本机实测）**

> **三个控制权重怎么选**（都放在 `G:\ComfyUI_new\models\controlnet\`，节点 `AnimaLLLiteApply_sdscripts` 的 `lllite_name`）：
> - `anima-lllite-any-test-like-v2.safetensors`（16.4 MB，**v2 代**；权重事实按 kohya-ss 模型卡核对）：训练基底 **Anima-Base v1.0**、4,000 张目标图 × 5 种条件 = **20,000 对**、发布权重累计 **epoch 12（≈20k 步）**；架构 **只注入 Q**（`--lllite_target_layers self_attn_q_pre`）、`cond_resblocks 6`、`cond_emb 32 / cond_dim 64 / mlp_dim 64`。五种条件 = HED 涂鸦 / PiDiNet 涂鸦 / Grayscale A / Grayscale B / lineart（3ch RGB，强增广）；lineart 后处理随机含 **invert/blur/contrast/brightness** ⇒ 反相线稿（白底黑线）也在分布内。v2 训练开 `caption_dropout_rate 0.15`（为支持推理期 CFG）。→ 模板 `anima_lllite_any` / `anima_lllite_any_img2img`，3ch 权重、**不需要 mask**。
> - `anima-lllite-pose-1.safetensors`（Preview3 代）= 只吃 **OpenPose 骨架**，要"同姿势新角色"时用它 → 模板 `anima_lllite_pose` / `anima_lllite_img2img`。
> - `anima-lllite-scribble-1.safetensors`（Preview3 代、base v1.0 上画质略降）= 涂鸦专用，**已由 any-test-like-v2 替代**，新图不要再选它。
> 实测（0.4.6-p69）：`anima_lllite_any`（turbo 10 步、init=涂鸦 D01、832×1216）与 `anima_lllite_any_img2img`（denoise 0.85、init=P13 + control=D01，产物 parent=P13/inputs=[P13,D01]）均跑通、不报缺权重。
> ⚠ **模型卡没给 any 分支的推理建议**（只给 inpainting 分支写了 img2img+mask），所以下文 `turbo / 10 步 / CFG1 / strength 1.0` 是**本机实测默认，不是作者推荐**。

**any-test-like-v2 到底跟不跟控制图走：受控 A/B（2026-11-03，任务 `wb_lllite_ab_20261103`，18 个 job）**

- 协议：控制图全部由同一张 Blender 成图派生，四种条件（gray / lineart / scribble / depth）各一对 **A=原样 / B=水平镜像**；**同 prompt 同 seed 只换控制图**。turbo CFG=1 单分支 ⇒ 控制图无效则两张逐像素相同。
- 指标：`mad_ab` = A/B 逐像素平均差（0–255，量影响大小）；`adherence_gain` = 输出与自己那张控图的相关 − 与镜像那张的相关（>0 且对角占优 = 跟随）；lineart/scribble 用边缘 F1（7×7 容差）。

| 臂 | 条件 | mad_ab | adherence_gain | 判读 |
|---|---|---|---|---|
| turbo 10步 CFG1 | gray | 63.4 / 66.5（两个种子） | **+0.256 / +0.252** | 跟随，可复现 |
| turbo | lineart | 67.7 | **+0.283** | 跟随 |
| turbo | scribble | 68.8 | **+0.299** | 跟随 |
| turbo | depth（**训练外条件**） | 58.5 | **+0.298** | 跟随 |
| base v1.0 30步 CFG5 | lineart | 82.3 | **+0.318** | 跟随 |
| base v1.0 30步 CFG5 | gray | 86.5 | **−0.023** | **不跟随** |
| base v1.0 30步 CFG3.5 | gray | 70.2 | +0.063 | 几乎不跟随 |
| 旧 `anima-lllite-scribble-1`（对比） | scribble | 31.2 | **−0.118** | 不跟随 |

- turbo 臂四种条件的 2×2 亲和度矩阵**全部对角占优**（如 gray：out_A↔A 0.370、↔B 0.144；out_B↔B 0.487、↔A 0.201），不是单点噪声；镜像只改控制图却有 58–87/255 的平均差 ⇒ 影响量级很大，不是旁挂。
- **灰度/深度定构图只在 turbo（CFG1）成立**（本机实测口径，见上文"模型卡未给推理建议"）；base v1.0 上灰度被 CFG 的无条件构图先验压掉（CFG5 增益 0、CFG3.5 仅 +0.06）。base 上做构图控制用 **lineart**（+0.318）。
- 用反相线稿（白底黑线）是分布内操作：模型卡的 lineart 后处理里随机含 invert/blur/contrast/brightness，所以 canny → 反相 这一路能吃。
- 旧 `scribble-1` 增益为负 ⇒ **"any 替代 scribble"有数据支撑**，新图不要再选它。
- 管线建议：Blender 渲出的**深度/灰度**可以不走"景深贴图"老用法，直接当 `anima_lllite_any` 的控制图（turbo 臂）→ 出图按渲染的空间布局走；depth 虽不在训练条件里，实测增益 +0.298。
- 局限（写在此处免得被当结论外推）：单 prompt、镜像式控制、低频结构指标（只判"跟不跟"，不判"好不好看"）、depth 只有 1 个 seed。证据：`G:\task_manage\tasks\wb_lllite_ab_20261103\wf\report_lllite_any_v2.md` + `metrics_*.csv`；脚本 `agent_work/scripts/lllite_any_controls.py`、`lllite_any_metric.py` 可复跑。

- 骨架图用 **OpenPose-18 配色**（`wb_tool pose` 默认就是，按关节/肢体分色 + 自动补 neck），**不要用"一人一色"的单色骨架**。
- 受控 A/B（同 seed `955388790`、同提示词、同 `strength 1.0`，只换控制图，`anima_lllite_pose` + Phoenix LoRA 1.0 + turbo 10 步）：
  单色骨架 → WD14 出 `white shirt` + **`white thighhighs` / `single thighhigh` / `garter belt`**；
  OpenPose-18 色 → 只有 `shirt`，**thighhigh 系列全部消失**，`black panties` 干净。⇒ 配色本身会改变模型对关节的服从度。
- 但配色**不能治服装漂移**：同一批 6 张里仍有 2 张出现下肢服装残留（`white pantyhose` / `white thighhighs`），
  说明"光腿 + 内衣"这组描述权重不够，是提示词问题，不是控制图问题。
- 处置：正向显式写 `bare legs`（必要时加权）；负向补 `thighhighs, pantyhose, garter belt`。
  ⚠ `anima-turbo` **CFG 1 时负向无效**，这条只在 `waiAnima`（CFG≈8）或把 cfg 抬到 ≥1.5 时才生效。
- 手改标注后出图：`wb_tool {name:"pose", args:{anno:"@A08"}}` 重渲染骨架（同一套配色），再丢给 `anima_lllite_pose`。

**① 灰度底图 + img2img 能治发色漂移（实测，2026-11-01）**
- 场景：`phoenix_in_bondage_20261101` S3（绷带）；模板 `anima_lllite_img2img`；base `waiANIMA_v10Base10`（steps 30 / cfg 8）、Phoenix LoRA 1.0、`lllite strength 1.0`、**denoise 0.85**。
- 输入：`init` = 原参考图转灰度（P03→P64），`control` = A03 的 openpose 骨架（P41）→ 产物 **P69 / P70**（832×1216）。
- WD14：`white hair` ✓、`bandages / mummy / bandaged head / mouth mask` ✓、`black bra + black panties` ✓ —— **发色没被参考图的原发色带偏**。
- 对照别搞混：发色漂成 `blonde` 的是 **P46**，走的是 `anima_lllite_pose` + turbo（纯骨架 t2i）；灰度底图这条路径没再出现。

**② 翻转骨架不能代替真姿势（实测）**
- 把悬吊骨架 P42 **旋转 180°** 当 control（P51）+ 灰度底图 P65（P04）+ denoise 0.85：P71 命中 `upside-down` + `bound/rope/shibari`，但背景漂成纯白；P72 **姿势丢失**（变成站姿反手绑）。
- 原因：LLLite 吃的是骨架的几何 + 语义，**旋转后手腕的语义（撑地/承重）已经变了**；模板本身没问题。
- 处置：① 在 Canvas 给倒吊那份标注补手/脚的支撑点，`pose {anno}` 重渲染后再走；② 或换用姿态本身成立的参考图（站姿反手绑），别靠翻转。

**XDoG 墨线（旧 Canny 回退）+ LLLite any：只留构图、丢掉原图质感（风格迁移，2026-11-22 定；2026-12-21 默认换 XDoG）**

场景：同一期多张交付图风格不一（MOSS/文生图那支扁平干净；原图直连 img2img 那支越重绘越积高频纹理），
要"统一到某个底模的画风、但构图仍贴原图"。

1. **控制图**：`wb_tool {name:"edges", args:{src:"@P33", long_edge:1600}}` → 长边 1600（8 的倍数）的
   **XDoG 墨线 + 1px 骨架**黑线白底 PNG（2026-12-21 起默认）。算法 = Lab L → 3×3 预平滑 → DoG(σ=0.8, k=1.9, γ=0.995)
   → `d < -0.85` → clean_ink 去实心团块 → skeletonize；零模型、CPU 约 0.2–0.4s。
   实测 1600×1096 对比旧 r27 Canny：Canny 原始边 95.7% 落在 XDoG skel 的 2px 邻域内、另补约 29% 低对比线，
   代价是连通块 727 vs 104。1px 偏细加 `dilate:1`；对比度不同要调 `thr`（Lab L 绝对差 0.5–4.0）。
   `mode:"valley"`（只覆盖约 62% Canny 边）备选；`mode:"canny"|"gray"|"both"` 是旧实现回退：
   GaussianBlur(3) → 自适应阈值（median×0.66 / ×1.33，`hi≥lo+20`，L2gradient）→ 2×2 dilate → 反相。
   算法抽自视频生成会话的 `edge_ink.py`（`D:\tem\edge_xdog_export`）并随仓库放在 `server/edge_ink.py`。
   > 与本地 cv2 脚本 `agent_work/scripts/r27_edges.py` 的产物**逐像素一致**（P33 → 1096×1600，max|diff|=0，
   > 1,753,600 px；墨线 12.33%），所以旧脚本的手工批次与工具可以混用。
   > 产物**必入库**（`parent=@src`，job spec 用 `@P` 引用才能保留控制图这条谱系）；批量（比如四个场景 `mode:"both"`）会一次多出 8 个资产——不要的用
   > `wb_tool {name:"delete", args:{uids:["@P104","@P105"]}}` 批量进回收站（可还原），别手动删磁盘文件。
2. **提示词**：从源图那个 job 的 spec 取 prompt，**剥掉风格词与权重语法**（`(xxx:1.45)`→`xxx`），
   只留内容：谁、在哪、什么姿势、绳子怎么走。**一个风格词都不要写**——风格由底模决定。
3. **参数**（`anima_lllite_any`，空 latent）：

```json
{"template":"anima_lllite_any",
 "base":"SilvermoonMix-Anima1-Evolved-Turbo-V2.3.0.safetensors",
 "prompt":"<完整内容描述，无风格词>",
 "negative":"worst quality, low quality, blurry, jpeg artifacts, extra fingers, bad anatomy, "
            "kamisato ayaka, lumine, blue hair, nun habit, favonius uniform",
 "init_image":"@P101", "width":1096, "height":1600,
 "lllite_model":"anima-lllite-any-test-like-v2.safetensors", "strength":0.8,
 "steps":10, "cfg":1.0, "sampler_name":"euler", "scheduler":"simple", "denoise":1.0, "seed":-1}
```

   - `width/height` **必须显式给成控制图尺寸**。模板里的 `size` 槽是 `EmptyLatentImage` 的默认 832×1216；
     不给宽高时不会自动吃控制图尺寸，会按 832 的比例算（画布会小一圈）。
   - **"空 latent" 指的是 KSampler 的 latent 输入为空，不等于提示词可以空**。实测把正向写成
     `anime illustration` 这类泛化词，人物和服装直接跑偏（P89–P91 三张全废）；写完整内容描述才稳。
   - `strength 0.8` 是本期实测值（模板默认 1.0 = 更强约束，本期没做 0.8/1.0 对照）；`denoise 1.0` 因为 latent 是空的。
4. **先定稿再放大**：原生尺度出图 → PS 修瑕疵 → 最后 `upscale`。
5. **两个 LLLite any 模板的区别**（选错会把原图质感带回来）：
   - `anima_lllite_any`：`EmptyLatentImage` + LLLite；`init_image` 槽位实际喂的是**控制图**（Line 10 LoadImage
     → LLLite.image），KSampler 吃空 latent、`denoise 1.0`。**风格迁移用这个**。
   - `anima_lllite_any_img2img`：`init_image` 是**底图**（ImageScale → VAEEncode）+ `control_image` 是控制图
     （LLLite.image）二合一，`denoise 0.8–0.9` 保构图。底图仍参与 latent，原图配色/高频纹理会残留，适合"改局部/保质感"，
     **不适合"丢掉原图质感"**。

证据：成功 `P92`–`P95`（源 `P33`/`P84`/`P68`/`P58` 四个不同风格场景）→ 四张画风统一、构图仍贴原图，
血缘已挂回各自链；失败 `P89`–`P91` 见上。脚本 `agent_work/scripts/r27_edges.py`（控制图）、
`r29_lllite_batch.py`（批量：从源 job 取 prompt 清洗后投递）。

**分辨率硬规则（本机实测，2026-11-22）**
- **重绘一律在原生尺度（长边 ≤1600），放大永远是最后一步。**
- 2400 画布整图重绘必崩：`P77`/`P78`/`P79` 以及 free 显存后同 seed 重跑的 `P80` 全崩；同一底图同 seed
  降到原生 1200 立刻干净（`P81`/`P82`/`P83`）。⇒ 崩坏来自画布远超训练尺度，与 seed、与 MOSS↔anima
  模型切换都无关。
- 工作台 `wb_tool edges` 默认 `long_edge=1600` 就是这个口径；控制图不要先放大再喂。

**尺寸与张数**
- `width/height` 必须是 **8 的倍数**（ComfyUI 会静默截断，不报错）；用 `wb_tool resize` 规整。
- **重绘/风格迁移在原生尺度做（长边 ≤1600），放大最后一步**——2400 画布整图重绘必崩（见上文分辨率硬规则）。
- `wb_run` 的 `count` 是批量抽卡，固定 seed 会依次 +1；`seed:-1` 每张随机。
- 一次可以连提交两个 job：后一个的 `@P` 引用在它开始执行时才解析，能吃前一个的输出。

**看图与交付**
- 给用户看结果用**页面**：资产视图点缩略图看大图、勾两张点「对比」、勾多张点「拼图」；不要在对话里塞图。
- 交付用 `wb_tool export`（JPEG q95 / 4:4:4，自动处理 RGBA→白底）。

**打码（`wb_tool censor`，本机 0.4.6-p75 实测）**
- 一次调用完成「读原图 + 掩版 → 打码 → 入库（`parent=@src`、`inputs=[@src,@mask]`）→ WD14 前后对比」：
  `{name:"censor", args:{src:"@P13", mask:"@M01", cell:32, cells:[16,32,64]}}`。`cell` 实测区间 16–64（允许 8–128），`fill=black|white|grey|r,g,b` 走平涂（给了 fill 就忽略 cell 并 warn），`dilate=N` 外扩掩版。
- **硬校验**：掩版空 → 拒绝；掩版外任意像素变化 → 拒绝；cell 越界 → 拒绝。掩版语义与 skill 脚本一致：**非零 = 要打码**（L 通道 > 0）。
- **`gate_after` 的口径**：看 `keypoints`（WD14 `BLOCK_TAGS ∩ 标签`，如 `nipples/pussy/nude`）有没有消失，**不是看 verdict 变没变**——WD14 感知不到马赛克本身。实测 `P13 + M01`（覆盖 13838 px / 0.326%）：cell16/32/64 三档 after 仍是 `BLOCK`，因为掩版只盖住一处、其它关键点还露着；**打码后仍 BLOCK 先检查掩版是否漏盖**，别急着调 cell。
- 多个关键点区域要分别画进同一张掩版；`outside_mask_max_diff` 必须是 0（工具已硬拒非 0）。
