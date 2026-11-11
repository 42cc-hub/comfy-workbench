"""统一的任务目录解析（2026-10-31 迁移后新增）。

任务数据已从 `pixiv_publishing/task/` 移到 `G:\\task_manage\\roots\\pixiv_publishing\\task`。
解析优先级：
  1. 环境变量 `PIXIV_TASKS_ROOT`
  2. 工作区根目录的 `workspace.json` 里的 `tasks_root`（可写相对路径）
  3. 旧位置 `<workspace>/task`（兼容回退，迁移前的老用法）
"""
from __future__ import annotations

import json
import os

HERE = os.path.abspath(os.path.dirname(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))          # task_manage 根（workspace.json 在这）


def _from_workspace_json():
    path = os.path.join(ROOT, "workspace.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return None
    value = (data or {}).get("tasks_root")
    if not value:
        return None
    if not os.path.isabs(value):
        value = os.path.join(ROOT, value)
    return os.path.normpath(value)


def resolve_tasks_root() -> str:
    env = os.environ.get("PIXIV_TASKS_ROOT")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    from_json = _from_workspace_json()
    if from_json:
        return from_json
    return os.path.join(ROOT, "task")


TASKS_ROOT = resolve_tasks_root()


def task_dir(name: str) -> str:
    """任务名 → 任务目录（绝对路径）。"""
    return os.path.join(TASKS_ROOT, name)


def list_task_dirs():
    """列出所有任务目录名（只读）。"""
    try:
        return sorted(n for n in os.listdir(TASKS_ROOT)
                      if os.path.isdir(os.path.join(TASKS_ROOT, n)))
    except FileNotFoundError:
        return []


def rel_to_root(path: str) -> str:
    """尽量给出相对 tasks_root 的展示路径（仅用于日志/索引展示）。"""
    try:
        return os.path.relpath(os.path.abspath(path), TASKS_ROOT)
    except Exception:
        return path


if __name__ == "__main__":
    print("ROOT       =", ROOT)
    print("TASKS_ROOT =", TASKS_ROOT)
    print("tasks      =", len(list_task_dirs()))
