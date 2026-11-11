#!/usr/bin/env python3
"""task_manage GUI（PyQt5）：检索 / 筛选 / 查看 / 发起投稿 / 写回作品 ID。

数据源是 `index.json`（由 `tm.py scan` 生成）；写操作全部走 `tm.py` 子命令，
所以 CLI 与 GUI 永远一致，GUI 不自己改 status.json / job.json。

用法：双击 `run_gui.cmd`，或 `E:\\conda\\envs\\sdenv\\python.exe task_manage_gui.py`。
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from PyQt5.QtCore import QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QFont, QIcon, QImageReader, QPixmap, QTextCursor
from PyQt5.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QDialogButtonBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMessageBox, QPushButton, QSplitter, QTableWidget,
    QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget,
)

ROOT = Path(__file__).resolve().parent
TM_PY = ROOT / "tm.py"
INDEX = ROOT / "index.json"
BRIDGE_PORT = 8790

STAGE_GROUPS = {
    "制作中": {"design", "producing", "artwork"},
    "待发布": {"ready", "staged"},
    "已发布": {"published"},
}
STAGE_LABEL = {
    "design": "设计", "producing": "制作中", "artwork": "制作中",
    "ready": "待发布", "staged": "待发布", "published": "已发布",
    "template": "模板",
}


# ---------------------------------------------------------------- 基础设施
def manager_python() -> str:
    """manager.json 里声明的解释器；读不到就用当前解释器。"""
    try:
        data = json.loads((ROOT / "manager.json").read_text(encoding="utf-8"))
        return data.get("python") or sys.executable
    except Exception:
        return sys.executable


def pixiv_root() -> Path | None:
    """桥脚本所在的工作区：老配置读 kind=pixiv；收编后就是 task_manage 自己。"""
    try:
        data = json.loads((ROOT / "manager.json").read_text(encoding="utf-8"))
        for root in data.get("roots") or []:
            if root.get("kind") == "pixiv" and root.get("path"):
                return Path(root["path"])
    except Exception:
        pass
    if (ROOT / "pipeline" / "pixiv_upload_bridge.py").is_file():
        return ROOT
    return None


def run_tm(args: list[str], timeout: int = 180) -> dict:
    """跑一次 tm.py 子命令并解析 JSON。返回 {ok, data, raw, err, code}。"""
    cmd = [manager_python(), "-X", "utf8", str(TM_PY), *args, "--json"]
    try:
        proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "data": None, "raw": "", "err": f"超时（>{timeout}s）", "code": -1}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "data": None, "raw": "", "err": str(exc), "code": -1}
    raw = (proc.stdout or "").strip()
    data = None
    if raw:
        for start in (raw.find("["), raw.find("{")):
            if start >= 0:
                try:
                    data = json.loads(raw[start:])
                    break
                except Exception:
                    continue
    return {"ok": proc.returncode == 0, "data": data, "raw": raw,
            "err": (proc.stderr or "").strip(), "code": proc.returncode}


def dedupe(tasks: list[dict]) -> list[dict]:
    """同一任务在 local / pixiv 快照 / workbench 里会重复出现。

    以 local 那条为准（它是权威），但把其它副本里缺的数字/分组/作品 ID 并进来，
    这样 workbench 侧的资产数、pixiv 侧的历史发布记录都不会丢。
    """
    rank = {"local": 0, "workbench": 1, "pixiv": 2}
    best: dict[str, dict] = {}
    for task in sorted(tasks, key=lambda item: rank.get(item.get("source"), 9)):
        name = task.get("task") or task.get("key")
        base = best.get(name)
        if base is None:
            base = dict(task)
            base["groups"] = list(task.get("groups") or [])
            base["_sources"] = [task.get("source")]
            best[name] = base
            continue
        base.setdefault("_sources", [base.get("source")])
        if task.get("source") not in base["_sources"]:
            base["_sources"].append(task.get("source"))
        for field in ("n_artifacts", "n_jobs", "date", "dir", "abs_dir"):
            if not base.get(field) and task.get(field):
                base[field] = task[field]
        ids = list(base.get("artwork_ids") or [])
        for artwork in task.get("artwork_ids") or []:
            if artwork not in ids:
                ids.append(artwork)
        base["artwork_ids"] = ids
        flags = list(base.get("flags") or [])
        for flag in task.get("flags") or []:
            if flag not in flags:
                flags.append(flag)
        base["flags"] = flags
        known = {group.get("id") for group in base.get("groups") or []}
        for group in task.get("groups") or []:
            if group.get("id") not in known:
                base["groups"].append(group)
                known.add(group.get("id"))
    return list(best.values())


def load_index() -> dict:
    try:
        return json.loads(INDEX.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"error": f"读不到 index.json：{exc}", "tasks": []}


def job_tags(job_abs: str | None) -> list[str]:
    if not job_abs:
        return []
    try:
        job = json.loads(Path(job_abs).read_text(encoding="utf-8"))
    except Exception:
        return []
    tags = job.get("tags") or {}
    out = []
    for key in ("recommended", "custom"):
        for tag in tags.get(key) or []:
            if tag not in out:
                out.append(tag)
    return out


def enrich(tasks: list[dict]) -> list[dict]:
    for task in tasks:
        groups = task.get("groups") or []
        tags: list[str] = []
        for group in groups:
            for tag in job_tags(group.get("job_abs")):
                if tag not in tags:
                    tags.append(tag)
        task["_tags"] = tags
        task["_stage"] = STAGE_LABEL.get(task.get("status") or "", task.get("status") or "")
        task["_n"] = sum(int(g.get("n") or 0) for g in groups) if groups else (task.get("n_artifacts") or 0)
        task["_ids"] = ", ".join(task.get("artwork_ids") or [])
        created = task_timestamp(task)
        task["_created"] = created
        if created:
            stamp = datetime.fromtimestamp(created)
            fmt = "%m-%d %H:%M" if stamp.year == datetime.now().year else "%Y-%m-%d"
            task["_created_text"] = stamp.strftime(fmt)
        else:
            task["_created_text"] = ""
    return tasks


def group_dir(group: dict) -> str:
    """分组在 publish/ 下的目录名（g1）；tm.py 的 check/record 要的是它，不是 job id。"""
    job_abs = group.get("job_abs") or ""
    if job_abs:
        name = Path(job_abs).parent.name
        if name:
            return name
    path = group.get("path") or ""
    name = Path(path).parent.name if path else ""
    return name or "g1"


def parse_artwork(text: str) -> tuple[str | None, str | None]:
    """接受作品 ID 或 pixiv 作品网址 → (id, url)。"""
    raw = (text or "").strip()
    if not raw:
        return None, None
    match = (re.search(r"/artworks?/(\d{5,})", raw)
             or re.search(r"illust_id=(\d{5,})", raw)
             or re.search(r"^(\d{5,})$", raw))
    if not match:
        return None, None
    artwork = match.group(1)
    url = raw if raw.startswith(("http://", "https://")) else f"https://www.pixiv.net/artworks/{artwork}"
    return artwork, url


def port_open(port: int = BRIDGE_PORT) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.35)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def task_timestamp(task: dict) -> float:
    """任务的创建时间（epoch 秒）：task.json 的 created_at → index 的 date → 目录 mtime。"""
    abs_dir = task.get("abs_dir") or ""
    if abs_dir:
        meta_file = Path(abs_dir) / "task.json"
        if meta_file.is_file():
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                meta = {}
            raw = meta.get("created_at")
            if isinstance(raw, (int, float)):
                return float(raw)
            if isinstance(raw, str) and raw.strip():
                text = raw.strip()
                try:
                    if text.isdigit():
                        return float(text)
                    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
                except ValueError:
                    pass
            for key in ("published_at", "date"):
                raw = meta.get(key)
                if isinstance(raw, str) and raw.strip():
                    try:
                        return datetime.fromisoformat(raw.strip().replace("Z", "+00:00")).timestamp()
                    except ValueError:
                        pass
    date_text = str(task.get("date") or "").strip()
    if date_text:
        try:
            return datetime.strptime(date_text[:10], "%Y-%m-%d").timestamp()
        except ValueError:
            pass
    if abs_dir and Path(abs_dir).is_dir():
        try:
            return Path(abs_dir).stat().st_mtime
        except OSError:
            pass
    return 0.0


class NumberItem(QTableWidgetItem):
    """按数值排序的单元格（显示文本，比较用 value）。"""

    def __init__(self, text: str, value: float):
        super().__init__(text)
        self._value = float(value or 0.0)

    def __lt__(self, other):  # noqa: D105
        if isinstance(other, NumberItem):
            return self._value < other._value
        return super().__lt__(other)


def collect_images(task: dict, group_id: str | None = None, limit: int = 80) -> list[Path]:
    """按「发布用文件 → 定稿 → art/ 全部」的顺序收集可预览的图片。"""
    root = Path(task.get("abs_dir") or "")
    paths: list[Path] = []
    groups = task.get("groups") or []
    group = next((g for g in groups if group_id and g.get("id") == group_id), None)
    if group is None and groups:
        group = groups[0]

    if group and group.get("job_abs"):
        job_path = Path(group["job_abs"])
        job_dir = job_path.parent
        try:
            job = json.loads(job_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            job = {}
        img_dir = job.get("imgDir") or ""
        for entry in job.get("files") or []:
            name = entry.get("name") or entry.get("filename") or ""
            if not name:
                continue
            cands = []
            if img_dir:
                cands.append(job_dir / img_dir / name)
            cands += [job_dir / name, job_dir / "upload" / name, job_dir / "uploads_img" / name]
            hit = next((c for c in cands if c.is_file()), None)
            if hit:
                paths.append(hit)

    if root.is_dir():
        finals: list[str] = []
        final_file = root / "final.json"
        if final_file.is_file():
            try:
                data = json.loads(final_file.read_text(encoding="utf-8"))
                for item in data.get("finals") or []:
                    asset = item.get("asset") if isinstance(item, dict) else item
                    if asset:
                        finals.append(str(asset))
            except Exception:  # noqa: BLE001
                pass
        art_dir = root / "art"
        for asset in finals:
            hit = next(iter(sorted(art_dir.glob(f"{asset}_*.png"))), None)
            if hit is None:
                candidate = art_dir / f"{asset}.png"
                hit = candidate if candidate.is_file() else None
            if hit:
                paths.append(hit)
        if not paths and art_dir.is_dir():
            paths = sorted(art_dir.glob("*.png"))

    seen: set[Path] = set()
    unique: list[Path] = []
    for path in paths:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved not in seen:
            seen.add(resolved)
            unique.append(path)
    return unique[:limit]


class PreviewLabel(QLabel):
    """等比缩放到自身大小的大图预览。"""

    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumHeight(240)
        self.setStyleSheet("background:#1e1e1e;color:#888")
        self.setText("点缩略图看大图；双击用系统看图器打开")
        self._pixmap: QPixmap | None = None

    def set_image(self, path: Path):
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        image = reader.read()
        if image.isNull():
            self._pixmap = None
            self.setText(f"读不出这张图：{path.name}")
            return
        self._pixmap = QPixmap.fromImage(image)
        self.setText("")
        self._rescale()

    def clear_image(self, hint: str = ""):
        self._pixmap = None
        self.setText(hint or "这个任务没有可预览的图片")

    def _rescale(self):
        if self._pixmap is not None and not self._pixmap.isNull():
            self.setPixmap(self._pixmap.scaled(self.size(), Qt.KeepAspectRatio,
                                               Qt.SmoothTransformation))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._rescale()


class ImagePane(QWidget):
    """第三栏：缩略图列表 + 大图预览 + 打开原图。"""

    THUMB = 132

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 10, 10, 10)

        row = QHBoxLayout()
        self.title = QLabel("图片")
        row.addWidget(self.title, 1)
        self.open_dir_btn = QPushButton("在资源管理器显示")
        self.open_dir_btn.setEnabled(False)
        self.open_dir_btn.clicked.connect(self._reveal)
        row.addWidget(self.open_dir_btn)
        layout.addLayout(row)

        self.list = QListWidget()
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setIconSize(QSize(self.THUMB, self.THUMB))
        self.list.setGridSize(QSize(self.THUMB + 26, self.THUMB + 40))
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setMovement(QListWidget.Static)
        self.list.setWrapping(True)
        self.list.setSpacing(4)
        self.list.itemClicked.connect(self._on_click)
        self.list.itemDoubleClicked.connect(self._on_double)
        layout.addWidget(self.list, 3)

        self.preview = PreviewLabel()
        layout.addWidget(self.preview, 4)
        self._paths: list[Path] = []

    def load(self, paths: list[Path], header: str = "图片"):
        self.list.clear()
        self._paths = list(paths)
        self.title.setText(f"{header}（{len(paths)} 张）" if paths else header)
        self.open_dir_btn.setEnabled(bool(paths))
        if not paths:
            self.preview.clear_image()
            return
        for path in paths:
            item = QListWidgetItem(path.name)
            item.setData(Qt.UserRole, str(path))
            item.setToolTip(str(path))
            item.setIcon(QIcon(self._thumb(path)))
            self.list.addItem(item)
        self.list.setCurrentRow(0)
        self.preview.set_image(paths[0])

    def _thumb(self, path: Path) -> QPixmap:
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        reader.setScaledSize(QSize(self.THUMB * 2, self.THUMB * 2))
        image = reader.read()
        if image.isNull():
            return QPixmap()
        return QPixmap.fromImage(image)

    def _on_click(self, item: QListWidgetItem):
        path = item.data(Qt.UserRole)
        if path:
            self.preview.set_image(Path(path))

    def _on_double(self, item: QListWidgetItem):
        path = item.data(Qt.UserRole)
        if path:
            try:
                os.startfile(path)  # noqa: S606
            except Exception as exc:  # noqa: BLE001
                QMessageBox.warning(self, "打不开", f"{path}\n{exc}")

    def _reveal(self):
        if not self._paths:
            return
        first = self._paths[0]
        try:
            subprocess.Popen(["explorer", "/select,", str(first)])
        except Exception:  # noqa: BLE001
            subprocess.Popen(["explorer", str(first.parent)])

    def clear(self):
        self._paths = []
        self.list.clear()
        self.preview.clear_image()


# ---------------------------------------------------------------- 后台线程
class TmWorker(QThread):
    finished_ok = pyqtSignal(object)

    def __init__(self, args: list[str], timeout: int = 180, payload=None):
        super().__init__()
        self.args = args
        self.timeout = timeout
        self.payload = payload

    def run(self):  # noqa: D102
        result = run_tm(self.args, self.timeout)
        if self.payload is not None:
            result["payload"] = self.payload
        self.finished_ok.emit(result)


class BridgeWorker(QThread):
    """起桥：转发 stdout 行，进程结束/停止时通知 UI。"""

    line = pyqtSignal(str)
    done = pyqtSignal(int)

    def __init__(self, script: Path, job_abs: str, cwd: Path):
        super().__init__()
        self.script = script
        self.job_abs = job_abs
        self.cwd = cwd
        self.proc: subprocess.Popen | None = None

    def run(self):  # noqa: D102
        cmd = [manager_python(), "-X", "utf8", str(self.script),
               "--job", self.job_abs, "--port", str(BRIDGE_PORT)]
        try:
            self.proc = subprocess.Popen(cmd, cwd=str(self.cwd), stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT, text=True,
                                         encoding="utf-8", errors="replace", bufsize=1)
        except Exception as exc:  # noqa: BLE001
            self.line.emit(f"起桥失败：{exc}")
            self.done.emit(-1)
            return
        assert self.proc.stdout is not None
        for text in self.proc.stdout:
            self.line.emit(text.rstrip())
        self.done.emit(self.proc.wait())

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


class RecordDialog(QDialog):
    """写回作品 ID：输入 ID 或网址，选分组。"""

    def __init__(self, parent, task: dict):
        super().__init__(parent)
        self.setWindowTitle(f"写回作品 ID — {task.get('task') or task.get('key')}")
        self.setMinimumWidth(560)
        self.task = task
        layout = QVBoxLayout(self)

        layout.addWidget(QLabel("作品 ID 或网址（可直接粘贴 https://www.pixiv.net/artworks/...）"))
        self.input = QLineEdit()
        self.input.setPlaceholderText("151534724  或  https://www.pixiv.net/artworks/151534724")
        layout.addWidget(self.input)

        self.preview = QLabel("")
        self.preview.setStyleSheet("color:#888")
        layout.addWidget(self.preview)

        row = QHBoxLayout()
        row.addWidget(QLabel("分组"))
        self.group = QComboBox()
        for group in task.get("groups") or []:
            label = f"{group.get('id') or '?'}（{group.get('n') or 0} 张"
            if group.get("published_ids"):
                label += f"，已发布 {','.join(group['published_ids'])}"
            label += "）"
            self.group.addItem(label, group_dir(group))
        row.addWidget(self.group, 1)
        layout.addLayout(row)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("写回")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.input.textChanged.connect(self._update_preview)

    def _update_preview(self):
        artwork, url = parse_artwork(self.input.text())
        self.preview.setText(f"→ 作品 ID {artwork}\n→ {url}" if artwork else "还不能解析出作品 ID")

    def values(self) -> tuple[str, str, str]:
        artwork, url = parse_artwork(self.input.text())
        return artwork or "", url or "", self.group.currentData() or "g1"


# ---------------------------------------------------------------- 主窗口
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("task_manage — 任务管理器")
        self.resize(1500, 900)
        self.tasks: list[dict] = []
        self.filtered: list[dict] = []
        self.current: dict | None = None
        self.bridge: BridgeWorker | None = None
        self.busy: set[str] = set()

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self._build_left())
        splitter.addWidget(self._build_right())
        self.images = ImagePane()
        splitter.addWidget(self.images)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setStretchFactor(2, 2)
        splitter.setSizes([800, 380, 420])
        self.setCentralWidget(splitter)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh_bridge_state)
        self.timer.start(2000)

        self.group_box.currentIndexChanged.connect(self.reload_images)
        self.statusBar().showMessage("就绪")
        self.reload()

    # ------------------------------------------------------------ 左侧
    def _build_left(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 10, 6, 10)

        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索：任务名 / 标题 / 标签 / 目录")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.apply_filter)
        row.addWidget(self.search, 1)

        self.stage = QComboBox()
        self.stage.addItem("全部阶段", None)
        for name in ("制作中", "待发布", "已发布"):
            self.stage.addItem(name, name)
        self.stage.currentIndexChanged.connect(self.apply_filter)
        row.addWidget(self.stage)

        self.reload_btn = QPushButton("刷新索引")
        self.reload_btn.setToolTip("跑 tm.py scan 重建 index.json（目录有改动时用）")
        self.reload_btn.clicked.connect(self.rescan)
        row.addWidget(self.reload_btn)
        layout.addLayout(row)

        row2 = QHBoxLayout()
        self.tag_filter = QLineEdit()
        self.tag_filter.setPlaceholderText("标签筛选（支持多词，用逗号分隔，全部命中才显示）")
        self.tag_filter.setClearButtonEnabled(True)
        self.tag_filter.textChanged.connect(self.apply_filter)
        row2.addWidget(self.tag_filter, 1)
        self.count_label = QLabel("0 个任务")
        row2.addWidget(self.count_label)
        layout.addLayout(row2)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["任务", "阶段", "创建时间", "图数", "分组", "作品 ID", "备注"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setSortingEnabled(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in range(1, 7):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Interactive)   # 创建时间：固定宽度，别被截断
        self.table.setColumnWidth(2, 124)
        header.setSectionResizeMode(5, QHeaderView.Interactive)   # 作品 ID：多个 ID 会撑很宽，固定宽+省略
        self.table.setColumnWidth(5, 150)
        self.table.setColumnHidden(6, True)   # 备注：详情面板里也看得到
        self.table.itemSelectionChanged.connect(self.on_select)
        layout.addWidget(self.table, 1)
        return panel

    # ------------------------------------------------------------ 右侧
    def _build_right(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(6, 10, 10, 10)

        self.detail = QTextBrowser()
        self.detail.setOpenExternalLinks(True)
        font = QFont("Microsoft YaHei UI", 9)
        self.detail.setFont(font)
        layout.addWidget(self.detail, 1)

        row0 = QHBoxLayout()
        row0.addWidget(QLabel("分组"))
        self.group_box = QComboBox()
        self.group_box.setMinimumWidth(260)
        row0.addWidget(self.group_box, 1)
        layout.addLayout(row0)

        row = QHBoxLayout()
        self.btn_open = QPushButton("打开目录")
        self.btn_open.clicked.connect(self.open_dir)
        self.btn_check = QPushButton("预检")
        self.btn_check.clicked.connect(self.do_check)
        self.btn_bridge = QPushButton("起桥投稿")
        self.btn_bridge.clicked.connect(self.toggle_bridge)
        self.btn_record = QPushButton("写回作品 ID")
        self.btn_record.clicked.connect(self.do_record)
        for button in (self.btn_open, self.btn_check, self.btn_bridge, self.btn_record):
            button.setEnabled(False)
            row.addWidget(button)
        layout.addLayout(row)

        self.log = QTextBrowser()
        self.log.setMaximumHeight(170)
        self.log.setFont(QFont("Consolas", 8))
        layout.addWidget(self.log)
        return panel

    # ------------------------------------------------------------ 数据
    def reload(self, data: dict | None = None):
        self.statusBar().showMessage("读取 index.json …")
        index = data or load_index()
        if index.get("error"):
            self.statusBar().showMessage(index["error"])
            return
        self.tasks = enrich(dedupe(index.get("tasks") or []))
        self.apply_filter()
        generated = str(index.get("generated_at") or "")
        self.statusBar().showMessage(f"索引 {generated[:19]}｜{len(self.tasks)} 个任务")

    def rescan(self):
        if "scan" in self.busy:
            return
        self.busy.add("scan")
        self.reload_btn.setEnabled(False)
        self.statusBar().showMessage("重建索引中（tm.py scan）…")
        worker = TmWorker(["scan"], timeout=600)
        worker.finished_ok.connect(self._on_scan_done)
        worker.start()
        self._keep(worker)

    def _on_scan_done(self, result: dict):
        self.busy.discard("scan")
        self.reload_btn.setEnabled(True)
        if not result.get("ok"):
            self.statusBar().showMessage(f"scan 失败：{result.get('err') or result.get('raw')}")
            return
        self.reload()
        self.append_log("索引已刷新")

    def _keep(self, worker):
        if not hasattr(self, "_workers"):
            self._workers = []
        self._workers.append(worker)
        worker.finished.connect(lambda w=worker: self._workers.remove(w) if w in self._workers else None)

    def apply_filter(self):
        text = self.search.text().strip().lower()
        stage = self.stage.currentData()
        tags = [t.strip().lower() for t in self.tag_filter.text().replace("，", ",").split(",") if t.strip()]
        rows = []
        for task in self.tasks:
            if stage and task.get("status") not in STAGE_GROUPS.get(stage, set()):
                continue
            haystack = " ".join([str(task.get("key") or ""), str(task.get("title") or ""),
                                 str(task.get("task") or ""), " ".join(task.get("_tags") or [])]).lower()
            if text and text not in haystack:
                continue
            if tags:
                low_tags = [t.lower() for t in task.get("_tags") or []]
                if not all(any(word in tag for tag in low_tags) for word in tags):
                    continue
            rows.append(task)
        self.filtered = rows
        self.fill_table(rows)
        self.count_label.setText(f"{len(rows)} 个任务")

    def fill_table(self, rows: list[dict]):
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for idx, task in enumerate(rows):
            groups = task.get("groups") or []
            flags = ",".join(task.get("flags") or [])
            if task.get("source") and task.get("source") != "local":
                flags = ",".join(x for x in [task.get("source"), flags] if x)
            values = [
                f"{task.get('task') or task.get('key')} — {task.get('title') or ''}",
                task.get("_stage") or task.get("status") or "",
                task.get("_created_text") or str(task.get("date") or ""),
                str(task.get("_n") or ""),
                str(len(groups)) if groups else "",
                task.get("_ids") or "",
                flags,
            ]
            for col, value in enumerate(values):
                if col == 2:
                    item = NumberItem(value, task.get("_created") or 0.0)
                else:
                    item = QTableWidgetItem(value)
                item.setData(Qt.UserRole, task)
                if col == 0:
                    item.setToolTip(str(task.get("key")))
                elif col == 5:
                    item.setToolTip(task.get("_ids") or "")
                self.table.setItem(idx, col, item)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(2, Qt.DescendingOrder)
        if rows:
            self.table.selectRow(0)
        else:
            self.current = None
            self.detail.setPlainText("没有匹配的任务。")
            self.set_buttons_enabled(False)
            self.images.clear()

    def on_select(self):
        items = self.table.selectedItems()
        if not items:
            return
        task = items[0].data(Qt.UserRole)
        if not task or task is self.current:
            return
        self.current = task
        self.render_detail(task)
        self.fill_groups(task)
        self.set_buttons_enabled(True)
        self.reload_images()

    def set_buttons_enabled(self, enabled: bool):
        has_groups = bool((self.current or {}).get("groups")) if enabled else False
        self.btn_open.setEnabled(enabled)
        self.btn_check.setEnabled(has_groups)
        self.btn_bridge.setEnabled(has_groups)
        self.btn_record.setEnabled(has_groups)

    def render_detail(self, task: dict):
        groups = task.get("groups") or []
        lines = [
            f"<h3>{task.get('title') or task.get('task')}</h3>",
            f"<b>key</b> {task.get('key')}<br>"
            f"<b>阶段</b> {task.get('_stage')}（{task.get('status')}）<br>"
            f"<b>目录</b> {task.get('abs_dir')}<br>"
            f"<b>作品</b> {', '.join(task.get('artwork_ids') or []) or '—'}<br>"
            f"<b>备注</b> {', '.join(task.get('flags') or []) or '—'}",
        ]
        if task.get("_tags"):
            tag_html = " ".join(f"<code>{t}</code>" for t in task["_tags"])
            lines.append(f"<p><b>标签（{len(task['_tags'])}）</b><br>{tag_html}</p>")
        if groups:
            lines.append("<p><b>分组</b></p><ul>")
            for group in groups:
                bits = [f"{group.get('id') or '?'}", f"{group.get('n') or 0} 张"]
                if group.get("published_ids"):
                    bits.append("已发布 " + ",".join(group["published_ids"]))
                if group.get("missing"):
                    bits.append("缺图 " + ",".join(group["missing"]))
                if group.get("submit"):
                    bits.append("submit=true(!)")
                lines.append(f"<li>{'｜'.join(bits)}<br><small>{group.get('job_abs')}</small></li>")
            lines.append("</ul>")
        if task.get("finals"):
            lines.append(f"<p><b>定稿</b> {', '.join(task['finals'])}</p>")
        self.detail.setHtml("".join(lines))

    # ------------------------------------------------------------ 动作
    def append_log(self, text: str):
        self.log.append(text)
        cursor = self.log.textCursor()
        cursor.movePosition(QTextCursor.End)
        self.log.setTextCursor(cursor)

    def open_dir(self):
        if not self.current:
            return
        path = self.current.get("abs_dir")
        if path and Path(path).is_dir():
            subprocess.Popen(["explorer", str(path)])
        else:
            self.append_log(f"目录不存在：{path}")

    def reload_images(self):
        if not self.current:
            self.images.clear()
            return
        group_id = self.group_box.currentData()
        paths = collect_images(self.current, group_id)
        label = "发布用图片" if (group_id and paths) else "图片"
        self.images.load(paths, label)

    def fill_groups(self, task: dict):
        self.group_box.blockSignals(True)
        self.group_box.clear()
        for group in task.get("groups") or []:
            label = f"{group.get('id') or '?'}（{group.get('n') or 0} 张"
            if group.get("published_ids"):
                label += f"，已发布 {','.join(group['published_ids'])}"
            label += "）"
            self.group_box.addItem(label, group_dir(group))
        self.group_box.blockSignals(False)

    def _group(self) -> str:
        return self.group_box.currentData() or "g1"

    def _current_group(self) -> dict | None:
        groups = (self.current or {}).get("groups") or []
        if not groups:
            return None
        want = self._group()
        for group in groups:
            if group_dir(group) == want:
                return group
        return groups[0]

    def do_check(self):
        if not self.current:
            return
        task = self.current.get("task") or ""
        group = self._group()
        self.append_log(f"$ tm.py publish check {task} {group}")
        worker = TmWorker(["publish", "check", task, group], timeout=180)
        worker.finished_ok.connect(self._on_check_done)
        worker.start()
        self._keep(worker)

    def _on_check_done(self, result: dict):
        data = result.get("data") or {}
        if isinstance(data, dict) and data:
            ok = data.get("ok")
            self.append_log(("✓ 通过" if ok else "✗ 有问题")
                            + f"：图片 {data.get('images')} 张 / 标签 {data.get('tags')} 个")
            for err in data.get("errors") or []:
                self.append_log(f"  - {err}")
            for warn in data.get("warnings") or []:
                self.append_log(f"  ! {warn}")
        else:
            self.append_log(result.get("raw") or result.get("err") or "（没有输出）")
            self.append_log(f"退出码 {result.get('code')}")

    def toggle_bridge(self):
        if self.bridge and self.bridge.isRunning():
            self.append_log("停桥…")
            self.bridge.stop()
            return
        group = self._current_group()
        if not group:
            self.append_log("这个任务没有分组，无法起桥")
            return
        job_abs = group.get("job_abs") or ""
        ws = pixiv_root()
        if not ws:
            self.append_log("manager.json 里没有 kind=pixiv 的 root")
            return
        script = ws / "pipeline" / "pixiv_upload_bridge.py"
        if not script.is_file():
            self.append_log(f"找不到桥脚本：{script}")
            return
        if port_open():
            self.append_log(f"端口 {BRIDGE_PORT} 已被占用（是不是已经有一个桥在跑？）")
            return
        self.append_log(f"起桥：{job_abs}")
        self.append_log(f"桥地址：http://127.0.0.1:{BRIDGE_PORT}/job ｜ 装好油猴脚本后在浏览器点『投稿』，投完点「停桥」")
        self._bridge_ready_logged = False
        self.bridge = BridgeWorker(script, job_abs, ws)
        self.bridge.line.connect(self.append_log)
        self.bridge.done.connect(self._on_bridge_done)
        self.bridge.start()
        self._refresh_bridge_state()

    def _on_bridge_done(self, code: int):
        self.append_log("桥已停止" + ("" if code in (0, 1, None) else f"（退出码 {code}）"))
        self.refresh_btn_bridge()

    def _refresh_bridge_state(self):
        running = bool(self.bridge and self.bridge.isRunning())
        self.refresh_btn_bridge(running)
        if running and not getattr(self, "_bridge_ready_logged", False) and port_open():
            self._bridge_ready_logged = True
            self.append_log(f"✓ 桥已就绪（127.0.0.1:{BRIDGE_PORT}）")

    def refresh_btn_bridge(self, running: bool | None = None):
        if running is None:
            running = bool(self.bridge and self.bridge.isRunning())
        self.btn_bridge.setText("停桥" if running else "起桥投稿")
        state = "桥运行中" if running else ("桥已停止" if self.bridge else "桥未启动")
        self.btn_bridge.setStyleSheet("color:#2e7d32" if running else "")

    def do_record(self):
        if not self.current:
            return
        task = self.current
        if not task.get("groups"):
            self.append_log("这个任务没有分组（没有 job.json），无法记录")
            return
        dialog = RecordDialog(self, task)
        current = self._group()
        for idx in range(dialog.group.count()):
            if dialog.group.itemData(idx) == current:
                dialog.group.setCurrentIndex(idx)
                break
        if dialog.exec_() != QDialog.Accepted:
            return
        artwork, url, group = dialog.values()
        if not artwork:
            QMessageBox.warning(self, "无法解析", "请输入作品 ID 或 pixiv 作品网址。")
            return
        name = task.get("task") or ""
        self.append_log(f"$ tm.py publish record {name} {group} {artwork} --url {url}")
        worker = TmWorker(["publish", "record", name, group, artwork, "--url", url], timeout=300)
        worker.finished_ok.connect(self._on_record_done)
        worker.start()
        self._keep(worker)

    def _on_record_done(self, result: dict):
        data = result.get("data") or {}
        if result.get("ok") and isinstance(data, dict):
            ids = ",".join(data.get("artwork_ids") or [])
            self.append_log(f"✓ 已写回：{ids}")
            for url in data.get("urls") or []:
                self.append_log(f"  {url}")
            self.reload()
        else:
            self.append_log("✗ 写回失败：" + (result.get("err") or result.get("raw") or "未知错误"))

    def closeEvent(self, event):  # noqa: N802
        if self.bridge and self.bridge.isRunning():
            self.bridge.stop()
        event.accept()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("task_manage")
    window = MainWindow()
    window.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
