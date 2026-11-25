# task_manage

> **新接手的 agent 先读** [agent_work/README.md](agent_work/README.md)：项目是什么、脚本优先原则、
> 生产流程、workbench 配套、草稿区纪律、常见坑；
> **§9 明确：tm.py / task_manage_gui.py / pipeline 归维护者所有，agent 只提交需求、不自行修改。**

**任务 / 发布事项**管理器。任务数据统一在 `tasks/`（2026-11 迁移完成，旧 `roots/` 快照与
`pixiv_publishing` 工作区已删除）；发布桥与标签脚本已收编进本仓库 `pipeline/`。

```
tasks/<name>/        # 权威任务目录（task.json / publish/gN / uploads_img / art ...）
pipeline/            # 发布桥 pixiv_upload_bridge.py、publish.py、标签探针、油猴脚本
templates/           # 标签/简介模板（tags.md 是标签规则的唯一来源）
manager.json         # roots（workbench/local）+ python 解释器 + pipeline 路径
workspace.json       # pipeline/paths.py 读的 tasks_root
index.json           # 机器生成（tm.py scan），勿手改
tm.py                # CLI
task_manage_gui.py   # PyQt5 前端（run_gui.cmd 启动）
```

## 任务目录内部（`tasks/<name>/`）

| 目录 | 放什么 |
|---|---|
| `art/` | workbench 资产（出图产物；由 workbench 管理，不要手放） |
| `canvas/` | 画布标注（人工/骨骼标注 JSON + 蒙版） |
| `wf/` | **可复现**的出图材料：工作流 JSON、提示词、参数、运行记录 |
| `doc/` | **不可复现**的文本资料：选题原文与出处、构思思路、角色考据、长文本对照表 |
| `publish/g<N>/` | 投稿单元（job.json + description.txt） |

`wf/` 与 `doc/` 的分工按"能不能重跑"划：参数与提示词重跑一遍就有 → `wf/`；原文、构思、考据丢了就得重新去找 → `doc/`。
`tm.py clean` / `trash purge` 只处理 workbench 里登记的资产（图），`doc/`、`wf/` 里的文件永不被这些命令清理；
会动整个目录的只有 `tm.py task delete`（整体移进 `_archive/deleted_tasks/`，可还原）。

## root（只剩两种）

| kind | 读取方式 | 权威数据 |
|---|---|---|
| `local` | 直接扫 `G:\task_manage\tasks\*/task.json` | 任务目录自身 |
| `workbench` | HTTP `GET /api/meta/tasks`（workbench 未启动则整 root 标 stale） | workbench 自己的 DB + 任务目录 `task.json` |

> 旧的 `pixiv` root（`roots/pixiv_publishing/task/*/status.json` 快照）已于 2026-11-01 迁移完成后删除。

## 命令

```bash
python tm.py roots                     # 看配置
python tm.py scan                      # 重新生成 index.json
python tm.py scan --json               # 顺便打印索引
python tm.py list [--status s] [--root id]
python tm.py show <task-key|task-name>
python tm.py staged                    # 可发布（含"归属不明"单列）
python tm.py png-meta <png|通配符>      # 读 ComfyUI PNG 的生成参数（模型/seed/尺寸/LoRA/正负向）
python tm.py char-tags <角色 tag>        # safebooru 共现 tag（选题查 canon）
python tm.py char-tag search <中/英/日/别名>   # 角色标签固定资产：默认只回「已核-用户/已核-证据」
python tm.py char-tag add --jp <pixiv 标签> --cn .. --en .. --ip .. --count .. --evidence .. [--status 已核-证据]
python tm.py char-tag verify <jp>      # 用户确认：已核-证据 → 已核-用户（唯一能写该状态的动作）
python tm.py char-tag list [--status 已核-用户|已核-证据|待核] [--ip ..]
python tm.py char-tag import --seed <json> [--apply]   # 一次性导入种子（默认 dry-run，幂等）
python tm.py trash list <task>       # 看回收站里有什么
python tm.py trash purge <task> --all [--apply]   # 彻底删除（默认 dry-run）
python tools\patch_text.py <spec.json>  # 维护者用：按 JSON 规格做带断言的文本替换
python tm.py queue add <root> <task_dir> <group_key>
python tm.py queue list
python tm.py record <task> <group> <artwork_id>   # 代理 pixiv publish.py record
```

> `char-tag --json` 统一信封 `{action, …}`：`search`→`hits[]`、`get/add/update/verify`→`row`、`list`→`count+rows[]`、`import`→`added/skipped/bad/dry_run`。
> 检索是字段子串匹配（**含 `alt`/`evidence`**）：IP 请用完整写法或 `list --ip`；简称（如 `ゼンゼロ`）只命中 alt/evidence 里的文本，不会归一化到 `ip` 字段。
> `publish check` 会追加**非阻断**的 `char_tag_warnings[]`（`kind: wrong|pending|unknown`）：错词条/待核逐条报，未收录只在人读输出里折叠成一行 `notice`；不改退出码，`warn:`/`notice:` 只是提醒。JSON 的 `message` 是**不带前缀**的正文，前缀由渲染层加。

## 判据（与 pixiv_publishing 对齐，别改回去）

