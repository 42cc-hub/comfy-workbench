# waiANIMA 五类画风配方（直出，可复制）

条件照抄实验：`waiANIMA_v10Base10.safetensors` + `waiANIMA_v10Base10_txt.safetensors` + `qwen_image_vae.safetensors`，
euler/simple，30 步，CFG 8，`896×1344`，**无 LoRA**。换分辨率/采样器/CFG 后未验证。
证据强度：**两轮观测**（第一轮出失败模式 → 第二轮修正），每类 3 主体 × 2 seed（个别主体只跑到 1 张，稳定性表按实际 n 记录）；参考样本每类只有 2–6 张。
**waiANIMA 直出默认风格 = 平滑渐变插画（类 IL，c4）。**

## 判据：参考样本客观值（768px 采样）

| 类 | 一句话判据 | n | mean | sat | lap | hf |
|---|---|---|---|---|---|---|
| 类手绘 c1 | 可见笔刷/草稿线、上色不均、纸感 | 3 | 136.0 | 0.207 | 19.89 | 0.268 |
| 干净赛璐璐 c2 | 硬边两色阴影、色块干净、无渐变 | 2 | 163.2 | 0.272 | 20.21 | 0.287 |
| 类渐变涂抹 c3 | 暖泥色、笔触成块、阴影过渡糊但形体可读 | 2 | 68.0 | 0.255 | 14.11 | 0.238 |
| 平滑渐变 c4 | 细线、喷枪渐变、背景虚化 | 2 | 131.8 | 0.218 | 12.88 | 0.197 |
| 半写实 c5 | 真实材质与光比、几乎无线稿 | 6 | 134.8 | 0.229 | 9.57 | 0.179 |

`sat` 饱和度均值、`lap` 拉普拉斯边缘能量、`hf` 高边缘像素占比。**半写实 lap 最低（9.57）**——
"无线稿"在数值上就是边缘能量低，是五类里最干净的客观判据。

## 结构

段序 `质量段 ; 画风段 ; 背景段 ; 场景段 ; 人物段`，段间分隔符是 **`;\n`（分号 + 换行）**，不是逗号。

质量段（固定，逐字）：
```text
masterpiece, best quality, very aesthetic, absurdres, newest, year 2025, score_9, score_8
```

## 五个配方（正向 / 反向逐字可复制）

### c1 类手绘
```text
(hand-drawn colored sketch, loose pencil construction lines:1.35), (visible pencil and ink pen strokes, uneven line weight:1.3), (watercolor and marker coloring, uneven fills:1.25), (paper grain texture, slight paper white showing through:1.2), (simple loose shading with visible strokes:1.2)
```
```text
worst quality, low quality, score_1, score_2, score_3, blurry, jpeg artifacts, screentone, halftone dots, manga panel, monochrome, grayscale, clean vector lines, perfect uniform lineart, 3d render, photorealistic, glossy plastic skin, text, watermark, signature
```
- 反向必须压 `screentone / halftone dots / manga panel / monochrome`：不压就出**黑白网点漫画稿**（第一轮 lap 71.5 vs 参考 19.89；第二轮 34.13，仍偏密）。
- 正向别让它变成"干净线稿"：反向同时堵 `clean vector lines / perfect uniform lineart`（同上两轮观测）。

### c2 干净赛璐璐平涂
```text
(clean cel shading with flat solid colors:1.3), (crisp uniform thin outline:1.3), (hard-edged two-tone shadows:1.25), (no gradients, flat color blocks:1.2), (clean balanced colors, comfortable saturation:1.15)
```
```text
worst quality, low quality, score_1, score_2, score_3, blurry, jpeg artifacts, soft airbrush gradient, painterly brush strokes, muddy shading, 3d render, photorealistic, grain, oversaturated, neon colors, text, watermark, signature
```
- 饱和度写死 `comfortable saturation:1.15`：不写 Anima 会飙荧光色（第一轮 sat 0.628 vs 参考 0.272；第二轮 0.307）。
- 反向 `soft airbrush gradient / painterly brush strokes` 必须留：漏了就会被拉回喷枪渐变（两轮观测）。

