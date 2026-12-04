"""Read-only components and license page using packaged build metadata."""
from __future__ import annotations

import json
from html import escape
import re
from importlib import metadata
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidget, QTextEdit,
    QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from refracdraft.release import app_version
from refracdraft.resources import resource_path
from refracdraft.ui.fluent import apply_detail_dialog_theme
from refracdraft.ui.window_state import remember_dialog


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
                        "license": "多组件许可：MIT、0BSD 及 Node.js 随附许可",
                        "summary_label": "多组件开源许可",
                        "summary": (
                            "本渲染组件将 DXF 图纸转换为矢量 PDF，支持 SHX / BigFont 字形解析。"
                            "它随包携带 Node.js 运行时及多个独立开源依赖，而非采用单一许可证。\n\n"
                            "MIT：MLightCAD 数据模型、PDF / Three 渲染器、MText 渲染器与解析器、"
                            "SHX 字形适配代码、pdf-lib、Three.js。允许使用、修改及再分发；"
                            "再分发须保留原版权与许可声明。\n\n"
                            "0BSD：@velipso/polybool。允许使用、复制、修改及分发，"
                            "通常不要求保留版权声明；软件不附带担保。\n\n"
                            "Node.js：运行时包含 Node.js 自身的 MIT 许可及其第三方依赖的独立许可，"
                            "适用的版权、许可和免责声明见随附 LICENSE-Node.js 等文件。\n\n"
                            "该渲染器不随包提供 SHX 字体，使用者应自行提供具有合法使用权的字体。"
                            "各项义务以实际随包原始许可及声明为准。"
                        ),
                        "text": "\n\n".join(sorted(notices)),
                        "links": "https://github.com/EventHorizon-13/solidcraft-roller-seal/blob/v2.4.11/THIRD_PARTY_NOTICES.md"})
    return records



# Summaries are keyed to explicitly declared licenses, never guessed from the
# package name. They are reading aids, not replacements for original terms.
LICENSE_SUMMARIES = (
    (r"\bMIT\b", "MIT 许可证",
     "允许使用、复制、修改和分发软件，包括商业使用。\n"
     "分发时须保留原版权声明及许可声明。\n"
     "软件按现状提供，不附带担保；责任限制以原文为准。"),
    (r"\bApache(?: Software)?(?: License)?[- ]?(?:2(?:\.0)?)?\b", "Apache 许可证",
     "允许使用、修改和分发，包括商业使用；包含专利授权条款。\n"
     "分发时须遵守许可文本、版权声明、修改标记及适用的 NOTICE 要求。"),
    (r"\bBSD(?:[- ](?:2|3)[- ]Clause)?\b", "BSD 许可证",
     "允许使用、修改及再分发；须保留适用的版权声明、许可条件和免责声明。\n"
     "具体限制取决于实际 BSD 版本，请查阅原文。"),
    (r"\b(?:OFL(?:[- ]1\.1)?|SIL Open Font License(?: 1\.1)?)\b", "SIL 开放字体许可证",
     "允许使用、嵌入、研究、修改及再分发字体。\n"
     "字体不得单独出售；再分发字体须遵守原许可证，修改时须遵守保留字体名称等条件。\n"
     "使用该字体生成的文档不因此必须采用 OFL。"),
    (r"\b(?:AGPL(?:[- ]?v?3(?:\.0)?)?|GNU Affero General Public License)\b", "GNU Affero 通用公共许可证（AGPL）",
     "允许使用、修改和分发；在适用情形下须提供对应源代码并遵守同许可证要求。\n"
     "修改版本通过网络供用户交互时，还须遵守 AGPL 的网络源代码提供条款。"),
    (r"\b(?:LGPL(?:[- ]?v?\d(?:\.\d)?)?|GNU Lesser General Public License|GNU Library General Public License)\b", "GNU 宽通用公共许可证（LGPL）",
     "允许使用和链接该库。修改、再分发库以及与其他软件组合分发时，须遵守相应版本的许可、源代码及可重新链接等适用要求。"),
    (r"\b(?:GPL(?:[- ]?v?\d(?:\.\d)?)?|GNU General Public License)\b", "GNU 通用公共许可证（GPL）",
     "允许使用、修改和分发；分发受许可约束的作品时，须遵守对应源代码及相同许可等适用条件。"),
    (r"\b(?:MPL(?:[- ]?2(?:\.0)?)?|Mozilla Public License)\b", "Mozilla 公共许可证（MPL）",
     "允许使用、修改、组合及分发；分发受 MPL 约束的源文件及其修改时，须遵守相应的源代码提供与许可要求。"),
    (r"\b(?:HPND|Historical Permission Notice and Disclaimer)\b", "HPND 许可",
     "属于宽松许可类型；具体使用、复制和分发条件及免责声明，请参阅组件原文。"),
    (r"\b(?:PSF|Python Software Foundation License)\b", "Python 软件基金会许可证",
     "允许使用、复制、修改及分发；须遵守版权、许可声明和适用的修改说明等条件。"),
    (r"\b(?:commercial|proprietary|proprietary license)\b", "商业或专有许可",
     "具体权利取决于适用的商业协议及授权条件。此处不表示已获得该授权。"),
)