- 期状态 = `status.json.status`；`design` / `producing` 归**制作中**，即使有 staged 组也不可发；
- **`task.json.status` 不是期状态**：那是 workbench 注册时写的元数据，可能长期停在 `producing`/`published`。
  `tm.py scan` 以前拿它当期状态，导致 workbench 里注册过的老期盖住 `status.json`（2026-11-10 修：
  现在优先级是「全组已发布 → published」>「`status.json.status`」>「`task.json.status`」>「有 job.json 即 ready」；
  `tm.py doctor` 会对两者不一致、且会影响渲染的期给提示）；
- **workbench 源任务**（`root=workbench` 的整目录期，如 `workbench/`）同样以 `<任务目录>/status.json` 为准：
  `tm.py scan` 从磁盘补 groups、读期/组声明，优先级与 local 完全一致；没有 status.json 才退回按 job/asset 数量推导。
  `list` / `staged` 展示时会把 workbench 里与 local 同目录（或同 task id）的副本按 local 去重——
  索引里仍保留这些行，`show workbench:<task>` 照常可查（2026-11-26）；
- **`tm.py staged` 覆盖 workbench 根型任务**：组状态为 staged（未发布、无证据、无 missing）就会列进可发布清单；
- 组状态枚举 `staged / publishing / published / aborted`；
- **可发布** = 期状态 ∉ {design, producing} 且组无 published 证据（`job.published` / 组目录里的 pixiv 链接 / 任务 README 靠近 id 或标题的链接）且 `missing == []`；
- 有证据但归属不明 → 单独列「归属不明」，需要人确认，**不要**擅自算已发布或可发布；
- `submit=false` **不是**发布判据，它只是人的闸门。

## 写操作（单写者）

投稿记录只有一条写路径：`pipeline/publish.py record`（`tm.py publish record` 只做参数整理 + 代理）。
它一次回填三处，**状态真相只有 `status.json`**：

1. `status.json`（经 `status_lib.save`，带 `.bak`）：组 `status=published` + `artwork_ids/urls/published_at` + `log[]`；
   **所有组都 published 才把期状态改成 `published`**（部分发布保持原状态）；
2. `job.json`：`published_ids / published_urls / published_at`（桥与 GUI 读这里）；
3. `final.json`：`groups[].artwork_ids/urls/published_at` 与 `finals[].artwork_ids`（定稿资产关联）。

**`task.json` 一个字段都不写**——它是 workbench 注册元数据，不是状态。
组名可用 `g1`（目录名）/ `publish/g1`（相对路径）/ job id 三种写法；重复记录同一 id 幂等。

调用前确认没有发布桥在跑（监听 8790 / 桥日志最后一行），记录后自动 `tm.py scan` 刷新索引。

## agent 使用纪律（重要）

- **优先用命令，不要自己写临时脚本**：几乎所有操作都有带参数的子命令（见下），
  `--json` 输出给 agent 解析；确实需要一次性脚本时，放 `agent_work/scripts/`。
- **不要在别的工作区留东西**：临时脚本/中间产物/日志一律进 `agent_work/`
  （`scripts/ logs/ tmp/`，可用 `python tm.py agent-work` 获取路径）。
- 长期有用的工具收进 `tm.py` 子命令或 `tools/`，不要散落在任务目录里。

### 命令一览

```
基础      roots / scan / list / search / show / staged
资产      assets <task> [--gate ok|review|block] / asset <task> P07
备注      note <task> "文字"                 # 追加到 <task>/NOTES.md + workbench 日志
清理      prune [--apply]                    # 中间件清理（prune.py，含审计日志）
三档清理  clean <task> --level 1|2|3 [--apply]
任务      task new <name> [--root DIR] / workbench open <task>
定稿      final mark|list|clear <task> [assets]
投稿      job write|show|imgdir|retag <task> --group g1 [--format jpg|png] ...   # 默认 jpg
          job imgdir <task> --group g1|all [--apply]   # 把 imgDir 改成文件实际所在目录（默认预览）
          job retag <task> --names "人名…" --ips "IP…" [--apply]   # 只重排标签顺序并修正 tag_groups（默认预览）
发布      publish plan|check|bridge|record
自检      doctor [--json]
草稿区    agent-work
```
- gate <task> <asset> human_ok|human_block|none [--note]   # 人工放行/拦下（不用点页面）
- publish check 对新格式任务（publish/gN/job.json）走 manager 自有预检：标题/图存在/标签≤9/submit=false/**投稿图必须是 JPG**（>3MB 警告、>8MB 报错）
- **投稿图一律 JPG**（`job write` 默认 q95 / 4:4:4 / RGBA→白底）：PNG 单张 6–7MB，多图上传会超时；PNG 只当工作资产，`--format png` 写了也会被 `publish check` 拦下
- prune --strip-completed：制作完成档连 ps/evidence/status.json.bak 一起删（dry-run 先行）

## 权威口径

- **已发布 = 新格式任务**：`status.json` 里该组 `status=published`（经 `publish.py record` 写），
  配套 `publish/gN/job.json` 的 `published_ids/urls/published_at` 与 `final.json` 的 artwork_ids；
  `task.json.status` **不参与**已发布判据（只是 workbench 注册元数据，可能长期陈旧）；
- 旧 `roots/pixiv_publishing/task/*/status.json` 快照已删除；迁移前状态如需回看，见 git/备份，不要重建快照；
- 记录命令：`tm.py publish record <task> <group> <artwork_id> --url <url>`（多 id：`111,222 --url u1,u2`）。
