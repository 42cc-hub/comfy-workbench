# MOSS-Image（5.1B DiT）—— 布局 bbox 与画面内文字

工作台 0.4.6-p74 起支持。它是本机第三个引擎：**Illustrious / Anima / MOSS-Image**。
MOSS 独有的两件事：**按 bbox 摆元素**（JSON 布局提示词）和**把指定字符串原样画进画面**。
它也是三个里唯一「自然语言长句 > tag 堆砌」的模型（Qwen3.5-9B 文本编码器）。

## 文件与模板

| 组件 | 文件 |
|---|---|
| DiT（SFT，INT8+ConvRot） | `moss_image_sft_int8_convrot.safetensors`（5.04 GB，`models/diffusion_models/`） |
| DiT（SFT + 2.5D merge） | `MOSS Image_2.5D_sft_pruned_int8_mix.safetensors`（5.04 GB，Civitai #3013378） |
| 文本编码器 | `qwen3.5_9b_w4a8_gptq.safetensors`（6.84 GB，`CLIPLoader` 的 `type=moss_image`） |
| VAE | `flux2-vae_small.safetensors`（0.23 GB） |

模板只有一个：**`moss_t2i`**（`engine=moss`）。`base` 换成 2.5D 那个文件名即半写实版：

```json
{"template":"moss_t2i","base":"moss_image_sft_int8_convrot.safetensors",
 "prompt":"A photo of a fisherman mending nets at dawn, 85mm f/1.8, soft north window light, film grain.",
 "width":1024,"height":1536,"steps":25,"cfg":2.5,"seed":-1}
```

## 参数（官方 ComfyUI 模板口径，别照抄 diffusers 卡片）

- **25 steps / CFG 2.5 / `er_sde` / `simple` / denoise 1** —— diffusers 卡片的 50 步、CFG 3 是另一套实现，
  在这个 port 上只会慢 2–3 倍。
- **`SkipLayerGuidanceDiTSimple`**（`single_layers="22"`、0 → 0.5）是 **MODEL patch**，必须接 `KSampler.model`
  （模板已接好，不要手工把它挪到 sampler 旁边）。
- **latent 节点是 `EmptyFlux2LatentImage`**，不是 `EmptyLatentImage`；**宽高必须是 16 的倍数**。
  工作台会自动把尺寸对齐到 16（`_dsh.size_align=16`），但给 agent 的 spec 里最好自己写 16 的倍数。
- **CFG 2.5 ⇒ 负向提示词是活的**（不像 Anima turbo 的 CFG 1）。默认负向留空即可。
- **不吃 LoRA**：Anima/Illustrious 的 LoRA 结构与 MOSS 不兼容，`loras` 会被直接拒绝（以前会被静默忽略）。
  角色长相/服装请写成自然语言描述；本地 LoRA 的 `trainedWords` / `ss_tag_frequency` 可以当"人物特征清单"翻译成句子。

## 提示词写法

- **自然语言句子**，一个元素一句话。danbooru tag 堆砌在这里收益很低。
- 角色外观写具体（发色、瞳色、发饰、服装部件、配饰）能把设计钉住。
- **写实是它的强项**；动画风需要一句 style clause，或直接用 2.5D merge。
- 尺寸甜点：**1024×1536**；2K 以上会明显增加人体比例错误。

### 画风：媒介句，不是质量词（2026-12-21 六风格对比）

数据来自 Civitai `base model = MOSS Image` 的作品 400 条（335 条带 prompt；model id 3005406，SFT 3409867 / Base 3409868；接口 `/api/v1/images?baseModels=MOSS%20Image&withMeta=true&sort=Most%20Reactions&period=AllTime&limit=100`，4 页；原始 JSON 在本机 `agent_work/moss_style_bbox_20261221/civitai_moss_image_prompts.json`）。观察：**MOSS 用户用媒介句定画风**（镜头/材质/媒介），不靠 `masterpiece` 之类的质量词；Civitai 用户参数不统一（10–50 步、cfg 1–4.5、er_sde / Euler 都有），本机仍固定 25 步 / CFG 2.5 / er_sde / simple。