def license_summary(declared):
    # The declaration is the authoritative identification field; license files
    # may include third-party notices which must not be mistaken for the
    # component's own license.
    declaration = str(declared or "")
    # A long embedded license text should be identified by its heading, rather
    # than incidental words anywhere in the legal text.
    identifier = declaration if len(declaration) <= 600 else "\n".join(declaration.splitlines()[:5])
    matches = [(name, body) for pattern, name, body in LICENSE_SUMMARIES
               if re.search(pattern, identifier, re.IGNORECASE)]
    if not matches:
        return ("未识别出可安全概述的许可类型",
                "请查看下方原文，确认组件实际声明与随附许可。")
    title = " / ".join(name for name, _ in matches)
    explanation = "\n\n".join(f"{name}\n{body}" for name, body in matches)
    if len(matches) > 1:
        explanation = ("该组件声明涉及多种许可，适用范围及是否可选择其中一种，"
                       "以许可表达式和原文为准。\n\n" + explanation)
    return title, explanation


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
        detail_panel = QWidget()
        detail_layout = QVBoxLayout(detail_panel)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(8)
        self.component_title = QLabel()
        self.component_title.setObjectName("componentTitle")
        title_font = QFont(self.component_title.font())
        if title_font.pointSizeF() > 0:
            title_font.setPointSizeF(max(14.0, title_font.pointSizeF() + 4.0))
        else:
            title_font.setPixelSize(max(19, title_font.pixelSize() + 5))
        title_font.setWeight(QFont.Weight.DemiBold)
        self.component_title.setFont(title_font)
        self.component_title.setWordWrap(True)
        detail_layout.addWidget(self.component_title)
        self.details = QTextEdit()
        self.details.setAcceptRichText(False)
        self.details.setObjectName("componentDetails")
        self.details.setReadOnly(True)
        detail_layout.addWidget(self.details, 1)
        split.addWidget(self.components)
        split.addWidget(detail_panel)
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
        remember_dialog(self, "components", split)

    def apply_theme(self):
        palette = apply_detail_dialog_theme(self)
        if palette is not None:
            for widget in (self.components, self.details):
                widget.setPalette(palette)
                widget.viewport().setPalette(palette)
                widget.viewport().update()

    def _select(self, row):
        if not 0 <= row < len(self.records):
            self.component_title.clear()
            self.details.clear()
            return
        record = self.records[row]
        self.component_title.setText(record["name"])
        parts = [f"用途：{record['purpose']}"]
        if record.get("version"):
            parts.append(f"版本：{record['version']}")
        if record.get("summary"):
            label, summary = record["summary_label"], record["summary"]
        else:
            label, summary = license_summary(record.get("license"))
        parts.append(f"许可：{label}")
        parts.append("中文许可说明\n" + summary)
        parts.append("中文说明仅供理解，不是正式法律译文。具体适用条件以原始许可文件为准。")
        parts.append("许可原文\n" + record["license"])
        parts.append(record.get("text") or "当前组件未提供可读取的许可正文，请参阅其原始发行文件。")
        if record.get("links"):
            parts.append(f"项目地址：\n{record['links']}")
        def paragraphs(values):
            return "".join("<p>" + escape(value).replace("\n", "<br>") + "</p>"
                           for value in values)
        boundary = next(index for index, part in enumerate(parts) if part.startswith("许可原文\n"))
        self.details.setHtml(paragraphs(parts[:boundary]) + "<hr>" + paragraphs(parts[boundary:]))
        self.details.verticalScrollBar().setValue(0)
