# comfy-workbench

本机 ComfyUI 的工作台：**独立 Flask 页面（127.0.0.1:7185）** + **薄 DSH 插件**。
页面提交 → 服务端记录请求 → 插件唤醒 agent → agent 只做判断（提示词 / 选用模板 / 看哪里不对）
→ 服务端建图、叠 LoRA、staging、提交、取回、过 gate → 页面自动刷新。
机械操作全部在服务端，agent 不贴路径、不贴图。

提示词写法另参考外部技能：[Luxvanyu/prompt-craft](https://github.com/Luxvanyu/prompt-craft)（MIT，本机装在 `~/.dsh/skills/prompt-craft`，引用与用法见 `docs/skills/prompt_craft.md`）。

```
浏览器(7185)  ←SSE──  Flask 服务（唯一权威：队列/资产/模板/gate/画布）
      │                      ↑ /internal/*            ↓ HTTP
      └── 提交请求 ──────────┘                ComfyUI (7187)
                             ↕
                    DSH 插件 dsh_plugin/（wb_* 工具 + inject/followup 唤醒）
```

## 跑起来

```powershell
& 'E:\conda\envs\sdenv\python.exe' 'F:\dsh_comfyui_interact\server\app.py'
# → http://127.0.0.1:7185     （端口被占用 = 已经有一个在跑，绑端口即单实例锁）
```

ComfyUI 本身要先起来（`G:\ComfyUI_new`，7187，需 danger-full-access）。

## 目录

```
server/          Flask 应用
  app.py           路由（页面 / 队列 / 资产 / gate / 画布 / PS / agent 桥 / SSE）
  store.py         SQLite 唯一权威 + 物理目录投影 + id 分配
  graphs.py        模板 + 槽位 → 具体 API graph（含 LoRA 链插入）
  graph_validate.py 提交前校验（节点存在 / 必填齐全 / 引用有效），不需要 GPU
  staging.py       走 POST /upload/image 送图（不需要对 G: 有写权限）
  runner.py        队列 worker：串行执行、WS 进度、取回归档、gate
  gate.py          复用 skill 里的 wd14_gate（import，不复制）
  comfy.py         只读探针（枚举兼容两种 /object_info 形状）
  comfy_client.py  提交 / history / view / WS 进度 / free
  gpu.py           GPU 显存采样：1 Hz 环形缓冲留 2 分钟，页面 VRAM 曲线读它
  check_state.py   DB ↔ 磁盘对账（--rebuild-status 重建投影）
web/             Jinja + 原生 JS + SSE，无构建步骤
  static/app.js    页面主逻辑（队列、资产、模型下拉、agent 会话）
  static/canvas.js 画布（蒙版 / 橡皮 / 打底色笔刷 / PS 导出回读）
templates/       带 _meta.dsh_slot 槽位的 API graph 基底
dsh_plugin/      DSH 插件（node:* + 自带的 toolkit.js，无外部依赖）
db.sqlite3       唯一权威索引（WAL）
task/<slug>_<date>/   物理隔离的一期：art/ canvas/ wf/ + status.json（workbench 投影写在 wb 块）
agent_work/
  common/        跨任务缓存（缩略图、PS 交换文件）
  runtime/       瞬态：日志、临时脚本
  trash_can/     唯一删除入口
```

## 三条硬约定

1. **SQLite 是权威，磁盘是投影。** `status.json` 随便删，`python server/check_state.py --rebuild-status` 重建。
   ⚠ 投影**只写 `wb` 块，且合并写入**（2026-11-10 修）：顶层 `status/groups/log/standards` 等字段属于 task_manage / pixiv 侧
   （那边 `status.json` 是发布状态的唯一权威），workbench 不写、不清；以前整份重写会把它们抹掉并把 DB 的 `active`
   写进顶层 `status`，造成跨系统写冲突（实测 22 期被反复覆盖）。
2. **资产不可变。** `P0001` 永远指同一张像素；任何修改产生新 id + `parent_uid`。蒙版是 `M####`（不是画面，不过语义 gate）。
3. **gate 两段式。** 机器 verdict（OK/REVIEW/BLOCK）永不改写；人工只动 `gate_release`（`human_ok` / `human_block`）。

## 模板（`templates/*.json`）

| 模板 | 干什么 |
|---|---|
| `il_t2i` | Illustrious / SDXL 文生图 |
| `anima_t2i` | Anima（Cosmos-Predict2-2B）文生图 |
| `moss_t2i` | **MOSS-Image（5.1B DiT / INT8）**文生图：自然语言长句、JSON 布局 bbox、画面内文字（细节见 `docs/MOSS.md`） |
| `anima_lllite_any` | **LLLite 通用控制（any-v2，3ch）**：空 latent + 控制图（`init_image` 槽位实际是控制图）→ 构图受控；**Canny/灰度风格迁移用这个**。`width/height` 显式给控制图尺寸、`strength 0.8`、`denoise 1.0` |
| `anima_lllite_any_img2img` | LLLite any 的图生图：底图(init) + 控制图(control) 二合一、`denoise 0.8–0.9` 保构图；会把原图质感带回来，不适合纯风格迁移 |
| `upscale` | UpscaleModel(4x-AnimeSharp) → Lanczos 到目标宽度 |
| `repaint_sd` / `repaint_anima` | SmartImageCrop + SetLatentNoiseMask + SmartImageStitcher（尺寸回到原图） |
| `load_preview` | 自检：读图→预览，纯 IO 不占 GPU |

槽位约定：节点上 `_meta: {"dsh_slot": "<slot>"}`（`base/positive/negative/sampler/size/crop_size/init_image/mask_image/upscale_model`），
文件头 `_dsh` 声明 `engine`、`base_field`、`roles{model,clip,vae}`；叠 LoRA 时 builder 自己插 `LoraLoader` 链并重连引用。
可选 `_dsh.size_align`（默认 8；`moss_t2i` 是 16）与 `_dsh.prompt_format="moss"`（入队前校验 JSON 布局提示词：
草稿格式会被拒，off-spec label 只给 warning）。

`spec` 长这样：`{template, base, prompt, negative, width, height, seed(-1=随机), steps, cfg,
sampler_name, scheduler, denoise, loras:[{name,strength_model,strength_clip}],
init_image:"@P0004", mask_image:"@M0001", upscale_model, timeout_s}`

## agent 工具（`dsh_plugin/`）

| 工具 | 作用 |
|---|---|
| `wb_attach` | 绑定会话到当前任务，返回资产表/模板表；页面从此会唤醒它 |
| `wb_status` | 任务快照（资产 gate、队列进度、错误） |
| `wb_handoff` | 长轮询领取页面请求（claim 语义，不会重复） |
| `wb_run` | 入队一个 job（服务端建图/叠 LoRA/staging/执行/gate） |
| `wb_finish` | 关掉请求并留一行结论 |
| `wb_say` | 往页面会话区说话（`highlight` 加粗置顶） |
| `wb_free` | 让 ComfyUI 卸载模型释放显存 |

唤醒两条路：拉（`wb_handoff` 长轮询）+ 推（插件定时器盯 `/internal/pending`，
`inject + followup` 唤醒绑定会话；运行中的会话只 inject 不打断）。

**安装 / 卸载**（已完成，配置已备份）：
```powershell
pwsh -File dsh_plugin/install.ps1 -Apply      # 备份 + junction + 写 patch（写入前校验 YAML）
pwsh -File dsh_plugin/install.ps1 -Uninstall  # 移除条目和 junction
```

建了 junction：`~/.dsh/profiles/web/node_modules/dsh-comfy-workbench → F:\dsh_comfyui_interact\dsh_plugin`；
在 `~/.dsh/profiles/web/cordis.patch.yml` 的 `insert` 列表里有一条 `id: comfy-workbench`。
改插件代码后要重启后端才生效（条目没走 `/boot` cache-busting 那一套）。

## 机械工具（`server/skilltools.py` → `wb_tool`）

skill 里的脚本一行不改，包成一次服务端调用：解析 `@P0004` → 建工作目录 → 跑子进程 → 解析输出 →
产物自动登记（蒙版进 `M####`，图进 `P####`）。错误带 stderr 尾巴，不会静默。

| 工具 | 脚本 | 干什么 |
|---|---|---|
| `parts` | `check_parts.py --json` | 人/手/脚/指趾/口塞/掩版检查，返回 `suspicious`、`n_hands`、`hands_state`、person box |
| `matte` | `matte_flat_bg.py` | 抠平背景（SAM，自家渲的 `plain white background`） |
| `mask` | `mask_compose.py` | 合成蒙版：图元 `boxes/ellipses/circles` ± 已有蒙版（`--union/--sub`），`feather` 羽化 |
| `maskview` | `mask_overlay.py` | 把蒙版叠到原图上先看一眼（纯 CPU），花 GPU 前先自查 |
| `censor` | 内置（等价 `mosaic_censor.py`） | 按掩版打码/平涂 → 产物入库（`parent=@src`、`inputs=[@src,@mask]`）→ WD14 前后对比；`cell`/`cells=[16,32,64]`/`fill`/`dilate`/`gate_after`；掩版空、掩版外像素变化、cell 越界都拒绝出图 |
| `cloud_edit` | `bailian_image_edit.py` | 云端图生图/指令编辑（DashScope，同步 9–50s，约 ¥0.10）：`src=@P33, prompt=...`，`model=wan2.7-image`（本账号实测；`qwen-image-edit-max` 404），可选 `refs`；输出 PNG 无 alpha、尺寸会被模型放大；产物 `parent=@src` |
| `cloud_cutout` | `bailian_image_edit.py` + `tools/mask_from_colors.py` | 云端分色抠图：`src=@P33, target="蓝色弓", refine="blue"` → 白=目标掩版 `M##`、透明底 RGBA、黑底 `P##`（`refine=blue` 用掩版 7px 邻域蓝色并集补细弦；细弦断口靠 `grow` 补不上）；`grow`/`tol` 可调 |
| `edges` | 内置（`server/edge_ink.py`，XDoG/valley）+ 旧 Canny 回退 | 边缘控制图（风格迁移第一步）：默认 `mode=xdog`（XDoG 墨线 + 1px 骨架，零模型 CPU 0.2–0.4s；`thr=0.85` 是 Lab L 绝对差、对比度不同要调；1px 偏细时 `dilate=1`），`mode=valley|valley_skel` 备选、`mode=canny|gray|both` 为旧 r27 实现回退；`src=@P33, long_edge=1600, multiple_of=8`；产物黑线白底、`parent=@src`，可直接喂 `anima_lllite_any` |

页面「资产」页顶部有一条工具条（parts / matte）；勾选图片后可直接点「放大 1800 / 放大 2400」（4x-AnimeSharp 排 upscale job，逐张挂到原图下游）。agent 侧走 `wb_tool({name, args})`。

## 画布 = human_canvas editor（直接复用，不自己造）

画布页嵌的是 dsh-man-in-loop 的 human_canvas editor（web/static/human_canvas.html，原文件一行没改，
只把三个 etch('/task'|'/submit') 改成 /api/canvas/* + 带上 location.search），因为人要的是
**多图层蒙版 + 关键点/边 + 注释**，重新实现一遍只会丢功能。

- 两种模式：**栅格**（多图层蒙版）与 **矢量**（关键点 + 边，每项带 label）。
- 顶栏按工作台宽度改窄了（原版在 700px 宽的面板里要横向滚，连「提交」都够不着）：
  - 工具只留常用的四个 —— **画笔 ✎ / 套索 ◯ / 磁性套索 ∿ / 多边形 ⬠**（其余橡皮/魔棒/矩形/椭圆/贝塞尔从界面上撤掉；右键减选仍然等价于橡皮，工具实现代码没动）；
  - 工具、模式、操作全部换成图标，**文字说明挂在 	itle 上，悬停才出**；
  - 半径/不透明度/柔边/容差/涂抹透明度/缩放六个滑条收进一个 **⚙ 弹层**：悬停或点一下向下展开，滑条是**纵向**的；点别处收起。
  - 一行现在是 ▨ ⌗ ✎ ◯ ∿ ⬠ ⚙ ↶ ⌫ ◐ ⤢ 提交，不再出现横向滚动条。
- 入口：资产右键 → Canvas 编辑，或画布页「底图」下拉选一张图后「载入 / 重载」。深链 /?base=<uid> 直接进。
- **提交**：POST /api/canvas/submit。每个**非空**图层登记成 M####（origin=human-canvas，label 用图层 label，parent_uid 指回底图）；
  空图层按 alpha 判空（A.getbbox() is None）直接丢弃——不能按 PNG 字节数判，全透明 832×1216 PNG 压完也有 1KB。
  矢量点/边、注释、图层清单写进 	ask/<id>/canvas/annotation_<时间戳>.json。
- 底图尺寸自动取图像原始尺寸；提交后页面轮询会发现新资产并刷新。
- 之前那个自研的简化画布（单帧笔刷 + 套索）已经删掉了。

点缩略图 → **页面内浮动预览**（不开新标签页）：滚轮缩放、拖动平移、双击复位、点空白或 Esc 关闭。
缩略图和大图预览都在图像底下垫**棋盘格**判断透明度；缩略图保留 alpha（store._make_thumb 存 RGBA WebP）。

## 资产视图：图片 | Canvas 产出，两种清理

资产页拆成左右两块，默认 **2:1**，中间那条分割线可以拖（比例存 `localStorage` 的 `wb-img-pct`）：

- 左「**谱系树**」= 参与了谱系的资产（有 parent 或有 child），**根在左、子代向右**，父节点居中于子树之上（tidy 布局），连线是三次贝塞尔；节点是缩略图 + `P0004` 这样的 id，可勾选、可右键、点图看大图；
  右键节点/游离资产：左列菜单、右列信息卡——job 产物给提示词，蒙版/涂鸦/标注/工具产物给资产信息
  （父/上游/下游、画布图层、蒙版覆盖率、标注点数/边数/备注与点标签、来源 job），原始 meta 可展开。
- 右「**游离资产**」= 既没有 parent 也没有 child 的孤立图 —— 通常就是抽卡抽出来、后来没用上的那些，方便一眼看完再清理。
- 生成新图 = 给它挂一个父节点（job 产物挂 `spec.init_image`，画布产物挂底图），所以树是**自动长出来**的。

**谱系是自动挂的**：画布提交时蒙版/标注的 `parent_uid` = 底图；job 产物的 `parent_uid` = `spec.init_image`；
卡片 meta 上会显示 `← P0004` 方便溯源。

两种清理，都只**搬走**不删除：

| 按钮 | 行为 |
|---|---|
| 删除所选 | 勾几张 → 文件 + sidecar 复制进 `agent_work/trash_can/<task>/<时间戳>_delete/`，写 `_manifest.json`，DB 里 `state='trashed'` |
| 清理其它枝干 | 勾几张当作"采纳的" → 保留集合 = 它们 + **全部祖先 + 全部后代**，其余枝干进 `..._prune/`。先 dry-run 报数再让你确认 |

这就是抽卡的正常流程：抽了一堆只留采纳的一两张，它们的派生（蒙版→重绘→放大）都跟着留，
没参与后续的枝干一次清掉。没有 `parent_uid` 的资产各自算一个根，不会被别人的枝干牵连。

## 验收记录（本机实测）

| 项 | 结果 |
|---|---|
| `il_t2i` 832×1216 / 14 步 / cfg 5 | **38.5 s**，P0004，gate REVIEW(sensitive) |
| `upscale` P0004 → 1200×1800 | **14.2 s**，P0005，3.0 MB |
| `repaint_sd` P0004 × M0001（denoise 0.5） | **33.7 s**，P0006，尺寸回到 832×1216 |
| 模板建图 + `/object_info` 校验（无 GPU） | 6 个模板全部通过，LoRA 链插入正确 |
| 页面请求 → 唤醒 agent → wb_run/wb_finish | 通（`R0003` 由绑定的自检会话自动处理并关闭） |
| **R0004 → agent 自己跑图** | 请求 `kind=task` → 插件唤醒 → agent `wb_handoff` → `wb_run` → `J0008` **25.5 s** → `P0012` 832×1216 → `wb_finish` 写回结论 |
| `parts` 检查 P0004 | **32.1 s**，1 人、`n_hands=0 (not_visible)`、`n_feet=1`、`suspicious: ["foot#1"]` |
| `mask` + `maskview` | 生成 `M0002/M0003` → 叠加图 `P0007` |
| 队列重排 | `POST /jobs/order` 生效（J0007 位置 1、J0006 位置 2） |
| DB↔磁盘对账 | `clean: true` |
| 跑完释放显存 | `POST /free` → VRAM 189 MiB / 6144 MiB |

## 还没做的

- agent 在页面上「正在用什么工具」的实时指示（现在只看到请求/任务/产物事件）。
- `harmonize`（合成后修接缝）、`hf_chunk_download`（下模型）、Blender 控制图这几条还没包成 `wb_tool` —— 它们的参数是路径/场景 JSON，等的是一次真实需求再定形。
- 画布图层仍是固定的两层（蒙版 / 打底），没有任意多图层、没有节点坐标/注释导出。
- **手势只验到能点的那部分**：缩放按钮（50%→63%）、适应、底图载入、展开/多选/用做底图都点过；
  滚轮缩放、中键平移、右键擦、套索画多边形需要真鼠标，我没有在浏览器里跑过 —— 第一次用请留意，不好用我按反馈调。

## License

MIT，见 [LICENSE](LICENSE)。运行时数据（任务目录、`db.sqlite3`、缩略图、回收站）默认放在仓库外，不在仓库与许可证覆盖范围内。