测试设置：同一主体、同一构图、同一 seed `20261221`，`moss_image_sft_int8_convrot` / 1024×1536 / 25 步 / CFG 2.5 / er_sde / simple，**只换开头的画风句**（6 条完整提示词见 `agent_work/moss_style_bbox_20261221/style_test_moss.md`；资产 P83–P88 / J25–J30；任务 `mtest_20261031`）。

| 画风 | 画风句开头（可抄） | 可复用的措辞组 |
|---|---|---|
| 真实 | Editorial portrait photograph, shot on an 85mm f/1.8 lens with shallow depth of field, natural window light, perfect exposure, delicate skin texture, soft shadows, subtle film grain, photorealistic. | 焦段/光圈、景深、自然窗光、皮肤质感、柔和阴影、细颗粒 |
| 3D CG | 3D CG render, high-end animated feature film still, 3D anime character, rendered subsurface scattering on skin, soft global illumination, ambient occlusion, clean geometry, depth of field, octane render, Unreal Engine 5 quality. | SSS、GI、AO、clean geometry、DOF、octane、UE5 |
| 二次元插画 | Japanese anime illustration, detailed hand-drawn illustration, clean line art, soft painterly shading, gentle warm light, subtle watercolour wash in the background. | clean line art、painterly shading、暖光、背景水彩晕染 |
| 赛璐璐 | Anime screencap, flat cel-shaded colors, bold clean outlines, hard-edged shadows, limited palette, 1990s anime style. | 截图感、平涂赛璐璐、粗描边、硬边阴影、限制色板、90 年代 |
| 素描 | Detailed graphite pencil sketch on cream sketchbook paper, cross-hatching, soft gradients, high contrast in grey tones, visible paper tooth, a few loose construction lines. | 石墨/铅笔、米色速写本纸、交叉排线、灰阶对比、纸纹、保留草稿线 |
| 油画 | Oil painting on canvas, thick impasto brushstrokes, visible bristle texture, rich warm pigments, classical painterly realism. | 画布、厚涂、鬃毛笔触、浓郁暖色颜料、古典写实 |

- 同一主体/seed、**只换画风句**是干净的对比方法；六条完整提示词与 12 个 Civitai 参考 image id、原文节选在 `agent_work/moss_style_bbox_20261221/style_test_moss.md`（本机材料）。参考图：`https://civitai.com/images/145927221`、`148119763`（真实）；`150445396`、`146569062`（3D CG）；`152311518`、`148803322`（二次元插画）；`151624384`、`151062878`（赛璐璐）；`152032399`、`152185346`（素描）；`148122037`、`146374079`（油画）。
- 本次为了看「干净度」**没加 prompt-craft 默认的颗粒层句**；用户点名要干净时也可以删（见 `keqing_ganyu_20261221` J40 干净版），要质感再按 prompt-craft 默认加。
- 画风句放开头，主体句照常用自然语言；这六组是词表不是模板，不要带 `masterpiece` 类质量词。

## JSON 布局提示词（按 bbox 摆元素 + 画面文字）

模型要的是**编译后**的单行 JSON（`abs_centralized` + `yxyx`，原点在画布中心、y 向下）：

```json
{"summary": {"meta": ["illustration"], "canvas": "single", "caption": "whole scene + style"},
 "items": [{"label": "character", "caption": "who + action + expression", "bbox": [y_min, x_min, y_max, x_max]},
           {"label": "text", "text": "EXACT STRING", "caption": "large bold black headline", "bbox": [...]}],
 "bbox_coord_space": "abs_centralized", "bbox_format": "yxyx"}
```

- `label` 词表**只有** `object` / `character` / `text`（`person` 能画出来但 off-spec，工作台会给 warning）。
- 画面里要出现的字符串放 `text` 项的 **`text` 字段**，不要写进散文；标题字号/粗细属于 caption 级描述。
- 布局是**粗摆放**，不是像素级边缘。

