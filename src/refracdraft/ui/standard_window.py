from __future__ import annotations

from collections import OrderedDict
from contextlib import ExitStack, contextmanager
from shutil import copy2
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime
from multiprocessing import get_context
from pathlib import Path
from queue import Empty, SimpleQueue
from tempfile import TemporaryDirectory
import json
import re
import sys

from PySide6.QtCore import (
    QByteArray, QEvent, QEventLoop, QIODevice, QItemSelectionModel, QLockFile, QPersistentModelIndex, QPointF, QRect, QSaveFile,
    QRegularExpression, QSettings, QSignalBlocker, QSize, QStandardPaths, QTimer, Qt, QUrl, Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QDoubleValidator,
    QFont,
    QFontDatabase,
    QIcon,
    QInputMethodEvent,
    QIntValidator,
    QKeySequence,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
    QRegularExpressionValidator,
    QShortcut,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextLayout,
    QTextOption,
    QValidator,
)
from PySide6.QtWidgets import (
    QAbstractItemDelegate,
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QStyle,
    QStyleOption,
    QStyleOptionButton,
    QStyleOptionViewItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from refracdraft.domain.models import (
    AnchorParameters,
    AnchorType,
    DIAMOND_ANCHOR_TYPES,
    WELDED_ANCHOR_TYPES,
    BoardFaceProfile,
    BoardParameters,
    GeometryType,
    ModuleParameters,
    Project,
)
from refracdraft.drawing.generator import DrawingGenerator
from refracdraft.drawing.model import TAPER_LABEL_PATTERN, TAPER_LABEL_SCALE
from refracdraft.exporters.dxf import export_dxf
from refracdraft.exporters.pdf import PdfPageCache, export_pdf, shx_detail_measure
from refracdraft.exporters.pdf_preview import render_pdf_preview
from refracdraft.exporters.project import export_complete_project, project_output_paths
from refracdraft.release import app_version
from refracdraft.resources import application_directory
from refracdraft.rules import prepare_editable_rules, restore_default_rules
from refracdraft.reference.library import ReferenceLibrary
from refracdraft.standard import ensure_standard_project
from refracdraft.standard_sheet import (
    AUTOMATIC, AUTOMATIC_FIELDS, COLUMN_SPECS, DEFAULT_AUTOMATIC_FIELDS, DEFAULT_ROW, EMPTY_SELECTS_AUTOMATIC, EQUAL_SEGMENTS,
    OPTIONAL_ANCHOR_FIELDS, STANDARD_LINK_VERSION, anchor_length_options, automatic_fields, build_standard_row,
    equal_segment_values, legacy_automatic_fields, legacy_source_note, resolve_automatic_values,
    row_values_from_models, standard_board_face_bounds, standard_taper_geometry, standard_taper_label,
)
from refracdraft.ui.about import AboutDialog
from refracdraft.ui.window_state import remember_dialog
from refracdraft.importers.excel import import_project_xlsx
from refracdraft.ui.board_face_dialog import BoardFaceDialog
from refracdraft.ui.fluent import (
    APPEARANCE_MODES, THEME_NAMES, command_icon, editor_theme, windows_contrast_enabled,
)
from refracdraft.ui.main_window import DrawingPreview, MainWindow, PageSpinBox
from refracdraft.ui.win_appearance import NativeTitleBarSync
from refracdraft.ui.caption_bar import CaptionBar, native_resize_result
from refracdraft.ui.win_frame import configure_native_frame, native_client_result
from refracdraft.ui.fluent import pin_accent, checkbox_colors


@dataclass(frozen=True)
class RowBase:
    models: tuple[ModuleParameters | None, BoardParameters | None, AnchorParameters | None] = (
        None, None, None,
    )
    profile: BoardFaceProfile | None = None
    automatic_fallback: dict[str, str | bool] | None = None


@dataclass(frozen=True)
class TableState:
    rows: tuple[dict[str, str | bool], ...]
    bases: tuple[RowBase, ...]


TITLE_BLOCK_FIELDS = ("图名", "图号", "批准", "审定", "项目经理", "校核", "设计", "制图", "订单编号", "项目单位", "图纸")

COLUMN_INDEX = {spec.key: index for index, spec in enumerate(COLUMN_SPECS)}
COMPACT_COLUMN_WIDTHS = {
    "density_kg_m3": 44, "production_quantity": 42, "taper_enabled": 46,
    "board_exists": 40, "show_upper_board": 48, "show_lower_board": 48,
    "anchor_enabled": 48, "anchor_material": 64, "anchor_position_mm": 70,
    "anchor_count": 58, "anchor_length_mm": 64, "thread_spec": 64,
    "pin_diameter_mm": 56, "hose_spec": 58, "bolt_type": 78, "bolt_exposure_mm": 88,
}
PROFILE_COLUMN = len(COLUMN_SPECS)
COLUMN_BY_KEY = {spec.key: spec for spec in COLUMN_SPECS}
AUTOMATIC_PREVIEW_ROLE = int(Qt.ItemDataRole.UserRole) + 1
NOTE_ALIGNMENT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
ARROW_STEPS = {
    Qt.Key.Key_Left: (0, -1),
    Qt.Key.Key_Right: (0, 1),
    Qt.Key.Key_Up: (-1, 0),
    Qt.Key.Key_Down: (1, 0),
}
TAPER_SETTING_KEYS = ("big_head_mm", "small_head_mm", "taper_type")
BOARD_SETTING_KEYS = ("board_material", "show_upper_board", "show_lower_board")
ANCHOR_SETTING_KEYS = (
    "anchor_position_mm",
    "anchor_spacing_mm",
    "anchor_count",
    "anchor_type",
    "bolt_type",
    "anchor_length_mm",
    "anchor_material",
    "thread_spec",
    "pin_diameter_mm",
    "hose_spec",
    "embedment_depth_mm",
    "bolt_exposure_mm",
)

def _default_filename_stem() -> str:
    return f"模块加工图_{datetime.now():%m%d}_"


class OperationProgress(QDialog):
    PDF_START = 450
    PDF_END = 950

    def __init__(self, parent: QWidget, text: str, steps: int, *, tracks_pdf: bool = False):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_WindowPropagation)
        self.setWindowTitle("正在处理")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        self.setMinimumWidth(320)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        self.label = QLabel(text)
        self._log_message = getattr(parent, "_append_log", lambda *_args, **_kwargs: None)
        self._log_message(text)
        self.bar = QProgressBar()
        self._steps = steps
        self._stage = 0
        self._stage_limit = self.PDF_START if tracks_pdf else 990
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        layout.addWidget(self.label)
        layout.addWidget(self.bar)
        self.show()
        QApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)

    def update_stage(self, text: str, completed: int, *, pump: bool = True) -> None:
        if text != self.label.text():
            self._log_message(text)
        self.label.setText(text)
        self.bar.setValue(completed)
        if pump:
            QApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)

    def advance(self, text: str, *, pump: bool = True) -> None:
        self._stage += 1
        completed = min(self._stage, self._steps) * self._stage_limit // self._steps
        self.update_stage(text, max(self.bar.value(), completed), pump=pump)

    def update_pdf_pages(self, done: int, total: int) -> None:
        completed = self.PDF_START + (self.PDF_END - self.PDF_START) * done // max(1, total)
        self.update_stage(f"正在渲染 PDF {done}/{total} 页…", completed, pump=False)

    def finish(self, text: str) -> None:
        self.bar.setProperty("semantic", "success")
        self.bar.style().unpolish(self.bar)
        self.bar.style().polish(self.bar)
        self.update_stage(text, self.bar.maximum())


def _preset_button_rect(cell_rect: QRect) -> QRect:
    return QRect(cell_rect.right() - 11, cell_rect.top(), 12, cell_rect.height())


def _cell_text_rect(cell_rect: QRect, has_options: bool, *, left_aligned: bool = False) -> QRect:
    """Identical display geometry in normal/selected states; centered dropdown text."""
    rect = cell_rect.adjusted(4, 0, -4, 0)
    if has_options:
        right = min(rect.right(), _preset_button_rect(cell_rect).left() - 1)
        rect.setRight(right)
        if not left_aligned:
            # Reserve the same space on both sides to center within the whole cell.
            rect.setLeft(cell_rect.left() + cell_rect.right() - right)
    return rect


_BACKGROUND_WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="refracdraft")


def _run_background(progress: OperationProgress, work):
    updates = SimpleQueue()
    loop = QEventLoop(progress)
    timer = QTimer(loop)
    timer.setInterval(30)
    def report(text):
        updates.put(text)

    def report_pages(done, total):
        updates.put((done, total))

    future = _BACKGROUND_WORKER.submit(work, report, report_pages)

    def refresh():
        while True:
            try:
                message = updates.get_nowait()
            except Empty:
                break
            if isinstance(message, tuple):
                progress.update_pdf_pages(*message)
            else:
                progress.advance(message, pump=False)
        if future.done() and updates.empty():
            timer.stop()
            loop.quit()

    timer.timeout.connect(refresh)
    timer.start()
    loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
    return future.result()


def _full_window_icon(button: QPushButton, active: bool) -> QIcon:
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(button.palette().color(QPalette.ColorRole.ButtonText), 1.4))
    for left, top in ((True, True), (False, True), (True, False), (False, False)):
        outer_x, outer_y = (2.5 if left else 13.5), (2.5 if top else 13.5)
        inner_x, inner_y = (6 if left else 10), (6 if top else 10)
        if active:
            painter.drawLine(QPointF(outer_x, inner_y), QPointF(inner_x, inner_y))
            painter.drawLine(QPointF(inner_x, inner_y), QPointF(inner_x, outer_y))
        else:
            painter.drawLine(QPointF(inner_x, outer_y), QPointF(outer_x, outer_y))
            painter.drawLine(QPointF(outer_x, outer_y), QPointF(outer_x, inner_y))
    painter.end()
    return QIcon(pixmap)


class ErrorLogHighlighter(QSyntaxHighlighter):
    """Color warning and error records; entries adapt when appearance changes."""

    def __init__(self, document):
        super().__init__(document)
        self.error_color = QColor("#9E2D21")
        self.warning_color = QColor("#8A5A00")
        self.timestamp_family = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family()

    def highlightBlock(self, text: str) -> None:
        fmt = QTextCharFormat()
        match = re.match(r"^\[\d{2}:\d{2}:\d{2}\] \[(错误|警告)\] ", text)
        if match:
            fmt.setForeground(self.error_color if match.group(1) == "错误" else self.warning_color)
            self.setFormat(0, len(text), fmt)
        timestamp = re.match(r"^\[\d{2}:\d{2}:\d{2}\] ", text)
        if timestamp:
            # Preserve the theme's size and severity color; only the timestamp
            # and its following space need fixed-width Latin glyphs.
            stamp_format = QTextCharFormat(fmt)
            stamp_format.setFontFamilies([self.timestamp_family])
            stamp_format.setFontFixedPitch(True)
            self.setFormat(0, timestamp.end(), stamp_format)


class OptionalNumberValidator(QDoubleValidator):
    def validate(self, text, position):
        if not text:
            return QValidator.State.Acceptable, text, position
        return super().validate(text, position)


