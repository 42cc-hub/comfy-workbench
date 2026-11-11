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
- **角色名对它是惰性的**：写"Chinatsu、Remielle"会得到四个不相关的女孩；改成外貌描述（发色、瞳色、发饰、服装部件、配饰）就对了。
- **写实是它的强项**；动画风需要一句 style clause，或直接用 2.5D merge。
- 尺寸甜点：**1024×1536**；2K 以上会明显增加人体比例错误。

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
| 人物长相不对 | 用了角色名；换成外貌描述（可从本地 LoRA 的元数据里摘） |
| 慢 2–3 倍 | 抄了 diffusers 卡片的 50 步 / CFG 3 |
