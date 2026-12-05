from __future__ import annotations

import json
from pathlib import Path

from ezdxf.colors import aci2rgb
from PySide6.QtCore import QEvent, QIODevice, QRectF, QSaveFile, Qt, Signal
from PySide6.QtGui import (
    QAction, QColor, QBrush, QFont, QFontMetricsF, QPen, QPainter, QPalette, QPixmap,
    QTextBlockFormat, QTextCursor, QTextOption, QTransform,
)
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QMainWindow,
    QMessageBox, QPushButton, QSpinBox, QSplitter, QTabWidget, QTableWidget,
    QTableWidgetItem, QToolBar, QVBoxLayout, QWidget,
)

from refracdraft.domain.models import Project
from refracdraft.drawing.generator import DrawingGenerator
from refracdraft.drawing.model import INSERT_ANCHOR_ACI, LAYER_MARK_ACI, LAYER_MARK_LINEWEIGHT, LEADER_ACI, linetype_role
from refracdraft.drawing.layout import (
    DETAIL_LINE_HEIGHT_MM,
    DETAIL_TEXT_SIZE_MM,
    DIMENSION_ARROW_SIZE_MM,
    DIMENSION_TEXT_SIZE_MM,
    FILENAME_LABEL_HEIGHT_MM,
    FILENAME_LABEL_POSITION,
    FILENAME_LABEL_WIDTH_MM,
    FRAME_INSET_MM,
    LEFT_FOOTER_FLOOR_MM,
    PAGE_HEIGHT_MM,
    PAGE_WIDTH_MM,
    SEPARATOR_BOTTOM_MM,
    SEPARATOR_TOP_MM,
    TITLE_BLOCK_TOP_MM,
    annotation_factor,
    leader_text_height,
    view_label_position,
    detail_box,
    detail_lines,
    detail_vertical_anchor,
    sheet_footer_text,
    view_placement,
)
from refracdraft.exporters.dxf import export_dxf
from refracdraft.exporters.pdf import export_pdf
from refracdraft.importers.excel import import_project_xlsx
from refracdraft.reference.library import ReferenceLibrary
from refracdraft.resources import resource_path


MODULE_COLUMNS = [
    "module_id", "name", "structure_type", "geometry_type", "front_width_mm", "front_height_mm", "expansion_length_mm",
    "front_left_height_mm", "front_right_height_mm", "side_length_mm", "side_left_height_mm",
    "side_right_height_mm", "board_face_width_mm", "board_face_height_mm", "board_face_template_id",
    "material", "density_kg_m3", "production_quantity", "source_note",
]
BOARD_COLUMNS = ["module_id", "exists", "material", "thickness_mm", "opening_mode", "custom_opening", "source_note",
                 "show_upper_board", "show_lower_board"]
ANCHOR_COLUMNS = [
    "module_id", "exists", "anchor_type", "material", "thread_spec", "diameter_mm", "length_mm",
    "embedment_depth_mm", "bolt_exposure_mm", "count", "layout_mode", "positions", "edge_offset_mm", "spacing_mm", "hose_spec",
    "dimension_horizontal", "dimension_vertical", "source_note",
]
MODULE_LABELS = ["模块编号", "模块名称", "结构类型", "几何类型", "正面宽度(mm)", "正面高度(mm)", "膨胀长度(mm)",
                 "正面左高(mm)", "正面右高(mm)", "侧面长度(mm)", "侧面左高(mm)", "侧面右高(mm)",
                 "夹板面宽(mm)", "夹板面高(mm)", "夹板面类型", "模块材质", "容重(kg/m³)", "生产数量", "备注"]
BOARD_LABELS = ["模块编号", "有无夹板", "夹板材质", "夹板厚度(mm)", "开口模式", "自定义开口坐标(JSON)", "备注",
                "上板图", "下板图"]
ANCHOR_LABELS = ["模块编号", "有无锚固件", "锚固件类型", "锚固件材质", "螺纹规格", "直径(mm)",
                 "长度(mm)", "嵌入深度(mm)", "螺栓外露长度(mm)", "数量", "布置方式", "坐标(JSON)", "端部留边(mm)", "间距(mm)", "胶管规格",
                 "标注水平定位尺寸", "标注垂直定位尺寸", "备注"]


