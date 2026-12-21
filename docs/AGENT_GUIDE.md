# dsh-comfy-workbench · agent 速查

工作台 = 本机 Flask 页面 `http://127.0.0.1:7185` + `dsh_plugin`（工具前缀 `wb_`）。
**页面是给人看的**：资产视图点缩略图看大图、勾两张点「对比」看滑动对比、画布页画蒙版/涂鸦/关键点。
agent 不需要把图塞进对话；只有自己要读像素时才 `read_image`（图在 `task/<id>/art/` 下）。

云端编辑/抠图（DashScope）与各主题技能原文见 `docs/skills/`，索引用 `wb_help {topic:"skills"}`；工具是 `wb_tool cloud_edit` / `cloud_cutout`。
提示词方法另有外部技能 `prompt-craft`（[Luxvanyu/prompt-craft](https://github.com/Luxvanyu/prompt-craft)，MIT）：写/改/诊断提示词时优先加载该技能；引用见 `docs/skills/prompt_craft.md` 或 `wb_help {topic:"craft"}`。

## 0. 自己拉起后端时的标准流程

> **最省事：直接调 wb_start** —— 一条 tool call 拉起后端并等健康检查，返回 bind token 与页面任务。下面的手工步骤只在要换 python/端口时用。

1. 用**后台常驻**进程起 `server/app.py`（`Start-Process … -WindowStyle Hidden`，或 harness 的 background job）；
   父 shell 退出就被回收的子进程不可用（Windows 的 job object 会带走它）。
2. 起来后服务端会打印 `READY base=… token=… bind=…`，并把 `base / token / 页面当前任务`
   写进 `D:\dsh_workbench\state\run\bind.json`。
3. 直接 `wb_attach()`（**不传参**）：它会自动读 bind.json，绑到页面当前打开的任务。
4. 任何 wb_* 报"连不上"先调 `wb_probe`：它返回 base、任务列表、ComfyUI 状态和真实报错。

## 1. 工具分工

| 工具 | 干什么 | 注意 |
|---|---|---|
| `wb_attach` | 绑定任务，返回资产表 + 模板表 | **先调它**；不传 `task` 绑最新任务 |
| `wb_status` | 只读快照（资产/队列/是否存在待处理请求） | 不改状态 |
| `wb_handoff` | **唯一**领取页面请求的入口（长轮询） | 领到就 claim，处理完必须 `wb_finish` |
| `wb_run` | 入队一个 job（可 `count` 批量） | spec 决定一切，见 §3 |
| `wb_wait` | **通用等待**：阻塞到有 job 结束或有人提交请求（1..300s） | 排完图用它，别轮询 wb_status |
| `wb_finish` | 关掉请求 | 用 **请求 uid（R0004）**，不是 job id |
| `wb_say` | 在页面聊天区说话（`level=highlight` 会高亮） | 一句话即可 |
| `wb_free` | 让 ComfyUI 卸载模型、释放显存 | 跑完批量后调用 |
| `wb_tool` | 机械工具：**`pose`** / `parts` / `matte` / `mask` / `maskview` / `harmonize` / `composite` / `diff` / `resize` / `stats` / `export` / `mask_people` / **`censor`** / **`edges`** / **`cloud_edit`** / **`cloud_cutout`** / **`delete`** | 产物自动登记成资产；`censor` = 按掩版打码/平涂（`src=@P13, mask=@M01, cell=32, fill=..., cells=[16,32,64], gate_after=true`；掩版空/掩版外像素变化/cell 越界 → 拒绝出图，产物 `parent=@src`、`inputs=[@src,@mask]`）；`edges` = 边缘控制图（**默认 XDoG 墨线 + 1px 骨架**，`src=@P33, long_edge=1600`；`mode=xdog|valley|valley_skel|canny|gray|both`，`canny|gray|both` 是旧 r27 回退；产物黑线白底、`parent=@src`，可直接当 `anima_lllite_any` 的 `init_image`）；`cloud_edit` = 云端图生图/编辑（`src=@P33, prompt=...`，`model=wan2.7-image`，同步 9–50s、约 ¥0.10，输出无 alpha、尺寸放大）；`cloud_cutout` = 云端分色抠图（`src=@P33, target="蓝色弓", refine="blue"` → 白=目标掩版 + 透明底 + 黑底；云掩版对细弦几乎必漏，`refine=blue` 做 7px 邻域蓝色并集补线）；`delete` 是**定向软删除**：`{name:"delete", args:{uids:["@P32","P33"]}}` → 进回收站，页面可还原，不物理删 |
| `wb_import` | 把本机已有的图收进任务 | 可带 `parent="@P0004"` 申报父子关系 |
| `wb_relink` | **改资产图结构**：`parent` 换主来源、`inputs` 重设全部上游（带环检测） | 修错谱系用它，不要新建重跑 |
| `wb_help` | 本速查 | |

`wb_handoff` 返回：`uid / kind / title / text / brief_json / spec_json / refs_json`。
`brief_json` = 页面需求单：`{template, model, aspect, long_edge, denoise, global, step, refs}`。

## 2. token → 真名（最容易踩的坑）

页面下拉给的是 **token**，spec 要的是 **权重文件名**。

| 页面/模型 token | `spec.base`（权重文件名） | 备注 |
|---|---|---|
| `anima-turbo` | `anima-turbo-v1.1.safetensors` | 10 步、CFG 1；**CFG 1 时负向提示完全无效** |
| `anima-base` | `anima-base-v1.0.safetensors` | |
| `anima-aesthetic` / `aesthetic` | `anima-aesthetic-v1.1.safetensors` | |
| `waiAnima` | `waiANIMA_v10Base10.safetensors` | 还要把 CLIP 换成 `waiANIMA_v10Base10_txt.safetensors`（走 `extra_inputs`） |
| `waiIllustriousSDXL` | `Illustrious\anime\waiIllustriousSDXL_v170.safetensors` | IL 引擎，配 `il_t2i` / `repaint_sd` |

| 页面 template token | 模板名 |
|---|---|
| 文生图 `t2i` | `anima_t2i`（IL 用 `il_t2i`） |
| 姿势控制 ControlNet | `anima_lllite_pose` |
| 通用控制（涂鸦/灰度/线稿） | `anima_lllite_any` |
| 底图 + 姿势（二合一） | `anima_lllite_img2img` |
| 底图 + 通用控制（二合一） | `anima_lllite_any_img2img` |
| 整图重绘 `repaint` | `anima_img2img` |
| 局部重绘 `repaint_local` | `repaint_anima`（IL 用 `repaint_sd`） |
| smartCrop `smartcrop` | `upscale` / 局部放大 |

完整模板列表以 `wb_attach` 返回的 `templates` 为准（当前 11 个：`anima_t2i / anima_img2img / repaint_anima / anima_lllite_pose / anima_lllite_any / anima_lllite_img2img / anima_lllite_any_img2img / il_t2i / repaint_sd / upscale / load_preview`）。

## 3. spec 速查

```json
{"template":"anima_t2i","base":"anima-turbo-v1.1.safetensors","prompt":"...","negative":"...",
 "width":800,"height":1200,"steps":10,"cfg":1,"seed":2024,
 "sampler_name":"euler","scheduler":"simple","denoise":1.0,
 "loras":[{"name":"character\\x.safetensors","strength_model":1.0,"strength_clip":1.0}],
 "init_image":"@P0004","mask_image":"@M0001","upscale_model":"4x-AnimeSharp.pth"}
```

- `width`/`height` **必须是 8 的倍数**（`moss_t2i` 是 **16**，工作台会自动对齐）；
- **MOSS-Image**：`template=moss_t2i`，`base` 用 `moss_image_sft_int8_convrot.safetensors`（或 2.5D merge），
  steps 25 / cfg 2.5 / sampler `er_sde` / scheduler `simple`；**不吃 LoRA**（传了会报错）。
  `prompt` 可以是自然语言句子，也可以是**编译后的单行 JSON 布局**（`abs_centralized`/`yxyx`，含 bbox 与画面文字）；
  细节见 **`docs/MOSS.md`**（或 `wb_help {topic:"moss"}`）；
- **尺寸只给一个也能工作**（0.4.6-p13+）：有 `init_image` 的模板（`upscale` 等）会按源图宽高比自动补另一个维度，
  例如 800×1200 的源图 `{"template":"upscale","width":1600}` → 输出 1600×2400；两个都不给时用模板默认宽度再按比例算高。
  没有源图的模板（`anima_t2i` / `il_t2i`）只给一个维度会**直接报错**（以前会静默用模板默认值把图拉变形）；
- **LLLite any 构图控制 / 风格迁移**：`template=anima_lllite_any`，`init_image` 给控制图（Canny/灰度/线稿），
  `width/height` **显式给成控制图尺寸**（模板默认 832×1216 不会自动跟控制图走），`strength 0.8`、`denoise 1.0`、
  `steps 10`、`cfg 1.0`、`euler/simple`，正向写完整内容、**不写风格词**。详见 §12.7 与 `docs/TECHNIQUES.md`。
- `seed=-1` = 随机；`denoise` 省略 = `1.0`；
- denoise 语义：0.2–0.4 改材质 / 0.5–0.6 改比例或换引擎 / 0.8–0.9 改拓扑；
- 引用写法：`@P0004`（资产图）、`@M0001`（蒙版）、`@J0003.out0`（job 的第 0 个输出）、**绝对路径也接受**（自造合成图直接喂）。

## 4. 页面需求单怎么读

`brief_json` 例子：

```json
{"template":"auto","model":"anima-turbo","aspect":"2:3","long_edge":"1600",
 "denoise":null,"global":"蓝发少女，素色背景","step":"基于 P0002 出一张","refs":["P0002"]}
```

- `auto` / `null` = 让你自己定；
- `aspect` + `long_edge` → 自己算出 `width`/`height` 并**凑到 8 的倍数**（2:3 + 长边 1600 → 1064×1600）；
- `refs[0]` 一般是底图、`refs[1]` 是蒙版，对应 `init_image` / `mask_image`。

## 5. 资产编号（per-task，单调不复用）

| 前缀 | 含义 |
|---|---|
| `P` | 图像（生成/放大/重绘/导入/涂鸦/合成） |
| `M` | 蒙版（画布图层、mask 工具） |
| `A` | 标注数据（json，**不参与 gate**） |
| `J` | job |
| `R` | 页面请求 |

**`J` 和 `R` 的编号是 per-task 的**：`test…:J0003` 和 `smoke…:J0003` 同时存在，任何查询都要带 task。

## 6. gate 两段式

- 机器 verdict（`OK` / `REVIEW` / `BLOCK`）由 WD14 判定，**只读、不可改写**；
- 人工只写 `gate_release`：`none` / `human_ok` / `human_block`（页面右键菜单里的 Gate 子菜单）；
- 你不需要自己判 allowed；报告里说清 verdict 和理由即可。

## 7. 队列

串行执行。**一次可以连提交两个 job**：后一个的 `@P` 引用在它开始执行时才解析，所以能吃前一个的输出（「放大 → 重绘」可以一次串完）。`depends_on` 由服务端从 spec 里的 `@` 引用自动推导。

## 8. 常见错误

| 报错 | 含义 |
|---|---|
| `节点 N 的源图不存在：@M0001` | 资产没登记 / 引用拼错 / 跨任务引用了 |
| `图校验未通过` | 节点类、必填字段或引用有问题，看 message |
| `template 不存在` | 用了页面 token（`t2i`）而不是模板名（`anima_t2i`） |
| `ckpt_name/unet_name 非法` | 用了下拉 token 而不是权重文件名，见 §2 |

## 8.5 服务重启会收尾残留 job

后端启动时会调 `store.reap_stuck_jobs()`：把上次停在 `running/dispatching` 的 job 标成 `failed`（错误写「服务器重启时中断（原状态 running）」），并往 `D:\dsh_workbench\state\run\jobs.jsonl` 追加一行 `"status": "interrupted"`（带 template/base/steps/w/h）。所以「卡在 23% 的假 running」不会再出现，看到 `interrupted` 就是上一轮被重启打断的。

## 9. 看图 & 汇报

- 用户看图用**页面**（大图 / 对比卡 / 画布）；你的回复里**不要贴图**；
- 给结论时写事实：耗时、尺寸、seed、gate verdict、改了哪里、还留什么瑕疵；
- 需要自己判读像素时才 `read_image` 原图。

## 10. 端到端例子

```
wb_handoff → brief_json {template:"auto", model:"anima-turbo", aspect:"2:3", long_edge:1200, denoise:null, refs:["P0002"]}
wb_run spec {template:"anima_t2i", base:"anima-turbo-v1.1.safetensors",
             prompt:"1girl, solo, ...", width:800, height:1200,
             steps:10, cfg:1, seed:2024}
wb_say  "J0004 已入队（anima-turbo 800×1200，10 步）"
wb_finish uid=<handoff 给的 R 号>
```

## 11. 补充（v0.4.2+）

**编号变短了**：新资产是 P01 / M03 / D02 / J05 / R01 这种 **2 位**格式（超过 99 自动 3 位）。
老任务里已存在的 4 位编号（如 P0004）保持不变，两种写法并存，引用时照抄页面上的写法即可。

**新增前缀 D**：画布「涂鸦」模式导出的图层是 D##（人手画的），与模型生成的 P## 区分开。
它可以直接当贴图喂给合成工具。

**新增两个标准化操作（不用再写临时脚本）**：
- wb_tool {name:composite, args:{base:@P0004, over:@D01, mode:over|add|screen|multiply|diff, mask:@M01}} —— 叠加；
- wb_tool {name:diff, args:{a:@P0004, b:@P0007, threshold:12, grow:14}} —— 求差，产出「diff 图 + 变化区蒙版」，并返回 changed_ratio。
- wb_tool {name:mask, args:{from_layer:"@D01"}} —— **画布图层 → 二值蒙版**（透明层按 alpha，不透明按最大通道）。repaint 模板只吃红通道，蓝色/深色笔刷图层红通道=0，会静默不重绘；派发时会自动归一（红→alpha→最大通道），全空则 job 直接 failed 报 MaskError，不会再空转。
产物都会记 meta.inputs（参与合成的所有输入 uid），所以**资产图会为它们画出多条虚线**——这是有向图，不是严格的树，多输入、分叉都正常，清理时按 parent_uid（主来源）+ 引用关系一起算。


**前缀 C**：PS 副本（点「用 PS 打开」时服务端建的下游节点，可被覆盖保存）。它只是草稿，读回之后会再生成一个新的 P## 作为正式产物。

## 12. 技巧文档（按需）

wb_help {topic} 直接取；也可以直接读文件：

- 	echniques → docs/TECHNIQUES.md（索引 + 本机实测结论，先看这个）
- prompt / cheatsheet → 提示词结构与速查
- 	ags → tag 审阅与评级口径
- styles / nima → 风格预设、anima-turbo 路线
- pipeline → 完整生产流程
- 	rouble → 报错排查
- gate → 内容安全判定细则
- mask / 
epaint → 定位、蒙版、大画布局部重绘

> 启动后端起不来？直接调 wb_start（一条 tool call），不要去找源码。

## 12.5 参考姿势 → 同姿势新角色（本地骨骼模型 + LLLite）

两步，两步都产出**既有格式**的资产，所以照样进资产图、照样能在页面 Canvas 里改：

1. `wb_tool {name:"pose", args:{src:"@P24"}}` —— 用本地二次元专用骨骼模型（skill 的 `anime_detection_suite` M1 ViTPose，不是 ComfyUI 的 DWPose）识别关键点，产出
   - 骨架图 `P##`（黑底彩色棍，`parent` = 源图）；
   - 标注 `A##`（Canvas 同款 JSON：点=关节点、边=骨架、label=COCO 名，`parent` = 源图）。
   `src` 也可以给绝对路径：不在任务里的图会先导入成 `P##` 当"pose 参考"（同一文件名复用同一个 `P##`），保证标注有底图、谱系不断。
   **多人/误检**：默认 `detect:"largest"` 只取面积最大的那条骨架；要全要 `detect:"all"`，按面积序号挑某人用 `person:0/1/2`。返回里 `data.persons` 给每人的 `bbox/points/area`，`data.missing` 列出缺的关节（vis=0 的点不进标注），需要就用 Canvas 补。
2. `wb_run {spec:{template:"anima_lllite_pose", base:"anima-turbo-v1.1.safetensors", init_image:"@P<骨架>", prompt, width, height, steps:10, cfg:1.0, lllite_model:"anima-lllite-pose-1.safetensors", strength:1.0}}`
   —— 骨架图作为 LLLite pose 控制图（`strength` 1.0 跟着走，0.6~0.8 更松），其余 prompt/LoRA/尺寸照旧。

**骨架配色**：默认 `palette:"openpose"` —— OpenPose-18 配色（关节点/肢体按官方 18 色），并**自动补 neck**（双肩中点）接回躯干，这是 ControlNet openpose 系模型的通用编码；多人调试要一人一色时给 `palette:"person"`。受控实测（同 seed 只换控制图）：单色骨架会带出 `white thighhighs/garter belt` 之类的服装残留，OpenPose-18 色没有 —— 详见 `docs/TECHNIQUES.md`「姿势控制 / LLLite」。

**底图 + 姿势（`anima_lllite_img2img`）的尺寸**：latent 来自底图 `VAEEncode`，所以
- 不给 `width/height` → 输出 = 底图尺寸；
- 只给一维（推荐，如 `width:824`）→ 另一维按底图比例补、对齐 8；
- 两维都给 → 拉伸到该画布（不裁切，长宽比不同会变形，别这么用）。

**改完的点要用起来**：`wb_tool {name:"pose", args:{anno:"@A08"}}` —— 不跑检测器，直接按标注里的点和边重渲染骨架图 `P##`（同一套线宽/配色，parent=底图，`meta.from_annotation` 记来源），拿这个 `P##` 去跑 `anima_lllite_pose`。标注里没边时只画点，会提示一句。

**通用控制（`anima_lllite_any` / `anima_lllite_any_img2img`）**：控制图可以是涂鸦、线稿、灰度块、深度图（3ch，不需要 mask），`lllite_model` 用 `anima-lllite-any-test-like-v2.safetensors`。
已做受控 A/B（18 job，同 prompt 同 seed 只换镜像控制图）：turbo 10 步 / CFG1 / strength 1.0 下 gray/lineart/scribble/depth **全部跟随**（adherence_gain +0.25~+0.30，深度属训练外条件也吃）；**base v1.0 上灰度不生效**（CFG5 增益 0、CFG3.5 仅 +0.06）—— 要用灰度/深度定构图就走 turbo，base 上做构图控制用 lineart。旧 `scribble-1` 增益为负、别再选。注意这是**本机实测默认**（模型卡只给了 inpainting 分支的推理建议），数字见 `docs/TECHNIQUES.md`「姿势控制 / LLLite」。

**识别不准就手改**：资产页勾选【底图 + 标注（+ 蒙版/涂鸦）】各最多一个 → 点「用 Canvas 打开」→ 画布里拖点/加点/删点、补边，提交后生成新的 `A##`（同格式），再拿新的 `A##` 对应的骨架重跑（或先重新 `pose` 一次再改）。Canvas 打开时四类内容会一起读回来：底图、涂鸦（D）、蒙版层（M）、点/边（A）。

## 12.6 MOSS-Image：布局 bbox + 画面内文字

第三个引擎（`template=moss_t2i`，`engine=moss`），独有：**按 bbox 摆元素**、**把指定字符串原样画进画面**，
并且是唯一「自然语言长句 > tag 堆砌」的模型。详细口径（文件、参数、JSON schema、实测耗时、常见错误）见 **`docs/MOSS.md`**，
`wb_help {topic:"moss"}` 也会读它。要点：

```json
{"template":"moss_t2i",
 "base":"moss_image_sft_int8_convrot.safetensors",
 "prompt":"<自然语言句子；或编译后的单行 JSON>",
 "width":1024,"height":1536,"steps":25,"cfg":2.5,"sampler_name":"er_sde","scheduler":"simple","seed":-1}
```

- 尺寸 **16 的倍数**（工作台自动对齐）；不要改模板里的 `SkipLayerGuidanceDiTSimple`（MODEL patch，层 22）。
- **不吃 LoRA**：传 `loras` 会直接报错。角色长相写进自然语言；本地 LoRA 的 `trainedWords` / `ss_tag_frequency`
  可以当"人物特征清单"翻译成句子。
- **JSON 布局**：模型要的是**编译后**的 `abs_centralized` + `yxyx`（原点画布中心、y 向下），
  绝不能把 draft（`abs`/`xyxy`）直接喂进去 —— 工作台会拦下并提示。
  用 `moss-image-prompt-enhancer` 技能：写 draft → `PYTHONUTF8=1 python <skill>/scripts/compile_prompt.py draft.json --output prompt.txt`
  → 把 `prompt.txt` 的内容作为 `prompt`；生成尺寸用 draft 的 `width/height`。
- `label` 只有 `object` / `character` / `text`；画面文字放 `text` 项的 `text` 字段（off-spec 或空 caption 只给 warning）。
- 实测：1024² / 25 步 ≈ 43 s；1536×1024 ≈ 75–81 s（6 GB 卡）。英文短句逐字符正确；**中文长句未验证，仍走云端**。
- **画风**（2026-12-21 六风格实测）：用**媒介句**定画风（photo / 3D CG / anime illustration / cel / sketch / oil），不写 `masterpiece` 类质量词；可抄词表见 `docs/MOSS.md` §「画风：媒介句…」与 `prompt_cheatsheet.md` §1 MOSS 块。
- **bbox_canvas → Layout**（J31/P89 实测）：`bbox_canvas` 画布要开成**生成尺寸**（16 的倍数，如 1024×1536）；每条 bbox 转一个 item（bbox 不改、caption 翻英文、label 用 `character`/`object`/`text`），summary 补画风/镜头/明暗/颜色/光衰减；必须先 `compile_prompt.py` 编译（草稿会被工作台拦下），再 `wb_run` `prompt=编译后的单行 JSON`。同一角色拆多个 `character` 部位框本次可行（n=1）但属非默认，出现重复肢体/换脸就合并回整身框。完整步骤与「MOSS caption / MOSS Layout / Anima tag」三条路线的取舍（含 n=1 的 Turbo 观感更强记录）见 `docs/MOSS.md`。

## 12.7 墨线控制图（默认 XDoG）+ LLLite any 风格迁移（只留构图，丢原图质感）

用途：一期多张图风格不统一（一支扁平干净、一支反复重绘堆积纹理），要把画风统一到底模、但构图仍贴原图。

1. 控制图：`wb_tool {name:"edges", args:{src:"@P33", long_edge:1600}}` → **默认 XDoG 墨线 + 1px 骨架**，黑线白底 P##
   （1600 是实测安全上限）。XDoG 是 Lab L 的 DoG 脊线（σ=0.8, k=1.9, γ=0.995, thr=0.85），零模型、CPU 约 0.2–0.4s；
   实测 1600×1096 对比旧 r27 Canny：Canny 原始边 95.7% 落在 XDoG skel 的 2px 邻域内，另补约 29% Canny 漏掉的低对比线，代价是连通块 727 vs 104、纹理更碎。
   - 1px 线对 LLLite 偏细时加 `dilate:1`；平滑阴影出假线可试 `gate:4~9`；对比度不同要调 `thr`（0.5–4.0，Lab L 绝对差）。
   - 只要构图、不要发丝：`mode:"valley"`（谷值，只覆盖约 62% Canny 边，别当默认）。
   - 旧实现回退：`mode:"canny"|"gray"|"both"`（与 `agent_work/scripts/r27_edges.py` 逐像素一致）。
   - 拓扑/来源：算法抽自视频生成会话的 `edge_ink.py`（`D:\tem\edge_xdog_export`；源 `pipeline_annot3.py` / `pipeline7.py` / `pipeline_sem2.py`）。
   - 产物必入库（`parent=@src`）；批量多出来的资产用 `wb_tool delete` 清（进回收站、可还原），**不要手动删磁盘文件**（会留悬空行）。
2. 提示词：从源图 job 的 spec 取 prompt，剥掉风格词/权重语法，只留内容（谁/在哪/姿势/绳子）；**不加任何风格词**。
3. 投递：

```json
{"template":"anima_lllite_any",
 "base":"SilvermoonMix-Anima1-Evolved-Turbo-V2.3.0.safetensors",
 "prompt":"<完整内容描述>",
 "negative":"worst quality, low quality, blurry, extra fingers, bad anatomy, "
            "kamisato ayaka, lumine, blue hair, nun habit, favonius uniform",
 "init_image":"@P101", "width":1096, "height":1600,
 "lllite_model":"anima-lllite-any-test-like-v2.safetensors", "strength":0.8,
 "steps":10, "cfg":1.0, "sampler_name":"euler", "scheduler":"simple", "denoise":1.0, "seed":-1}
```

- `width/height` 必须给成控制图尺寸（否则模板按 832×1216 的比例算画布）。
- `anima_lllite_any` = 空 latent + 控制图（`init_image` 槽位实际是控制图，denoise 1.0）；
  `anima_lllite_any_img2img` = 底图 + 控制图二合一（denoise 0.8–0.9，原图配色/纹理会残留），**风格迁移别用**。
- **"空 latent" ≠ 空提示词**：只写 `anime illustration` 这类泛化词会让人物/服装跑偏（P89–P91 实测）；
  必须写完整内容描述。
- **分辨率硬规则**：重绘一律在原生尺度（长边 ≤1600），放大永远是最后一步。
  2400 画布整图重绘必崩（P77–P80 同 seed 重跑仍崩），降到 1200 立刻干净（P81–P83）。
- 定稿后再 `upscale`；交付前照常 `wb_tool {name:"censor"}`、`export`。

## 13. 资产图（有向图）维护


**多对一必须申报全部来源。** 局部重绘这类「原图 + 涂鸦/蒙版 → 产物」，只写 `init_image` 会丢掉另一条边：

```json
{"template":"repaint_anima","init_image":"@D02","mask_image":"@M01",
 "inputs":["@P14","@D02"], "...": "..."}
```

`spec.inputs` 里的每个 `@` 引用都会记进 `meta.inputs`，成为产物的上游（`wb_run` 的描述里也写了这条）。

**谱系错了就地改，不要新建重跑**：

```
wb_relink {uid:"P11", parent:"P14", inputs:["P14","D02"]}   # 修主来源 + 全部上游
wb_relink {uid:"P11", parent:""}                            # 清空父节点（变根节点）
```

服务端做环检测，成环的编辑会被拒绝并说明原因。改完资产图立刻重画，不需要重新出图。

## 13.5 人手动改父子关系（页面）

资产页工具栏「建立连线 / 清除连线」：**勾两个资产，先勾的是父、后勾的是子**，点按钮即建立；已连着时按钮变成「清除连线」，再点即断开。卡片右上角会标「父」「子」，避免记错顺序。等价接口是同一个 `POST /api/tasks/<tid>/artifacts/relink`（`{uid, parent}`，`parent:""` 表示清除），带环检测（400「会形成环，拒绝」）。

资产图里的连线现在是**有向箭头**（父 → 子），虚线仍表示 job.spec 派生出来的 init/mask 关系（同样带箭头）。

## 13.6 锁定：边做边定稿 + 清理保护（页面）

工具栏「锁定」（快捷键 **L**）：勾一批资产点一下 → 锁定（紫框 + 🔒）；再点一下（或对已锁定的点一下）→ 解锁。
- **锁定 = 交付候选**：这一期做完后，用户**明确说**"把锁定的当交付材料"时，才跑 `tm.py final mark <task> --locked`（会与已有定稿合并，`final.json` 里 note 记「页面锁定」）。
  ⚠ **锁 ≠ 定稿**：用户只是锁了图（常发生在制作中途，只当清理保护）时**不要**自动跑 `--locked`；锁定本身从不改 `final.json`、也不触发投稿，交付永远由人一句话触发。
- **锁定 = 清理保护**：`清理其它枝干` 会把锁定资产当"保留根"（连同它们的上游）一起跳过；`删除所选` 也会跳过锁定项，要删先解锁。接口层：`POST /api/tasks/<tid>/artifacts/prune` 的返回里有 `locked_kept`；delete 返回 `skipped_locked`；强制删除才传 `force:true`。
- **颜色只做提示、不抢勾选态**：锁定节点紫框（`#a06bff`）、它的上游依赖链粉框（`#ff7ab8`）；被勾选时仍是原来的蓝色选中框。
- 接口：`POST /api/tasks/<tid>/artifacts/lock` `{uids:[...], locked:true|false}` → `{ids, locked_total}`；`/api/meta/tasks/<tid>/summary` 的每个资产带 `locked` 字段、顶层带 `n_locked`。

## 14. 等待与闹钟（别死盯一个 job）

排完图**不要**反复调 `wb_status`，也不要在对话里干等：

1. `wb_run` 返回 job id 后，**立刻去干下一件事** —— 写下一批提示词、调 `wb_handoff` 接用户新提交的需求；
2. 想知道"排的图跑完没有"，调 **`wb_wait {wait_s}`**：它阻塞到「有 job 结束/失败」或「有人提交了新请求」或超时，
   返回事件摘要（`J45 done → P47 1232×1800`）。一次最长 300s，可以连续调；
3. `wb_wait` 开始时会先查「待处理请求」，等待期间也会被新请求立刻打断（事件里有
   `请求 R26 待处理` 就马上 `wb_handoff`，不用等满 wait_s）；超时后再查一次，防止游标
   刚好越过请求。
   闹钟轮询（插件后台）只消费 job 事件，不会把请求事件"吃掉"——所以人在页面上发消息/
   提需求，agent 不会出现"要等 wb_wait 退出才看到"的情况。
4. 另外工作台有**完成闹钟**：绑定会话里，任何 job 结束/失败都会主动推一条
   `[工作台·闹钟] J45 完成 → P47 ...` 的消息（agent 空闲时起新回合，运行中插入）。
   所以"排三张、同时做别的场景"是可行的工作方式：闹钟响了再回来看结果。

判断分工：**闹钟只报事实，要不要继续/交付由人定**。

## 15. 看图纪律（默认不要自己看图）

- **默认不读图、不裁剪放大自查**。agent 看图的效率与准确率都低于人（尤其手指、发丝、文字、服装细节），
  裁剪+放大+反复读还会吃掉大量时间和上下文。
- 把图交给用户判断：页面资产视图点缩略图看大图，选两张点「对比」做滑动对比；
  需要用户确认时用 `wb_say` 说清"哪几张、要看哪里"。
- 只有**用户明确要求**你检查某张图时才看，且只看被点名的那张，看完只报客观差异（尺寸/颜色/区域），不要下"合格/不合格"结论。
- gate 的 `REVIEW` 是给用户看的信号；你不需要为了"确认质量"去跑一遍视觉检查。若用户要求剔除多指/畸形，让用户挑图，你只改提示词重跑。
