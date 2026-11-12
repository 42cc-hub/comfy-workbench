# pipeline —— 工具与可复用模板（任务无关）

只放**换任何题目都用得上**的东西。每期的产物（工作流实例、候选图、文案）放 `../task/theme<日期>/`。

| 文件 | 用途 |
|---|---|
| `workflow_anima_lora.json` | Anima + 角色 LoRA 起手模板（带 `EXPLAIN_THE_SCENE_IN_A_SENTENCE_HERE` 之类占位符，直接改成当天场景） |
| `workflow_illustrious.json` | Illustrious（SDXL anime）tag 式起手模板 |
| `workflow_anima_inpaint.json` | **掩膜局部重绘**模板：`LoadImage→VAEEncode→SetLatentNoiseMask→KSampler`，只有 mask 内被加噪，mask 外基本不动 |
| `workflow_upscale_4x.json` | **放大**模板，默认 `4x-AnimeSharp.pth`（插画/线稿最佳档）。1216×832 → 4864×3328；交付尺寸可在后面接一步降采样回 2× |
| `make_grid.py` | 候选图拼成对比图，给人挑 |
| `make_inpaint_mask.py` | 生成**粗矩形**局部重绘遮罩 |
| `make_diff_mask.py` | **差分遮罩**：比对原图与人手改后的图，自动得出该重绘的区域（含膨胀 + 羽化）。人机协作用它，人不必另画遮罩 |
| `check_docs.py` | **收尾体检**：编码（乱码 / U+FFFD / BOM 政策）、文档里的死引用、目录体积。每次清理后跑一遍，退出码非 0 表示有问题 |
| `annotate_deleted.py` | **清理后的收尾**：跑一遍 `check_docs.py`，把每条死引用所在行补上「（整理时已删除）」。`check_docs.py` 认这个标记，所以记录留着、检查也过 |
| `comfy_run.py` | **提交并落盘一次出图**：`python comfy_run.py <wf.json> <out.png> [--timeout 1800]`。存在的理由：`comfy_generate.mjs` 的轮询上限写死 300 s，而 4 MP 一次采样就要 326 s，会误报"没做完"。**读操作内置重试**：ComfyUI 加载权重时会阻塞事件循环、listen backlog 拒连，一次抖动曾两次丢掉已经渲染好的图（2026-09-21，产物其实在 `output/` 里是好的）；提交 POST 仍是单次，避免重复提交 |
| `layer_to_mask.py` | **人机协作的入口**：把 `human_canvas` 导出的图层 PNG 转成软遮罩（膨胀 + 羽化）。`python layer_to_mask.py --layer layer_L1.png --out mask.png --dilate 12 --feather 4` |
| `char_crop.py` | **裁到遮罩框**再重绘（遮罩只给"在哪"、不给"多大"；不裁的话场景先验会把主体画小）。`char_crop.py sky --base IMG --mask IMG --margin 60` |
| `char_paste.py` | 把上一步的重绘结果**按软遮罩贴回**原画布；配合 `crop_<name>.json` 使用，遮罩外逐像素不变 |
| `fetch_url.py` | **走代理下载**：本机 shell 无直连外网（HTTPS 被 schannel 挡住），只有「代理 `127.0.0.1:6132` + Python」这条路能下东西。`--head` 可只探大小 |
| `console.py` | **控制台/管道输出卫生**（2026-11-11）：中文 Windows 控制台是 GBK，`✓`/`✗` 不在码表里，`print` 会 `UnicodeEncodeError` 把整个命令打断。脚本入口最早处 `import console; console.setup()` —— 真实控制台（isatty）保留本地编码、管道/重定向改 UTF-8（agent harness 按 UTF-8 解码管道，GBK 字节流会把中文变成乱码），两种情况都 `errors="replace"`；再把 `✓/✗/★` 换成 `[OK]/[X]/*`。不改控制台代码页、不改文件编码 |
| `pixiv_upload_bridge.py` | **投稿任务服务**：把 `job.json` 里点名的图片**按字节**送给油猴脚本（网页 JS 读不到本地路径），并把脚本回执追加成 `.log` 供 agent 读。只监听 `127.0.0.1`，**用完即停** |
| `probe_tag_count.py` | **pixiv 标签作品数 + 样例**（一次 ajax 请求同时拿 `illustManga.total` 和最新作品）：`--samples N` 给每个标签带 N 条样例（title + 前 10 个共现标签），`--json` 给 agent 解析（`{tag,count,error,samples}`），`--selftest` 不联网验契约。**失败打 `n/a`、异常只进 stderr，绝不把错误文本塞进计数列**（2026-11-12 修：之前 SSL 抖动会让 `suggest` 推荐出垃圾）。计数口径 = `s_mode=s_tag` 的 `total`，**与 tag 页 HTML 的 illustrations 口径不同，不可跨口径比绝对值**。规则：人名/角色标签未看样例不许定名（`docs/pixiv_STANDARD.md` §3）；`tm.py tags probe … --task <期> --group g1` 会把本次探测（谁/何时/每个标签的 count+样例）落到 `publish/g1/tags_evidence.json`；该文件名已进 `tidy_published.standard_keep` 白名单，清理与 `check_tasks` 都不会把它当"标准外文件" |
| `publish.py` | **投稿记录的唯一写者**（2026-11-10 合并，用户点头的 T2）：`check` / `start` / `record`。`record` 一次回填三处 —— `status.json`（组 published + artwork_ids/urls + log[]；**全组发完才把期状态改成 published**，部分发布保持原状态）、`job.json`（`published_ids/urls/published_at`）、`final.json`（`groups[].artwork_ids/urls`、`finals[].artwork_ids`）；**`task.json` 一个字段都不写**（那是 workbench 注册元数据）。组名认 `g1` / `publish/g1` / job id；多 id `111,222 --url u1,u2` 配对；重复记录幂等；`record --selftest` 造临时任务目录跑全流程（含 task.json md5 不变断言） |
| `backfill_published.py` | **一次性回填**（2026-11-10，配合写路径合并）：把只有 `job.json.published_ids` 证据、`status.json` 里还没有组记录的老期补成自描述。**只认一级证据**（README/文本里的作品链接永不写盘）；只补缺不覆盖（冲突只打印、不写）；**老路径组按 label/id 认领**（迁移前 `uploads_job/g1/job.json`、`job.json`+`key:"."` 与磁盘 `publish/g1/job.json` 对不上，只比路径会插重复组；命中但路径不同记 `path_mismatch`，只报告不改写）；期状态只在「全组都有 id」时收敛 `published`，`status.json` 是合法词表外旧值（`active`）的一律不推断、列「需人定」。默认 dry-run，`--apply` 才写（`status_lib.save` 自动 `.bak`），幂等；`--selftest` 造临时期自测（含两批老路径写法） |
| `pixiv_uploader.user.js` | **油猴投稿代理**（v0.6.0）：读一份 `job.json` 一键配齐**图片 + 标题 + 说明 + 全部设定项 + 标签**（`submit=true` 才点投稿）。**插画页与小说页都支持**（小说＝逐张上传挿絵拿 `[uploadedimage:ID]` → 把正文里 `{{IMGN}}` 换成标签 → 标题/说明/设定/中文标签）。幂等，可重跑。安装地址见下 |
| `new_task.ps1` | 开一期新题目：建目录树、复制工作流模板、生成 README 骨架 |
| `prompt_writing.md` | 提示词写法 + **角色块（默认版 / 换装版）+ 绳缚题材 + 借词规则**（权威版在 skill：`skills\comfyui-image-generation\references\prompt_writing.md`） |
| `POST_TEMPLATE.md` | 投稿计划模板 |
| `data/lora_trigger_words.txt` | 本地 121 个 LoRA 的 civitai 元数据摘录（`trainedWords` / tags / 说明）。想知道"某个效果本地有没有可借的词"时查它 |
| `build_lora_trigger_words.py` | 上面那份缓存的**生成器**（原来是次性生成、LoRA 改名后留死键）：无参整份重建；`--inspect <子串>` 单看一个 LoRA —— `.metadata.json` 的 trainedWords 为空时，从 safetensors 头部 `__metadata__.ss_tag_frequency` 按频次挖真触发词（克拉蕾 `claret flint (zenless zone zero)` 199/199 就是这么查出来的）；`--selftest` 造假 safetensors 自测 |
| `canvas_mask.py` | **人机协作的另一入口**：把 `human_canvas` 的**两层**（L1 要重绘 − L2 要保留）合成软蒙版，可 `--box` 限定范围。人涂不精确没关系，保护层是给他"别碰这里"的开关 |
| `red_mask.py` | **通道分离取"正红"区域**（自动定红绳/红布范围，不劳人涂）：HSV 色相 ≤`--hue-max`、饱和度/明度下限 → 连通块按面积筛 → `--drop` 框丢掉误选（红蒲团、暖棕地板、橘猫都能排掉） |
| `cloud_patch.py` | **把云端（百炼/GPT-image）改好的裁切块合回原图**。`rect`＝整块矩形；`bird`＝只合并主体轮廓（旧∪新剪影膨胀羽化），背景逐像素保留原图，羽化环取更暗的一侧防光晕；`--match-sky` 先对齐云端天空色调；**红绳像素任何模式都保留原图**（编辑模型必改绳走向，羽化救不回来） |
| `merge_masked.py` | **按蒙版把外部结果贴回**（羽化过渡）并顺手核对"对方有没有越界改"：云端工具守不住蒙版外侧（GPT-image 实测蒙版外仍有 3.57% 像素差 >12，且与错位无关——±6px 平移最佳仍是 0,0） |
| `composite_split.py` | **两版按竖线合成**（`--split/--feather`）：例如身体段用 0.3、天空段用 0.5，交界沿主体方向过渡 |
| `patch_local_il.py` | **IL（Illustrious）版局部重绘**：与 Anima 版 `patch_local.py`（那份随 `wall_arrest` 实验目录清掉了）同一套裁切→采样→回贴逻辑，只是栈换成 Illustrious＋角色 LoRA（要保住角色脸型时用；`--lora-strength` 真的生效） |
| `sheet3.py` | **同区域叠 N 张图**做 1:1 对比（带中文标签）：`sheet3.py OUT.png x0,y0,x1,y1 --labels a,b IMG1 IMG2` |
| `crop_view.py` | 裁一块并叠坐标网格（定位/量坐标用） |
| `ascii_map.py` | 把一块区域打成 ASCII 图（R=红绳 / S=肤色 / .=背景），用来**量出蒙版边界**再下手 |
| `img_metrics.py` | **两图差异 + 蒙版内外 + 锐度的数字指标**（局部重绘后第一件事就是看这个）：`MAD`、`>2/8/16` 占比、给 `--mask` 分报蒙版内/外 + 覆盖率 + 「蒙版外 >3% 判超噪」的提示，`--sharp` 给 Laplacian 方差；`--thresh 12,40,80 --bbox` 保留原 `diff_report.py` 的老口径（该脚本已并入本工具）；尺寸差 1px 时按较小尺寸对齐并明确警告（重绘产物常少 1px）；`--selftest` 造图自测 |
| `series_reskin.py` | **系列图「换人重绘」取参**：读一组 PNG 内嵌的 ComfyUI API 工作流，分出正/负向、抽 seed 与尺寸、按替换对（`--map` 多对 / `--from --to` 单对）换角色提示词，导 JSON 供 `wb_run` 逐张用；`--list` 只看；`--selftest` 造 PNG 自测 |
| `publish_bridge.py` | **投稿桥一次性起停**：`start --job <job.json>` 起桥并自检 `/ping` `/job` `/file`(sha) `/userscript`(版本)，`status` 看 pid/job，`stop` 杀进程树并确认端口释放；状态文件在 `<task_manage>/.state/bridge-<port>.json`。只起停进程，不点投稿、不写 job.json（作品 id 仍走 `tm.py publish record`）；`--selftest` 全流程自测 |
| `clear_queue.py` | 起重活前清 ComfyUI 队列（`/interrupt` + `/queue {clear:true}`） |
| `check_artwork.py` | **读已发布作品的作品页数据**：走 `ajax/illust/<id>` 读回标题/说明/标签/`aiType`/`xRestrict`，`--job` 可与本期 job.json 逐项比对（pixiv 会自动塞"翻译标签"，脚本会标出来）。**⚠ 已不在常规流程内**：机侧不做线上核对（用户 2026-10-13 定，见根 README §⑨），只在他明确要求查某件作品时手动用 |
| `list_staged.py` | **"还有哪几期没发"**：全部读 `status_lib.from_disk()` 的组状态（**别再靠记忆**），并**分两栏**：待发布（期状态 ready/published/submitting）与**制作中**（期状态 `design`/`producing` —— 组建好了但还没渲染/定稿；2026-10-13 加，之前这种期会被当成"待发布"，实测刚建期的 `loose_pieces_20261013` 就撞上过）。`--all` 连已发布一起列。已发布判据与 `build_task_index.py` 同源 —— 这份是"只列待发"的轻量版 |
| `status_set.py` | **改 `status.json` 的唯一参数化入口**（2026-10-13 建，用户要求）：`--status/--phase/--note/--log/--gap/--artwork`，`--dry-run` 只看差异。**先校验**（状态词表；`published` 只允许"本期所有组都已发布"时写 —— 部分发布必须保持 `ready`；文本不许含 U+FFFD/乱码特征/控制字符；`--artwork` 必须是纯数字）→ 走 `status_lib.save()`（自带 `.bak`）→ **读回复核**（JSON 可解析、`schema` 未变、无 BOM、以 LF 结尾）。**agent 不许再用一次性脚本拼字段写 `status.json`**（值必须从参数进来、由脚本把关） |
| `build_task_index.py` | **期清单写进 `../task_index.json`，不写进 README**：扫 `task/*/` 的标准化文件（各期 `job.json` 的 id/标题/类型/张数/`published`、`README.md` 的标题行与作品链接、子目录布局）生成全量清单（`status`／`artwork_ids`／`jobs[]`／`flags`）。已发布判据直接调 `list_staged.resolve()`；缺 `job.json` 的期改看 README 里"已发布＋作品链接"同窗出现。`flags` 记缺口：`no_readme`／`missing_upload_files`／`no_job_json`／`partially_published`。**期状态一律取期自己声明的值**（`design`/`producing`/`ready`/…；部分发布的期保持 `ready`，`staged` 只是组状态、不当期状态用；2026-10-13 修，摘要里单列"待投稿 N"）。收尾跑 `--check`（不一致退出码 1），要看表跑 `--md`，CJK 输出加 `-X utf8`（坑 23） |
| `check_tasks.py` | **每期目录标准化的校验器（2026-09-30 起）**：只读跑一遍全部任务，报 `error`（单元缺 `job.json`/`status.json`、交付目录里混了非图片、job.json 点名的图找不到、`status.json` 与证据矛盾、`keep` 条目越界）与 `warn`（缺 README、缺工作流目录、`keep` 指向不存在的路径/通配没命中、已发布期还留着标准外的辅助脚本）。**布局一律按任务级 `status.json.dirs` 认**：v3 的投稿单元＝`uploads_job/g<N>/`、图在 `uploads_img/`、工作流在 `uploads_wf/`（2026-10-13 同步；此前写死 `upload/` ＋ "job.json 必须在单元根"，害**每个 v3 期吃 3~4 条误报**、真问题被淹）。另报两类"声明 ≠ 实况"：①`dirs` 的 `img`/`job`/`wf` 指向不存在的目录（只在真用了 v3 槽位的期查）；②`keep` 条目首段与 `dirs` 键名不符（如 `keep: ["ps/"]` 而 `dirs.ps="ps_edit"` —— 这种条目**保护不了任何东西**）。`--fix` 就地标准化（**旧约定**：job.json 提到单元根、成稿图归 `upload/`、`wf_*.json` 收进 `wf/`、缺 `status.json` 按证据建，**不删东西**；**v3 一律不动**，否则会把交付物搬错位置）；`--set-status <目录> <状态> --artwork ID --note …`、`--gap finals_missing` 同前。标准结构与 `status.json` 字段（含 `keep`）见根 README「每期任务目录的标准结构」，这轮同步的来龙去脉与数据修正见 `../metadata_fix_20261013.md` |
| `tidy_published.py` | **已发布期的归档清理**：只留「`upload/` 全留 ＋ `wf/**` ＋ `README.md` ＋ `job.json` ＋ `status.json` ＋ `description.txt`/`job.json.log`」，外加 `user_work/`/`user_candidates/`/`final/`、`novel/`、blender 场景 spec 与 `refs` 文本、任务根的笔记类 `.md`、以及**每个单元 `status.json` 的 `keep` 清单（优先级最高）**。`--dry-run` 先看清单，`--apply` 才删（并把每条删除自动写进 `../cleanup_log_<日期>.txt`）；**`--standard`** = 连辅助脚本、裸 `.json`/日志、中间图、**`ps*`/`canvas_*`/`masks*`（人的 PS 手改稿与画布蒙版 —— 2026-10-01 用户授权"也可以清理"）**一起清；`--strict` 更激进（连 `user_*`/源件也删）。已发布判据复用 `list_staged`，无 `job.json` 的手工投稿期按 `status.json` 认。**成稿的"交付目录"以该期 `status.json.dirs.img` 为准**（期根与各单元的 `status.json` 都读，兜底 `upload`／`uploads_img`）——2026-10-13 修：安全网原先写死字面量 `upload/`，`uploads_img/` 的期被误判成"成稿不在交付目录"，于是把全期同名副本（含被取代的 `art/final_prelock/**`）全当成"最后一份"保护起来、本该清的赖着不走（`check_tasks.py` 只报一条 warn，属静默失效） |
| `rope_texture.py` | **绳子走向提取 + 程序化绞绳纹理**（不需要模型）：`path` 从人涂的区域/蒙版/成品图里抽出中心线、弧长、粗细（从**成品图**抽绳要加 `--drop-blobs`：画面里的红桌布/红印章也是红的，但形状是团块 —— 判据 面积/(π·最大内切半径²)，实测绳带 4.6–55、团块 1.6–3.4，默认阈值 4；人画的引导线**不要开**，打结处本来就是团块）；`render` 沿走向画绞绳（股数·节距·**全局光照方向**·接触阴影可调），输出 layer / mask / **给 LoadImage 的反相 alpha** / composite。绳子的样子是"中心线的函数"（螺旋相位 = 弧长/节距 + 周向角），所以可程序化，且能直接当重绘模型的先验 |
| `rope_segments.py` | **把骨架拆成"节点 + 连续条状段"，并判定 交叉(X) / 打结(K) / 毛刺**：连通块法挖出条状段（构造上连续），判据用**鼓包比**（节点处 DT 最大值 / 臂平均半径；两根等粗绳垂直交叉理论值 √2≈1.41，实测 1.44–1.51）+ **臂配对共线度**（全配上=交叉，配不上=打结）。`--selftest` 用合成三例（干净曲线/十字/三股重叠）验收。输出 `strip_paths.json` 可直接喂给 `rope_texture.py render` |
| `knot_presets.py` | **预置绳结**：把"绳结"翻译成工作台能吃的矢量（锚点 + 每段 Z）—— 求曲线自交 → 在自交处切段 → 按**交错结（alternating）**的规律"沿绳走一上一下"设 Z（这正是 Knot Atlas 里 Gauss/DT code 记 O/U 的同一件事）。收录**核对过交叉数**的四个：单结 1、蝴蝶结 2、三叶结 3、八结 4（`--selftest` 会打印"自交数 / Z 一致数"，两者不等就别用）。参数曲线取自 KnotPlot 那类画法（三叶结 `sin t+2sin2t`、八结 `(2+cos2t)(cos3t,sin3t)`）。**平结/双套结/称人结暂未收录**：手写控制点不收敛（4 组候选都只有 1 个交叉），应改用 **braid word** 构造（辫词自带"谁压谁"）。同一套机制也给工作台提供了「选中曲线：自交处自动切段＋交替 Z」 |
| `rope_studio.py` | **绳子工作台（PyQt5，跑在 `E:\conda\envs\sdenv`）**：**可回编的矢量绳** —— 一条绳=一条贝塞尔曲线（左键逐点打锚点，曲线过点，右键/回车结束），曲线由锚点切成"段"，**Z-order 的最小单位是"段"**（所以一条绳能和自己打结：自己在自己上面/下面）。三层选择模式同 Blender：**对象**（整条：拖动平移/复制/删除/整体 Z 上下移）、**节点**（拖动锚点/细分插入/删除/在该处断开成两条）、**段落**（该段 Z 上移下移一层/细分/删除=断开）。Z 列表列出所有段（下面=被压住）。另可**插入预置绳结**（见 `knot_presets.py`）或对选中曲线**自动切段＋交替 Z**。**生成纹理**按 Z 升序做画家算法：每段先投自己的阴影（按光照偏移）再画自己 ⇒ 交叉处"下股被压断＋接触阴影"自动；段两端各延长半个线宽，同层相邻段不露缝。**全局光照**：拖面板上的光照表盘给出一个屏幕方向（点=光源那一侧，八向都有标签），绳子就按它分成向光面/背光面 —— 方向与世界坐标绑定，所以绕圈/打结的绳明暗面一致（旧的标量 --light 是高光在横截面坐标上的位置，会跟着走向转，只适合单根直绳；仍保留兼容）。接触阴影也按同一方向落在背光侧。另有保存/载入场景 JSON（每段带 Z）、**导出 SVG**（一段一个 path、按 Z 顺序=文档顺序表达叠压）、载底图、存 PNG、参数滑块。`--selftest` 离屏自检（含坐标序与编辑功能断言） |
| `mahjong_tiles.py` | **程序画麻将牌面 + 四点透视贴图**（模型画不对牌面，主 README 坑 31）：`m1..m9` 万 / `p1..p9` 筒 / `s1..s9` 索 / `z1..z7` 东南西北中发白 / `b` 牌背，共 34 种正面。`sheet` 出自检对照图；`paste --base in.png --out o.png --tile m1 --quad x1,y1,...,x4,y4`（TL,TR,BR,BL）把牌按透视贴到画面上，可重复。用在"牌面要有语义"的镜头（散牌 / 和牌 / 牌背记号） |
| `strip_bom.py` | 去 UTF-8 BOM（`.ps1` 之外的文件都不该带 BOM，见下） |