**不要手算坐标**：用 `moss-image-prompt-enhancer` 技能。写人类可读的 draft
（`summary` + 扁平 `items`、`bbox_coord_space="abs"`、`bbox_format="xyxy"`、明确的 `width/height`），然后：

```powershell
$env:PYTHONUTF8=1
python C:\Users\Administrator\.dsh\skills\moss-image-prompt-enhancer\scripts\compile_prompt.py draft.json --output prompt.txt
```

编译器会把坐标取整到像素、减去画布中心、输出一行 `abs_centralized/yxyx`，越界框直接报错而不是裁剪。
**用 draft 的 `width/height` 当生成尺寸**（prompt 里不含尺寸）。

工作台会在派发前体检：「草稿格式」（`abs`/`xyxy`）会**直接报错**并提示去编译——因为坐标系不同只会静默摆错位置；
`person` 这类 off-spec label、空的 `summary.caption`、`text` 项没给 `text` 只给 warning，不拦。

### bbox_canvas → MOSS Layout 实操（2026-12-21，mtest_20261031 J31/P89）

1. **画布**：`bbox_canvas` 开 **1024×1536**（纵向 2:3，16 的倍数，且**等于生成尺寸**）。人填 `global_text` + 框；提交得到 `bboxes.json`（`global_text` + `[{id,bbox,text}]`，abs/xyxy）、`bitmap.png`、`preview.png`。框 id 可能跳号（本次没有 b10），不要按连续 id 假设。
2. **写 draft**：每条 bbox → 一个 item，**bbox 数值不改**，caption 翻英文、配 label；顶层写 `width=1024, height=1536, bbox_coord_space="abs", bbox_format="xyxy"`。`summary` 补画风、镜头（低机位 / 仰拍 / 距离）、明暗（高调）、颜色、光衰减和尺寸锚。**布局本身不要写进 `summary.caption` 的散文**。
3. **编译**：`PYTHONUTF8=1 python C:\Users\Administrator\.dsh\skills\moss-image-prompt-enhancer\scripts\compile_prompt.py draft.json --output prompt.txt` → 单行 JSON（`abs_centralized` / `yxyx`，本次 3228 字符）。
4. **体检**：`wb_run` 直接传编译后的 JSON；传 draft（abs/xyxy）会被工作台拦下。对 draft 跑 `prompt-craft` 的 `scripts/lint.py draft.json` 十四关：本次初版因机位缺「俯仰/视平线」FAIL；补 summary（低机位 + 仰拍 + 三步距离、高调定调、三个色相、光衰减）后 0 FAIL、2 WARN（未写近黑锚点、无材质高光锚点）。lint 是 MOSS 口径，别拿它的结论去改 NAI 稿。
5. **出图**：`wb_run` `template=moss_t2i`、`prompt=prompt.txt 的内容`、`base=moss_image_sft_int8_convrot`、`width=1024, height=1536`、25 步 / CFG 2.5 / er_sde / simple / seed -1 → J31 / P89。
6. **同场景 Anima Turbo 对照**：同一场景改写成 Anima tag 提示词，`anima-turbo-v1.1.safetensors`、8 步 / CFG 1.2 / euler / simple / seed -1、shibari LoRA 0.7、1024×1536 → J32 / P90。

**同一角色拆多个 `character` 部位框**：本次把同一个人的头 / 胸 / 双膝 / 双脚写成 6 个 `label="character"` 的部位框（另外 6 个 `object`：脚趾间的牌、牌盒、散落的牌、椅面、两条椅腿），工作台接受并出了图（n=1；`draft.json` 实际是 6 character + 6 object）。建议：默认「一个可见单位一个框」；只有确实要单独控制部位位置时才拆，拆时各框用同一套角色外观词、别把同一部位写两遍；若出现重复肢体 / 换脸 / 身份漂移，合并回整个角色一个框。`label` 只允许 `character` / `object` / `text`。这属于**可行的非默认做法**，不是硬规则。