class ParameterDelegate(QStyledItemDelegate):
    """Editable preset editor used by the spreadsheet-style module table."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)

    def createEditor(self, parent: QWidget, option, index):
        if index.column() == PROFILE_COLUMN:
            return None
        spec = COLUMN_SPECS[index.column()]
        if spec.kind == "check":
            return None
        editor = QLineEdit(parent)
        editor.setAlignment(NOTE_ALIGNMENT if spec.key == "source_note" else Qt.AlignmentFlag.AlignCenter)
        if spec.key != "anchor_spacing_mm":
            editor.setMaxLength(180)
        editor.setAutoFillBackground(True)
        editor.setProperty("cellEditor", True)
        if not self.parent().property("systemContrast"):
            editor.setFrame(False)
        if spec.kind == "number":
            validator_type = OptionalNumberValidator if spec.key in OPTIONAL_ANCHOR_FIELDS else QDoubleValidator
            validator = validator_type(0.0, 1_000_000.0, 2, editor)
            validator.setNotation(QDoubleValidator.Notation.StandardNotation)
            editor.setValidator(validator)
        elif spec.kind == "integer":
            validator = QIntValidator(0, 1_000_000, editor)
            editor.setValidator(validator)
        elif spec.kind == "enum" and "自定义" not in spec.options:
            choices = QRegularExpression("|".join(QRegularExpression.escape(value) for value in spec.options))
            editor.setValidator(QRegularExpressionValidator(choices, editor))
        return editor

    def eventFilter(self, editor, event) -> bool:
        if not isinstance(editor, QLineEdit) or event.type() != QEvent.Type.KeyPress:
            return super().eventFilter(editor, event)
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if editor.hasAcceptableInput():
                self.parent()._commit_and_move(editor, 1, 0, commit_at_edge=True)
            return True
        if key in ARROW_STEPS and event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier):
            row_step, column_step = ARROW_STEPS[key]
            if column_step and not self._at_text_edge(editor, column_step):
                return super().eventFilter(editor, event)
            if editor.hasAcceptableInput():
                self.parent()._commit_and_move(editor, row_step, column_step)
            return True
        return super().eventFilter(editor, event)

    @staticmethod
    def _at_text_edge(editor: QLineEdit, step: int) -> bool:
        if editor.hasSelectedText():
            return False
        # Qt's cursor position counts UTF-16 code units.
        edge = 0 if step < 0 else len(editor.text().encode("utf-16-le")) // 2
        return editor.cursorPosition() == edge

    def setEditorData(self, editor, index) -> None:
        if not isinstance(editor, QLineEdit) or editor.isModified():
            return
        value = index.data(Qt.ItemDataRole.DisplayRole) or ""
        if value in (AUTOMATIC, EQUAL_SEGMENTS):
            value = index.data(AUTOMATIC_PREVIEW_ROLE) or ""
        if editor.text() != str(value):
            editor.setText(str(value))
            editor.selectAll()

    def setModelData(self, editor, model, index) -> None:
        if isinstance(editor, QLineEdit):
            if index.data(Qt.ItemDataRole.EditRole) in (AUTOMATIC, EQUAL_SEGMENTS) and not editor.isModified():
                return
            model.setData(index, editor.text(), Qt.ItemDataRole.EditRole)

    def initStyleOption(self, option, index) -> None:
        super().initStyleOption(option, index)
        suggestion = index.data(AUTOMATIC_PREVIEW_ROLE)
        if suggestion is not None:
            option.text = str(suggestion)
            option.font.setItalic(True)
        elif index.column() == COLUMN_INDEX["anchor_position_mm"] and option.text == EQUAL_SEGMENTS:
            option.text = ""
        if index.column() == COLUMN_INDEX["taper_type"] and TAPER_LABEL_PATTERN.fullmatch(option.text):
            option.font = self._larger_taper_font(option.font)
            color = self._taper_color(option)
            for role in (QPalette.ColorRole.Text, QPalette.ColorRole.HighlightedText):
                option.palette.setColor(role, color)

    @staticmethod
    def _larger_taper_font(base: QFont) -> QFont:
        font = QFont(base)
        if font.pointSizeF() > 0:
            font.setPointSizeF(font.pointSizeF() * TAPER_LABEL_SCALE)
        else:
            font.setPixelSize(round(font.pixelSize() * TAPER_LABEL_SCALE))
        return font

    @staticmethod
    def _taper_color(option: QStyleOptionViewItem) -> QColor:
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        role = QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
        return option.palette.color(role)

    def _paint_cell_text(self, painter, option, index) -> None:
        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)
        spec = COLUMN_SPECS[index.column()]
        rect = _cell_text_rect(styled.rect, bool(spec.options), left_aligned=spec.key == "source_note")
        if not rect.isValid():
            return
        painter.save()
        painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
        painter.setFont(styled.font)
        role = (QPalette.ColorRole.HighlightedText if styled.state & QStyle.StateFlag.State_Selected
                else QPalette.ColorRole.Text)
        painter.setPen(styled.palette.color(role))
        text = " ".join(styled.text.splitlines())
        text = painter.fontMetrics().elidedText(text, styled.textElideMode, rect.width())
        alignment = NOTE_ALIGNMENT if spec.key == "source_note" else Qt.AlignmentFlag.AlignCenter
        painter.drawText(rect, int(alignment), text)
        painter.restore()

    def _paint_cell_focus(self, painter, option) -> None:
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.setPen(QPen(option.palette.color(QPalette.ColorRole.Accent), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(option.rect.adjusted(0, 0, -1, -1))
            painter.restore()

    def _paint_note(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)
        text = " ".join(styled.text.splitlines())
        labels = tuple(TAPER_LABEL_PATTERN.finditer(text))
        if not labels:
            self._paint_cell_text(painter, option, index)
            return
        rect = _cell_text_rect(styled.rect, bool(COLUMN_SPECS[index.column()].options), left_aligned=True)
        if not rect.isValid():
            return
        layout = QTextLayout(text, styled.font)
        text_option = QTextOption()
        text_option.setWrapMode(QTextOption.WrapMode.NoWrap)
        layout.setTextOption(text_option)
        emphasis = QTextCharFormat()
        emphasis.setFont(self._larger_taper_font(styled.font))
        emphasis.setForeground(self._taper_color(styled))
        formats = []
        for label in labels:
            run = QTextLayout.FormatRange()
            run.start = len(text[:label.start()].encode("utf-16-le")) // 2
            run.length = len(label.group())
            run.format = emphasis
            formats.append(run)
        layout.setFormats(formats)
        layout.beginLayout()
        line = layout.createLine()
        line.setLineWidth(rect.width())
        layout.endLayout()
        selected = bool(styled.state & QStyle.StateFlag.State_Selected)
        role = QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
        painter.save()
        painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
        painter.setPen(styled.palette.color(role))
        layout.draw(painter, QPointF(rect.left(), rect.top() + (rect.height() - line.height()) / 2))
        painter.restore()

    def updateEditorGeometry(self, editor, option, index) -> None:
        editor.setGeometry(option.rect)

    def paint(self, painter, option, index):
        if index.column() == PROFILE_COLUMN:
            super().paint(painter, option, index)
            return
        spec = COLUMN_SPECS[index.column()]
        item = self.parent().item(index.row(), index.column())
        background = (
            option.palette.alternateBase()
            if index.row() % 2
            else option.palette.base()
        )
        if option.state & QStyle.StateFlag.State_Selected:
            background = option.palette.highlight()
        if item is not None and not (item.flags() & Qt.ItemFlag.ItemIsEnabled):
            painter.fillRect(option.rect, background)
            return
        if spec.kind == "check":
            painter.save()
            painter.fillRect(option.rect, background)
            indicator = QRect(option.rect.center().x() - 8, option.rect.center().y() - 8, 16, 16)
            checked = item is not None and item.checkState() == Qt.CheckState.Checked
            if self.parent().property("systemContrast"):
                control = QStyleOptionButton()
                control.initFrom(self.parent())
                control.rect = indicator
                control.state = QStyle.StateFlag.State_Enabled | (
                    QStyle.StateFlag.State_On if checked else QStyle.StateFlag.State_Off
                )
                self.parent().style().drawControl(
                    QStyle.ControlElement.CE_CheckBox, control, painter, self.parent(),
                )
            else:
                palette = option.palette
                fill = QColor(self.parent().property("checkFill") or palette.accent().color().name())
                border = fill if checked else palette.mid().color()
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(QPen(border, 1))
                painter.setBrush(border if checked else palette.base())
                painter.drawRoundedRect(indicator.adjusted(1, 1, -1, -1), 3, 3)
                if checked:
                    mark = QColor(self.parent().property("checkInk") or "#FFFFFF")
                    painter.setPen(QPen(mark, 1.4, Qt.PenStyle.SolidLine,
                                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                    x, y = indicator.x(), indicator.y()
                    painter.drawLine(QPointF(x + 4, y + 8), QPointF(x + 7, y + 11))
                    painter.drawLine(QPointF(x + 7, y + 11), QPointF(x + 12, y + 5))
            self._paint_cell_focus(painter, option)
            painter.restore()
            return
        # Both states must use the identical text rectangle, alignment and font.
        # Use the system palette in contrast mode without a different text path.
        painter.fillRect(option.rect, background)
        if spec.key == "source_note":
            self._paint_note(painter, option, index)
        else:
            self._paint_cell_text(painter, option, index)
        if spec.options:
            button = QStyleOption()
            button.initFrom(self.parent())
            button.rect = _preset_button_rect(option.rect).adjusted(2, 0, -2, 0)
            self.parent().style().drawPrimitive(
                QStyle.PrimitiveElement.PE_IndicatorArrowDown, button, painter, self.parent()
            )
        self._paint_cell_focus(painter, option)


class CommandBar(QWidget):
    """Explicit command row: no platform-specific QToolBar layout offsets."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("mainCommandBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(8, 0, 8, 6)
        self._row.setSpacing(3)
        self._row.addStretch(1)
        self._buttons: dict[QAction, QToolButton] = {}
        self._icon_size = QSize(16, 16)

    def iconSize(self) -> QSize:
        return self._icon_size

    def addAction(self, action: QAction) -> None:
        super().addAction(action)
        button = QToolButton(self)
        button.setDefaultAction(action)
        button.setIconSize(self._icon_size)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setAutoRaise(True)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._buttons[action] = button
        self.addWidget(button)
        action.changed.connect(lambda action=action, button=button: button.setVisible(action.isVisible()))
        button.setVisible(action.isVisible())

    def widgetForAction(self, action: QAction):
        return self._buttons.get(action)

    def addWidget(self, widget: QWidget) -> None:
        self._row.insertWidget(self._row.count() - 1, widget, 0, Qt.AlignmentFlag.AlignVCenter)


