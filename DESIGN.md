# task_manage 设计：生产流程与 manager ↔ workbench 交互

> 状态：v1 草案（2026-10-31）。所有领域操作都走 `tm.py` 子命令（`--json` 给 agent），agent 不直接读写 JSON。

## 0. 角色与边界

| 角色 | 职责 |
|---|---|
| **workbench**（`F:\dsh_comfyui_interact`） | 单任务的资产图、出图、gate、画布、定稿素材的实际存储。**目录无关**：任务开在哪个目录由调用方给。 |
| **task_manage**（`G:\task_manage`） | 跨任务的索引与检索、发布事项、定稿标记、清理策略、把任务“推”给 workbench。不复制资产。 |
| **pipeline/**（本仓库） | 发布桥的实现（`publish.py` / `pixiv_upload_bridge.py`）；已从 pixiv_publishing 收编，manager 直接调用，不重实现。 |

**权威口径（2026-11-10 定，取代 2026-10-31 版）**：`published` 只认 `status.json` 的组状态（由
`pipeline/publish.py record` 写入），配套 `publish/gN/job.json.published_ids/urls/published_at` 与
`final.json` 的 artwork_ids 作为证据；`task.json.status` **不再参与**判据（它是 workbench 注册元数据，
可能长期停在 `producing`/`published`）。
`tasks/<name>/` 是唯一权威目录（旧 `roots/` 快照已删；老工具读它看到 staged/published 的差异属预期）。

数据归属：workbench 的资产在任务目录里（`art/`、`wf/`、`log.jsonl`、`task.json`）；发布契约在 `publish/g*/job.json`（pixiv 老期在 `uploads_job/g*/job.json`）；定稿记录在 `final.json`。

## 1. 生产流程（一次完整周期）

```
① 开会话：在 G:\task_manage 新建 agent 会话
   agent 第一步：tm.py scan → 看到全景；需要时 tm.py workbench open <task>

② 建任务（可选）
   tm.py task new portrait_20261101 --root D:\works\tasks\portrait_20261101
     → 建目录 + task.json（schema 1：id/title/created/dirs）+ art/ canvas/ wf/ doc/ publish/
   tm.py workbench open portrait_20261101            # 让 workbench 后台直接加载这个空任务
     → POST /api/tasks/open{path}（不存在则 /api/tasks{slug,title,root}）
     → 成功后 POST /api/tasks/<id>/log 记一行"manager 已打开任务"

③ 制作：照旧在 workbench 里出图/重绘/画布（agent 用 wb_* 工具）

④ 定稿：用户在 workbench 勾选成品 + 在需求框里用自然语言说"这些是定稿"
   agent：tm.py final mark <task> P07,P09 --note "第 3 版，脸和手都对了"
     → 写 <task>/final.json（finals[]）
     → 同时在 workbench 任务日志写一行（人可在页面看到）
   支持 final list / final clear

⑤ 投稿材料
   tm.py job write <task> --group g1 --title "…" --description-file desc.md --format jpg \
        --images P07,P09 [--tags a,b] [--submit false]
     → 写 <task>/publish/g1/{job.json,description.txt}
     → 老 pixiv 期沿用 uploads_job/gN/（只读登记，不迁移）
   tm.py job show <task> --group g1

⑥ 发布
   tm.py publish check  <task> g1     # 代理 publish.py check（新期走 manager 自己的预检）
   tm.py publish bridge <task> g1     # 只打印起桥命令；点投稿由人完成
   人回填 artwork id → tm.py publish record <task> g1 151420908
     → 代理 pipeline/publish.py record（唯一写者：status.json + job.json + final.json）
     → 自动 tm.py scan 刷新索引

⑦ 清理（三档，见 §3）
   tm.py clean <task> --level 1 --apply
```

## 2. 定稿记录 `final.json`

```json
{"schema":1, "task":"portrait_20261101",
 "finals":[{"asset":"P07","uid":"portrait_20261101:P07","marked_at":"2026-11-01T10:00:00+08:00",
            "note":"脸和手都对","job":"J12"}],
 "groups":{"g1":{"title":"…","description":"desc.txt","images":["P07","P09"]}}}