> **标题 / 标签 / 简介都不标 AI**（2026-09-26 用户重申，已写进 `templates/`）。
> 合规申报完全由投稿页的「AI生成作品=是」承担，**不要**在标题后面加 `／AI生成`、
> **不要**加 `AIイラスト` / `生成AI` / `DSH` / `DeepSeekHarness` / `ComfyUI` / `waiAnima` 这类技术性标签，
> 简介也只写内容（故事/台词/一句感谢），不写制作过程或合规声明。
> 标签额度全留给**内容**：人物、作品、题材、当天情境。
>
> **图上也不叠 AI 角标。** 画面保持干净；历史上有个 `stamp_ai_label.py` 会往图上盖 `AI GENERATED` 徽章，
> **该做法已废弃，脚本已删除**；不要重新引入。

## 每期目录约定（2026-09-30 标准化；校验器 `check_tasks.py`）

```
task/<期名>/                     任务根
├─ README.md      本期干什么、怎么做的、结论与未完成事项
├─ wf/            工作流 JSON（复现路径）
├─ job.json       上传信息（标题/说明/设定/标签/files/submit）┐
├─ status.json    状态（design/producing/ready/submitting/published）+ 作品 id + **keep 清单** ├ 投稿单元
├─ upload/        最终上传的图片（**只放图**，配置不进这个目录）              │
├─ description.txt（可选，job.json 的 descriptionFile）                       │
└─ job.json.log   （可选，投稿回执）                                        ┘
```

