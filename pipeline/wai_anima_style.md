# waiANIMA 系列起手：风格 / 质量块 / 参数（2026-10-16 立）

**这份文件是为了解决一个已实测的坑**：同一段内容，质量块与底模换错，整套图会**偏黄偏暖**，
而且抽多少张都一样（"再抽几张"救不了措辞层的错）。

**证据来源**：用户系列图 `C:\Users\Administrator\Pictures\candidate\probe_final\1.png` 的
**PNG `prompt` chunk**（ComfyUI 的 API 图，2771 字节，逐字可读）。
⇒ **凡是有参考图的期，先去读它的 PNG `prompt` chunk**，不要自己拼质量块：

```python
from PIL import Image; import json
g = json.loads(Image.open("REF.png").info["prompt"])   # 节点图：UNETLoader/CLIPLoader/KSampler/CLIPTextEncode…
```

## 一、引擎与采样参数（逐字）

| 项 | 值 |
|---|---|
| UNETLoader | `waiANIMA_v10Base10.safetensors`（`weight_dtype=default`） |
| CLIPLoader | `waiANIMA_v10Base10_txt.safetensors`（`type=stable_diffusion`） |
| VAELoader | `qwen_image_vae.safetensors` |
| KSampler | steps **30** / cfg **8.0** / euler / simple / denoise 1.0 |
| EmptyLatentImage | 竖幅 **832x1216**（方形用 1024x1024） |
| 输出 | `PreviewImage`（落 `temp/`，再由脚本按文件名取回，别写 `output/`） |

起手图：`pipeline/workflow_anima_wai.json`（就是上面这一套的原样备份，可直接提交）。

## 二、正向骨架（四段 + 一条画风尾）

```
masterpiece, best quality, score_7,
<角色块：lumine \(genshin impact\), 1girl, solo, blonde hair, short hair, golden eyes, hair flower, hair ornament,>
<服装/身体块>
<束缚块>
<场景 + 动作块>            ← 每期只换这一段（和它的负面）
<机位块>
soft painterly anime illustration, clean lineart, warm lighting, intricate details    ← 画风尾，逐字保留
```

**画风尾与开头这两行不要改**——它们就是这条系列的"质量块"。反面例子（我第一版用错、结果全偏黄）：

```
✗ score 9, score 8, newest, very aesthetic, highres, absurdres, anime illustration,
  illustration style, soft shading, warm colors, bright, vivid colors, detailed, …
✗ 引擎 anima-base-v1.0 + qwen_3_06b_base（技能模板的默认，不是这条系列的）
```

## 三、可复用的两段（逐字取自 `1.png`）

**裸体围裙 + 绳**（`lumine_daily_bound_20261016` 用的就是这段）：

```
completely nude, bare body, bare back, bare shoulders, bare arms, bare legs, barefoot,
wearing only a white apron, naked apron, white apron with a bib,
the apron covers her chest and her crotch, the apron covers the front of her body, nothing else on,
arms bound behind her back with red rope, wrists tied together behind her back with red rope,
red rope wrapped around her thighs, red rope around her upper legs, thigh bondage, bound thighs,
rope bondage, shibari, bound, restrained,
```

**负面（这条系列的调子，含"围裙下不许有衣服"与"手不许自由"）**：

```
worst quality, low quality, score_1, score_2, score_3, artist name, blurry, jpeg artifacts, lowres, censor,
watermark, signature, text, letters, hanzi,
shirt, blouse, skirt, dress, pants, shorts, underwear, panties, bra, clothes under the apron,
nipples, areola, pussy, exposed breasts, exposed nipples, exposed genitals, exposed crotch,
unbound arms, free arms, arms in front of her body,
outdoors, restaurant, bad hands, extra fingers, extra limbs, bad anatomy, multiple girls
```
> 换场景时**只换场景相关的那几条**（例：`holding the pan in her hand, spatula in her hand, deformed pan,
> floating food` → `she holds the fork in her hand, feeding herself, deformed fork, extra hands`），
> 其余整段照抄。**不要**在负面里加 `nude / naked`（那是这条系列要的正向内容）。

## 四、用法

```bash
# 一条命令出一张（引擎/参数已在命令行给出；提示词写在 pos.txt / neg.txt）
python agent_work/overnight_20261015/gen.py --out out/cand.png \
    --pos-file pos.txt --neg-file neg.txt --seed 910121 --size 832x1216 \
    --unet waiANIMA_v10Base10.safetensors --clip waiANIMA_v10Base10_txt.safetensors
```
（`gen.py` 会把最终图另存一份 `<out>.wf.json` 作为凭据；要复用直接拿那个文件也行。）

## 五、与 `anima-base-v1.0` 的关系

`pipeline/workflow_anima_lora.json` 与 2026-10-13 那批（loose_pieces）用的是
`anima-base-v1.0` + `qwen_3_06b_base`，那是**技能模板的默认**，能跑、但**不是这条系列的调子**。
2026-10-15 那 16 期的底图就是用它出的 ⇒ 已在每期 `status.json.known_gaps` 里标注
**"待用 waiANIMA_v10Base10 重跑"**（先标注、暂不重跑）。