```

- 资产不可变、编号不复用，所以记 **asset id**（外加 uid 便于跨工具解析）；
- 定稿是"人对成品的确认"，不是 gate 判定；gate 结果另看 workbench；
- `final.json` 由 manager 写，workbench 只通过 log 感知（不反向读）。

## 3. 三档清理（workbench 资产图）

设 F = 定稿集合。资产图的边：`parent_uid` + `meta.inputs`。

| 挡位 | 含义 | 保留集合 K |
|---|---|---|
| **L1 组件** | 保留成品的**连通分量**（含兄弟姐妹，不只是直系） | 与 F 在同一条无向连通边上的所有资产 |
| **L2 直系** | 只保留成品 + 其祖先链（= workbench 的「删除其它枝干」） | F ∪ ancestors(F) |
| **L3 只留成品** | 连直系也不留 | F |

流程：`tm.py clean <task> --level N` 先 dry-run 打印"保留 m / 删除 n、体积"；`--apply` 才调
`POST /api/tasks/<id>/artifacts/delete {uids}`（workbench 的软删除 → 回收站，可还原）。
L1/L2 的保留集合可由 manager 用 `GET /api/meta/tasks/<id>/summary` 的 `parent_uid/inputs` 算出，不需要 workbench 加新接口。

## 4. manager ↔ workbench 接口（只用这些）

| 方向 | 接口 | 用途 |
|---|---|---|
| m→w | `GET /api/meta/tasks` | 任务全景（资产数/gate/最新） |
| m→w | `GET /api/meta/tasks/<id>/summary` | 资产清单（id/parent_uid/inputs/gate/尺寸）→ 算清理集合 |
| m→w | `POST /api/tasks` / `POST /api/tasks/open` | 建任务 / 打开任务（agent 免人工点击） |
| m→w | `POST /api/tasks/<id>/log` | 回写"manager 做了什么"（定稿、打开、清理） |
| m→w | `POST /api/tasks/<id>/artifacts/delete` | 清理三档的落地（软删除） |
| w→m | 无 | workbench 不反向依赖 manager（保持目录无关、可单跑） |

## 5. 已完成的成品档位

处于 `published` / `ready`（制作完成）的任务，目录只保留：

- **成品图**（`final.json` 指向的资产文件 + 其 `wf/` 工作流）
- `task.json` / `README.md` / `status.json`（老期）/ `publish/g*/job.json` + description
- 不再保留 `ps/`、`evidence/`、`.runtime`、`art/work*`、`preview`、`blender`、`pose_ctrl`、`canvas_*`

`tm.py prune`（已实现）当前保守，保留 `ps/evidence`；下一版按此表收紧（**裁剪仍写 `prune_log.json` 审计**）。

## 5.5 agent 纪律

- 操作优先走 `tm.py` 子命令（带参数、`--json` 输出），**不要为一次性需求写脚本**；
- 确需脚本：放 `G:\task_manage\agent_work\scripts\`，日志 `logs/`，临时文件 `tmp/`；
- 不往 `pixiv_publishing`、workbench 仓库、任务目录里写临时文件；
- 长期有用的工具沉淀成 `tm.py` 子命令。

## 5.6 外部选稿导入

用户在外面（任意目录）挑好的图 → `tm.py import <task> <paths...> [--parent][--inputs][--label]`：
multipart 上传到 workbench（不依赖服务端读路径），返回资产编号，随后 `final mark` / `job write`。
对应需求单 `agent_work/requests/20261031-wb-import-outside-workspace.md`。

## 5.7 标签口径（投稿前）

角色优先（二游角色厨检索「角色+场景」），同一角色多写法先 `tm.py tags probe` 实测取高频，
定名前必须实测，预算 9（10 − 自动 R-18）。唯一来源 `docs/pixiv_STANDARD.md §3`。

## 6. 命令清单（v1 已实现 / 计划）

已实现：`scan` `list` `search` `show` `staged` `publish plan|check|bridge|record` `queue add|remove|list`
本次新增：`task new` / `workbench open` / `final mark|list|clear` / `job write|show` / `clean --level 1|2|3`
计划：`prune --completed`（§5 收紧版）、`doctor`（索引/文件一致性自检）、`link`（把外部目录登记成任务）