- **多投稿任务**：任务根放 `README.md`+`wf/`，每个投稿单元一个子目录（`p1_*`/`post`/`novel`），各自带齐
  `job.json`+`status.json`+`upload/`。单投稿任务就把这三样放在任务根。
- **`status.json` 的 `keep`**（2026-10-01 用户定）：条目**相对本单元**、`/` 分隔，支持 `*.txt` 通配与
  `/` 结尾的目录，**优先级高于一切清理白名单** —— 这一期特有的源件（原诗存档、外部素材、人给的参考文件）
  写在里面就永远不会被 `--standard` 清掉（例：`task/shangui_liyue/status.json` 的 `keep: ["poem_source.md"]`）。
  校验器会查：绝对路径 / `..` 报 error，指向不存在的路径报 warn。
- 制作期还会用到 `candidates/`、`preview/`、`caption/`、`ps_edit/`（文案骨架与「反例放 `candidates/offtheme/`」（整理时已删除）
  不变）；**发布之后**只留上面这些 + 人做的东西，其余按下面「清理」处理。

清理原则：**每期收尾时清中间产物**（重复的对比图、写死路径的一次性脚本、被取代的中间定稿），
但**保留**最终投稿图、工作流、文案、以及能说明"为什么错"的反例。
**删之前先按文件名核对，别用"只留某个文件"的通配过滤**——定稿可能就藏在同一目录里（根 README 坑 9）。

