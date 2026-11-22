"""路径与常量。

任务数据**不在**仓库里：每个任务是一个用户选择的目录（内含 task.json），
运行时数据（db / bind.json / thumbs / trash）在 D:\\dsh_workbench\\state。"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent      # 插件/服务端代码（只读）
WEB_DIR = ROOT / "web"
TEMPLATE_DIR = ROOT / "templates"                  # 跨任务共享的 API graph 基底

_BASE = Path(os.environ.get("WB_HOME") or r"D:\dsh_workbench")
RUNTIME_BASE = _BASE / "state"                      # 运行时数据根（不在仓库、也不在 C 盘）
DB_PATH = RUNTIME_BASE / "db.sqlite3"
AGENT_WORK = RUNTIME_BASE / "agent"
COMMON_DIR = RUNTIME_BASE / "common"
THUMB_DIR = RUNTIME_BASE / "thumbs"
RUNTIME_DIR = RUNTIME_BASE / "run"
TRASH_DIR = RUNTIME_BASE / "trash"
DEFAULT_TASKS = _BASE / "tasks"                    # 未指定目录时的落点
TASK_DIR = DEFAULT_TASKS                           # 兼容旧引用

HOST = "127.0.0.1"
PORT = 7185
APP_NAME = "comfy-workbench"
VERSION = "0.4.6-p83"

TASK_SUBDIRS = ("art", "canvas", "wf", "doc")
GATE_THRESHOLD_DEFAULT = 0.35
THUMB_MAX = 384
SSE_QUEUE_CAP = 500


def ensure_base_dirs():
    for d in (TEMPLATE_DIR, RUNTIME_BASE, AGENT_WORK, COMMON_DIR, THUMB_DIR,
              RUNTIME_DIR, TRASH_DIR, DEFAULT_TASKS):
        d.mkdir(parents=True, exist_ok=True)