class PageSpinBox(QSpinBox):
    """Page selector whose step buttons follow document order from top to bottom."""

    def set_page_count(self, count: int) -> None:
        total = max(1, count)
        self.setMaximum(total)
        self.setSuffix(f"/{total}")
        self.updateGeometry()

    def stepBy(self, steps: int) -> None:
        super().stepBy(-steps)

    def stepEnabled(self):
        native = super().stepEnabled()
        flags = QSpinBox.StepEnabledFlag
        enabled = flags.StepNone
        if native & flags.StepUpEnabled:
            enabled |= flags.StepDownEnabled
        if native & flags.StepDownEnabled:
            enabled |= flags.StepUpEnabled
        return enabled


class DrawingPreview(QGraphicsView):
    page_step_requested = Signal(int)
    zoom_requested = Signal(float)
    module_clicked = Signal(str)

    def __init__(self, parent=None, *, auto_fit: bool = False):
        super().__init__(parent)
        self._auto_fit = auto_fit
        self._fitted = True
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self._module_panels = {}
        self._highlighted_module = None
        self._press_position = None
        self._apply_theme_background()

    def set_module_panels(self, modules=()) -> None:
        self._module_panels = {
            placed.drawing.module_id: QRectF(
                placed.x_mm / PAGE_WIDTH_MM, FRAME_INSET_MM / PAGE_HEIGHT_MM,
                placed.panel_width_mm / PAGE_WIDTH_MM,
                (PAGE_HEIGHT_MM - FRAME_INSET_MM - (
                    LEFT_FOOTER_FLOOR_MM if placed.drawing.use_left_footer_space else TITLE_BLOCK_TOP_MM
                )) / PAGE_HEIGHT_MM,
            )
            for placed in modules
        }
        self.viewport().update()

    def highlight_module(self, module_id: str | None) -> None:
        self._highlighted_module = module_id
        self.viewport().update()

    def _panel_scene_rect(self, panel: QRectF) -> QRectF:
        page = self.sceneRect()
        return QRectF(
            page.x() + page.width() * panel.x(), page.y() + page.height() * panel.y(),
            page.width() * panel.width(), page.height() * panel.height(),
        )

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._module_panels:
            self._press_position = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if (self._press_position is not None and
                (event.position().toPoint() - self._press_position).manhattanLength() >= QApplication.startDragDistance()):
            self._press_position = None
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        position = event.position().toPoint()
        click = (
            event.button() == Qt.MouseButton.LeftButton and self._press_position is not None
            and (position - self._press_position).manhattanLength() < QApplication.startDragDistance()
        )
        point = self.mapToScene(position) if click else None
        self._press_position = None
        super().mouseReleaseEvent(event)
        if point is not None:
            for module_id, panel in self._module_panels.items():
                if self._panel_scene_rect(panel).contains(point):
                    self.module_clicked.emit(module_id)
                    break

    def drawForeground(self, painter, rect) -> None:
        super().drawForeground(painter, rect)
        panel = self._module_panels.get(self._highlighted_module)
        if panel is None:
            return
        color = self.palette().color(QPalette.ColorRole.Highlight)
        fill = QColor(color)
        fill.setAlpha(27)
        pen = QPen(color, 2)
        pen.setCosmetic(True)
        painter.save()
        painter.setPen(pen)
        painter.setBrush(QBrush(fill))
        painter.drawRect(self._panel_scene_rect(panel))
        painter.restore()

    def _apply_theme_background(self) -> None:
        self.setBackgroundBrush(self.palette().brush(QPalette.ColorRole.Window))

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.PaletteChange:
            self._apply_theme_background()
        super().changeEvent(event)

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if not delta:
            event.ignore()
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            factor = 1.1 if delta > 0 else 0.9
            self.zoom_requested.emit(factor)
        else:
            step = -1 if delta > 0 else 1
            self.page_step_requested.emit(step)
        event.accept()

    def show_page(self, document, page_index: int = 0):
        scene = self.scene()
        scene.clear()
        if not document.pages:
            return
        page = document.pages[max(0, min(page_index, len(document.pages) - 1))]
        scene.setSceneRect(0, 0, 297, 210)
        scene.addRect(0, 0, 297, 210, QPen(Qt.PenStyle.NoPen), QBrush(QColor("#ffffff")))
        scene.addRect(7, 7, 283, 196, QPen(QColor("#111111"), 0.25), QBrush(Qt.BrushStyle.NoBrush))
        for placed in page.modules[1:]:
            scene.addLine(
                placed.x_mm,
                PAGE_HEIGHT_MM - SEPARATOR_TOP_MM,
                placed.x_mm,
                PAGE_HEIGHT_MM - SEPARATOR_BOTTOM_MM,
                QPen(QColor("#222222"), 0.2),
            )
        scene.addRect(168.5, 172, 121.5, 31, QPen(QColor("#111111"), 0.2), QBrush(Qt.BrushStyle.NoBrush))
        footer = sheet_footer_text(document, page.page_number)
        if footer:
            x, y = FILENAME_LABEL_POSITION
            item = self._add_text(scene, footer, x, y, FILENAME_LABEL_HEIGHT_MM, "#111111")
            width = item.boundingRect().width() * item.scale()
            if width > FILENAME_LABEL_WIDTH_MM:
                item.setTransform(QTransform.fromScale(FILENAME_LABEL_WIDTH_MM / width, 1.0))
        for placed in page.modules:
            drawing, px = placed.drawing, placed.content_x_mm
            placement = view_placement(drawing)
            denominator = page.scale_denominator
            self._draw_view(scene, drawing.front_view, (px, placement.top_y), drawing.module_id, denominator)
            if drawing.side_view:
                self._draw_view(
                    scene,
                    drawing.side_view,
                    (px + placement.side_x, placement.top_y),
                    drawing.module_id,
                    denominator,
                )
            self._draw_view(
                scene,
                drawing.board_view,
                (px, placement.board_y),
                drawing.module_id,
                denominator,
            )
            for view, (x, y) in zip(drawing.board_details, placement.board_detail_origins, strict=True):
                self._draw_view(scene, view, (px + x, placement.board_y + y), drawing.module_id, denominator)
            if drawing.details:
                left, available_width = detail_box(placed)
                anchor_y, align_bottom = detail_vertical_anchor(placed)
                self._add_multiline_text(
                    scene,
                    "\n".join(detail_lines(placed)),
                    left,
                    available_width,
                    anchor_y,
                    align_bottom,
                    annotation_factor(denominator),
                )
        self.fit_current()

    def show_page_image(self, pixmap: QPixmap) -> None:
        scene = self.scene()
        scene.clear()
        item = scene.addPixmap(pixmap)
        item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        scene.setSceneRect(item.boundingRect())
        self.fit_current()

    def fit_current(self) -> None:
        scene = self.scene()
        if scene is not None and not scene.sceneRect().isEmpty():
            self.fitInView(scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
            self._fitted = True

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._auto_fit and self._fitted:
            self.fit_current()

    def zoom_by(self, factor: float) -> None:
        self._fitted = False
        self.scale(factor, factor)

    def _add_text(self, scene, text, x, y, size, color):
        item = scene.addText(text)
        item.setDefaultTextColor(QColor(color))
        item.setScale(size / 10.0)
        item.setPos(x, 210 - y - size)
        return item

    def _add_multiline_text(self, scene, text, x, max_width, anchor_y, align_bottom, text_factor=1.0):
        item = scene.addText(text)
        font = QFont(self.font())
        font.setPixelSize(100)
        item.setFont(font)
        scale = DETAIL_TEXT_SIZE_MM * text_factor / QFontMetricsF(font).capHeight()
        item.setDefaultTextColor(QColor("#111111"))
        item.document().setDocumentMargin(0)
        options = item.document().defaultTextOption()
        options.setWrapMode(QTextOption.WrapMode.NoWrap)
        item.document().setDefaultTextOption(options)
        cursor = item.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        block = QTextBlockFormat()
        block.setLineHeight(DETAIL_LINE_HEIGHT_MM * text_factor / scale, QTextBlockFormat.LineHeightTypes.FixedHeight.value)
        cursor.mergeBlockFormat(block)
        bounds = item.boundingRect()
        if bounds.width() * scale > max_width:
            item.setTransform(QTransform.fromScale(max_width / (bounds.width() * scale), 1.0))
        item.setScale(scale)
        top = PAGE_HEIGHT_MM - anchor_y
        if align_bottom:
            top -= bounds.height() * scale
        item.setPos(x, top)

    def _draw_view(self, scene, view, origin, module_id, denominator):
        ox, oy = origin
        scale = 1 / denominator
        text_factor = annotation_factor(denominator)
        pts = [(ox + x * scale, 210 - (oy + y * scale)) for x, y in view.outline.points]
        if len(pts) >= 2:
            for a, b in zip(pts, pts[1:] + ([pts[0]] if view.outline.closed else [])):
                scene.addLine(a[0], a[1], b[0], b[1], QPen(QColor("#111111"), 0.25))
        for dim in view.dimensions:
            x1, y1 = ox + dim.start[0] * scale, oy + dim.start[1] * scale
            x2, y2 = ox + dim.end[0] * scale, oy + dim.end[1] * scale
            if dim.orientation == "horizontal":
                y = oy + dim.line_position * scale
                self._dim_line(scene, x1, y, x2, y, dim.label, True, text_factor)
            else:
                x = ox + dim.line_position * scale
                self._dim_line(scene, x, y1, x, y2, dim.label, False, text_factor)
        for leader in view.leaders:
            x, y = leader.tip
            start_x, start_y = ox + x * scale, oy + y * scale
            pen = QPen(QColor(*aci2rgb(LEADER_ACI)), 0.15)
            for path in leader.paths_mm:
                points = [(start_x + u, start_y + v) for u, v in path]
                for (x1, y1), (x2, y2) in zip(points, points[1:]):
                    scene.addLine(x1, 210 - y1, x2, 210 - y2, pen)
            end_x, end_y = start_x + leader.offset_mm[0], start_y + leader.offset_mm[1]
            item = self._add_text(scene, leader.text, end_x, end_y, leader_text_height(denominator), "#111111")
            if leader.align_right:
                item.setX(end_x - item.boundingRect().width() * item.scale())
        for cutout in view.cutouts:
            p = [(ox + x * scale, 210 - (oy + y * scale)) for x, y in cutout.points]
            for a, b in zip(p, p[1:] + ([p[0]] if cutout.closed else [])):
                scene.addLine(a[0], a[1], b[0], b[1], QPen(QColor("#111111"), 0.25))
        for line in view.internal_lines:
            p = [(ox + x * scale, 210 - (oy + y * scale)) for x, y in line.points]
            for a, b in zip(p, p[1:]):
                scene.addLine(a[0], a[1], b[0], b[1], QPen(QColor("#111111"), 0.22))
        layer_mark_pen = QPen(QColor(*aci2rgb(LAYER_MARK_ACI)), LAYER_MARK_LINEWEIGHT / 100.0)
        for line in view.layer_marks:
            (x1, y1), (x2, y2) = line.points
            scene.addLine(ox + x1 * scale, 210 - oy - y1 * scale,
                          ox + x2 * scale, 210 - oy - y2 * scale, layer_mark_pen)
        hidden_pen = QPen(QColor("#111111"), 0.13, Qt.PenStyle.DashLine)
        hidden_pen.setDashPattern([9.2, 4.6])
        for line in view.hidden_lines:
            (x1, y1), (x2, y2) = line.points
            scene.addLine(ox + x1 * scale, 210 - oy - y1 * scale,
                          ox + x2 * scale, 210 - oy - y2 * scale, hidden_pen)
        aci_colors = {1: "#ff0000", 2: "#ffff00", 3: "#00ff00", 4: "#00ffff", 5: "#0000ff",
                      6: "#ff00ff", 7: "#111111", 8: "#808080", 9: "#c0c0c0",
                      INSERT_ANCHOR_ACI: QColor(*aci2rgb(INSERT_ANCHOR_ACI)).name()}
        for symbol_index, symbol in enumerate(view.anchor_symbols):
            p = [(ox + x * scale, 210 - (oy + y * scale)) for x, y in symbol.flattened_points()]
            aci = view.anchor_symbol_colors[symbol_index] if symbol_index < len(view.anchor_symbol_colors) else 5
            lineweight = view.anchor_symbol_lineweights[symbol_index] if symbol_index < len(view.anchor_symbol_lineweights) else 22
            linetype = view.anchor_symbol_linetypes[symbol_index] if symbol_index < len(view.anchor_symbol_linetypes) else "CONTINUOUS"
            pen = QPen(QColor(aci_colors.get(aci, "#111111")), lineweight / 100.0)
            role = linetype_role(linetype)
            if role == "center":
                pen.setDashPattern([16.0, 3.0, 3.0, 3.0])
            elif role == "hidden":
                pen.setDashPattern([9.2, 4.6])
            for a, b in zip(p, p[1:] + ([p[0]] if symbol.closed else [])):
                scene.addLine(a[0], a[1], b[0], b[1], pen)
        for x, y in view.anchor_points:
            cx, cy = ox + x * scale, 210 - (oy + y * scale)
            if view.anchor_marker_style == "target":
                scene.addEllipse(cx - 0.6, cy - 0.6, 1.2, 1.2, QPen(QColor("#ff0000")), QBrush(QColor("#ffff00")))
                scene.addLine(cx - 1.5, cy, cx + 1.5, cy, QPen(QColor("#ff0000"), 0.18))
            else:
                scene.addLine(cx - 1.5, cy, cx + 1.5, cy, QPen(QColor("#ff0000"), 0.25))
                scene.addLine(cx, cy - 1.5, cx, cy + 1.5, QPen(QColor("#ff0000"), 0.25))
        label = view.note or module_id
        label_x, label_y = view_label_position(view, module_id, denominator)
        center = ox + label_x
        item = self._add_text(scene, label, center, oy + label_y, 4 * text_factor, "#111111")
        item.setX(center - item.boundingRect().width() * item.scale() / 2)
        if view.view_type == "board-face":
            item.setY(PAGE_HEIGHT_MM - oy - label_y - item.boundingRect().height() * item.scale() / 2)

    def _dim_line(self, scene, x1, y1, x2, y2, label, horizontal, text_factor=1.0):
        pen = QPen(QColor("#00ffff"), 0.25)
        scene.addLine(x1, 210 - y1, x2, 210 - y2, pen)

        def arrow(x, y, ux, uy):
            length, half_width = DIMENSION_ARROW_SIZE_MM, 0.20
            bx, by = x - ux * length, y - uy * length
            px, py = -uy * half_width, ux * half_width
            tip = (x, 210 - y)
            left = (bx + px, 210 - (by + py))
            right = (bx - px, 210 - (by - py))
            scene.addLine(tip[0], tip[1], left[0], left[1], pen)
            scene.addLine(tip[0], tip[1], right[0], right[1], pen)

        if horizontal:
            direction = 1.0 if x2 >= x1 else -1.0
            arrow(x1, y1, -direction, 0)
            arrow(x2, y2, direction, 0)
            self._add_text(
                scene, label, (x1 + x2) / 2 - 2, y1 + 1.5, DIMENSION_TEXT_SIZE_MM * text_factor, "#00ff00"
            )
        else:
            direction = 1.0 if y2 >= y1 else -1.0
            arrow(x1, y1, 0, -direction)
            arrow(x2, y2, 0, direction)
            text = self._add_text(scene, label, x1, (y1 + y2) / 2, DIMENSION_TEXT_SIZE_MM * text_factor, "#00ff00")
            text.setRotation(-90)
            bounds = text.sceneBoundingRect()
            text.moveBy(x1 - 0.6 - bounds.right(), PAGE_HEIGHT_MM - (y1 + y2) / 2 - bounds.center().y())


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("RefracDraft — 模块加工图生成器")
        self.resize(1500, 900)
        self.project = Project()
        self.drawing_document = None
        self.reference_dxf = resource_path("references/示例.dxf")
        self.reference_pdf = resource_path("references/江阴铁包-11098-qf.pdf")
        self.tables: dict[str, QTableWidget] = {}
        self._build_ui()
        self._add_empty_rows()

    def _build_ui(self):
        toolbar = QToolBar("主工具栏")
        self.addToolBar(toolbar)
        actions = [
            ("新建", self.new_project), ("打开 JSON", self.open_json), ("导入 Excel", self.import_excel),
            ("保存 JSON", self.save_json), ("生成预览", self.generate),
            ("导出 DXF", self.export_dxf_file), ("导出 PDF", self.export_pdf_file),
        ]
        for label, callback in actions:
            action = QAction(label, self)
            action.triggered.connect(callback)
            toolbar.addAction(action)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        self.tabs = QTabWidget()
        for key, title, columns, labels in (
            ("modules", "模块参数", MODULE_COLUMNS, MODULE_LABELS),
            ("boards", "夹板参数", BOARD_COLUMNS, BOARD_LABELS),
            ("anchors", "锚固件参数", ANCHOR_COLUMNS, ANCHOR_LABELS),
        ):
            table = QTableWidget(0, len(columns))
            table.setHorizontalHeaderLabels(labels)
            table.horizontalHeader().setStretchLastSection(True)
            table.setAlternatingRowColors(True)
            self.tables[key] = table
            tab = QWidget()
            tab_layout = QVBoxLayout(tab)
            tab_layout.addWidget(table)
            row_actions = QHBoxLayout()
            add = QPushButton("添加行")
            remove = QPushButton("删除选中行")
            add.clicked.connect(lambda _=False, t=table, k=key: self._add_row(t, k))
            remove.clicked.connect(lambda _=False, t=table: self._remove_row(t))
            row_actions.addWidget(add)
            row_actions.addWidget(remove)
            tab_layout.addLayout(row_actions)
            self.tabs.addTab(tab, title)
        left_layout.addWidget(self.tabs)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        self.page_controls = QWidget()
        page_row = QHBoxLayout(self.page_controls)
        page_row.setContentsMargins(0, 0, 0, 0)
        page_row.addWidget(QLabel("预览页"))
        self.page_spin = PageSpinBox()
        self.page_spin.setMinimum(1)
        self.page_spin.setMaximum(1)
        self.page_spin.valueChanged.connect(self._show_selected_page)
        page_row.addWidget(self.page_spin)
        page_row.addStretch(1)
        right_layout.addWidget(self.page_controls)
        self.page_controls.hide()
        self.preview = DrawingPreview()
        right_layout.addWidget(self.preview)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setSizes([760, 740])
        self.setCentralWidget(splitter)
        self.statusBar().showMessage("参数修改后点击「生成预览」更新图纸；不会自动实时重绘。")

    def _add_empty_rows(self):
        self._add_row(self.tables["modules"], "modules", {
            "module_id": "M1", "geometry_type": "普通", "front_width_mm": "300", "front_height_mm": "300",
            "board_face_width_mm": "300", "board_face_height_mm": "230", "board_face_template_id": "rectangular",
            "production_quantity": "1",
        })
        self._add_row(self.tables["boards"], "boards", {"module_id": "M1", "exists": "是", "material": "9厘夹板"})
        self._add_row(self.tables["anchors"], "anchors", {
            "module_id": "M1", "exists": "否", "anchor_type": "无", "count": "0", "layout_mode": "均布",
        })

    def _add_row(self, table, key, values=None):
        values = values or {}
        columns = MODULE_COLUMNS if key == "modules" else BOARD_COLUMNS if key == "boards" else ANCHOR_COLUMNS
        row = table.rowCount()
        table.insertRow(row)
        for col, name in enumerate(columns):
            value = values.get(name)
            item = QTableWidgetItem("" if value is None else str(value))
            table.setItem(row, col, item)

    def _remove_row(self, table):
        rows = sorted({item.row() for item in table.selectedItems()}, reverse=True)
        for row in rows:
            table.removeRow(row)

    def _table_rows(self, key):
        table = self.tables[key]
        columns = MODULE_COLUMNS if key == "modules" else BOARD_COLUMNS if key == "boards" else ANCHOR_COLUMNS
        result = []
        for row in range(table.rowCount()):
            values = {}
            for col, name in enumerate(columns):
                item = table.item(row, col)
                if item and item.text().strip():
                    values[name] = item.text().strip()
            if values:
                result.append(values)
        return result

    def _collect_project(self):
        from refracdraft.importers.excel import _normalize_row
        modules = [_normalize_row(row, "modules") for row in self._table_rows("modules")]
        boards = [_normalize_row(row, "boards") for row in self._table_rows("boards")]
        anchors = [_normalize_row(row, "anchors") for row in self._table_rows("anchors")]
        for row in anchors:
            if row.get("positions") and isinstance(row["positions"], str):
                row["positions"] = json.loads(row["positions"])
            if row.get("exists") is False:
                row["anchor_type"] = "无"
                row["count"] = 0
        return Project(metadata=self.project.metadata, modules=modules, boards=boards, anchors=anchors)

    def new_project(self):
        self.project = Project()
        for table in self.tables.values():
            table.setRowCount(0)
        self._add_empty_rows()
        self.drawing_document = None
        self.preview.scene().clear()
        self.page_controls.hide()

    def open_json(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开项目", "", "RefracDraft 项目 (*.json)")
        if not path:
            return
        try:
            self.project = Project.model_validate_json(Path(path).read_text(encoding="utf-8"))
            self._populate_tables()
        except Exception as exc:
            QMessageBox.critical(self, "打开失败", str(exc))

    def import_excel(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入 Excel", "", "Excel 工作簿 (*.xlsx *.xlsm)")
        if not path:
            return
        try:
            self.project = import_project_xlsx(path)
            self._populate_tables()
            self.statusBar().showMessage(f"已导入：{path}")
        except Exception as exc:
            QMessageBox.critical(self, "导入失败", str(exc))

    def _populate_tables(self):
        for key, group in (("modules", self.project.modules), ("boards", self.project.boards), ("anchors", self.project.anchors)):
            table = self.tables[key]
            table.setRowCount(0)
            columns = MODULE_COLUMNS if key == "modules" else BOARD_COLUMNS if key == "boards" else ANCHOR_COLUMNS
            for model in group:
                values = model.model_dump(mode="json")
                self._add_row(table, key, {k: json.dumps(v, ensure_ascii=False) if isinstance(v, list) else v for k, v in values.items()})

    def _project_save_path(self) -> Path | None:
        path, _ = QFileDialog.getSaveFileName(self, "保存项目", "project.json", "RefracDraft 项目 (*.json)")
        return Path(path) if path else None

    def save_json(self):
        try:
            project = self._collect_project()
            path = self._project_save_path()
            if path:
                # Keep ordinary projects readable by versions predating custom labels.
                excluded = {
                    "modules": {
                        index: {"custom_structure_label"}
                        for index, module in enumerate(project.modules)
                        if not module.custom_structure_label
                    },
                    "anchors": {
                        index: {"custom_type_label"}
                        for index, anchor in enumerate(project.anchors)
                        if not anchor.custom_type_label
                    },
                }
                if not project.standard_auto_fields:
                    excluded["standard_auto_fields"] = True
                if project.standard_link_version == 1:
                    excluded["standard_link_version"] = True
                path.parent.mkdir(parents=True, exist_ok=True)
                data = project.model_dump_json(indent=2, exclude=excluded).encode("utf-8")
                output = QSaveFile(str(path))
                if not output.open(QIODevice.OpenModeFlag.WriteOnly):
                    raise OSError(output.errorString())
                if output.write(data) != len(data):
                    output.cancelWriting()
                    raise OSError(output.errorString())
                if not output.commit():
                    raise OSError(output.errorString())
                self.project = project
                self.statusBar().showMessage(f"项目已保存：{path}")
                return True
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", str(exc))
        return False

    def generate(self):
        try:
            self.project = self._collect_project()
            library = ReferenceLibrary(self.reference_dxf) if self.reference_dxf.exists() else None
            self.drawing_document = DrawingGenerator(library).generate(self.project)
            self.page_spin.setMaximum(max(1, len(self.drawing_document.pages)))
            self.page_spin.setValue(1)
            self.page_controls.setVisible(len(self.drawing_document.pages) > 1)
            self.preview.show_page(self.drawing_document, 0)
            warnings = "\n".join(self.drawing_document.warnings)
            self.statusBar().showMessage("图纸已生成" + (f"；警告：{warnings}" if warnings else ""))
        except Exception as exc:
            QMessageBox.critical(self, "生成失败", str(exc))

    def _show_selected_page(self, value):
        if self.drawing_document:
            self.preview.show_page(self.drawing_document, value - 1)

    def export_dxf_file(self):
        if not self.drawing_document:
            self.generate()
        if not self.drawing_document:
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出 DXF", "module-drawing.dxf", "DXF 文件 (*.dxf)")
        if not path:
            return
        try:
            export_dxf(self.drawing_document, path, self.reference_dxf)
            self.statusBar().showMessage(f"DXF 已导出：{path}")
        except Exception as exc:
            QMessageBox.critical(self, "DXF 导出失败", str(exc))

    def export_pdf_file(self):
        if not self.drawing_document:
            self.generate()
        if not self.drawing_document:
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出 PDF", "module-drawing.pdf", "PDF 文件 (*.pdf)")
        if not path:
            return
        try:
            export_pdf(
                self.drawing_document,
                path,
                reference_pdf=self.reference_pdf,
                reference_dxf=self.reference_dxf,
            )
            self.statusBar().showMessage(f"PDF 已导出：{path}")
        except Exception as exc:
            QMessageBox.critical(self, "PDF 导出失败", str(exc))