> **已发布的期另有更严的归档指标（2026-09-26 用户定）**：只留
> **最终成稿图片 ＋ `wf/*.json` ＋ `README.md` ＋ `job.json`**（外加 `description.txt`、`job.json.log`，
> 以及人的手改稿 `ps*/user*`、blender 场景 spec）。工具：`pipeline/tidy_published.py --dry-run|--apply`，
> 它从 `list_staged.py` 的同一套判据取"已发布"的期。详见根 README「收尾与固化」。

## 常用命令

```powershell
# 开新一期（在 pipeline 目录下执行）
.\new_task.ps1 -Date 20260917 -Theme "髪飾り" -Slug kamikazari

# 出图
node "$env:USERPROFILE\.dsh\skills\comfyui-image-generation\scripts\comfy_generate.mjs" `
     "..\task\theme20260917\wf\wf_kamikazari_a.json" "..\task\theme20260917\candidates\a.png"

# 拼对比图（在任务目录下执行，路径按需改）
python ..\..\pipeline\make_grid.py preview\theme.png candidates\a.png candidates\b.png `
       candidates\c.png candidates\d.png --cols 4 --labels "A" "B" "C" "D"

# 放大 2×（先改 wf 里的 INPUT_IMAGE_HERE，并把图放进 input\dsh_edit\）
node "$env:USERPROFILE\.dsh\skills\comfyui-image-generation\scripts\comfy_generate.mjs" `
     "wf\wf_up.json" "candidates\up.png"