实测材料：`agent_work/moss_style_bbox_20261221/`（`report.md`、`style_test_moss.md`、`bbox_canvas_2x3/` 的 `bboxes.json` / `draft.json` / `prompt.txt`；本机材料，未随仓库分发）。

## caption / Layout / Anima tag：三条路线怎么选（2026-12-21）

| 路线 | 适合 | 控制手段 | 限制 |
|---|---|---|---|
| MOSS caption（自然语言） | 普通场景、人物写真、写实 / 一般插画；默认 | 媒介句、镜头 / 光 / 材质句；不写布局 | 没有 bbox；不吃 LoRA；无精细位置保证 |
| MOSS Layout JSON | 指定文字、严格摆放元素、多格 / 群像、要手绘框的位置 | 每元素 bbox + 画面文字；`bbox_canvas` 可人工画框 | 需 `compile_prompt.py` 编译；bbox 是粗摆放；16 的倍数画布；不吃 LoRA |
| Anima tag | 角色 LoRA、ControlNet / LLLite、二次元立绘、需要更高质量观感 | tag 串 + 画师串 + 权重 + LoRA；turbo 8 步快 | 没有 bbox 布局；MOSS 的 bbox 能力用不上 |

- 用户评价（单例，2026-12-21）：「感觉甚至 turbo 版本的质量更好的一些。不过 bbox 定位引导也算是 moss 的一种技巧了。」→ 记录为 n=1 观感，不推成「MOSS 不如 Anima」的通用结论；要位置 / 文字 / 多格用 MOSS Layout，要 LoRA / 立绘 / 更高观感用 Anima。
- 两条都写时，内容（谁、动作、服装、道具、光）保持一致；MOSS 用自然语言 / 布局，Anima 用 tag。

## 画面内文字（本地首次可用）

实测：27 个字符的英文标题 `DEEPSEEK RELEASES NEW MODEL` 在写实晨光场景里**逐字符正确**。
正文段落是模型自己编的合理栏排纹理，只有 `text` 字段的字符串是受控的。
**未验证**：长句、大小写+标点混排、**CJK** —— 中文书法/招牌仍建议走云端（见 `TECHNIQUES.md` 的云端合并）。

## 实测耗时（6 GB 卡）

| 画布 | 步数 | 总耗时 | 每步 | 峰值显存 |
|---|---|---|---|---|
| 768×768 | 10 | 27.2 s | 2.7 s | ~5.0 GB |
| 1024×1024 | 25 | 42.6 s | 1.7 s | ~4.9 GB |
| 1536×1024 | 25 | 75–81 s | 3.0–3.3 s | ~5.0 GB |
| 1024×1536 | 25 | 75.4 s | 3.0 s | ~5.0 GB |

首帧多 ~10 s（加载/编码/解码）。INT8 走 comfy-kitchen 的 tensor-core 反量化 + comfy-aimdo 动态显存，
所以 5 GB 的 DiT 在 6 GB 卡上不需要回退 CPU。

## 什么时候用它

- **要一段指定文字出现在图里**（英文短句、招牌、标题）→ MOSS。
- **多个主体各做各的动作/表情，且位置要固定** → MOSS + JSON 布局。
- 角色 LoRA 必须生效 → 用 Anima/Illustrious，别用 MOSS。
- 纯动画立绘、图解、需要 ControlNet/LLLite → 仍用 Anima/IL（MOSS 的 Control-LoRA 本机未装）。

## 常见错误

| 现象 | 原因 |
|---|---|
| `latent 形状/格式不对` | 用了 `EmptyLatentImage`；MOSS 要 `EmptyFlux2LatentImage` |
| 尺寸报错 / 出图变形 | 宽高不是 16 的倍数（工作台会自动对齐，手写模板时注意） |
| 布局完全没按框走 | 传了草稿格式（`abs`/`xyxy`），没编译成 `abs_centralized`/`yxyx` |
| 画里没有字 | 把字写进了 caption/散文，没放在 `items[].text` |
| 慢 2–3 倍 | 抄了 diffusers 卡片的 50 步 / CFG 3 |
