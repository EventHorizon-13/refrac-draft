"""Read-only components and license page using packaged build metadata."""
from __future__ import annotations

import json
from importlib import metadata
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidget, QPlainTextEdit,
    QPushButton, QSplitter, QVBoxLayout,
)

from refracdraft.release import app_version
from refracdraft.resources import resource_path
from refracdraft.ui.fluent import apply_detail_dialog_theme


COMPONENTS = (
    ("PySide6", "Qt 图形界面"),
    ("ezdxf", "DXF 图纸读写"),
    ("PyMuPDF", "PDF 处理与预览"),
    ("ReportLab", "PDF 生成"),
    ("openpyxl", "Excel 文件读写"),
    ("pydantic", "参数及数据验证"),
    ("Pillow", "图像处理"),
    ("manifold3d", "三维布尔运算"),
)


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def component_records():
    records = []
    for name, purpose in COMPONENTS:
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        meta = dist.metadata
        declared = (meta.get("License-Expression") or meta.get("License") or
                    "\n".join(c for c in (meta.get_all("Classifier") or [])
                              if c.startswith("License ::")) or "未在包元数据中声明")
        texts = []
        for entry in dist.files or ():
            filename = Path(str(entry)).name.upper()
            if filename.startswith(("LICENSE", "COPYING", "NOTICE")):
                path = dist.locate_file(entry)
                content = read_text(path)
                if content:
                    texts.append(f"--- {entry} ---\n{content}")
        records.append({
            "name": name, "purpose": purpose, "version": dist.version,
            "license": declared.strip(), "text": "\n\n".join(texts),
            "links": "\n".join(meta.get_all("Project-URL") or
                              ([meta["Home-page"]] if meta.get("Home-page") else [])),
        })
    return records


def _bundled_records():
    manifest = resource_path("assets/components.json")
    try:
        records = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        records = component_records()
    project_license = read_text(resource_path("assets/licenses/LICENSE")) or read_text(resource_path("LICENSE"))
    records.insert(0, {"name": "模块加工图生成器", "purpose": "本软件", "version": app_version(),
                       "license": "MIT", "text": project_license, "links": ""})
    for name, file, purpose, url in (
        ("思源黑体", "LICENSE-SourceHanSans.txt", "界面字体", "https://github.com/adobe-fonts/source-han-sans"),
        ("思源宋体", "LICENSE-SourceHanSerif.txt", "PDF 默认字体", "https://github.com/adobe-fonts/source-han-serif"),
    ):
        records.append({"name": name, "purpose": purpose, "version": "",
                        "license": "SIL Open Font License 1.1",
                        "text": read_text(resource_path("assets/fonts/" + file)), "links": url})
    renderer = resource_path("assets/pdf-exporter")
    if renderer.is_dir():
        notices = []
        for file in renderer.rglob("*"):
            if file.is_file() and file.name.upper().startswith(("LICENSE", "NOTICE", "COPYING")):
                value = read_text(file)
                if value:
                    notices.append(f"--- {file.relative_to(renderer)} ---\n{value}")
        records.append({"name": "SHX PDF 渲染组件", "purpose": "SHX 字体及矢量 PDF 渲染",
                        "version": "随包运行时（来源：辊密封生成器 v2.4.11）",
                        "license": "以运行时随附许可为准",
                        "text": "\n\n".join(notices), "links": ""})
    return records


class ComponentsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_WindowPropagation)
        self.setWindowTitle("组件与许可")
        self.resize(720, 460)
        self.setMinimumSize(520, 340)
        self.records = _bundled_records()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.components = QListWidget()
        self.components.setObjectName("componentRows")
        self.components.setMinimumWidth(150)
        self.components.setMaximumWidth(240)
        self.details = QPlainTextEdit()
        self.details.setObjectName("componentDetails")
        self.details.setReadOnly(True)
        split.addWidget(self.components)
        split.addWidget(self.details)
        split.setStretchFactor(1, 1)
        layout.addWidget(split, 1)
        for record in self.records:
            self.components.addItem(record["name"])
        self.components.currentRowChanged.connect(self._select)
        self.components.setCurrentRow(0)
        actions = QHBoxLayout()
        actions.addStretch()
        close = QPushButton("关闭")
        close.setDefault(True)
        close.clicked.connect(self.accept)
        actions.addWidget(close)
        layout.addLayout(actions)
        self.setProperty("detailDialogTheme", True)
        self.apply_theme()

    def apply_theme(self):
        palette = apply_detail_dialog_theme(self)
        if palette is not None:
            for widget in (self.components, self.details):
                widget.setPalette(palette)
                widget.viewport().setPalette(palette)
                widget.viewport().update()

    def _select(self, row):
        if not 0 <= row < len(self.records):
            self.details.clear()
            return
        record = self.records[row]
        parts = [record["name"], f"用途：{record['purpose']}"]
        if record.get("version"):
            parts.append(f"版本：{record['version']}")
        parts.append(f"许可：{record['license']}")
        if record.get("links"):
            parts.append(f"项目地址：\n{record['links']}")
        parts.append(record.get("text") or "当前组件未提供可读取的许可正文，请参阅其原始发行文件。")
        self.details.setPlainText("\n\n".join(parts))