# 人机协作：人改完图后，自动得出重绘遮罩
python ..\..\pipeline\make_diff_mask.py candidates\base.png ps_edit\human_edit.png `
       candidates\mask.png --dilate 28 --feather 8

# 投稿：起任务服务（后台常驻到投完为止；打印出的 /pixiv_uploader.user.js 就是安装地址）
python ..\..\pipeline\pixiv_upload_bridge.py --job ..\task\theme20260917\job.json --port 8790
# 读回执（脚本每步都会写 JSONL）
Get-Content ..\task\theme20260917\job.json.log

# 每期目录标准化：只读校验 → 就地搬家（不删东西）
python -X utf8 check_tasks.py
python -X utf8 check_tasks.py --fix

# 期清单：扫 task/*/ 的 job.json 等重生成 ..\task_index.json（清单不进 README）
python -X utf8 build_task_index.py            # 重生成
python -X utf8 build_task_index.py --check    # 校验清单是否最新（收尾体检）
python -X utf8 build_task_index.py --md       # 打一张给人看的 markdown 表
```

## 注意

- **`.ps1` 里有中文就必须存成 UTF-8 *带 BOM*。** Windows PowerShell 5.1 读**无 BOM** 的 `.ps1` 会按 ANSI（本机 GBK）
  解码，脚本里所有非 ASCII 字面量在**解析阶段**就被毁掉，而脚本还照样退出 0。2026-09-17 `new_task.ps1`
  因此生成了整篇乱码的 README，还把 `$Source` 的 `$` 吃掉导致没展开。命令行**参数**不受影响，所以很难发现。
