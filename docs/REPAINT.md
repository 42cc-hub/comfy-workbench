# 局部重绘 & 模板契约（本工作台版本）

> 这份是**我们工作台自己的**接线说明。`docs/skills/local_repaint_bigcanvas.md` 讲的是 SmartImageCrop/SmartImageStitcher 那套大画布方案，**本工作台不用它**（模板已改成全帧 `SetLatentNoiseMask`）。

## 1. 重绘走哪条线

```
LoadImage(init) → VAEEncode → SetLatentNoiseMask(ImageToMask(mask)) → KSampler → VAEDecode → PreviewImage
```

- **全帧采样**：整张 latent 参与采样，只有蒙版区域被去噪；没有裁切、没有拼接、没有二次缩放。
- **输出尺寸 = init 图的尺寸**：模板里**没有** size slot，`width/height` 传了也会被忽略（别以为是 bug）。

## 2. 蒙版格式契约（最容易踩的地方）

模板里是：

```json
"8": {"class_type": "ImageToMask", "inputs": {"image": ["7", 0], "channel": "red"}}
```

所以 **mask 图必须让红色通道表达蒙版**：

| 你给什么 | 结果 |
|---|---|
| 黑底白区（灰度图） | ✅ 正确：白=重绘，黑=保留 |
| 带透明通道的图层（画布 D 层） | ⚠️ 取决于内容：**红笔画出来的 D 层，红通道≈105–188，不是 255** → 得到半透明蒙版，重绘很弱，且**不报错** |
| 画布图层用**蓝色/深色**笔刷涂（RGB 全黑，信息全在 alpha） | ❌ 红通道=0 ⇒ 蒙版整张黑 ⇒ **重绘静默不生效**，任务照样 done + REVIEW（p64 起不再静默，见下） |
| 彩色图片当蒙版 | ❌ 只有红色通道参与，颜色越"红"越像"要重绘" |

**v0.4.6-p64 起的两道保险**：

> 真正坑人的不是"红通道"这个口径，而是**静默**：画的图层红通道为 0 时，重绘一点都不生效，但任务照样 `done + REVIEW`、一条报错都没有（实测浪费过 4 轮）。所以下面第 1 条（提交前校验/归一）比通道口径本身更重要。

1. **派发前归一**（`server/masks.py::normalize_for_repaint`）：红通道白区 ≥0.5% → 原样送；不足则依次退到 **alpha**（画布图层：alpha>8 的像素转白）→ **最大通道**（不透明彩色图），转成「白=重绘」的 RGB 再上传。用的是哪个口径、三种覆盖率多少，都记在 job spec 的 `_meta.mask_check` 里。
   三种口径都 <0.5% → job **直接 failed**：`MaskError: 蒙版是空的：红通道白区 0.00%、alpha …%、最大通道 …%…`，不会再空转出图、也不会假 done。
2. **正规转换路**：`wb_tool {name:"mask", args:{from_layer:"@D01"}}`（可再叠 `union`/图元/`shrink`/`feather`）把画布图层转成 `M##` 二值蒙版，之后当 `mask_image` 用。

**正确做法**：画布导出的 `D##` 图层先转成二值蒙版再当 `mask_image`：

```python
from PIL import Image
im = Image.open("D01.png").convert("RGBA")
alpha = im.getchannel("A")                       # 笔画处 alpha>0
mask = alpha.point(lambda v: 255 if v > 0 else 0)  # 二值化
mask.convert("RGB").save("mask.png")             # 灰度写进三通道即可
```

或者更省事：`wb_tool {name:"mask", args:{like:"@P14", boxes:[...]}}`，或先 `wb_import` 把转换后的图入库再 `@` 引用。

**注意 `@D` 现在可以直接当引用**（`@D01` / `@C02` 都能解析）。p64 起直接当 `mask_image` 也会被派发前归一（alpha→白区），但**要确定性结果就用 `from_layer` 显式转一次**——转换口径记进 `M##` 的元数据，别人接手时不用猜。

