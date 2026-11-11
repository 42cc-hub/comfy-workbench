# task_manage 框架（另一个分支）

本分支是 **task_manage 框架**的备份/迁移基底，与 `main`（comfy-workbench）**没有共同祖先** ——
两个项目放同一个私有库，各占一个分支。恢复时按下面做。

## 这个分支有什么

```
tm.py                 统一 CLI：scan/list/show/staged/publish/job/final/status/... （只读扫描 + 子进程代理写）
task_manage_gui.py    PyQt5 前端（检索/筛选/详情/起桥投稿/写回作品 ID）
pipeline/             72 个工具与权威实现：status_lib（状态唯一真相）、build_task_index（索引）、
                      publish（预检/起桥/回填，投稿记录唯一写者）、publish_bridge（起停）、
                      backfill_published、img_metrics、series_reskin、pixiv_upload_bridge + 油猴脚本、
                      paths.py（任务根解析）、check_tasks / tidy_published / 一键模板等
templates/            投稿/文案模板（tags.md、POST_TEMPLATE.md 等）
tools/                patch_text 等通用小工具
docs/                 标准与设计文档
workspace.json / manager.json   工作区与根目录配置（含本机路径，换机要改）
README.md / DESIGN.md 使用说明与设计（权威口径、写操作单写者、目录约定）
```

## 不含什么（自己准备/另备份）

| 东西 | 说明 |
|---|---|
| `tasks/`（2.7 GB） | 每期任务目录：`task.json`/`status.json`/`art/`/`publish/g*/job.json`/`final.json` 等，**数据本体，务必单独备份** |
| `agent_work/`（250 MB） | 草稿区：一次性脚本、日志、模板 |
| `_archive/` / `_hsr_img/` | 归档与素材图 |
| `index.json` / `task_index.json` / `publish_queue.json` | 生成物，`tm.py scan`、`pipeline/build_task_index.py` 可重建 |
| ComfyUI 模型与自定义节点 | 与 comfy-workbench 分支共用（见那边的 RESTORE.md） |

## 恢复步骤

1. `git clone -b task-manage <本仓库> task_manage`（或把本分支内容放回 `G:\task_manage`）
2. Python：`pip install pillow numpy requests`（GUI 另需 `PyQt5`）
3. 改 `workspace.json` 的 `tasks_root` 指向你的任务根；`manager.json` 里的 root 路径按机器调整
4. 把备份的 `tasks/` 放回，`python tm.py scan` 重建索引，`python tm.py doctor` 自检
5. 撤回旧 data 后按需跑：`tm.py list` / `tm.py staged` / `pipeline/build_task_index.py --print`

## 权威口径（别改回去）

- 期状态 = `status.json.status`；`task.json.status` 只是 workbench 注册元数据，不参与判据；
- 已发布 = `status.json` 组状态 `published` + `job.json.published_ids/urls` + `final.json.artwork_ids`；
- 写操作单写者：`pipeline/publish.py record` 一次回填 `status.json` + `job.json` + `final.json`；
- `pipeline/status_set.py` 是改期状态的唯一入口（别手改 `status.json`）；
- workbench 的投影只写 `wb` 块（另一个分支里 `server/store.py` 的实现），不会覆盖这里的状态字段。