- **双引号 here-string 里，字面反引号要写两个（` `` `）。** 单个反引号是 PowerShell 的转义符：
  它会从输出里消失，并且把 `` `$Theme `` 变成字面量 `$Theme` 而不是展开成变量值。
  2026-09-17 的 README 骨架就是这么坏掉的（`.ps1` 和 markdown 的转义规则撞在一起）。
- **工作流 JSON 不要用 `Set-Content -Encoding UTF8` 生成**：PowerShell 5.1 会写 BOM，`comfy_generate.mjs` 会 `SyntaxError`。用文本编辑工具，或
  `[System.IO.File]::WriteAllText($f, $json, (New-Object System.Text.UTF8Encoding $false))`。
- **中文文档一律用文件工具读写，不要过 PowerShell 管道**：曾把一份 md 读成 GBK 又写成 UTF-8，
  结果整篇乱码、且 `\r` 变成字面量（用 Python 按 `utf-8` 读、`encode('utf-8').decode('gbk')` 也救不回来，
  因为已是有损转换）。坏文件只能重写。
- prompt 正文**不要写中文**（GBK 管道会乱码）。
- **工作流 JSON 里的 `lora_name` 必须是服务端 enum 的原值**：`character\vesnaV2-000130.safetensors`（**单**反斜杠）。
  经 PowerShell → `python -c` 注入时极易被多转义成双反斜杠，提交直接 400：
  `value_not_in_list: 'character\\\\vesnaV2-...' not in (list of length 223)`。稳妥做法是**从一份能跑通的 wf 里抄**这个字段，
  或先查 `GET /object_info/LoraLoader` 的 enum（2026-10-01 实测踩过，`lora_name` 是唯一会被引号转义搞坏的字段）。
- 局部重绘 / 图生图的输入图与遮罩要放到 `G:\ComfyUI_new\input\dsh_edit\`，节点用 `LoadImage`。
- `make_inpaint_mask.py` 只适合**粗矩形**区域；窄条 mask 会被模型填成硬色块（见根 README 坑 6）。
  要按"人改到哪就重绘哪"来定遮罩，用 `make_diff_mask.py`。
- 投稿页自动化的两条通道：
  - **浏览器桥**（11 个固定动作）：标题/说明/设定项/标签都能写，**图片上传做不了** ✗。
    键盘路线 6 种打法全失败（根 README 坑 7）——别再花时间试。
  - **油猴脚本**（`pixiv_uploader.user.js`）：跑在已登录页面里，能建真实 `File` 并派发事件，
    因此**图片、标题说明、全部设定项、标签都能自动化**。上传两条路都留着（先 `input.files`+`change`，
    失败再派发 `dragenter/dragover/drop`）——**别把"判据错"当成"路线错"**：0.1.0 曾误记成"input 不吃"，
    0.4.0 实测 input 路线在新建页面上直接成功。自定义标签按 候选点击→**space-char**→空格→回车→粘贴→失焦→
    React props 依次试，成败**只认 `n/10` 计数器**（innerText 里有镜像元素，会造成"已加"的假阳性），
    加完还要等 900ms 复核。**实际生效的是 `space-char`**：标签提交靠"值里出现尾随空格"，
    不是按空格键 —— 合成 keydown 不产生字符插入。
    判断图片成功**要数缩略图文件名**，页面上的 `n/32` 是标题计数器。
    代价是脚本必须**手动触发**（角标上的按钮），刻意不做自动轮询——否则在别的投稿页会误跑旧任务。