## 3. denoise × cfg（本机实测）

| 目标 | denoise | cfg | 现象 |
|---|---|---|---|
| 只改材质/肤色/光影 | 0.55 | 1.0 | 五官基本不动 |
| 改表情/五官/口部动作 | 0.70 | 1.5 | 这一档才真的动 |
| 整图重绘（img2img） | 0.30–0.40 | 1.0 | 70%+ 像素变化，锐度可能下降 |

`anima-turbo` 在 **CFG 1 时负向提示无效**（uncond 不算）；要压掉某样东西必须抬 cfg。

## 4. 重绘后怎么验

1. `wb_asset_detail {id:"@新图"}` → 拿路径、gate、seed；
2. `wb_tool {name:"stats", args:{src:"@新图", ref:"@旧图"}}` → `degraded`（边缘能量掉 >30% 或 p99 掉 >25%）就换 seed 重跑；
3. 看接缝：把两张图丢到页面「对比」（勾两张点对比），别用肉眼在缩略图上猜。

## 5. 各模板吃哪些 spec 字段

| 模板 | 必填 | 会用 | 忽略 |
|---|---|---|---|
| `anima_t2i` / `il_t2i` | prompt, width, height | steps, cfg, seed, sampler, scheduler, loras | init_image, mask_image |
| `anima_img2img` | init_image, denoise | prompt, steps, cfg, seed, loras | width/height（由 init 决定） |
| `repaint_anima` / `repaint_sd` | init_image, mask_image | denoise, steps, cfg, seed, sampler, scheduler | **width/height（无 size slot）** |
| `upscale` | init_image | upscale_model, width（目标宽） | prompt |
| `load_preview` | init_image | — | 其余全部 |

`denoise` 省略 = 1.0；`seed=-1` = 随机；`width/height` 必须是 8 的倍数。
不同模板的**输出节点编号不同**（t2i 常是 9，repaint 是 15），所以产物文件名里的 `n9` / `n15` 不要拿来推断模板——用 `wb_asset_detail` 看 `job` 和模板。

## 6. 谱系

- `init_image` / `mask_image` 用 `@` 引用时**一定**记进 `meta.inputs`，成为产物的上游；用绝对路径时，只有该文件名恰好等于某个已入库资产的文件名才会被认出来，否则**不记谱系**；
- **绝对路径若指向一个未入库的文件，谱系会为空**（不是 bug，是那个文件不是资产）。要它进入谱系：先 `wb_import {path, inputs:["@P14","@D02"]}` 入库，再用 `@` 引用；
- 需要多来源时，`wb_import` 的 `inputs` 数组就是"多父级"的申报方式。
- **重绘/合成这类多对一，`spec.inputs` 里必须写全**（如 `["@P14","@D02"]`），否则资产图会缺边；
- 已经错了就地改：`wb_relink {uid:"P11", parent:"P14", inputs:["P14","D02"]}`，不要新建重跑。

## 时间成本：denoise 不减少步数

ComfyUI 的 `KSampler` 拿到 `steps=N, denoise=d` 时，会先算 `new_steps = int(N/d)` 的 sigma 表，
再取**尾部 N+1 个** sigma（`G:\ComfyUI_new\comfy\samplers.py:1417-1422`）——
**实际执行的采样步数恒等于 `steps`**，denoise 只决定从 sigma 表的哪里开始。

所以"0.3 denoise 的重绘"如果写 `steps=30`，仍然跑 30 步（在 1232×1800 上约 135s）。
要省钱就降 `steps`（如 10），而不是降 denoise。本机实测：`steps=30, denoise=0.3, 1232×1800` ≈ 135s/张；
同样分辨率 `steps=10` ≈ 45s；`824×1200, steps=10` ≈ 17s。单价约 1.7–2.0 s/（MP·步）。

**不要为此改流程**：放大后再重绘是为了在大尺寸上保留/重绘细节，这个顺序是用户定的；
真要提速，先问用户能否接受低步数或低分辨率重绘。