### c3 类渐变涂抹（类 turbo）
```text
(semi-painterly shading with softened gradient shadows:1.3), (slightly muddy mid-tones, uneven color blending:1.25), (moderate contrast, warm slightly dirty palette:1.2), (soft brush edges but clearly readable shapes:1.25), (visible paint texture and brush patches:1.2)
```
```text
worst quality, low quality, score_1, score_2, score_3, blurry, jpeg artifacts, washed out, lost details, muddy silhouette, unreadable shapes, paint splatter, color splash, red splatter, clean vector lines, flat cel shading, engraving, cross-hatching, monochrome, neon colors, text, watermark, signature
```
- 反向必须堵 `paint splatter / color splash`：写 `gradient smearing / brush patches / color bleeding` 会直接出**泼漆海报**（第一轮观测）。
- 同时必须堵 `washed out / lost details`：否则糊成一块米色（衬衫变纯色，第一轮观测）；正向留 `clearly readable shapes`。

### c4 平滑渐变插画（类 IL）— **默认**
```text
(smooth airbrushed gradients, soft volumetric shading:1.35), (warm rim light, gentle ambient occlusion:1.25), (thin clean lineart, polished rendering:1.25), (rich but smoothly blended colors:1.2), (soft luminous skin shading, no speckles:1.2)
```
```text
worst quality, low quality, score_1, score_2, score_3, blurry, jpeg artifacts, rough sketchy lines, hatching, hard cel flat shading, muddy colors, 3d render, photorealistic, grain, cyan spots, blue speckles, chromatic aberration, text, watermark, signature
```
- 高光写成 `warm rim light`，并把 `cyan spots / blue speckles` 放进反向：不写就会在皮肤上撒**青蓝光点**（第一轮观测）。
- 想更贴参考可把 `rich but smoothly blended colors` 从 1.2 降到 1.0（生成 sat 0.334 vs 参考 0.218）；**默认配方仍用 1.2**（实测那一版）。

### c5 半写实
```text
(photorealistic 3d anime render:1.3), (natural matte skin with soft subsurface scattering:1.3), (no lineart, soft blurred edges:1.3), (realistic fabric, hair and room materials:1.3), (soft diffused window light, cinematic depth of field, subtle film grain:1.25)
```
```text
worst quality, low quality, score_1, score_2, score_3, blurry, jpeg artifacts, lineart, cel shading, flat colors, anime screencap, rough sketch, hatching, oversaturated, heavy black outline, rubber doll, inflatable, plastic joints, glossy wet legs, text, watermark, signature
```
- 皮肤写 `natural matte skin with soft subsurface scattering`，反向补 `rubber doll / inflatable / plastic joints / glossy wet legs`：写 `waxy glossy skin` 会出**充气橡胶娃娃**（第一轮观测）。
- 生成偏柔（lap 5.42 vs 参考 9.57）：要贴近需在正向补材质细节（布料纤维、发丝分组），不是调权重（两轮观测）。

## 稳定线

同配方、同主体、只换 seed：`sat` 波动 **≤13%**、`lap` 波动 **≤11%**（每组 n=2，两轮观测）。
类渐变涂抹最松（CV sat .127 / lap .093）——它的定义就是"过渡糊、允许不均"，容差天然更大；其余四类 cv ≤.11。
超出这条线说明正向里混进了互斥描述（典型"又 flat 又 painterly"）。
**五类反向必须互相堵住其它四类的标志词**（见各条反向段）：不堵就串味（两轮观测）。

## LoRA 建议

- **半写实 / 平滑渐变**：可挂角色 LoRA `0.6–1.0`。
- **类手绘 / 干净赛璐璐**：建议**不挂**，靠名字 tag —— LoRA 会把画法拉回它训练时的风格。

## 用在 turbo 打底 → waiANIMA 精修路线时

`anima_turbo_route_workflow.json` 是 **turbo 打底 → waiANIMA denoise 0.35 精修**。
**本报告未实测精修轮（只测直出）。** 推断：denoise 0.35 主要重绘细节，风格段影响应弱于直出 —— **未验证**。
要在精修轮换画风，需把 denoise 提到 0.5 以上再验（会改比例，同样未验证）。
