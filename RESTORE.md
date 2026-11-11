# 还原 / 迁移说明（私有备份）

这是**私有备份库**，不是发布物；目的是重装或换机时能把这套 workbench 拉回来当基底。
仓库只放代码与文档，**不含数据、不含模型、不含日志**。

## 仓库里有什么

```
server/       Flask 服务：app.py（HTTP/SSE）、store.py（SQLite）、runner.py（队列→ComfyUI）、
              graphs.py（模板→API 图）、skilltools.py / pose_detect.py / masks.py / annotations.py 等
web/          单页前端（static/app.js + app.css + human_canvas.html，templates/index.html）
templates/    11 个 ComfyUI API 格式工作流（t2i / img2img / repaint / upscale / LLLite pose|any / load_preview）
dsh_plugin/   把工作台接成 agent 工具的 DSH 客户端插件（node>=22，wb_* 工具由它注册）
docs/         AGENT_GUIDE（agent 使用手册）、TECHNIQUES（实测技巧/死路）、REPAINT（局部重绘）
```

## 仓库里**没有**什么（重装时自己准备）

| 东西 | 说明 |
|---|---|
| 任务数据 / `db.sqlite3` / 缩略图 / 回收站 / 绑定 token | 默认在 `D:\dsh_workbench\state`（可用环境变量 `WB_HOME` 改）。建议单独备份这个目录 |
| 任务目录（`task.json`/`art/`/`canvas/`/`wf/`） | 每期任务的物理目录，由任务创建时指定（本项目示例在 `G:\task_manage\tasks`） |
| `agent_work/` | 草稿区：一次性探针脚本 + 调试日志（其中 `_wb.log` 单文件 40MB+），故意不入库 |
| ComfyUI 本体与模型 | 工作台只走 ComfyUI 的 HTTP API（`server/comfy_client.py` 的 `BASE = "http://127.0.0.1:7187"`；工作台自己是 **7185**，见 `server/config.py`） |
| ComfyUI 自定义节点 | `SmartImageCrop/SmartImageStitcher`（smartCrop）、`AnimaLLLiteApply_sdscripts`（Anima LLLite） |
| 外部脚本路径 | `server/gate.py`、`server/skilltools.py` 里有指向本机 skill 目录的常量（抠图/打标/姿势检测）；换机要改 |
| Photoshop | 可选；`app.py` 里有 PS 可执行文件路径探测（Windows） |

## 重装步骤（Windows）

1. `git clone <本仓库> comfy-workbench && cd comfy-workbench`
2. Python 环境（本机用 conda）：`pip install -r requirements.txt`
3. 建数据目录：`setx WB_HOME D:\dsh_workbench`（或直接用默认值），首次启动会自动建库
4. 起 ComfyUI（端口与 `server/comfy_client.py` 的 `BASE` 一致，默认 7187），确认 `http://127.0.0.1:7187/object_info` 可访问
5. 启动工作台：`python server/app.py` → 打开 `http://127.0.0.1:7185/`，`/health` 返回 `{"ok": true, "version": ...}`
6. （可选）装 DSH 插件让 agent 能调 `wb_*`：把 `dsh_plugin/` 放进 DSH 的插件目录（Node >= 22，无外部依赖）
7. 恢复旧数据：把备份的 `WB_HOME/state` 整个放回、任务目录放回原路径，再启动服务即可（DB 用绝对/相对 `root_path` 记录任务位置）

## 换机时要改的本机常量

- `server/config.py`：`HOST/PORT`（工作台 7185）、`WB_HOME` 默认值
- `server/comfy_client.py`：ComfyUI `BASE`（默认 `http://127.0.0.1:7187`）
- `server/gate.py`、`server/skilltools.py`：skill 脚本/权重目录（WD14 打标、SAM 抠图）
- `server/pose_detect.py`：本地二次元骨骼检测实验目录
- 图片进 ComfyUI 走官方 `POST /upload/image`（`server/staging.py`，子目录 `wb_input`），不需要直接写 ComfyUI 的 `input/`
- `dsh_plugin/lib/tools.js`：默认 Python 解释器（可用 `WB_PYTHON` 覆盖）

## 日常更新备份

改了代码/文档后（数据与日志不会进库）：

```
git add -A
git commit -m "工作台 0.4.6-pNN：一句话说明"
git push
```

## 已知边界

- Windows + 中文界面为主；PS 集成、资源管理器打开、`ctypes` 调用都是 Windows 路径。
- 版本号在 `server/config.py` 的 `VERSION`，页面标题栏会显示；回滚到旧备份时注意数据目录（DB）需要同版本或向前兼容。