class ParameterTable(QTableWidget):
    """QTableWidget with an Excel-style fill handle and multi-cell paste."""

    changed = Signal()
    rowsRequired = Signal(int)
    moveModulesRequested = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(0, PROFILE_COLUMN + 1, parent)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.horizontalScrollBar().setSingleStep(16)
        self._fill_source: tuple[int, int, int, int] | None = None
        self._fill_target: tuple[int, int] | None = None
        self._fill_dragging = False
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self._preset_list = QListWidget(self.viewport())
        self._preset_list.setObjectName("parameterPresetList")
        self._preset_list.viewport().setAutoFillBackground(True)
        self._preset_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._preset_list.setMouseTracking(True)
        self._preset_list.hide()
        self._preset_list.itemClicked.connect(self._select_preset)
        self.currentCellChanged.connect(self._preset_list.hide)
        self.horizontalScrollBar().valueChanged.connect(self._preset_list.hide)
        self.verticalScrollBar().valueChanged.connect(self._preset_list.hide)

    def _visible_selected_range(self) -> tuple[int, int, int, int] | None:
        indexes = [index for index in self.selectionModel().selectedIndexes()
                   if index.column() != PROFILE_COLUMN and not self.isColumnHidden(index.column())]
        if not indexes:
            return None
        rows = [index.row() for index in indexes]
        columns = [index.column() for index in indexes]
        return min(rows), min(columns), max(rows), max(columns)

    def _handle_rect(self) -> QRect:
        selected = self._visible_selected_range()
        if selected is None:
            return QRect()
        top, left, bottom, right = selected
        corner = self.visualRect(self.model().index(bottom, right))
        return QRect(corner.right() - 5, corner.bottom() - 5, 6, 6)

    def _edit_cell(self, row: int, column: int) -> None:
        self._preset_list.hide()
        index = self.model().index(row, column)
        if index.isValid():
            self.setCurrentIndex(index)
            self.edit(index)

    def _adjacent_cell(self, row_step: int, column_step: int) -> tuple[int, int] | None:
        row = self.currentRow()
        column = self.currentColumn()
        if row < 0 or column < 0:
            return None
        row += row_step
        column += column_step
        while 0 <= row < self.rowCount() and 0 <= column < self.columnCount():
            item = self.item(row, column)
            if (
                not self.isRowHidden(row)
                and not self.isColumnHidden(column)
                and item is not None
                and item.flags() & Qt.ItemFlag.ItemIsEnabled
            ):
                return row, column
            row += row_step
            column += column_step
        return None

    def _move_current_cell(self, row_step: int, column_step: int) -> None:
        self._preset_list.hide()
        cell = self._adjacent_cell(row_step, column_step)
        if cell is not None:
            self.clearSelection()
            self.setCurrentCell(*cell)
            self.setFocus()
            self._show_cell_menu(*cell)

    def _commit_and_move(self, editor: QLineEdit, row_step: int, column_step: int, *,
                         commit_at_edge: bool = False) -> None:
        if not commit_at_edge and self._adjacent_cell(row_step, column_step) is None:
            return
        self.commitData(editor)
        self.closeEditor(editor, QAbstractItemDelegate.EndEditHint.NoHint)
        self._move_current_cell(row_step, column_step)

    def _show_cell_menu(self, row: int, column: int) -> None:
        self._preset_list.hide()
        item = self.item(row, column)
        if column == PROFILE_COLUMN or item is None or not (item.flags() & Qt.ItemFlag.ItemIsEnabled):
            return
        spec = COLUMN_SPECS[column]
        if not spec.options:
            return
        choices = self._preset_list
        choices.clear()
        current = item.text().strip()
        options = spec.options
        if spec.key == "anchor_length_mm":
            options = anchor_length_options(self.item(row, COLUMN_INDEX["anchor_type"]).text())
        if spec.key in AUTOMATIC_FIELDS and AUTOMATIC not in options:
            options = (AUTOMATIC,) + options
        for option in options:
            if option == "自定义":
                continue
            entry = QListWidgetItem(option, choices)
            entry.setData(Qt.ItemDataRole.UserRole, option)
            if current == option:
                choices.setCurrentItem(entry)
        if spec.key in OPTIONAL_ANCHOR_FIELDS or spec.key == "source_note":
            entry = QListWidgetItem("留空", choices)
            entry.setData(Qt.ItemDataRole.UserRole, "")
            if not current:
                choices.setCurrentItem(entry)
        if spec.kind != "enum" or "自定义" in spec.options:
            QListWidgetItem("自定义…", choices)
        rect = self.visualRect(self.model().index(row, column))
        viewport = self.viewport()
        width = min(viewport.width(), max(rect.width(), choices.sizeHintForColumn(0) + 32))
        desired_height = choices.sizeHintForRow(0) * choices.count() + 2 * choices.frameWidth()
        below = viewport.height() - rect.bottom() - 1
        above = rect.top()
        height = min(desired_height, max(above, below))
        if height <= 0:
            return
        left = max(0, min(rect.left(), viewport.width() - width))
        top = rect.bottom() + 1 if below >= height else above - height
        choices.setGeometry(left, top, width, height)
        choices.show()
        choices.raise_()

    def _select_preset(self, entry: QListWidgetItem) -> None:
        value = entry.data(Qt.ItemDataRole.UserRole)
        self._preset_list.hide()
        row, column = self.currentRow(), self.currentColumn()
        item = self.item(row, column)
        if item is None or not (item.flags() & Qt.ItemFlag.ItemIsEnabled):
            return
        if value is None:
            self._edit_cell(row, column)
        else:
            item.setText(value)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._fill_dragging and self._fill_source and self._fill_target:
            row, column = self._fill_target
            top, left, bottom, right = self._fill_source
            bounds = (min(top, row), min(left, column), max(bottom, row), max(right, column))
            start = self.visualRect(self.model().index(bounds[0], bounds[1]))
            end = self.visualRect(self.model().index(bounds[2], bounds[3]))
            if start.isValid() and end.isValid():
                painter = QPainter(self.viewport())
                accent = self.palette().color(QPalette.ColorRole.Accent)
                painter.setPen(QPen(accent, 1.0, Qt.PenStyle.DashLine))
                accent.setAlpha(32)
                painter.setBrush(accent)
                painter.drawRect(QRect(start.topLeft(), end.bottomRight()))
                painter.end()
        selected = self._visible_selected_range()
        if selected is None:
            return
        handle = self._handle_rect()
        if not handle.isEmpty():
            painter = QPainter(self.viewport())
            painter.fillRect(handle, self.palette().accent())
            painter.setPen(QPen(self.palette().base().color(), 1.0))
            painter.drawRect(handle.adjusted(0, 0, -1, -1))
            painter.end()

    def mousePressEvent(self, event) -> None:
        # Remember the open cell before hiding the menu: clicking it again toggles it closed.
        open_cell = self.currentIndex() if self._preset_list.isVisible() else None
        self._preset_list.hide()
        if event.button() == Qt.MouseButton.LeftButton:
            position = event.position().toPoint()
            target = self.indexAt(position)
            handle = self._handle_rect()
            if not handle.isEmpty() and handle.contains(position):
                self._fill_source = self._visible_selected_range()
                self._fill_target = (target.row(), target.column()) if target.isValid() else None
                self._fill_dragging = self._fill_source is not None
                self.viewport().setCursor(Qt.CursorShape.SizeFDiagCursor)
                event.accept()
                return
            if target.isValid() and target.column() != PROFILE_COLUMN:
                item = self.item(target.row(), target.column())
                spec = COLUMN_SPECS[target.column()]
                if item is not None and item.flags() & Qt.ItemFlag.ItemIsEnabled and spec.kind == "check":
                    self.setCurrentCell(target.row(), target.column())
                    next_state = (
                        Qt.CheckState.Unchecked
                        if item.checkState() == Qt.CheckState.Checked
                        else Qt.CheckState.Checked
                    )
                    item.setCheckState(next_state)
                    self.cellClicked.emit(target.row(), target.column())
                    event.accept()
                    return
        super().mousePressEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            if target.isValid() and target == self.currentIndex() and target != open_cell:
                self._show_cell_menu(target.row(), target.column())

    def mouseDoubleClickEvent(self, event) -> None:
        target = self.indexAt(event.position().toPoint())
        if (
            event.button() == Qt.MouseButton.LeftButton and target.isValid()
            and target.column() != PROFILE_COLUMN
        ):
            spec = COLUMN_SPECS[target.column()]
            item = self.item(target.row(), target.column())
            if spec.options and item is not None and item.flags() & Qt.ItemFlag.ItemIsEditable:
                self._edit_cell(target.row(), target.column())
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def focusOutEvent(self, event) -> None:
        self._preset_list.hide()
        super().focusOutEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._fill_dragging:
            target = self.indexAt(event.position().toPoint())
            if target.isValid() and target.column() != PROFILE_COLUMN and not self.isColumnHidden(target.column()):
                self._fill_target = (target.row(), target.column())
                self.viewport().update()
            event.accept()
            return
        if self._handle_rect().adjusted(-2, -2, 2, 2).contains(event.position().toPoint()):
            self.viewport().setCursor(Qt.CursorShape.SizeFDiagCursor)
        else:
            self.viewport().unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._fill_dragging and event.button() == Qt.MouseButton.LeftButton:
            if self._fill_source and self._fill_target:
                target = self.indexAt(event.position().toPoint())
                if target.isValid() and target.column() != PROFILE_COLUMN:
                    self._fill_target = (target.row(), target.column())
                    self._apply_fill(self._fill_source, self._fill_target)
            self._fill_dragging = False
            self._fill_source = None
            self._fill_target = None
            self.viewport().unsetCursor()
            self.viewport().update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _copy_item(self, target: QTableWidgetItem, source: QTableWidgetItem) -> None:
        target.setText(source.text())
        if source.flags() & Qt.ItemFlag.ItemIsUserCheckable:
            target.setCheckState(source.checkState())

    def _apply_fill(self, source: tuple[int, int, int, int],
                    target: tuple[int, int]) -> None:
        top, left, bottom, right = source
        target_row, target_column = target
        target_bounds = (
            min(top, target_row),
            min(left, target_column),
            max(bottom, target_row),
            max(right, target_column),
        )
        if target_bounds == source:
            return
        source_height = bottom - top + 1
        source_width = right - left + 1
        self.blockSignals(True)
        try:
            for row in range(target_bounds[0], target_bounds[2] + 1):
                for column in range(target_bounds[1], target_bounds[3] + 1):
                    if top <= row <= bottom and left <= column <= right:
                        continue
                    if self.isColumnHidden(column):
                        continue
                    source_row = top + (row - top) % source_height
                    source_column = left + (column - left) % source_width
                    source_item = self.item(source_row, source_column)
                    target_item = self.item(row, column)
                    if source_item is not None and target_item is not None:
                        self._copy_item(target_item, source_item)
        finally:
            self.blockSignals(False)
        self.setCurrentCell(target_bounds[2], target_bounds[3])
        self.changed.emit()

    def keyPressEvent(self, event) -> None:
        key = event.key()
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        choices = self._preset_list
        if (key in (Qt.Key.Key_Up, Qt.Key.Key_Down)
                and modifiers == (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
                and self.state() != QAbstractItemView.State.EditingState):
            choices.hide()
            self.moveModulesRequested.emit(-1 if key == Qt.Key.Key_Up else 1)
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            item = self.currentItem()
            if (modifiers == Qt.KeyboardModifier.ControlModifier and item is not None
                and item.column() < PROFILE_COLUMN and COLUMN_SPECS[item.column()].kind == "check"):
                if item.flags() & Qt.ItemFlag.ItemIsEnabled and not event.isAutoRepeat():
                    item.setCheckState(Qt.CheckState.Unchecked if item.checkState() == Qt.CheckState.Checked
                                       else Qt.CheckState.Checked)
            elif modifiers == Qt.KeyboardModifier.NoModifier and choices.isVisible():
                entry = choices.currentItem()
                if entry is not None:
                    self._select_preset(entry)
            else:
                self._move_current_cell(1, 0)
            event.accept()
            return
        if (
            key == Qt.Key.Key_Down
            and event.modifiers() == Qt.KeyboardModifier.AltModifier
            and self.currentIndex().isValid()
        ):
            self._show_cell_menu(self.currentRow(), self.currentColumn())
            event.accept()
            return
        if (
            key in ARROW_STEPS
            and modifiers == Qt.KeyboardModifier.NoModifier
            and self.state() != QAbstractItemView.State.EditingState
        ):
            row_step, column_step = ARROW_STEPS[key]
            if row_step and choices.isVisible():
                last = choices.count() - 1
                current = choices.currentRow()
                if current < 0:
                    current = -1 if row_step > 0 else last + 1
                choices.setCurrentRow(max(0, min(last, current + row_step)))
            else:
                self._move_current_cell(row_step, column_step)
            event.accept()
            return
        choices.hide()
        if event.matches(QKeySequence.StandardKey.Paste):
            self._paste_clipboard()
            event.accept()
            return
        if event.matches(QKeySequence.StandardKey.Delete):
            self._clear_selection()
            event.accept()
            return
        text = event.text()
        modifiers = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier
        index = self.currentIndex()
        required_flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsEditable
        if (
            text and text.isprintable() and not event.modifiers() & modifiers
            and self.state() != QAbstractItemView.State.EditingState
            and (index.flags() & required_flags) == required_flags
        ):
            # Qt delivers the original key to the editor after it is initialized.
            if self.edit(index, QAbstractItemView.EditTrigger.AnyKeyPressed, event):
                event.accept()
                return
        super().keyPressEvent(event)

    def wheelEvent(self, event) -> None:
        shifted = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        pixels, angles = event.pixelDelta(), event.angleDelta()
        # Native horizontal gestures take precedence; Shift converts vertical wheels.
        if shifted or pixels.x() or angles.x():
            pixel_delta = pixels.x() or (pixels.y() if shifted else 0)
            angle_delta = angles.x() or (angles.y() if shifted else 0)
            bar = self.horizontalScrollBar()
            if pixel_delta:
                distance = pixel_delta
            elif angle_delta:
                lines = max(1, QApplication.wheelScrollLines())
                distance = round(angle_delta / 120 * lines * bar.singleStep())
            else:
                event.ignore()
                return
            bar.setValue(bar.value() - distance)
            event.accept()
            return
        super().wheelEvent(event)

    def inputMethodEvent(self, event: QInputMethodEvent) -> None:
        index = self.currentIndex()
        editable = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsEditable
        if (event.commitString() and not event.preeditString()
            and self.state() != QAbstractItemView.State.EditingState
            and (index.flags() & editable) == editable):
            # A commit without preedit can arrive before an editor has focus.
            self._preset_list.hide()
            if self.edit(index, QAbstractItemView.EditTrigger.AllEditTriggers, None):
                editor = self.indexWidget(index)
                if isinstance(editor, QLineEdit):
                    QApplication.sendEvent(editor, event)
                    event.accept()
                    return
        super().inputMethodEvent(event)

    def _clear_selection(self) -> None:
        self.blockSignals(True)
        try:
            for index in self.selectionModel().selectedIndexes():
                item = self.item(index.row(), index.column())
                if item is None or not (item.flags() & Qt.ItemFlag.ItemIsEditable):
                    continue
                item.setText("")
        finally:
            self.blockSignals(False)
        self.changed.emit()

    def _paste_clipboard(self) -> None:
        text = QApplication.clipboard().text()
        if not text:
            return
        rows = text.replace("\r", "").split("\n")
        if rows and rows[-1] == "":
            rows.pop()
        matrix = [row.split("\t") for row in rows]
        if not matrix:
            return
        start_row = max(0, self.currentRow())
        start_column = max(0, self.currentColumn())
        while start_column < PROFILE_COLUMN and self.isColumnHidden(start_column):
            start_column += 1
        if start_column >= PROFILE_COLUMN:
            return
        missing_rows = start_row + len(matrix) - self.rowCount()
        if missing_rows > 0:
            self.rowsRequired.emit(missing_rows)
        self.blockSignals(True)
        try:
            for row_offset, values in enumerate(matrix):
                row = start_row + row_offset
                if row >= self.rowCount():
                    break
                visible_columns = [
                    column
                    for column in range(start_column, PROFILE_COLUMN)
                    if not self.isColumnHidden(column)
                ]
                all_columns = list(range(start_column, PROFILE_COLUMN))
                columns = all_columns if len(values) > len(visible_columns) else visible_columns
                column_index = 0
                for value in values:
                    if column_index >= len(columns):
                        break
                    column = columns[column_index]
                    item = self.item(row, column)
                    if item is not None:
                        spec = COLUMN_SPECS[column]
                        if spec.kind == "check":
                            checked = value.strip().lower() in {"1", "是", "yes", "true", "y"}
                            item.setCheckState(
                                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
                            )
                            item.setText("")
                        elif item.flags() & Qt.ItemFlag.ItemIsEditable or (
                            spec.key == "anchor_spacing_mm" and item.flags() & Qt.ItemFlag.ItemIsEnabled
                            and self.item(row, COLUMN_INDEX["anchor_position_mm"]).text() != EQUAL_SEGMENTS
                        ):
                            item.setText(value.strip())
                    column_index += 1
        finally:
            self.blockSignals(False)
        self.changed.emit()


class StandardWindow(MainWindow):
    def __init__(self):
        self._preview_pdf: tuple[str | None, bytes] | None = None
        self._pdf_page_cache = PdfPageCache()
        self._preview_cache_pages = None
        self._drawing_generator: DrawingGenerator | None = None
        self._reference_key = None
        self._focused_module_id: str | None = None
        self._preview_images = OrderedDict()
        self._preview_jobs = {}
        self._preview_pool = None
        self._shown_preview_page = None
        self._preview_workers_failed = False
        self._drawing_dirty = False
        self._full_window_active = False
        self._full_window_layout_state: dict[str, object] | None = None
        self._settings = QSettings("EventHorizon", "RefracDraft Standard")
        self._recovery_enabled = False
        self._recovery_lock = None
        self._recovery_last_data = None
        self._allow_discard_on_close = False
        self._appearance_mode = self._settings.value("appearance/mode", "system", type=str)
        self._appearance_theme = self._settings.value("appearance/theme", "paper", type=str)
        if self._appearance_mode not in APPEARANCE_MODES:
            self._appearance_mode = "system"
        if self._appearance_theme not in THEME_NAMES:
            self._appearance_theme = "paper"
        self._history_ready = False
        self._history_restoring = False
        self._undo_stack: list[TableState] = []
        self._redo_stack: list[TableState] = []
        self._history_state: TableState | None = None
        super().__init__()
        # Build a real client-area title bar before the window is first shown.
        self.caption_bar = None
        if sys.platform == "win32" or QApplication.platformName() == "offscreen":
            self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
            self.caption_bar = CaptionBar(self, self.stay_on_top_action)
            self.setMenuWidget(self.caption_bar)
            self.stay_on_top_action.setVisible(False)
        self._apply_remembered_title_fields()
        self.resize(1280, 760)
        self._theme_timer = QTimer(self)
        self._theme_timer.setSingleShot(True)
        self._theme_timer.timeout.connect(self._refresh_theme)
        app = QApplication.instance()
        app.paletteChanged.connect(self._schedule_theme_refresh)
        app.styleHints().colorSchemeChanged.connect(self._schedule_theme_refresh)
        self._native_title_bars = NativeTitleBarSync(self)
        if self._native_title_bars.enabled:
            app.installEventFilter(self._native_title_bars)
        self._refresh_theme()
        self._preview_timer = QTimer(self)
        self._preview_timer.setInterval(35)
        self._preview_timer.timeout.connect(self._collect_preview_pages)
        self._exit_full_window_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._exit_full_window_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._exit_full_window_shortcut.activated.connect(self._exit_preview_full_window)
        self._exit_full_window_shortcut.setEnabled(False)
        self._generate_shortcut = QShortcut(QKeySequence("F5"), self)
        self._generate_shortcut.activated.connect(self.generate)
        self._history_ready = True
        self._reset_history()
        self._saved_snapshot = self._project_snapshot()
        geometry = self._settings.value("window/geometry", QByteArray())
        if isinstance(geometry, QByteArray) and not geometry.isEmpty():
            self.restoreGeometry(geometry)
        split = self._settings.value("window/output_splitter", QByteArray())
        if isinstance(split, QByteArray) and not split.isEmpty():
            self.output_splitter.restoreState(split)
        main_split = self._settings.value("window/main_splitter", QByteArray())
        if isinstance(main_split, QByteArray) and not main_split.isEmpty():
            self.main_splitter.restoreState(main_split)
        self.stay_on_top_action.setChecked(self._settings.value("window/stay_on_top", False, type=bool))
        self.setWindowTitle(f"模块加工图生成器 · v{app_version()}")
        self.statusBar().showMessage("拖动选区右下角可批量填充。")
        self._append_log(f"模块加工图生成器 v{app_version()} 已启动")
        if "--smoke-test" not in sys.argv:
            QTimer.singleShot(0, self._start_recovery)

    def _build_ui(self) -> None:
        self.setObjectName("standardWindow")
        self._row_bases: list[RowBase] = []
        self._updating_table = False

        toolbar = self.main_toolbar = CommandBar(self)
        self._command_icons = {}
        self._command_separators: list[tuple[QWidget, QWidget]] = []
        for icon, label, callback, shortcut in (
            ("new", "新建", self.new_project, "Ctrl+N"),
            ("open", "打开", self.open_json, "Ctrl+O"),
            ("import", "导入 Excel", self.import_excel, "Ctrl+I"),
            ("save", "保存", self.save_json, "Ctrl+S"),
        ):
            action = QAction(label, self)
            action.setShortcut(QKeySequence(shortcut))
            action.setToolTip(f"{label}（{shortcut}）")
            action.triggered.connect(callback)
            toolbar.addAction(action)
            self._command_icons[icon] = action
            if icon == "open":
                self.recent_menu = QMenu(self)
                self.recent_menu.setToolTipsVisible(True)
                self.recent_menu.aboutToShow.connect(self._refresh_recent_menu)
                button = toolbar.widgetForAction(action)
                if isinstance(button, QToolButton):
                    button.setMenu(self.recent_menu)
                    button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self._add_command_separator(toolbar)
        self.undo_action = QAction("撤销", self)
        self.undo_action.setShortcut(QKeySequence("Ctrl+Z"))
        self.undo_action.setToolTip("撤销（Ctrl+Z）")
        self.undo_action.triggered.connect(self.undo)
        toolbar.addAction(self.undo_action)
        self._command_icons["undo"] = self.undo_action
        self.redo_action = QAction("重做", self)
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        self.redo_action.setToolTip("重做（Ctrl+Y）")
        self.redo_action.triggered.connect(self.redo)
        toolbar.addAction(self.redo_action)
        self._command_icons["redo"] = self.redo_action
        self._add_command_separator(toolbar)
        self.stay_on_top_action = QAction("置顶", self)
        self.stay_on_top_action.setCheckable(True)
        self.stay_on_top_action.setToolTip("保持主窗口在其他窗口上方")
        self.stay_on_top_action.toggled.connect(self._set_stay_on_top)
        toolbar.addAction(self.stay_on_top_action)
        self.settings_action = QAction("设置", self)
        self.settings_action.triggered.connect(self._edit_appearance)
        toolbar.addAction(self.settings_action)
        about = QAction("关于", self)
        about.triggered.connect(self._show_about)
        toolbar.addAction(about)
        for button in toolbar.findChildren(QToolButton):
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        splitter = self.main_splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setHandleWidth(6)
        splitter.setChildrenCollapsible(False)

        parameter_panel = self.parameter_panel = QFrame()
        parameter_panel.setProperty("panel", True)
        parameter_layout = QVBoxLayout(parameter_panel)
        parameter_layout.setContentsMargins(1, 1, 1, 1)
        parameter_layout.setSpacing(0)
        header_widget = QWidget()
        header_widget.setObjectName("parameterHeader")
        header = QHBoxLayout(header_widget)
        header.setContentsMargins(12, 6, 10, 6)
        header.setSpacing(8)
        title = QLabel("模块参数")
        title.setProperty("role", "heading")
        header.addWidget(title)
        self.row_count_label = QLabel("0 个模块")
        self.row_count_label.setProperty("role", "secondary")
        header.addWidget(self.row_count_label)
        header.addStretch(1)
        add_button = QPushButton("添加模块")
        add_button.setObjectName("addModuleButton")
        add_button.setProperty("secondaryAccent", True)
        remove_button = QPushButton("删除模块")
        remove_button.setObjectName("removeModuleButton")
        remove_button.setProperty("semantic", "softDanger")
        add_button.clicked.connect(lambda _checked=False: self._add_module())
        remove_button.clicked.connect(lambda _checked=False: self._remove_selected_module())
        header.addWidget(add_button)
        header.addWidget(remove_button)
        parameter_layout.addWidget(header_widget)

        self.parameter_table = ParameterTable()
        self.module_table = self.parameter_table
        self.tables = {"modules": self.parameter_table}
        table = self.parameter_table
        table.setObjectName("moduleParameterTable")
        table.setAccessibleName("模块参数表")
        table.setHorizontalHeaderLabels([
            "插针长度" if spec.key == "anchor_length_mm" else spec.label for spec in COLUMN_SPECS
        ] + ["异形"])
        table.setColumnWidth(PROFILE_COLUMN, 78)
        table.horizontalHeader().moveSection(PROFILE_COLUMN, COLUMN_INDEX["thickness_mm"] + 1)
        table.setItemDelegate(ParameterDelegate(table))
        table.setAlternatingRowColors(True)
        table.setWordWrap(False)
        table.setShowGrid(True)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.AnyKeyPressed)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        table.horizontalHeader().setStretchLastSection(False)
        table.horizontalHeader().setMinimumSectionSize(38)
        table.verticalHeader().setDefaultSectionSize(max(28, table.fontMetrics().height() + 10))
        table.verticalHeader().setMinimumWidth(32)
        table.verticalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
        table.setMinimumHeight(132)
        for column, spec in enumerate(COLUMN_SPECS):
            width = COMPACT_COLUMN_WIDTHS.get(spec.key, spec.width)
            table.setColumnWidth(column, max(width, table.horizontalHeader().sectionSizeHint(column)))
            header_item = table.horizontalHeaderItem(column)
            if header_item is not None:
                header_item.setToolTip(header_item.text())
                header_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        table.horizontalHeader().sectionDoubleClicked.connect(self._edit_whole_column)
        table.itemChanged.connect(self._table_item_changed)
        table.currentCellChanged.connect(self._current_cell_changed)
        table.cellClicked.connect(self._locate_module_from_table)
        table.horizontalHeaderItem(COLUMN_INDEX["module_id"]).setToolTip("选中任意参数单元格可定位到对应模块")
        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(self._module_context_menu)
        table.changed.connect(self._table_bulk_changed)
        table.rowsRequired.connect(self._ensure_row_count)
        table.moveModulesRequested.connect(self._move_selected_modules)
        parameter_layout.addWidget(table)

        preview_panel = self.preview_panel = QWidget()
        preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.output_splitter = preview_splitter
        preview_splitter.setChildrenCollapsible(False)
        preview_splitter.setHandleWidth(8)

        output_panel = self.output_panel = QFrame()
        output_panel.setProperty("panel", True)
        output_panel.setMinimumWidth(236)
        output_layout = QVBoxLayout(output_panel)
        output_layout.setContentsMargins(12, 10, 12, 12)
        output_layout.setSpacing(7)

        directory_label = QLabel("工作目录")
        directory_label.setProperty("role", "secondary")
        output_layout.addWidget(directory_label)
        directory_row = QHBoxLayout()
        directory_row.setSpacing(4)
        self.output_directory_edit = QLineEdit()
        directory_label.setBuddy(self.output_directory_edit)
        self.output_directory_edit.setPlaceholderText("选择保存目录")
        self.working_directory_edit = self.output_directory_edit
        self.browse_directory_button = QPushButton("选择…")
        self.browse_directory_button.setAccessibleName("选择工作目录")
        self.browse_directory_button.clicked.connect(self._choose_output_directory)
        self.open_directory_button = QPushButton("打开")
        self.open_directory_button.setAccessibleName("打开工作目录")
        self.open_directory_button.setToolTip("在文件管理器中打开工作目录")
        self.open_directory_button.clicked.connect(self._open_output_directory)
        directory_row.addWidget(self.output_directory_edit, 1)
        directory_row.addWidget(self.browse_directory_button)
        directory_row.addWidget(self.open_directory_button)
        output_layout.addLayout(directory_row)

        filename_label = QLabel("文件名")
        filename_label.setProperty("role", "secondary")
        output_layout.addWidget(filename_label)
        self.output_filename_edit = QLineEdit(_default_filename_stem())
        filename_label.setBuddy(self.output_filename_edit)
        self.output_filename_edit.setPlaceholderText("不含扩展名")
        output_layout.addWidget(self.output_filename_edit)
        self._print_filename = self._settings.value("output/print_filename", False, type=bool)
        title_button = QPushButton("标题栏属性…")
        title_button.clicked.connect(self._edit_title_block)
        output_layout.addWidget(title_button)
        self.task_log = QPlainTextEdit()
        self.task_log.setObjectName("taskLog")
        self.task_log.setAccessibleName("任务日志")
        self.task_log.setReadOnly(True)
        self.task_log.setUndoRedoEnabled(False)
        self.task_log.setMaximumBlockCount(1000)
        self._log_highlighter = ErrorLogHighlighter(self.task_log.document())
        self.task_log.setMinimumHeight(48)
        self.task_log.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.task_log.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.task_log.customContextMenuRequested.connect(self._log_context_menu)
        output_layout.addWidget(self.task_log, 1)

        export_row = QHBoxLayout()
        export_row.setSpacing(6)
        self.output_dxf_button = QPushButton("导出 DXF")
        self.output_pdf_button = QPushButton("导出 PDF")
        self.output_dxf_button.clicked.connect(self.export_dxf_file)
        self.output_pdf_button.clicked.connect(self.export_pdf_file)
        export_row.addWidget(self.output_dxf_button, 1)
        export_row.addWidget(self.output_pdf_button, 1)
        output_layout.addLayout(export_row)
        self.output_project_button = QPushButton("导出完整项目")
        self.output_project_button.setProperty("primary", True)
        self.output_project_button.clicked.connect(self.export_project_file)
        output_layout.addWidget(self.output_project_button)

        preview_canvas = self.preview_canvas = QFrame()
        preview_canvas.setProperty("panel", True)
        preview_canvas.setMinimumWidth(280)
        canvas_layout = QVBoxLayout(preview_canvas)
        canvas_layout.setContentsMargins(1, 1, 1, 1)
        canvas_layout.setSpacing(0)

        preview_header = QFrame()
        preview_header.setObjectName("previewHeader")
        tools_layout = QHBoxLayout(preview_header)
        tools_layout.setContentsMargins(12, 6, 8, 6)
        tools_layout.setSpacing(6)
        preview_heading = QLabel("图纸预览")
        preview_heading.setProperty("role", "heading")
        tools_layout.addWidget(preview_heading)
        tools_layout.addStretch(1)

        self.page_controls = QWidget()
        page_row = QHBoxLayout(self.page_controls)
        page_row.setContentsMargins(0, 0, 0, 0)
        page_row.setSpacing(6)
        self.page_spin = PageSpinBox()
        self.page_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.page_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_spin.setMinimum(1)
        self.page_spin.set_page_count(1)
        self.page_spin.setAccessibleName("页码")
        self.page_spin.setToolTip("当前页/总页数，可输入页码跳转")
        self.page_spin.valueChanged.connect(self._show_selected_page)
        page_row.addWidget(self.page_spin)
        tools_layout.addWidget(self.page_controls)
        self.page_controls.hide()

        self.preview_button = QPushButton("生成预览")
        self.preview_button.setProperty("secondaryAccent", True)
        self.preview_button.setToolTip("生成或更新图纸预览（F5）")
        self.preview_button.clicked.connect(self.generate)
        tools_layout.addWidget(self.preview_button)
        self.full_window_button = QPushButton()
        self.full_window_button.setObjectName("previewFullWindowButton")
        self.full_window_button.setFixedWidth(34)
        self.full_window_button.setShortcut(QKeySequence("F11"))
        self.full_window_button.clicked.connect(self._toggle_preview_full_window)
        tools_layout.addWidget(self.full_window_button)

        viewport = QWidget()
        viewport_layout = QGridLayout(viewport)
        viewport_layout.setContentsMargins(0, 0, 0, 0)
        self.preview = DrawingPreview(auto_fit=True)
        self.preview.setObjectName("drawingPreview")
        self.preview.setAccessibleName("加工图预览")
        self.preview.page_step_requested.connect(self._preview_page_step)
        self.preview.zoom_requested.connect(self._preview_zoom)
        self.preview.module_clicked.connect(self._locate_module_from_preview)
        self.preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        viewport_layout.addWidget(self.preview, 0, 0)
        self.preview_hint = QLabel("点击「生成预览」或按 F5")
        self.preview_hint.setProperty("role", "secondary")
        self.preview_hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        viewport_layout.addWidget(self.preview_hint, 0, 0, Qt.AlignmentFlag.AlignCenter)
        canvas_layout.addWidget(preview_header)
        canvas_layout.addWidget(viewport, 1)

        preview_splitter.addWidget(output_panel)
        preview_splitter.addWidget(preview_canvas)
        preview_splitter.setStretchFactor(0, 0)
        preview_splitter.setStretchFactor(1, 1)
        preview_splitter.setSizes([280, 992])
        preview_layout.addWidget(preview_splitter)

        splitter.addWidget(parameter_panel)
        splitter.addWidget(preview_panel)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([268, 450])
        central = QWidget()
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(10, 8, 10, 8)
        central_layout.addWidget(splitter)
        # Keep the caption in QMainWindow's menu widget; use a single explicit
        # vertical layout for the command row and the existing workspace.
        root = QWidget(self)
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        root_layout.addWidget(toolbar)
        root_layout.addWidget(central, 1)
        self.setCentralWidget(root)

        self.setTabOrder(remove_button, table)
        self.setTabOrder(table, self.output_directory_edit)
        self.setTabOrder(self.output_project_button, self.page_spin)
        self.setTabOrder(self.page_spin, self.preview_button)
        self.setTabOrder(self.preview_button, self.full_window_button)
        self.setTabOrder(self.full_window_button, self.preview)

        remembered_directory = str(self._settings.value("output/last_directory", ""))
        preferred_directory = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation
        )
        output_directory = (
            remembered_directory
            if remembered_directory and Path(remembered_directory).expanduser().is_dir()
            else preferred_directory or str(Path.cwd())
        )
        self.output_directory_edit.setText(output_directory)
        self.output_directory_edit.textChanged.connect(self._update_output_tooltips)
        self.output_filename_edit.textChanged.connect(self._update_output_tooltips)
        self.output_filename_edit.textChanged.connect(self._filename_label_changed)
        self.output_directory_edit.editingFinished.connect(self._save_output_settings)
        self._update_output_tooltips()

    def _refresh_theme(self) -> None:
        contrast = windows_contrast_enabled()
        palette, stylesheet = editor_theme(
            QApplication.palette(), contrast=contrast,
            mode=self._appearance_mode, theme=self._appearance_theme,
        )
        self.parameter_table.setProperty("systemContrast", contrast)
        self.parameter_table.viewport().setProperty("systemContrast", contrast)
        self.setPalette(palette)
        self.parameter_table.setPalette(palette)
        self.preview.setPalette(palette)
        self.setStyleSheet(stylesheet)
        # Use the original theme tokens, not the palette mutated by Qt's QSS polish.
        self._theme_palette = QPalette(palette)
        for dialog in self.findChildren(QDialog):
            if dialog.property("detailDialogTheme"):
                dialog.apply_theme()
        if not contrast:
            check_fill, check_ink = checkbox_colors(self._theme_palette, self._appearance_theme)
            self.parameter_table.setProperty("checkFill", check_fill)
            self.parameter_table.setProperty("checkInk", check_ink)
        self.parameter_table.viewport().update()
        if self.caption_bar is not None:
            self.caption_bar.set_theme(palette, contrast=contrast, accent=pin_accent(
                self._appearance_theme, palette.window().color().lightness() < 128))
            self.caption_bar.sync_pin(self.stay_on_top_action.isChecked())
        self._log_highlighter.error_color = palette.text().color() if contrast else QColor(
            "#F17661" if palette.window().color().lightness() < 128 else "#9E2D21"
        )
        self._log_highlighter.warning_color = palette.text().color() if contrast else QColor(
            "#F4C76A" if palette.window().color().lightness() < 128 else "#8A5A00"
        )
        self._log_highlighter.rehighlight()
        self._native_title_bars.refresh(palette, contrast=contrast)
        self.preview.setBackgroundBrush(palette.brush(
            QPalette.ColorRole.Window if contrast else QPalette.ColorRole.Dark
        ))
        for icon, action in self._command_icons.items():
            action.setIcon(command_icon(palette, icon))
        self._fit_command_toolbar(contrast)
        self._update_full_window_button()

    def _add_command_separator(self, toolbar: CommandBar) -> None:
        # Both separator and buttons are vertically centered in the same row.
        wrapper = QWidget(toolbar)
        wrapper.setFixedWidth(13)
        wrapper.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        wrapper.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout = QHBoxLayout(wrapper)
        layout.setContentsMargins(6, 0, 6, 0)
        layout.setSpacing(0)
        line = QWidget(wrapper)
        line.setObjectName("commandSeparatorLine")
        line.setFixedSize(1, 18)
        line.setBackgroundRole(QPalette.ColorRole.Mid)
        line.setAutoFillBackground(True)
        layout.addWidget(line, 0, Qt.AlignmentFlag.AlignCenter)
        toolbar.addWidget(wrapper)
        self._command_separators.append((wrapper, line))

    def _fit_command_toolbar(self, contrast: bool) -> None:
        toolbar = self.main_toolbar
        commands = [toolbar.widgetForAction(action) for action in toolbar.actions()]
        buttons = [button for button in commands if isinstance(button, QToolButton)]
        wrappers = [wrapper for wrapper, _line in self._command_separators]
        # Keep equal button/separator heights; the outer row's bottom margin
        # moves the entire content line up without clipping any button.
        for button in buttons:
            button.ensurePolished()
        button_height = max(28, toolbar.iconSize().height() + 8,
                            max((button.fontMetrics().height() + 8 for button in buttons), default=28))
        if contrast:
            button_height = max(button_height, *(button.sizeHint().height() for button in buttons))
        for widget in [*buttons, *wrappers]:
            widget.setFixedHeight(button_height)
        toolbar.layout().setContentsMargins(8, 0, 8, 6)
        toolbar.setFixedHeight(button_height + 6)
        toolbar.layout().invalidate()
        toolbar.layout().activate()
        toolbar.updateGeometry()

    def _add_empty_rows(self) -> None:
        self._add_module()

    def _append_log(self, message: str, *, error: bool = False, warning: bool = False) -> None:
        if not hasattr(self, "task_log"):
            return
        log = self.task_log
        bar = log.verticalScrollBar()
        following = bar.value() >= bar.maximum() - 2
        previous_scroll = bar.value()
        cursor = QTextCursor(log.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not log.document().isEmpty():
            cursor.insertBlock()
        prefix = "[错误] " if error else "[警告] " if warning else ""
        cursor.insertText(f"[{datetime.now():%H:%M:%S}] " + prefix + str(message).strip())
        if following:
            bar.setValue(bar.maximum())
        else:
            bar.setValue(previous_scroll)

    def _log_context_menu(self, position) -> None:
        menu = self.task_log.createStandardContextMenu()
        menu.addSeparator()
        menu.addAction("清空日志", self.task_log.clear)
        menu.exec(self.task_log.mapToGlobal(position))
        menu.deleteLater()

    def _uses_native_topmost(self) -> bool:
        return sys.platform == "win32" and QApplication.platformName() == "windows"

    def _set_stay_on_top(self, enabled: bool) -> None:
        if self._uses_native_topmost():
            if self.isVisible():
                try:
                    from refracdraft.ui.win_topmost import set_topmost
                    set_topmost(int(self.winId()), enabled)
                except OSError as exc:
                    with QSignalBlocker(self.stay_on_top_action):
                        self.stay_on_top_action.setChecked(not enabled)
                    if self.caption_bar is not None:
                        self.caption_bar.sync_pin(not enabled)
                    self._append_log(f"切换置顶失败：{exc}", error=True)
                    self.statusBar().showMessage(f"切换置顶失败：{exc}")
                    return
        else:
            visible = self.isVisible()
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
            if visible:
                self.show()
        self._settings.setValue("window/stay_on_top", enabled)

    def nativeEvent(self, event_type, message):
        if getattr(self, "caption_bar", None) is not None:
            try:
                client = native_client_result(self, message)
                if client is not None:
                    return True, client
                hit = native_resize_result(self, message)
                if hit is not None:
                    return True, hit
            except (OSError, AttributeError, ValueError):
                pass
        return super().nativeEvent(event_type, message)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and getattr(self, "caption_bar", None):
            self.caption_bar.sync_window_state()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._uses_native_topmost():
            if self.caption_bar is not None:
                try:
                    configure_native_frame(self)
                except (OSError, AttributeError, ValueError) as exc:
                    self._append_log(f"原生窗口框架设置失败：{exc}", error=True)
            QTimer.singleShot(0, self._restore_native_topmost)

    def _restore_native_topmost(self) -> None:
        if self.isVisible() and self._uses_native_topmost():
            self._set_stay_on_top(self.stay_on_top_action.isChecked())

    def _update_full_window_button(self) -> None:
        if not hasattr(self, "full_window_button"):
            return
        self.full_window_button.setIcon(_full_window_icon(self.full_window_button, self._full_window_active))
        self.full_window_button.setAccessibleName("还原窗口" if self._full_window_active else "全窗口")
        self.full_window_button.setToolTip(
            "还原参数区和输出设置 (F11 / Esc)"
            if self._full_window_active
            else "在当前窗口内铺满图纸预览 (F11)"
        )

    def _schedule_theme_refresh(self, *_args) -> None:
        self._theme_timer.start(0)

    def _mark_preview_stale(self) -> None:
        self._drawing_dirty = True

    def _toggle_preview_full_window(self) -> None:
        if self._full_window_active:
            self._exit_preview_full_window()
        else:
            self._enter_preview_full_window()

    def _enter_preview_full_window(self) -> None:
        if self._full_window_active:
            return
        self._full_window_layout_state = {
            "toolbar": not self.main_toolbar.isHidden(),
            "status": not self.statusBar().isHidden(),
            "parameter": not self.parameter_panel.isHidden(),
            "output": not self.output_panel.isHidden(),
            "main_splitter": self.main_splitter.saveState(),
            "output_splitter": self.output_splitter.saveState(),
        }
        self._full_window_active = True
        self.preview.highlight_module(None)
        self.main_toolbar.hide()
        self.statusBar().hide()
        self.parameter_panel.hide()
        self.output_panel.hide()
        self.main_splitter.setSizes([0, 1])
        self.output_splitter.setSizes([0, 1])
        self._exit_full_window_shortcut.setEnabled(True)
        self._update_full_window_button()
        self.preview.setFocus()
        QTimer.singleShot(0, self.preview.fit_current)

    def _exit_preview_full_window(self) -> None:
        if not self._full_window_active:
            return
        state = self._full_window_layout_state or {}
        self._full_window_active = False
        self.preview.highlight_module(self._focused_module_id)
        self._exit_full_window_shortcut.setEnabled(False)
        self.parameter_panel.setVisible(bool(state.get("parameter", True)))
        self.output_panel.setVisible(bool(state.get("output", True)))
        self.main_toolbar.setVisible(bool(state.get("toolbar", True)))
        self.statusBar().setVisible(bool(state.get("status", True)))
        main_splitter_state = state.get("main_splitter")
        if isinstance(main_splitter_state, QByteArray):
            self.main_splitter.restoreState(main_splitter_state)
        output_splitter_state = state.get("output_splitter")
        if isinstance(output_splitter_state, QByteArray):
            self.output_splitter.restoreState(output_splitter_state)
        self._full_window_layout_state = None
        self._update_full_window_button()
        QTimer.singleShot(0, self.preview.fit_current)

    def _remembered_title_fields(self) -> dict[str, str]:
        try:
            data = json.loads(self._settings.value("title_block/fields", "{}", type=str))
        except (TypeError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {key: value for key, value in data.items() if key in TITLE_BLOCK_FIELDS and isinstance(value, str) and value.strip()}

    def _apply_remembered_title_fields(self) -> None:
        fields = {**self._remembered_title_fields(), **self.project.metadata.title_block_fields}
        self.project.metadata = self.project.metadata.model_copy(update={"title_block_fields": fields})

    def _edit_title_block(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("标题栏属性")
        dialog.setMinimumWidth(640)
        layout = QVBoxLayout(dialog)
        hint = QLabel("标题栏属性自动记忆，新建项目沿用上次设置；留空使用原有默认值。")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        grid = QGridLayout()
        edits = {}
        fields = self.project.metadata.title_block_fields
        for index, name in enumerate(TITLE_BLOCK_FIELDS):
            row, side = divmod(index, 2)
            edit = QLineEdit(fields.get(name, ""))
            edit.setObjectName("titleField_" + name)
            label = QLabel(name)
            label.setBuddy(edit)
            grid.addWidget(label, row, side * 2)
            grid.addWidget(edit, row, side * 2 + 1)
            edits[name] = edit
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        layout.addLayout(grid)
        print_filename = QCheckBox("图框左下角显示文件名")
        print_filename.setObjectName("titlePrintFilenameCheck")
        print_filename.setChecked(self._print_filename)
        layout.addWidget(print_filename)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        remember_dialog(dialog, "title_block")
        refresh = False
        if dialog.exec() == QDialog.DialogCode.Accepted:
            updated = {key: value for key, value in fields.items() if key not in TITLE_BLOCK_FIELDS}
            updated.update({key: edit.text().strip() for key, edit in edits.items() if edit.text().strip()})
            self._settings.setValue("title_block/fields", json.dumps(
                {key: value for key, value in updated.items() if key in TITLE_BLOCK_FIELDS}, ensure_ascii=False))
            self._settings.sync()
            filename_changed = self._print_filename != print_filename.isChecked()
            self._print_filename = print_filename.isChecked()
            self._save_output_settings()
            self._settings.sync()
            if updated != fields or filename_changed:
                self.project.metadata = self.project.metadata.model_copy(update={"title_block_fields": updated})
                self._mark_preview_stale()
                refresh = self.drawing_document is not None
        dialog.deleteLater()
        if refresh:
            self.generate()
        else:
            self.statusBar().showMessage("标题栏属性将在生成预览时应用。")

    def _edit_appearance(self) -> None:
        previous = (self._appearance_mode, self._appearance_theme)
        dialog = QDialog(self)
        dialog.setWindowTitle("设置")
        dialog.setMinimumWidth(420)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        heading = QLabel("外观")
        heading.setProperty("role", "heading")
        layout.addWidget(heading)
        grid = QGridLayout()
        grid.setVerticalSpacing(8)
        grid.setHorizontalSpacing(10)
        mode = QComboBox()
        mode.setObjectName("appearanceMode")
        for key, title in APPEARANCE_MODES.items():
            mode.addItem(title, key)
        mode.setCurrentIndex(mode.findData(previous[0]))
        mode_label = QLabel("深浅模式")
        mode_label.setBuddy(mode)
        grid.addWidget(mode_label, 0, 0)
        grid.addWidget(mode, 0, 1)
        theme = QComboBox()
        theme.setObjectName("appearanceTheme")
        for key, title in THEME_NAMES.items():
            theme.addItem(title, key)
        theme.setCurrentIndex(theme.findData(previous[1]))
        theme_label = QLabel("界面主题")
        theme_label.setBuddy(theme)
        grid.addWidget(theme_label, 1, 0)
        grid.addWidget(theme, 1, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        sample = QFrame()
        sample.setObjectName("appearancePreview")
        sample.setProperty("panel", True)
        sample_layout = QHBoxLayout(sample)
        sample_layout.addWidget(QLabel("主题预览"), 1)
        primary = QPushButton("主要操作")
        primary.setProperty("primary", True)
        primary.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        sample_layout.addWidget(primary)
        layout.addWidget(sample)
        advanced = QLabel("高级设置")
        advanced.setProperty("role", "heading")
        layout.addWidget(advanced)
        advanced_hint = QLabel("编辑规则文件可调整默认参数、规格选项和出图规则。修改后需重启软件。")
        advanced_hint.setObjectName("advancedRulesHint")
        advanced_hint.setWordWrap(True)
        advanced_hint.setProperty("role", "secondary")
        layout.addWidget(advanced_hint)
        advanced_actions = QHBoxLayout()
        edit_rules = QPushButton("编辑 rules.toml…")
        edit_rules.setObjectName("editRulesButton")
        edit_rules.clicked.connect(lambda _checked=False: self._edit_rules_file(dialog))
        advanced_actions.addWidget(edit_rules)
        restore_rules = QPushButton("恢复默认规则")
        restore_rules.setObjectName("restoreRulesButton")
        restore_rules.clicked.connect(lambda _checked=False: self._restore_rules_file(dialog))
        advanced_actions.addWidget(restore_rules)
        layout.addLayout(advanced_actions)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        def fit_controls():
            for control in (mode, theme, primary, edit_rules, restore_rules,
                            buttons.button(QDialogButtonBox.StandardButton.Ok),
                            buttons.button(QDialogButtonBox.StandardButton.Cancel)):
                control.ensurePolished()
                control.setMinimumHeight(max(control.sizeHint().height(), control.fontMetrics().height() + 12, 34))
                control.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            layout.invalidate()
            layout.activate()
            minimum = layout.totalMinimumSize().expandedTo(QSize(420, 0))
            dialog.setMinimumSize(minimum)
            dialog.resize(dialog.size().expandedTo(minimum).expandedTo(dialog.sizeHint()))

        def preview_appearance(*_args):
            self._appearance_mode = mode.currentData()
            self._appearance_theme = theme.currentData()
            self._refresh_theme()
            dialog.setPalette(self.palette())
            # Explicitly refresh the top-level dialog in addition to its parent.
            dialog.setStyleSheet(self.styleSheet())
            fit_controls()

        mode.currentIndexChanged.connect(preview_appearance)
        theme.currentIndexChanged.connect(preview_appearance)
        dialog.setPalette(self.palette())
        dialog.setStyleSheet(self.styleSheet())
        fit_controls()
        remember_dialog(dialog, "appearance")
        fit_controls()
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._settings.setValue("appearance/mode", self._appearance_mode)
            self._settings.setValue("appearance/theme", self._appearance_theme)
            self._settings.sync()
        else:
            self._appearance_mode, self._appearance_theme = previous
            self._refresh_theme()
        dialog.deleteLater()

    def _edit_rules_file(self, parent: QWidget | None = None) -> None:
        owner = parent or self
        path = application_directory() / "rules.toml"
        answer = QMessageBox.warning(
            owner, "高级设置 · 编辑规则",
            "修改规则会影响默认材料、锚固件自动选长、尺寸和加工图输出。"
            "\n\n错误的配置可能导致软件无法启动或图纸错误，请仅在了解规则含义时修改。"
            "\n\n现有文件会备份为 rules.toml.bak。保存后请重启软件，并复核生成的图纸。"
            f"\n\n文件位置：{path}\n\n是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            path = prepare_editable_rules()
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve()))):
                raise OSError("系统未能打开 TOML 文件，请使用文本编辑器手动打开。")
        except OSError as exc:
            QMessageBox.warning(owner, "无法打开规则文件", f"{path}\n{exc}")

    def _restore_rules_file(self, parent: QWidget | None = None) -> None:
        owner = parent or self
        path = application_directory() / "rules.toml"
        answer = QMessageBox.warning(
            owner, "恢复默认规则",
            "将以本版本内置的默认规则替换当前 rules.toml，所有自定义规则将被重置。"
            "\n\n当前文件会备份为 rules.toml.bak。恢复后请重启软件，重新检查生成的图纸。"
            f"\n\n文件位置：{path}\n\n确定恢复默认规则？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            restore_default_rules()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(owner, "恢复规则失败", f"{path}\n{exc}")
            return
        QMessageBox.information(owner, "已恢复默认规则", "默认规则已恢复，重启软件后生效。")

    def _show_about(self) -> None:
        dialog = AboutDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def _default_output_directory(self) -> Path:
        text = self.output_directory_edit.text().strip() if hasattr(self, "output_directory_edit") else ""
        if text:
            return Path(text).expanduser()
        return Path.cwd()

    def _choose_output_directory(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self,
            "选择输出工作目录",
            str(self._default_output_directory()),
        )
        if directory:
            self.output_directory_edit.setText(directory)
            self._save_output_settings()

    def _open_output_directory(self) -> None:
        directory = self._default_output_directory()
        if not directory.is_dir():
            QMessageBox.warning(self, "无法打开工作目录", f"目录不存在：\n{directory}")
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory.absolute()))):
            QMessageBox.warning(self, "无法打开工作目录", str(directory))

    def _save_output_settings(self, *_args) -> None:
        if not hasattr(self, "output_directory_edit"):
            return
        self._settings.setValue(
            "output/last_directory", self.output_directory_edit.text().strip()
        )
        self._settings.setValue("output/print_filename", self._print_filename)

    def _filename_label(self) -> str:
        return self._filename_stem() if self._print_filename else ""

    def _filename_label_changed(self, *_args) -> None:
        if self.drawing_document and self.drawing_document.filename_label != self._filename_label():
            self._mark_preview_stale()

    def closeEvent(self, event) -> None:
        if ("--smoke-test" not in sys.argv and not self._allow_discard_on_close
                and not self._confirm_unsaved("关闭项目")):
            event.ignore()
            return
        self._clear_recovery()
        if self._recovery_lock is not None:
            self._recovery_lock.unlock()
            self._recovery_enabled = False
        if self._full_window_active:
            self._exit_preview_full_window()
        self._reset_preview_pdf()
        if self._preview_pool is not None:
            self._preview_pool.shutdown(wait=False, cancel_futures=True)
            self._preview_pool = None
        self._save_output_settings()
        self._settings.setValue("window/geometry", self.saveGeometry())
        self._settings.setValue("window/output_splitter", self.output_splitter.saveState())
        self._settings.setValue("window/main_splitter", self.main_splitter.saveState())
        super().closeEvent(event)

    def _filename_stem(self) -> str:
        value = self.output_filename_edit.text().strip() if hasattr(self, "output_filename_edit") else ""
        if value.lower().endswith((".dxf", ".pdf", ".json", ".xlsx", ".zip")):
            value = Path(value).stem
        value = re.sub(r'[<>:"/\\|?*]+', "-", value).strip(" .")
        return value or _default_filename_stem()

    def _project_save_path(self) -> Path:
        self._save_output_settings()
        return self._default_output_directory() / f"{self._filename_stem()}.json"

    def _update_output_tooltips(self, *_args) -> None:
        directory = self.output_directory_edit.text().strip()
        self.output_directory_edit.setToolTip(directory)
        self.output_filename_edit.setToolTip(self._filename_stem())

    def _output_target(self, suffix: str) -> Path | None:
        self._save_output_settings()
        directory_text = self.output_directory_edit.text().strip()
        if not directory_text:
            path, _ = QFileDialog.getSaveFileName(
                self,
                f"导出 {suffix.removeprefix('.').upper()}",
                f"{self._filename_stem()}{suffix}",
                f"{suffix.removeprefix('.').upper()} 文件 (*{suffix})",
            )
            return Path(path) if path else None
        directory = Path(directory_text).expanduser()
        target = directory / f"{self._filename_stem()}{suffix}"
        if target.exists():
            dialog = QMessageBox(QMessageBox.Icon.Warning, "覆盖文件",
                                 f"文件已存在，是否覆盖？\n{target}",
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
            dialog.button(QMessageBox.StandardButton.Yes).setProperty("semantic", "danger")
            dialog.setDefaultButton(QMessageBox.StandardButton.No)
            dialog.setEscapeButton(QMessageBox.StandardButton.No)
            answer = dialog.exec()
            dialog.deleteLater()
            if answer != QMessageBox.StandardButton.Yes:
                return None
        return target

    @property
    def rows(self) -> list[int]:
        return list(range(self.parameter_table.rowCount()))

    def _next_unique_module_id(self, base: str, used: set[str]) -> str:
        match = re.match(r"^(.*?)(\d+)$", base.strip())
        if match:
            prefix, number_text = match.groups()
            number = int(number_text)
            width = len(number_text)
            while True:
                number += 1
                candidate = f"{prefix}{number:0{width}d}"
                if candidate not in used:
                    return candidate
        candidate = f"{base}-2"
        index = 2
        while candidate in used:
            index += 1
            candidate = f"{base}-{index}"
        return candidate

    def _write_row(self, row: int, values: dict[str, str | bool], profile: BoardFaceProfile | None) -> None:
        table = self.parameter_table
        for column, spec in enumerate(COLUMN_SPECS):
            value = values.get(spec.key, DEFAULT_ROW.get(spec.key, ""))
            item = QTableWidgetItem()
            if spec.kind == "check":
                if isinstance(value, str):
                    checked = value.strip().lower() in {"1", "是", "yes", "true", "y"}
                else:
                    checked = bool(value)
                item.setText("")
                item.setFlags(
                    Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsUserCheckable
                )
                item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if spec.key in {"show_upper_board", "show_lower_board"}:
                    item.setToolTip(f"勾选后绘制{spec.label}，同时保留夹板面总图。")
            else:
                item.setText("" if value is None else str(value))
                item.setFlags(
                    Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsEditable
                )
                item.setTextAlignment(NOTE_ALIGNMENT if spec.key == "source_note" else Qt.AlignmentFlag.AlignCenter)
            table.setItem(row, column, item)
        button = QPushButton()
        button.setObjectName("boardFaceProfileButton")
        self._set_profile_button(button, profile)
        index = QPersistentModelIndex(table.model().index(row, PROFILE_COLUMN))
        button.clicked.connect(lambda: self._edit_board_face(index.row(), button))
        table.setCellWidget(row, PROFILE_COLUMN, button)

    @staticmethod
    def _set_profile_button(button: QPushButton, profile: BoardFaceProfile | None) -> None:
        button.setText("异形 ✓" if profile is not None else "非异形")
        button.setToolTip("编辑夹板面、正面和侧面的切口")

    def _edit_board_face(self, row: int, button: QPushButton) -> None:
        if not 0 <= row < len(self._row_bases):
            return
        self.parameter_table.setCurrentCell(row, COLUMN_INDEX["module_id"])
        self._locate_module_from_table(row, PROFILE_COLUMN)
        values = self._sheet_values(row)
        try:
            length, thickness = standard_board_face_bounds(values)
            geometry = (
                standard_taper_geometry(str(values["taper_type"]), str(values["module_id"]))
                if values["taper_enabled"] else GeometryType.NORMAL
            )
            height_key = "big_head_mm" if values["taper_enabled"] else "expansion_length_mm"
            height = float(str(values[height_key]).replace(",", ""))
            if not 0 < height < float("inf"):
                raise ValueError("请填写有效的膨胀长度或大头尺寸")
            options = {}
            if geometry != GeometryType.NORMAL:
                small = float(str(values["small_head_mm"]).replace(",", ""))
                if not 0 < small < float("inf"):
                    raise ValueError("请填写有效的小头尺寸")
                if small == height:
                    raise ValueError("两端尺寸相等时请使用普通模块")
                if geometry == GeometryType.FRONT_TAPER:
                    options = {"front_left_height_mm": height, "front_right_height_mm": small}
                else:
                    left, right = (small, height) if geometry == GeometryType.REVERSE_TAPER else (height, small)
                    options = {"side_length_mm": thickness, "side_left_height_mm": left, "side_right_height_mm": right}
            module = ModuleParameters(
                module_id=str(values["module_id"]) or f"第 {row + 1} 行",
                geometry_type=geometry, front_width_mm=length,
                front_height_mm=max(height, small) if geometry != GeometryType.NORMAL else height,
                expansion_length_mm=height,
                board_face_width_mm=length, board_face_height_mm=thickness, **options,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "请先填写有效的外尺寸", str(exc))
            return
        base = self._row_bases[row]
        dialog = BoardFaceDialog(module, base.profile, self)
        remember_dialog(dialog, "board_face")
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.profile != base.profile:
            self._row_bases[row] = replace(base, profile=dialog.profile)
            self._set_profile_button(button, dialog.profile)
            self._record_history()
            self.statusBar().showMessage("异形切口已修改，点击「预览」更新图纸。")
        dialog.deleteLater()
        self.activateWindow()
        self.parameter_table.setFocus(Qt.FocusReason.OtherFocusReason)

    def _sheet_values(self, row: int) -> dict[str, str | bool]:
        values: dict[str, str | bool] = {}
        for column, spec in enumerate(COLUMN_SPECS):
            item = self.parameter_table.item(row, column)
            if item is None:
                values[spec.key] = False if spec.kind == "check" else ""
            elif spec.kind == "check":
                values[spec.key] = item.checkState() == Qt.CheckState.Checked
            else:
                values[spec.key] = item.text().strip()
        return values

    def _add_module(
        self,
        source: tuple[ModuleParameters, BoardParameters, AnchorParameters] | None = None,
    ) -> int:
        table = self.parameter_table
        if source is not None:
            module, board, anchor = source
            fallback = row_values_from_models(module, board, anchor)
            automatic = self.project.standard_auto_fields.get(module.module_id)
            if automatic is None:
                automatic = legacy_automatic_fields(fallback)
            values = {**fallback, **dict.fromkeys((key for key in AUTOMATIC_FIELDS if key in automatic), AUTOMATIC)}
            if self.project.standard_link_version < STANDARD_LINK_VERSION and "source_note" not in automatic:
                values["source_note"] = legacy_source_note(values)
            profile = module.board_face_outline
            base = RowBase(source, profile if isinstance(profile, BoardFaceProfile) else None, fallback)
        elif table.rowCount():
            values = self._sheet_values(table.rowCount() - 1)
            used = {
                str(self._sheet_values(row).get("module_id", "")).strip()
                for row in range(table.rowCount())
            }
            base_id = str(values.get("module_id", "M1")).strip() or "M1"
            values["module_id"] = self._next_unique_module_id(base_id, used)
            previous = self._row_bases[-1]
            base = RowBase(profile=previous.profile, automatic_fallback=previous.automatic_fallback)
        else:
            values = dict(DEFAULT_ROW)
            values.update(dict.fromkeys(DEFAULT_AUTOMATIC_FIELDS, AUTOMATIC))
            base = RowBase()

        row = table.rowCount()
        self._updating_table = True
        table.blockSignals(True)
        try:
            table.insertRow(row)
            self._write_row(row, values, base.profile)
            self._row_bases.append(base)
        finally:
            table.blockSignals(False)
            self._updating_table = False
        self._update_row_count()
        self._update_conditional_states()
        table.clearSelection()
        table.setCurrentCell(row, 0)
        self._record_history()
        return row

    def _selected_module_rows(self):
        table = self.parameter_table
        rows = sorted({index.row() for index in table.selectedIndexes()})
        return rows or ([table.currentRow()] if table.currentRow() >= 0 else [])

    def _module_context_menu(self, position):
        table = self.parameter_table
        index = table.indexAt(position)
        if index.isValid() and index.row() not in self._selected_module_rows():
            table.setCurrentCell(index.row(), index.column(),
                                 QItemSelectionModel.SelectionFlag.ClearAndSelect)
        rows = self._selected_module_rows()
        if not rows:
            return
        menu = QMenu(table)
        menu.addAction("复制模块", lambda: self._insert_module_rows(rows, rows[-1] + 1))
        menu.addAction("上方插入模块", lambda: self._insert_module_rows([rows[0]], rows[0]))
        menu.addAction("下方插入模块", lambda: self._insert_module_rows([rows[-1]], rows[-1] + 1))
        menu.addSeparator()
        up = menu.addAction("上移模块\tCtrl+Shift+↑", lambda: self._move_module_rows(rows, -1))
        down = menu.addAction("下移模块\tCtrl+Shift+↓", lambda: self._move_module_rows(rows, 1))
        up.setEnabled(rows[0] > 0)
        down.setEnabled(rows[-1] < table.rowCount() - 1)
        menu.addSeparator()
        menu.addAction("删除模块", self._remove_selected_module)
        menu.exec(table.viewport().mapToGlobal(position))
        menu.deleteLater()

    def _move_selected_modules(self, step: int) -> None:
        self._move_module_rows(self._selected_module_rows(), step)

    def _move_module_rows(self, sources, step: int) -> None:
        table = self.parameter_table
        selected = sorted({row for row in sources if 0 <= row < table.rowCount()})
        if (step not in (-1, 1) or not selected
                or selected[0] + step < 0 or selected[-1] + step >= table.rowCount()):
            return
        before = self._capture_table_state()
        order = list(range(len(before.rows)))
        for row in (selected if step < 0 else reversed(selected)):
            order[row], order[row + step] = order[row + step], order[row]
        current = table.currentIndex()
        cells = [(index.row(), index.column()) for index in table.selectedIndexes()
                 if index.row() in selected]
        target_row = current.row() + step if current.row() in selected else selected[0] + step
        target_column = max(0, current.column())
        horizontal, vertical = table.horizontalScrollBar().value(), table.verticalScrollBar().value()
        # Move values and their complete RowBase together, including machining
        # profiles, original model objects and automatic-field fallbacks.
        self._restore_table_state(TableState(tuple(before.rows[i] for i in order),
                                             tuple(before.bases[i] for i in order)))
        self._history_state = before
        self._record_history()
        selection = table.selectionModel()
        selection.clearSelection()
        selection.setCurrentIndex(table.model().index(target_row, target_column),
                                  QItemSelectionModel.SelectionFlag.NoUpdate)
        for row, column in cells or [(selected[0], target_column)]:
            selection.select(table.model().index(row + step, column),
                             QItemSelectionModel.SelectionFlag.Select)
        table.horizontalScrollBar().setValue(horizontal)
        table.verticalScrollBar().setValue(vertical)
        table.scrollTo(table.model().index(target_row, target_column))
        table.setFocus(Qt.FocusReason.OtherFocusReason)
        self.statusBar().showMessage("已" + ("上移" if step < 0 else "下移") + f" {len(selected)} 个模块，请更新预览。")

    def _insert_module_rows(self, sources, target):
        table = self.parameter_table
        valid = [row for row in sources if 0 <= row < table.rowCount()]
        if not valid:
            return
        used = {str(self._sheet_values(row)["module_id"]) for row in range(table.rowCount())}
        copies = []
        for row in valid:
            values = self._sheet_values(row)
            values["module_id"] = self._next_unique_module_id(str(values["module_id"]) or "M1", used)
            used.add(str(values["module_id"]))
            old = self._row_bases[row]
            copies.append((values, RowBase(profile=old.profile, automatic_fallback=old.automatic_fallback)))
        self._updating_table = True
        with QSignalBlocker(table):
            try:
                for offset, (values, base) in enumerate(copies):
                    row = target + offset
                    table.insertRow(row)
                    self._row_bases.insert(row, base)
                    self._write_row(row, values, base.profile)
            finally:
                self._updating_table = False
        self._update_row_count()
        self._update_conditional_states()
        table.clearSelection()
        table.setCurrentCell(target, 0)
        self._record_history()

    def _ensure_row_count(self, extra: int) -> None:
        for _ in range(max(0, int(extra))):
            self._add_module()

    def _remove_selected_module(self) -> None:
        table = self.parameter_table
        rows = sorted({index.row() for index in table.selectionModel().selectedIndexes()}, reverse=True)
        if not rows:
            current = table.currentRow()
            if current >= 0:
                rows = [current]
        if not rows:
            return
        table.blockSignals(True)
        try:
            for row in rows:
                table.removeRow(row)
                if 0 <= row < len(self._row_bases):
                    self._row_bases.pop(row)
        finally:
            table.blockSignals(False)
        if table.rowCount() == 0:
            self._add_module()
        else:
            table.clearSelection()
            table.setCurrentCell(min(rows[-1], table.rowCount() - 1), 0)
        self._update_row_count()
        self._update_conditional_states()
        self._record_history()

    def _update_row_count(self) -> None:
        count = self.parameter_table.rowCount()
        self.row_count_label.setText(f"{count} 个模块")

    def _clear_rows(self) -> None:
        self.parameter_table.blockSignals(True)
        try:
            self.parameter_table.setRowCount(0)
            self._row_bases.clear()
        finally:
            self.parameter_table.blockSignals(False)
        self._update_row_count()
        self._update_conditional_states()

    def _set_cell_text(self, row: int, key: str, text: str) -> None:
        item = self.parameter_table.item(row, COLUMN_INDEX[key])
        if item is not None:
            item.setText(text)

    def _cell_text(self, row: int, key: str) -> str:
        item = self.parameter_table.item(row, COLUMN_INDEX[key])
        if item is None:
            return ""
        suggestion = item.data(AUTOMATIC_PREVIEW_ROLE)
        return str(item.text() if suggestion is None else suggestion).strip()

    def _cell_bool(self, row: int, key: str) -> bool:
        item = self.parameter_table.item(row, COLUMN_INDEX[key])
        return item is not None and item.checkState() == Qt.CheckState.Checked

    def _sync_expansion_length(self, row: int) -> None:
        if self._cell_bool(row, "taper_enabled"):
            big = self._cell_text(row, "big_head_mm")
            if big:
                self._set_cell_text(row, "expansion_length_mm", big)

    def _set_cell_enabled(self, row: int, key: str, enabled: bool, *, editable: bool = True) -> None:
        item = self.parameter_table.item(row, COLUMN_INDEX[key])
        if item is None:
            return
        previous = flags = item.flags()
        if enabled:
            flags |= Qt.ItemFlag.ItemIsEnabled
            if editable and COLUMN_BY_KEY[key].kind != "check":
                flags |= Qt.ItemFlag.ItemIsEditable
            else:
                flags &= ~Qt.ItemFlag.ItemIsEditable
        else:
            flags &= ~Qt.ItemFlag.ItemIsEnabled
            flags &= ~Qt.ItemFlag.ItemIsEditable
        if flags != previous:
            item.setFlags(flags)

    def _update_conditional_states(self) -> None:
        table = self.parameter_table
        if table.rowCount() == 0:
            for key in (*TAPER_SETTING_KEYS, *BOARD_SETTING_KEYS, *ANCHOR_SETTING_KEYS):
                table.setColumnHidden(COLUMN_INDEX[key], True)
            return
        any_taper = any(self._cell_bool(row, "taper_enabled") for row in range(table.rowCount()))
        any_board = any(self._cell_bool(row, "board_exists") for row in range(table.rowCount()))
        any_anchor = any(self._cell_bool(row, "anchor_enabled") for row in range(table.rowCount()))
        any_diamond = any(
            self._cell_bool(row, "anchor_enabled") and self._cell_text(row, "anchor_type") in DIAMOND_ANCHOR_TYPES
            for row in range(table.rowCount())
        )
        any_welded = any(
            self._cell_bool(row, "anchor_enabled") and self._cell_text(row, "anchor_type") in WELDED_ANCHOR_TYPES
            for row in range(table.rowCount())
        )
        any_hose = any(
            self._cell_bool(row, "anchor_enabled") and self._cell_text(row, "anchor_type") not in WELDED_ANCHOR_TYPES
            for row in range(table.rowCount())
        )
        any_pin_anchor = any(
            self._cell_bool(row, "anchor_enabled") and self._cell_text(row, "anchor_type") not in DIAMOND_ANCHOR_TYPES
            for row in range(table.rowCount())
        )
        for key in TAPER_SETTING_KEYS:
            table.setColumnHidden(COLUMN_INDEX[key], not any_taper)
        for key in BOARD_SETTING_KEYS:
            table.setColumnHidden(COLUMN_INDEX[key], not any_board)
        for key in ANCHOR_SETTING_KEYS:
            table.setColumnHidden(COLUMN_INDEX[key], not any_anchor)
        table.setColumnHidden(COLUMN_INDEX["embedment_depth_mm"], not any_diamond)
        table.setColumnHidden(COLUMN_INDEX["pin_diameter_mm"], not any_pin_anchor)
        table.setColumnHidden(COLUMN_INDEX["bolt_exposure_mm"], not any_welded)
        table.setColumnHidden(COLUMN_INDEX["bolt_type"], not any_welded)
        table.setColumnHidden(COLUMN_INDEX["hose_spec"], not (any_anchor and any_hose))

        was_updating = self._updating_table
        self._updating_table = True
        try:
            for row in range(table.rowCount()):
                taper = self._cell_bool(row, "taper_enabled")
                board = self._cell_bool(row, "board_exists")
                anchor = self._cell_bool(row, "anchor_enabled")
                anchor_type = self._cell_text(row, "anchor_type")
                is_diamond = anchor_type in DIAMOND_ANCHOR_TYPES
                is_welded = anchor_type in WELDED_ANCHOR_TYPES
                taper_item = table.item(row, COLUMN_INDEX["taper_type"])
                taper_item.setText(standard_taper_label(taper_item.text()))
                position_item = table.item(row, COLUMN_INDEX["anchor_position_mm"])
                equal = anchor and position_item.text() == EQUAL_SEGMENTS
                self._set_cell_enabled(row, "expansion_length_mm", not taper)
                for key in TAPER_SETTING_KEYS:
                    self._set_cell_enabled(row, key, taper)
                self._set_cell_enabled(row, "board_material", board)
                self._set_cell_enabled(row, "show_upper_board", board)
                self._set_cell_enabled(row, "show_lower_board", board)
                for key in ANCHOR_SETTING_KEYS:
                    enabled = anchor and not (key == "pin_diameter_mm" and is_diamond)
                    enabled = enabled and not (key == "embedment_depth_mm" and not is_diamond)
                    enabled = enabled and not (key == "bolt_type" and anchor_type not in WELDED_ANCHOR_TYPES)
                    enabled = enabled and not (key == "bolt_exposure_mm" and anchor_type not in WELDED_ANCHOR_TYPES)
                    enabled = enabled and not (key == "hose_spec" and is_welded)
                    self._set_cell_enabled(row, key, enabled, editable=not (equal and key == "anchor_spacing_mm"))
                if taper:
                    self._sync_expansion_length(row)
                values = self._sheet_values(row)
                spacing_item = table.item(row, COLUMN_INDEX["anchor_spacing_mm"])
                layout = equal_segment_values(values) if equal else None
                for item, value in zip((position_item, spacing_item), layout or (None, None)):
                    item.setData(AUTOMATIC_PREVIEW_ROLE, f"{value:g}" if value is not None else None)
                position_item.setToolTip("首个锚固件在第一等份的中心" if equal else "")
                spacing_item.setToolTip(
                    "均分间距 = 模块长度 ÷ 锚固件数量" if equal else
                    "单值用于所有相邻锚固件，或按 1→2、2→3… 输入逗号分隔的间距，例如 300,350,600。"
                )
                suggestions = resolve_automatic_values(values, self._row_bases[row].automatic_fallback)
                for key in AUTOMATIC_FIELDS:
                    item = table.item(row, COLUMN_INDEX[key])
                    if key == "hose_spec" and is_welded:
                        if item.text().strip():
                            item.setText("")
                        item.setData(AUTOMATIC_PREVIEW_ROLE, "")
                        item.setToolTip("焊接锚固件不使用胶管")
                        continue
                    if key in EMPTY_SELECTS_AUTOMATIC and not item.text().strip():
                        item.setText(AUTOMATIC)
                    suggestion = suggestions.get(key)
                    item.setData(AUTOMATIC_PREVIEW_ROLE, suggestion)
                    if key == "source_note":
                        item.setToolTip(
                            (suggestion or "随大小头类型和锚固件参数自动填写") if key in suggestions else item.text()
                        )
                    else:
                        item.setToolTip(f"自动计算 · {suggestion or '待填写参数'}" if key in suggestions else "")
        finally:
            self._updating_table = was_updating

    def _capture_table_state(self) -> TableState:
        rows = tuple(self._sheet_values(row) for row in range(self.parameter_table.rowCount()))
        bases = list(self._row_bases[: self.parameter_table.rowCount()])
        while len(bases) < len(rows):
            bases.append(RowBase())
        return TableState(rows=rows, bases=tuple(bases))

    def _reset_history(self) -> None:
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._history_state = self._capture_table_state()
        self._refresh_history_actions()

    def _record_history(self) -> None:
        if not self._history_ready or self._history_restoring:
            return
        current = self._capture_table_state()
        if self._history_state is None:
            self._history_state = current
            return
        if current == self._history_state:
            return
        self._mark_preview_stale()
        self._undo_stack.append(self._history_state)
        if len(self._undo_stack) > 100:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self._history_state = current
        self._refresh_history_actions()

    def _refresh_history_actions(self) -> None:
        if hasattr(self, "undo_action"):
            self.undo_action.setEnabled(bool(self._undo_stack))
        if hasattr(self, "redo_action"):
            self.redo_action.setEnabled(bool(self._redo_stack))

    def _restore_table_state(self, state: TableState) -> None:
        table = self.parameter_table
        self._history_restoring = True
        self._updating_table = True
        table.blockSignals(True)
        try:
            table.setRowCount(0)
            self._row_bases.clear()
            for row, values in enumerate(state.rows):
                table.insertRow(row)
                base = state.bases[row]
                self._write_row(row, values, base.profile)
                self._row_bases.append(base)
        finally:
            table.blockSignals(False)
            self._updating_table = False
            self._history_restoring = False
        self._update_row_count()
        self._update_conditional_states()
        self._history_state = state
        self._mark_preview_stale()
        self._refresh_history_actions()

    def undo(self) -> None:
        if not self._undo_stack:
            return
        current = self._capture_table_state()
        previous = self._undo_stack.pop()
        self._redo_stack.append(current)
        self._restore_table_state(previous)
        self.statusBar().showMessage("已撤销参数修改。")

    def redo(self) -> None:
        if not self._redo_stack:
            return
        current = self._capture_table_state()
        following = self._redo_stack.pop()
        self._undo_stack.append(current)
        self._restore_table_state(following)
        self.statusBar().showMessage("已重做参数修改。")

    def _edit_whole_column(self, column: int) -> None:
        if column < 0 or column >= len(COLUMN_SPECS):
            return
        table = self.parameter_table
        if table.isColumnHidden(column) or table.rowCount() == 0:
            return
        spec = COLUMN_SPECS[column]
        if spec.kind == "check":
            items = [table.item(row, column) for row in range(table.rowCount())]
            target = not all(
                item is not None and item.checkState() == Qt.CheckState.Checked
                for item in items
            )
            table.blockSignals(True)
            try:
                for item in items:
                    if item is None:
                        continue
                    item.setCheckState(
                        Qt.CheckState.Checked if target else Qt.CheckState.Unchecked
                    )
                    item.setText("")
            finally:
                table.blockSignals(False)
            self._table_bulk_changed()
            return

        dialog = QInputDialog(self)
        dialog.setWindowTitle(f"修改整列 - {spec.label}")
        options = spec.options
        if spec.key in AUTOMATIC_FIELDS and AUTOMATIC not in options:
            options = (AUTOMATIC,) + options
        hint = "，".join(options) if options else "输入任意自定义内容"
        dialog.setLabelText(f"将第 {column + 1} 列设置为：\n{hint}")
        if options:
            dialog.setComboBoxItems(list(options))
            dialog.setComboBoxEditable(True)
        table.blockSignals(True)
        try:
            values = {
                table.item(row, column).text().strip()
                for row in range(table.rowCount())
                if table.item(row, column) is not None
            }
        finally:
            table.blockSignals(False)
        if len(values) == 1:
            dialog.setTextValue(next(iter(values)))
        if dialog.exec() != QInputDialog.DialogCode.Accepted:
            return
        value = dialog.textValue().strip()
        if not value:
            return
        table.blockSignals(True)
        try:
            for row in range(table.rowCount()):
                item = table.item(row, column)
                if item is not None:
                    item.setText(value)
        finally:
            table.blockSignals(False)
        self._table_bulk_changed()

    def _table_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating_table or item.row() >= len(self._row_bases):
            return
        spec = COLUMN_SPECS[item.column()]
        self._updating_table = True
        try:
            if spec.kind == "check":
                checked = item.checkState() == Qt.CheckState.Checked
                item.setText("")
            if spec.key in {"taper_enabled", "big_head_mm"}:
                self._sync_expansion_length(item.row())
        finally:
            self._updating_table = False
        self._update_conditional_states()
        self._record_history()
        self.statusBar().showMessage("参数已修改，点击「预览」更新图纸。")

    def _table_bulk_changed(self) -> None:
        if self._updating_table:
            return
        self._updating_table = True
        try:
            self._ensure_unique_module_ids()
        finally:
            self._updating_table = False
        self._update_row_count()
        self._update_conditional_states()
        self._record_history()
        self.statusBar().showMessage("参数已修改，点击「预览」更新图纸。")

    def _ensure_unique_module_ids(self) -> None:
        used: set[str] = set()
        for row in range(self.parameter_table.rowCount()):
            module_id = self._cell_text(row, "module_id") or "M1"
            if module_id in used:
                module_id = self._next_unique_module_id(module_id, used)
                item = self.parameter_table.item(row, COLUMN_INDEX["module_id"])
                if item is not None:
                    item.setText(module_id)
            used.add(module_id)

    def _current_cell_changed(self, current_row: int, _current_column: int,
                              _previous_row: int, _previous_column: int) -> None:
        if self._updating_table or current_row < 0 or current_row >= self.parameter_table.rowCount():
            return
        self._locate_module_from_table(current_row, _current_column)

    def _module_page(self, module_id: str | None) -> int | None:
        if self.drawing_document and module_id:
            for index, page in enumerate(self.drawing_document.pages, 1):
                if any(placed.drawing.module_id == module_id for placed in page.modules):
                    return index
        return None

    def _locate_module_from_table(self, row: int, column: int) -> None:
        if self._updating_table or not 0 <= row < self.parameter_table.rowCount():
            return
        module_id = self._cell_text(row, "module_id").strip()
        self._focused_module_id = module_id or None
        if not self.drawing_document:
            self.statusBar().showMessage(f"当前模块：{module_id or row + 1}")
            return
        page = self._module_page(module_id)
        if page is None:
            self.preview.highlight_module(None)
            self.statusBar().showMessage("当前预览没有此模块，请先生成或更新预览。")
            return
        self.preview.highlight_module(None if self._full_window_active else module_id)
        self.page_spin.setValue(page)
        self.statusBar().showMessage(f"模块 {module_id} · 第 {page} 页")

    def _locate_module_from_preview(self, module_id: str) -> None:
        table = self.parameter_table
        column = COLUMN_INDEX["module_id"]
        for row in range(table.rowCount()):
            if self._cell_text(row, "module_id").strip() == module_id:
                if self._full_window_active:
                    self._exit_preview_full_window()
                self._focused_module_id = module_id
                self.preview.highlight_module(module_id)
                table.setCurrentCell(row, column, QItemSelectionModel.SelectionFlag.ClearAndSelect)
                table.scrollToItem(table.item(row, column))
                table.setFocus(Qt.FocusReason.MouseFocusReason)
                self.statusBar().showMessage(f"模块 {module_id} · 第 {self.page_spin.value()} 页")
                return
        self.statusBar().showMessage(f"参数表已没有模块 {module_id}，请更新预览。")

    def _populate_tables(self) -> None:
        ensure_standard_project(self.project)
        self.drawing_document = None
        self._focused_module_id = None
        self._reset_preview_pdf()
        self._mark_preview_stale()
        self.preview.scene().clear()
        self.preview_hint.show()
        self.page_controls.hide()
        self._clear_rows()
        for module in self.project.modules:
            self._add_module((
                module,
                self.project.board_for(module.module_id),
                self.project.anchor_for(module.module_id),
            ))
        if not self.project.modules:
            self._add_module()
        self._update_row_count()
        self._update_conditional_states()
        self._reset_history()

    def _project_snapshot(self):
        return self._capture_table_state(), self.project.metadata.model_dump_json()

    def _confirm_unsaved(self, title):
        if self._project_snapshot() == self._saved_snapshot:
            return True
        choice = QMessageBox.question(
            self, title, "当前项目有未保存的修改，是否先保存？",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        return choice == QMessageBox.StandardButton.Discard or (
            choice == QMessageBox.StandardButton.Save and self.save_json())

    def _recent_paths(self):
        value = self._settings.value("projects/recent", [], type=list)
        return [str(path) for path in value if path]

    def _remember_project(self, path):
        path = str(Path(path).resolve())
        others = [p for p in self._recent_paths() if Path(p) != Path(path)]
        self._settings.setValue("projects/recent", [path, *others][:10])

    def _clear_recent_projects(self):
        self._settings.remove("projects/recent")
        self._settings.remove("projects/recent_saved")

    def _refresh_recent_menu(self):
        self.recent_menu.clear()
        self.recent_menu.addSection("最近")
        paths = self._recent_paths()
        if not paths:
            self.recent_menu.addAction("暂无最近项目").setEnabled(False)
        for path in paths:
            item = self.recent_menu.addAction(Path(path).name.replace("&", "&&"))
            item.setToolTip(path)
            item.setEnabled(Path(path).is_file())
            item.triggered.connect(lambda _checked=False, p=path: self._open_recent_project(p))
        self.recent_menu.addSeparator()
        clear = self.recent_menu.addAction("清空最近记录", self._clear_recent_projects)
        clear.setEnabled(bool(paths))

    def _open_recent_project(self, path):
        try:
            project = Project.model_validate_json(Path(path).read_text(encoding="utf-8"))
            ensure_standard_project(project)
        except Exception as exc:
            QMessageBox.critical(self, "打开失败", str(exc))
            return
        if not self._confirm_unsaved("打开项目"):
            return
        self.project = project
        self._populate_tables()
        self.output_directory_edit.setText(str(Path(path).parent))
        self.output_filename_edit.setText(Path(path).stem)
        self._saved_snapshot = self._project_snapshot()
        self._clear_recovery()
        self._remember_project(path)
        self._append_log(f"已打开项目 · {self.parameter_table.rowCount()} 个模块")

    def save_json(self):
        if super().save_json():
            self._saved_snapshot = self._project_snapshot()
            self._clear_recovery()
            self._remember_project(self._project_save_path())
            self._append_log("项目 JSON 已保存")
            return True
        return False

    def open_json(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开项目", "", "项目文件 (*.json)")
        if path:
            self._open_recent_project(path)

    def import_excel(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入 Excel", "", "Excel 工作簿 (*.xlsx *.xlsm)")
        if not path:
            return
        try:
            project = import_project_xlsx(path)
            ensure_standard_project(project)
        except Exception as exc:
            QMessageBox.critical(self, "导入失败", str(exc))
            return
        if not self._confirm_unsaved("导入 Excel"):
            return
        self.project = project
        self._populate_tables()
        self._apply_remembered_title_fields()
        self._saved_snapshot = None
        self._clear_recovery()
        self._write_recovery()
        self._append_log(f"已导入 Excel · {self.parameter_table.rowCount()} 个模块")

    def _start_recovery(self):
        directory = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
        try:
            directory.mkdir(parents=True, exist_ok=True)
            self._recovery_path = directory / "project-recovery.json"
            self._recovery_lock = QLockFile(str(directory / "project-recovery.lock"))
            self._recovery_lock.setStaleLockTime(0)
            if not self._recovery_lock.tryLock(0):
                self._recovery_lock = None
                self._append_log("其他实例正在使用项目恢复功能，本窗口不覆盖其恢复文件。")
                return
            if self._recovery_path.is_file():
                choice = QMessageBox.question(
                    self, "恢复未保存项目", "发现上次未正常退出时的项目记录，是否恢复？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Yes,
                )
                if choice == QMessageBox.StandardButton.Cancel:
                    self._append_log("已保留上次恢复文件，本次不覆盖。")
                    return
                if choice == QMessageBox.StandardButton.Yes:
                    self._restore_recovery()
                else:
                    self._recovery_path.unlink()
            self._recovery_enabled = True
            self._recovery_timer = QTimer(self)
            self._recovery_timer.setInterval(15000)
            self._recovery_timer.timeout.connect(self._write_recovery)
            self._recovery_timer.start()
            self._write_recovery()
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self._append_log(f"项目恢复暂不可用，原恢复记录保留：{exc}", error=True)

    def _recovery_payload(self):
        state = self._capture_table_state()
        bases = []
        for base in state.bases:
            bases.append({
                "models": [model.model_dump(mode="json") if model is not None else None for model in base.models],
                "profile": base.profile.model_dump(mode="json") if base.profile is not None else None,
                "automatic_fallback": base.automatic_fallback,
            })
        return {
            "schema": 1, "rows": state.rows, "bases": bases,
            "metadata": self.project.metadata.model_dump(mode="json"),
            "directory": self.output_directory_edit.text(),
            "filename": self.output_filename_edit.text(),
            "print_filename": self._print_filename,
        }

    def _write_recovery(self):
        if not self._recovery_enabled or self._updating_table:
            return
        if self._project_snapshot() == self._saved_snapshot:
            self._clear_recovery()
            return
        try:
            data = json.dumps(self._recovery_payload(), ensure_ascii=False).encode("utf-8")
            if data == self._recovery_last_data:
                return
            file = QSaveFile(str(self._recovery_path))
            if not file.open(QIODevice.OpenModeFlag.WriteOnly):
                raise OSError(file.errorString())
            if file.write(data) != len(data):
                file.cancelWriting()
                raise OSError(file.errorString())
            if not file.commit():
                raise OSError(file.errorString())
            self._recovery_last_data = data
        except (OSError, ValueError, TypeError) as exc:
            self._append_log(f"自动恢复记录写入失败：{exc}", error=True)

    def _clear_recovery(self):
        if not self._recovery_enabled:
            return
        try:
            self._recovery_path.unlink(missing_ok=True)
            self._recovery_last_data = None
        except OSError as exc:
            self._append_log(f"清理恢复记录失败：{exc}", error=True)

    def _restore_recovery(self):
        data = json.loads(self._recovery_path.read_text(encoding="utf-8"))
        if data.get("schema") != 1 or not data["rows"] or len(data["rows"]) != len(data["bases"]):
            raise ValueError("恢复文件格式无效")
        bases = []
        for raw in data["bases"]:
            models = tuple(cls.model_validate(value) if value is not None else None
                           for cls, value in zip((ModuleParameters, BoardParameters, AnchorParameters), raw["models"], strict=True))
            profile = BoardFaceProfile.model_validate(raw["profile"]) if raw["profile"] is not None else None
            bases.append(RowBase(models, profile, raw["automatic_fallback"]))
        project = Project.model_validate({"metadata": data["metadata"]})
        state = TableState(tuple(data["rows"]), tuple(bases))
        self.project = project
        self._restore_table_state(state)
        self.output_directory_edit.setText(data["directory"])
        self.output_filename_edit.setText(data["filename"])
        self._print_filename = bool(data["print_filename"])
        self._reset_history()
        self._saved_snapshot = None
        self._append_log("已恢复未保存项目，请核对后保存。")

    def new_project(self) -> None:
        if not self._confirm_unsaved("新建项目"):
            return
        self.project = Project()
        self._apply_remembered_title_fields()
        self.drawing_document = None
        self._focused_module_id = None
        self._reset_preview_pdf()
        self._mark_preview_stale()
        self.preview.scene().clear()
        self.preview_hint.show()
        self.page_spin.set_page_count(1)
        self.page_controls.hide()
        self._clear_rows()
        self._add_module()
        self._reset_history()
        self._saved_snapshot = self._project_snapshot()
        self._clear_recovery()
        self._append_log("已新建项目")

    def _build_project_row(self, row: int) -> tuple[ModuleParameters, BoardParameters, AnchorParameters]:
        base = self._row_bases[row]
        return build_standard_row(
            self._sheet_values(row), base.models, board_face_profile=base.profile, fallback=base.automatic_fallback,
        )

    def _collect_project(self) -> Project:
        modules: list[ModuleParameters] = []
        boards: list[BoardParameters] = []
        anchors: list[AnchorParameters] = []
        auto_fields = {}
        for row in range(self.parameter_table.rowCount()):
            module, board, anchor = self._build_project_row(row)
            modules.append(module)
            boards.append(board)
            anchors.append(anchor)
            auto_fields[module.module_id] = automatic_fields(self._sheet_values(row))
        project = Project(
            metadata=self.project.metadata,
            modules=modules,
            boards=boards,
            anchors=anchors,
            standard_auto_fields=auto_fields,
            standard_link_version=STANDARD_LINK_VERSION,
        )
        ensure_standard_project(project)
        return project

    def _get_drawing_generator(self, reference: Path | None) -> DrawingGenerator:
        def stamp(path: Path):
            try:
                info = path.stat()
            except FileNotFoundError:
                return None
            return info.st_size, info.st_mtime_ns, info.st_ctime_ns

        key = None
        if reference is not None:
            candidate = reference.parent / "derived" / "quick_insert_opening_candidate.json"
            key = reference, stamp(reference), stamp(candidate)
        if self._drawing_generator is None or key != self._reference_key:
            self._drawing_generator = DrawingGenerator(
                ReferenceLibrary(reference) if reference else None, reuse_modules=True
            )
            self._reference_key = key
        return self._drawing_generator

    def generate(self) -> None:
        module_count = self.parameter_table.rowCount()
        progress = OperationProgress(self, "正在整理参数…", module_count + 4, tracks_pdf=True)
        try:
            project = self._collect_project()
            font_directory = self._pdf_font_directory()
            label = self._filename_label()
            reference = self.reference_dxf if self.reference_dxf.exists() else None
            previous_cache_pages = self._pdf_page_cache.pages

            def work(report, report_pages):
                report("正在读取参考图块…")
                generator = self._get_drawing_generator(reference)
                report(f"正在生成模块视图 0/{module_count}…")
                drawing = generator.generate(
                    project,
                    measure_detail=shx_detail_measure(font_directory),
                    on_module_drawn=lambda count: report(
                        f"正在生成模块视图 {count}/{module_count}…"
                        if count < module_count else "正在排版…"
                    ),
                )
                reused = generator.reused_module_count
                drawing = replace(drawing, filename_label=label)
                report("正在准备 PDF 预览…")
                library = generator.reference_library
                try:
                    with TemporaryDirectory(prefix="refracdraft-preview-") as directory:
                        path = export_pdf(
                            drawing, Path(directory) / "preview.pdf", reference_dxf=reference,
                            font_directory=font_directory, progress=report, workers=2, page_progress=report_pages,
                            page_cache=self._pdf_page_cache, reference_document=library.doc if library else None,
                        )
                        return drawing, path.read_bytes(), None, reused, self._pdf_page_cache.reused_page_count
                except Exception as exc:
                    return drawing, None, f"暂用绘图预览，PDF 预览生成失败：{exc}", reused, 0

            self.drawing_document, pdf_bytes, warning, reused, reused_pages = _run_background(progress, work)
            self.project = project
            self._drawing_dirty = False
            self.preview_hint.hide()
            images = ()
            if pdf_bytes is not None and self._preview_cache_pages is previous_cache_pages:
                reused_numbers = {index + 1 for index in self._pdf_page_cache.reused_page_indices}
                images = [(number, image) for number, image in self._preview_images.items() if number in reused_numbers]
            self._reset_preview_pdf(
                (font_directory, pdf_bytes) if pdf_bytes is not None else None
            )
            if pdf_bytes is not None and self._pdf_page_cache.pages is not previous_cache_pages:
                self._preview_cache_pages = self._pdf_page_cache.pages
                self._preview_images.update(images)
            page = self._module_page(self._focused_module_id) or 1
            with QSignalBlocker(self.page_spin):
                self.page_spin.set_page_count(len(self.drawing_document.pages))
                self.page_spin.setValue(page)
            self.page_controls.setVisible(len(self.drawing_document.pages) > 1)
            warnings = list(self.drawing_document.warnings)
            self._show_selected_page(page)
            if warning:
                warnings.append(warning)
            progress.finish("图纸已生成")
            summary = f"图纸已生成 · 复用 {reused}/{module_count} 个模块" if reused else "图纸已生成"
            if pdf_bytes is not None:
                summary += f" · 复用 {reused_pages}/{len(self.drawing_document.pages)} 页 PDF"
            self.statusBar().showMessage(summary + ("；" + "；".join(warnings) if warnings else ""))
            if warnings:
                self._append_log("；".join(warnings), warning=True)
            self._append_log(summary)
        except Exception as exc:
            progress.hide()
            self._append_log(f"生成失败：{exc}", error=True)
            QMessageBox.critical(self, "生成失败", str(exc))
        finally:
            progress.hide()
            progress.deleteLater()

    def _reset_preview_pdf(self, pdf=None) -> None:
        self._preview_pdf = pdf
        self._preview_cache_pages = None
        for future in self._preview_jobs.values():
            future.cancel()
        self._preview_jobs.clear()
        self._preview_images.clear()
        self._shown_preview_page = None
        self.preview.set_module_panels()
        if hasattr(self, "_preview_timer"):
            self._preview_timer.stop()

    def _show_selected_page(self, value: int) -> None:
        if self._preview_pdf is None or not self.drawing_document or self._preview_workers_failed:
            super()._show_selected_page(value)
            self._set_preview_panels(value)
            return
        if value != self._shown_preview_page:
            if value in self._preview_images:
                self._preview_images.move_to_end(value)
                self.preview.show_page_image(self._preview_images[value])
                self._set_preview_panels(value)
            else:
                self.preview.scene().clear()
                self.preview.set_module_panels()
            self._shown_preview_page = value
        page_count = len(self.drawing_document.pages)
        try:
            if self._preview_pool is None:
                self._preview_pool = ProcessPoolExecutor(max_workers=2, mp_context=get_context("spawn"))
            for page in (value, value + 1, value - 1):
                if len(self._preview_jobs) >= 2:
                    break
                if 1 <= page <= page_count and page not in self._preview_images and page not in self._preview_jobs:
                    self._preview_jobs[page] = self._preview_pool.submit(render_pdf_preview, self._preview_pdf[1], page - 1)
        except (OSError, RuntimeError) as exc:
            self._disable_preview_workers(exc)
        if self._preview_jobs and not self._preview_timer.isActive():
            self._preview_timer.start()

    def _disable_preview_workers(self, error: Exception) -> None:
        pdf = self._preview_pdf
        self._reset_preview_pdf()
        self._preview_pdf = pdf
        self._shown_preview_page = self.page_spin.value()
        self._preview_workers_failed = True
        super()._show_selected_page(self.page_spin.value())
        self._set_preview_panels(self.page_spin.value())
        self.statusBar().showMessage(f"暂用绘图预览：{error}")
        self._append_log(f"暂用绘图预览：{error}", warning=True)

    def _collect_preview_pages(self) -> None:
        current = self.page_spin.value()
        for page, future in tuple(self._preview_jobs.items()):
            if not future.done():
                continue
            del self._preview_jobs[page]
            try:
                pixmap = QPixmap()
                if not pixmap.loadFromData(future.result()):
                    raise ValueError("无法读取预览页面")
            except Exception as exc:
                self._disable_preview_workers(exc)
                return
            self._preview_images[page] = pixmap
            self._preview_images.move_to_end(page)
            if len(self._preview_images) > 6:
                self._preview_images.popitem(last=False)
            if page == current:
                self.preview.show_page_image(pixmap)
                self._set_preview_panels(page)
        self._show_selected_page(current)
        if not self._preview_jobs:
            self._preview_timer.stop()

    def _set_preview_panels(self, value: int) -> None:
        pages = self.drawing_document.pages if self.drawing_document else ()
        self.preview.set_module_panels(pages[value - 1].modules if 1 <= value <= len(pages) else ())
        self.preview.highlight_module(None if self._full_window_active else self._focused_module_id)

    def _pdf_font_directory(self) -> str | None:
        directory = application_directory() / "fonts"
        return str(directory) if directory.is_dir() else None

    def _render_pdf(
        self, path: Path, font_directory: str | None, progress: OperationProgress,
        *, filename_label: str | None = None,
    ) -> Path:
        drawing = self.drawing_document
        if filename_label is not None:
            drawing = replace(drawing, filename_label=filename_label)
        reference = self.reference_dxf
        return _run_background(progress, lambda report, report_pages: export_pdf(
            drawing, path, reference_dxf=reference, font_directory=font_directory,
            progress=report, workers=2, page_progress=report_pages, page_cache=self._pdf_page_cache,
        ))

    def _confirm_project_sidecar(self, path: Path) -> bool:
        target = path.with_suffix(".json")
        if not target.exists():
            return True
        try:
            if Project.model_validate_json(target.read_text(encoding="utf-8")) == self.project:
                return True
        except (ValueError, OSError):
            pass
        answer = QMessageBox.question(
            self, "覆盖项目文件", f"同时导出的 JSON 已存在且内容不同，是否覆盖？\n{target}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    @contextmanager
    def _paired_export(self, path: Path):
        """Stage both files and restore previous outputs if either replacement fails."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="refracdraft-pair-", dir=path.parent) as directory:
            stage = Path(directory)
            drawing = stage / path.name
            json_file = drawing.with_suffix(".json")
            json_file.write_text(self.project.model_dump_json(indent=2), encoding="utf-8")
            yield drawing
            with ExitStack() as rollback:
                for index, (source, target) in enumerate(((drawing, path), (json_file, path.with_suffix(".json")))):
                    if target.exists():
                        backup = stage / f"previous-{index}.bak"
                        copy2(target, backup)
                        source.replace(target)
                        rollback.callback(backup.replace, target)
                    else:
                        source.replace(target)
                        rollback.callback(target.unlink, missing_ok=True)
                rollback.pop_all()
        self._saved_snapshot = self._project_snapshot()
        self._clear_recovery()
        self._remember_project(path.with_suffix(".json"))

    def _offer_open_export(self, path: Path, *, directory: bool = False) -> None:
        """Offer to open the actual exported file or its working directory."""
        kind = "工作目录" if directory else "文件"
        title = "完整项目已导出" if directory else f"{path.suffix[1:].upper()} 已导出"
        dialog = QMessageBox(QMessageBox.Icon.Information, "导出完成",
                             f"{title}。是否打开{kind}？",
                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setInformativeText(str(path.absolute()))
        dialog.button(QMessageBox.StandardButton.Yes).setText("打开" + kind)
        dialog.button(QMessageBox.StandardButton.No).setText("关闭")
        dialog.setDefaultButton(QMessageBox.StandardButton.Yes)
        dialog.setEscapeButton(QMessageBox.StandardButton.No)
        if dialog.exec() == QMessageBox.StandardButton.Yes:
            self._open_export_target(path, directory=directory)

    def _open_export_target(self, path: Path, *, directory: bool = False) -> None:
        kind = "工作目录" if directory else "文件"
        exists = path.is_dir() if directory else path.is_file()
        if not exists:
            QMessageBox.warning(self, "无法打开" + kind, f"路径不存在：\n{path}")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.absolute()))):
            QMessageBox.warning(self, "无法打开" + kind,
                                f"导出已完成，但系统无法打开{kind}：\n{path}")

    def export_dxf_file(self) -> None:
        if self._drawing_dirty or not self.drawing_document:
            self.generate()
        if self._drawing_dirty or not self.drawing_document:
            return
        path = self._output_target(".dxf")
        if path is None or not self._confirm_project_sidecar(path):
            return
        progress = OperationProgress(self, "正在准备 DXF…", 2)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            progress.advance("正在写入 DXF…")
            label = path.stem if self._print_filename else ""
            drawing = replace(self.drawing_document, filename_label=label)
            reference = self.reference_dxf
            with self._paired_export(path) as staged:
                _run_background(progress, lambda _report, _report_pages: export_dxf(drawing, staged, reference))
            progress.finish("DXF 和 JSON 已导出")
            self.statusBar().showMessage(f"DXF 和 JSON 已导出：{path}")
            self._append_log(f"DXF 和 JSON 已导出：{path}")
        except Exception as exc:
            progress.hide()
            self._append_log(f"DXF 导出失败：{exc}", error=True)
            QMessageBox.critical(self, "DXF 导出失败", str(exc))
            return
        finally:
            progress.hide()
            progress.deleteLater()
        self._offer_open_export(path)

    def export_pdf_file(self) -> None:
        if self._drawing_dirty or not self.drawing_document:
            self.generate()
        if self._drawing_dirty or not self.drawing_document:
            return
        path = self._output_target(".pdf")
        if path is None or not self._confirm_project_sidecar(path):
            return
        progress = OperationProgress(self, "正在准备 PDF…", 2, tracks_pdf=True)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            font_directory = self._pdf_font_directory()
            label = path.stem if self._print_filename else ""
            same_label = label == self.drawing_document.filename_label
            reuse_pdf = same_label and self._preview_pdf is not None and self._preview_pdf[0] == font_directory
            with self._paired_export(path) as staged:
                if reuse_pdf:
                    progress.update_stage("正在保存预览 PDF…", progress.bar.maximum() - 1)
                    staged.write_bytes(self._preview_pdf[1])
                else:
                    self._render_pdf(staged, font_directory, progress, filename_label=label)
            if same_label and not reuse_pdf:
                self._reset_preview_pdf((font_directory, path.read_bytes()))
                self._show_selected_page(self.page_spin.value())
            progress.finish("PDF 和 JSON 已导出")
            self.statusBar().showMessage(f"PDF 和 JSON 已导出：{path}")
            self._append_log(f"PDF 和 JSON 已导出：{path}")
        except Exception as exc:
            progress.hide()
            self._append_log(f"PDF 导出失败：{exc}", error=True)
            QMessageBox.critical(self, "PDF 导出失败", str(exc))
            return
        finally:
            progress.hide()
            progress.deleteLater()
        self._offer_open_export(path)

    def export_project_file(self) -> None:
        self._save_output_settings()
        path = self._default_output_directory() / self._filename_stem()
        existing = [file.name for file in project_output_paths(path).values() if file.exists()]
        if existing:
            names = "\n".join(existing)
            answer = QMessageBox.question(
                self, "覆盖文件", f"以下文件已存在，是否覆盖？\n{names}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        progress = OperationProgress(self, "正在整理项目参数…", 6, tracks_pdf=True)
        try:
            project = self._collect_project()
            progress.advance("正在读取参考图块…")
            reference = self.reference_dxf if self.reference_dxf.exists() else None
            progress.advance("正在生成模块图纸…")
            font_directory = self._pdf_font_directory()
            label = self._filename_label()

            def work(report, report_pages):
                generator = self._get_drawing_generator(reference)
                drawing = generator.generate(project, measure_detail=shx_detail_measure(font_directory))
                library = generator.reference_library
                export_complete_project(
                    project, replace(drawing, filename_label=label), path, reference_dxf=reference,
                    font_directory=font_directory, progress=report, pdf_workers=2, pdf_page_progress=report_pages,
                    pdf_page_cache=self._pdf_page_cache, reference_document=library.doc if library else None,
                )

            _run_background(progress, work)
            self._saved_snapshot = self._project_snapshot()
            self._clear_recovery()
            self._remember_project(project_output_paths(path)["json"])
            progress.finish("完整项目已导出")
            self.statusBar().showMessage(f"完整项目已导出到：{path.parent}")
            self._append_log(f"完整项目已导出到：{path.parent}")
        except Exception as exc:
            progress.hide()
            self._append_log(f"完整项目导出失败：{exc}", error=True)
            QMessageBox.critical(self, "完整项目导出失败", str(exc))
            return
        finally:
            progress.hide()
            progress.deleteLater()
        self._offer_open_export(path.parent, directory=True)

    def _preview_page_step(self, step: int) -> None:
        if not self.drawing_document:
            return
        page_count = len(self.drawing_document.pages)
        if page_count <= 1:
            return
        next_page = max(1, min(page_count, self.page_spin.value() + step))
        self.page_spin.setValue(next_page)

    def _preview_zoom(self, factor: float) -> None:
        if not self.drawing_document:
            return
        self.preview.zoom_by(factor)
