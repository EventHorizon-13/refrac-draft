from __future__ import annotations

import os
import sys


def _check_command_toolbar(window) -> dict:
    """Validate the actual command row, including its painted separator geometry."""
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QToolButton

    toolbar = window.main_toolbar
    if not window.styleSheet():
        return {"height": toolbar.height(), "system_contrast": True}
    buttons = [toolbar.widgetForAction(action) for action in toolbar.actions() if action.isVisible()]
    buttons = [button for button in buttons if isinstance(button, QToolButton)]
    expected = max(28, toolbar.iconSize().height() + 8,
                   max((button.fontMetrics().height() + 8 for button in buttons), default=28))
    if toolbar.height() != expected + 6:
        raise ValueError(f"顶部命令栏实际高度异常：{toolbar.height()} px")
    centers = []
    for command in buttons:
        if not command.isVisible() or command.height() < 24 or command.height() < command.fontMetrics().height() + 6:
            raise ValueError("顶部命令按钮点击区域过小或被隐藏")
        rect = QRect(command.mapTo(toolbar, QPoint()), command.size())
        if not toolbar.rect().contains(rect):
            raise ValueError(f"顶部命令按钮超出工具栏：{command.text()} {rect} / {toolbar.rect()}")
        centers.append(rect.center().y())
    if not centers or max(centers) - min(centers) > 1:
        raise ValueError(f"顶部命令按钮未共用一条水平中心线：{centers}")
    separator_centers = []
    for wrapper, line in window._command_separators:
        rect = QRect(line.mapTo(toolbar, QPoint()), line.size())
        if not wrapper.isVisible() or not line.isVisible() or not toolbar.rect().contains(rect):
            raise ValueError("顶部命令分隔线被隐藏或裁切")
        if abs(rect.center().y() - centers[0]) > 1:
            raise ValueError(f"顶部命令与分隔线中心未对齐：{centers[0]} / {rect.center().y()}")
        separator_centers.append(rect.center().y())
    if len(separator_centers) != 2:
        raise ValueError("顶部命令分隔线数量异常")
    if abs(centers[0] - (toolbar.rect().center().y() - 3)) > 1:
        raise ValueError(f"顶部命令内容未正确上移：{centers[0]} / {toolbar.rect().center().y()}")
    return {"height": toolbar.height(), "button_height": expected,
            "content_centers": centers, "separator_centers": separator_centers}


def _smoke_test_log_timestamp_alignment(window) -> None:
    from PySide6.QtGui import QFontMetricsF
    from PySide6.QtWidgets import QPlainTextEdit
    from refracdraft.ui.standard_window import ErrorLogHighlighter

    log = QPlainTextEdit()
    log.setFont(window.task_log.font())
    highlighter = ErrorLogHighlighter(log.document())
    stamps = ("[11:11:11] ", "[11:18:09] ", "[22:44:58] ")
    log.setPlainText("\n".join(stamp + message for stamp, message in zip(
        stamps, ("普通日志", "[警告] 测试", "[错误] 测试"))))
    highlighter.rehighlight()
    widths = []
    for i, stamp in enumerate(stamps):
        block = log.document().findBlockByNumber(i)
        ranges = block.layout().formats()
        fmt = next((r.format for r in ranges if r.start == 0 and r.length == len(stamp)), None)
        if fmt is None or not fmt.fontFixedPitch():
            raise ValueError("日志时间戳未应用等宽字体")
        font = fmt.font().resolve(log.document().defaultFont())
        widths.append(QFontMetricsF(font).horizontalAdvance(stamp))
        if i and fmt.foreground().color() != (highlighter.warning_color if i == 1 else highlighter.error_color):
            raise ValueError("等宽时间戳丢失警告或错误颜色")
        if any(r.start >= len(stamp) and r.format.fontFixedPitch() for r in ranges):
            raise ValueError("日志正文被强制使用等宽字体")
    if max(widths) - min(widths) > 0.1:
        raise ValueError(f"日志时间戳宽度不一致：{widths}")


def _smoke_test_module_order_and_recent(window) -> None:
    from dataclasses import replace
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtTest import QTest
    from refracdraft.domain.models import BoardFaceFeature, BoardFaceProfile
    from refracdraft.ui.standard_window import COLUMN_INDEX, PROFILE_COLUMN

    table = window.parameter_table
    original = window._capture_table_state()
    settings = window._settings
    undo, redo = list(window._undo_stack), list(window._redo_stack)
    dirty, saved = window._drawing_dirty, window._saved_snapshot
    try:
        window._add_module()
        window._add_module()
        profile = BoardFaceProfile(features=(BoardFaceFeature(type=1, a=40, b=30),))
        window._row_bases[1] = replace(window._row_bases[1], profile=profile,
                                       automatic_fallback={"source_note": "move test"})
        window._set_profile_button(table.cellWidget(1, PROFILE_COLUMN), profile)
        window._reset_history()
        before = window._capture_table_state()
        table.clearSelection()
        table.setCurrentCell(1, COLUMN_INDEX["module_id"])
        table.setFocus()
        QTest.keyClick(table, Qt.Key.Key_Up,
                       Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        after = window._capture_table_state()
        if after.rows != (before.rows[1], before.rows[0], before.rows[2]) or after.bases != (before.bases[1], before.bases[0], before.bases[2]):
            raise ValueError("上移模块未完整保留参数及异形数据")
        if table.currentRow() != 0 or window._selected_module_rows() != [0]:
            raise ValueError("移动模块后选区没有跟随")
        QTest.keyClick(table, Qt.Key.Key_Up,
                       Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        if window._capture_table_state() != after or len(window._undo_stack) != 1:
            raise ValueError("首行上移边界或撤销记录错误")
        window.undo()
        if window._capture_table_state() != before:
            raise ValueError("模块排序无法撤销")
        window.redo()
        if window._capture_table_state() != after:
            raise ValueError("模块排序无法重做")
        window._move_module_rows([0, 1], 1)
        if window._capture_table_state().rows != (after.rows[2], after.rows[0], after.rows[1]):
            raise ValueError("多选模块下移顺序错误")
        with TemporaryDirectory(prefix="refracdraft-recent-") as directory:
            path = Path(directory)
            window._settings = QSettings(str(path / "settings.ini"), QSettings.Format.IniFormat)
            first, second, opened = (path / name for name in ("first.json", "second.json", "opened.json"))
            for file in (first, second, opened):
                file.touch()
            window._remember_project(first)
            window._remember_project(second)
            window._remember_project(first)
            window._remember_project(opened)
            window._settings.sync()
            window._settings = QSettings(str(path / "settings.ini"), QSettings.Format.IniFormat)
            if window._recent_paths() != [str(opened.resolve()), str(first.resolve()), str(second.resolve())]:
                raise ValueError("最近项目未按操作时间排序、去重或持久化")
            window._refresh_recent_menu()
            labels = [action.text() for action in window.recent_menu.actions()]
            if labels.count("first.json") != 1 or not {"最近", "second.json", "opened.json"} <= set(labels) or {"最近保存", "最近打开"} & set(labels):
                raise ValueError("打开菜单没有合并最近项目")
            first.unlink()
            window._refresh_recent_menu()
            if next(action for action in window.recent_menu.actions() if action.text() == "first.json").isEnabled():
                raise ValueError("已不存在的最近文件仍可打开")
            window._clear_recent_projects()
            if window._recent_paths():
                raise ValueError("最近记录未清空")
    finally:
        window._settings = settings
        window._restore_table_state(original)
        window._undo_stack[:] = undo
        window._redo_stack[:] = redo
        window._refresh_history_actions()
        window._drawing_dirty, window._saved_snapshot = dirty, saved
        table.setCurrentCell(0, 0)


def _smoke_test_welded_output(window) -> None:
    from pathlib import Path
    from tempfile import TemporaryDirectory

    import ezdxf
    import pymupdf
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from refracdraft.domain.models import BoardFaceFeature, BoardFaceProfile, Project
    from refracdraft.drawing.generator import DrawingGenerator
    from refracdraft.drawing.model import LEADER_ACI
    from refracdraft.exporters.dxf import export_dxf
    from refracdraft.exporters.pdf import export_pdf
    from refracdraft.reference.library import ReferenceLibrary
    from refracdraft.standard_sheet import DEFAULT_ROW, STANDARD_LINK_VERSION, build_standard_row
    from refracdraft.ui.standard_window import COLUMN_INDEX

    common = {
        **DEFAULT_ROW, "anchor_enabled": True, "thread_spec": "M8",
        "source_note": "自动", "hose_spec": "无", "anchor_position_mm": "150",
    }
    short = build_standard_row(
        {**common, "module_id": "W1", "length_mm": "600", "anchor_type": "焊接M型", "bolt_exposure_mm": "50",
         "bolt_type": "六角头",
         "show_upper_board": True, "show_lower_board": True,
         "taper_enabled": True, "taper_type": "正常敲", "big_head_mm": "300", "small_head_mm": "220"},
        board_face_profile=BoardFaceProfile(features=[
            BoardFaceFeature(type=1, a=80, b=60, cut_depth_mm=75, cut_start="上夹板"),
        ]),
    )
    long = build_standard_row(
        {**common, "module_id": "W2", "length_mm": "4700", "thickness_mm": "550", "board_exists": False,
         "anchor_type": "焊接菱形", "anchor_length_mm": "220", "bolt_exposure_mm": "170",
         "embedment_depth_mm": "150",
         "bolt_type": "直型",
         "anchor_count": "12", "anchor_spacing_mm": "380"},
    )
    modules, boards, anchors = zip(short, long)
    window.project = Project(
        modules=modules, boards=boards, anchors=anchors, standard_link_version=STANDARD_LINK_VERSION,
    )
    window._populate_tables()
    project = window._collect_project()
    if [anchor.bolt_exposure_mm for anchor in project.anchors] != [50, 170]:
        raise ValueError("焊接螺栓外露尺寸未从界面保存到项目")
    if [anchor.bolt_type.value for anchor in project.anchors] != ["六角头", "直型"]:
        raise ValueError("焊接螺栓形式未与锚固件独立保存")
    if any(anchor.hose_spec for anchor in project.anchors):
        raise ValueError("焊接锚固件仍保存了胶管")
    diamond = project.anchors[1]
    if (diamond.embedment_depth_mm, diamond.bolt_length_mm, diamond.length_mm) != (150, 320, 220):
        raise ValueError("焊接菱形的嵌入深度、螺栓长度和锚固件长度未正确保存")
    if project.modules[1].source_note != "螺栓长度320mm，外露170mm":
        raise ValueError("焊接菱形的螺栓长度和外露长度未进入备注")
    cut = project.modules[0].board_face_outline.features[0]
    if (cut.cut_depth_mm, cut.cut_start) != (75, "上夹板"):
        raise ValueError("异形剪切深度或起切夹板未从界面保存到项目")

    reference = window.reference_dxf
    drawing = DrawingGenerator(ReferenceLibrary(reference)).generate(project)
    if [page.scale_denominator for page in drawing.pages] != [10, 20]:
        raise ValueError("焊接长模块未使用独立的 1:20 图页")
    short_drawing = drawing.pages[0].modules[0].drawing
    upper_plate = short_drawing.upper_board_view
    if upper_plate is None or (80, 60) not in upper_plate.outline.points:
        raise ValueError("上板图缺少实际缺口轮廓")
    if any(leader.machining for leader in short_drawing.board_view.leaders):
        raise ValueError("出上板图后夹板面仍有重复缺口引线")
    if short_drawing.lower_board_view is None or (0, 0) not in short_drawing.lower_board_view.outline.points:
        raise ValueError("下夹板未单独保留完整轮廓")
    if not short_drawing.side_view or len(short_drawing.side_view.anchor_symbols) <= 2:
        raise ValueError("焊接 M 型侧视图缺少锚固件本体")
    if any("胶管" in line for line in short_drawing.details):
        raise ValueError("焊接锚固件明细仍显示胶管")
    long_board = drawing.pages[1].modules[0].drawing.board_view
    if any("胶管" in line for line in drawing.pages[1].modules[0].drawing.details):
        raise ValueError("焊接菱形明细仍显示胶管")
    leader, = long_board.leaders
    if leader.text != "焊接M8螺栓 外露170":
        raise ValueError("焊接菱形外露引线缺失")
    if not {"150", "170", "320"} <= {dim.label for dim in long_board.dimensions} or len(leader.vertices_mm) != 2:
        raise ValueError("焊接菱形轴向尺寸缺失或引线不是直线")
    with TemporaryDirectory(prefix="refracdraft-welded-smoke-") as directory:
        dxf_path = export_dxf(drawing, Path(directory) / "mixed.dxf", reference)
        modelspace = ezdxf.readfile(dxf_path).modelspace()
        if modelspace.doc.layers.get("LEADERS").color != LEADER_ACI:
            raise ValueError("引线图层颜色未写入 DXF")
        dimensions = modelspace.query("DIMENSION")
        if not any(dim.dxf.dimstyle == "_20" and dim.get_measurement() == 4700 for dim in dimensions):
            raise ValueError("可编辑 DXF 中缺少 _20 样式或 4700 mm 实际尺寸")
        if not modelspace.query("LEADER") or not any(dim.dxf.text == "75" for dim in dimensions):
            raise ValueError("DXF 缺少焊接外露引线或剪切深度")
        footer = {entity.dxf.text for entity in modelspace.query("TEXT")}
        if not {"第1页 共2页", "第2页 共2页"} <= footer:
            raise ValueError("混合比例 DXF 页码缺失")
        rendered_pages = []
        pdf_path = export_pdf(
            drawing, Path(directory) / "mixed.pdf", dxf_path=dxf_path, workers=2,
            page_progress=lambda done, total: rendered_pages.append((done, total)),
        )
        if rendered_pages != [(0, 2), (1, 2), (2, 2)]:
            raise ValueError("并行 PDF 渲染没有逐页报告进度")
        with pymupdf.open(pdf_path) as pdf:
            if len(pdf) != 2 or not all(page.get_drawings() for page in pdf):
                raise ValueError("混合比例 PDF 未生成两页矢量图")
            length_pt = 4700 / 20 * 72 / 25.4
            if not any(abs(path["rect"].width - length_pt) < 2 for path in pdf[1].get_drawings()):
                raise ValueError("PDF 长模块的实际纸面比例不是 1:20")
            for pdf_page in pdf:
                widths = [path["width"] * 25.4 / 72 for path in pdf_page.get_drawings()
                          if path.get("color") is not None and path.get("width") is not None]
                if not widths or min(widths) < 0.125:
                    raise ValueError(f"PDF 纸面线宽过细：{min(widths) if widths else '无矢量描边'}")
                if not any(width >= 0.245 for width in widths):
                    raise ValueError("PDF 缺少 0.25 mm 模块轮廓或图框线宽")

    window.drawing_document = drawing
    window.page_spin.set_page_count(2)
    window.page_spin.setValue(1)
    if window.page_spin.text() != "1/2":
        raise ValueError("分页控件未显示当前页/总页数")
    window._show_selected_page(1)
    table = window.parameter_table
    id_column = COLUMN_INDEX["module_id"]
    module_cell = table.item(1, id_column)
    table.scrollToItem(module_cell)
    QApplication.processEvents()
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualItemRect(module_cell).center())
    if window.page_spin.value() != 2 or window.preview._highlighted_module != "W2":
        raise ValueError("点击编号未跳到 1:20 图页并高亮对应模块")
    if window.page_spin.text() != "2/2":
        raise ValueError("自动翻页后页码显示未更新")
    length_column = COLUMN_INDEX["length_mm"]
    for row, column, page, module in ((0, length_column, 1, "W1"),
                                       (1, length_column, 2, "W2"),
                                       (0, COLUMN_INDEX["taper_enabled"], 1, "W1")):
        cell = table.item(row, column)
        table.scrollToItem(cell)
        QApplication.processEvents()
        old_check = cell.checkState() if column == COLUMN_INDEX["taper_enabled"] else None
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualItemRect(cell).center())
        if window.page_spin.value() != page or window.preview._highlighted_module != module:
            raise ValueError("非编号单元格未定位对应模块")
        if old_check is not None:
            cell.setCheckState(old_check)
    table.setCurrentCell(0, length_column)
    QTest.keyClick(table, Qt.Key.Key_Down)
    if window.page_spin.value() != 2 or window.preview._highlighted_module != "W2":
        raise ValueError("键盘移动单元格未跨页定位模块")
    window.page_spin.setValue(1)
    QApplication.processEvents()
    preview = window.preview
    panel = preview._panel_scene_rect(preview._module_panels["W1"])
    QTest.mouseClick(preview.viewport(), Qt.MouseButton.LeftButton, pos=preview.mapFromScene(panel.center()))
    if table.currentRow() != 0 or table.currentColumn() != id_column or preview._highlighted_module != "W1":
        raise ValueError("点击预览未跳回对应参数行")
    window._enter_preview_full_window()
    if preview._highlighted_module is not None or window._focused_module_id != "W1":
        raise ValueError("全窗口预览未隐藏模块高亮或丢失当前模块")
    window.page_spin.setValue(2)
    window._set_preview_panels(2)
    window.page_spin.setValue(1)
    window._set_preview_panels(1)
    if preview._highlighted_module is not None:
        raise ValueError("全窗口预览翻页后重新出现选中框")
    window._exit_preview_full_window()
    if preview._highlighted_module != "W1":
        raise ValueError("退出全窗口预览后未恢复模块高亮")

    # Erase previously saved values through the real parameter cells, then use the
    # very same project and exporters the user gets from Preview / Export.
    for row in (0, 1):
        table.item(row, COLUMN_INDEX["bolt_exposure_mm"]).setText("")
    QApplication.processEvents()
    cleared = window._collect_project()
    if any(a.bolt_exposure_mm is not None or a.bolt_length_mm is not None for a in cleared.anchors):
        raise ValueError("清空螺栓外露后出图项目中仍有数值")
    blank_drawing = DrawingGenerator(ReferenceLibrary(reference)).generate(cleared)
    for page in blank_drawing.pages:
        draw = page.modules[0].drawing
        if not draw.board_view.anchor_symbols or any("外露" in x.text for x in draw.board_view.leaders):
            raise ValueError("空外露时未保留锚固件本体或仍有外露引线")
    with TemporaryDirectory(prefix="refracdraft-blank-weld-") as directory:
        dxf = export_dxf(blank_drawing, Path(directory) / "blank.dxf", reference)
        pdf_path = export_pdf(blank_drawing, Path(directory) / "blank.pdf", dxf_path=dxf)
        with pymupdf.open(pdf_path) as pdf:
            if len(pdf) != 2 or not all(page.get_drawings() for page in pdf):
                raise ValueError("留空外露时无法导出两页矢量图")


def main() -> None:
    from multiprocessing import freeze_support
    from pathlib import Path

    freeze_support()
    smoke = "--smoke-test" in sys.argv
    if len(sys.argv) in (5, 6) and sys.argv[1] == "--apply-update":
        from refracdraft.ui.installer import run_installer
        raise SystemExit(run_installer(int(sys.argv[2]), sys.argv[3], sys.argv[4],
                                       ready=sys.argv[5] if len(sys.argv) == 6 else None))
    if len(sys.argv) == 3 and sys.argv[1] == "--recover-update":
        from refracdraft.ui.installer import run_installer
        raise SystemExit(run_installer(0, sys.argv[2], None))
    if len(sys.argv) == 4 and sys.argv[1] in ("--cleanup-update", "--cleanup-install"):
        from threading import Thread
        from refracdraft.updater import cleanup_update, cleanup_install
        cleanup = cleanup_install if sys.argv[1] == "--cleanup-install" else cleanup_update
        Thread(target=cleanup, args=tuple(sys.argv[2:]), daemon=True).start()
        sys.argv = sys.argv[:1]
    elif getattr(sys, "frozen", False) and not smoke:
        from threading import Thread
        from refracdraft.updater import cleanup_install
        Thread(target=cleanup_install, args=(str(Path(sys.executable).parent / ".refracdraft-update"),),
               daemon=True).start()
    from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QTimer, Qt
    from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QImage, QInputMethodEvent, QKeyEvent, QMouseEvent, QPainter, QPalette, QPixmap, QWheelEvent
    from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QStyle, QStyleOptionViewItem, QWidget

    trace = Path("RefracDraft-Standard-smoke-trace.txt")
    if smoke:
        trace.write_text("start\n", encoding="utf-8")
    app = QApplication([sys.argv[0]] if smoke else sys.argv)
    app.setOrganizationName("EventHorizon")
    app.setApplicationName("RefracDraft Standard")
    from refracdraft.ui.splash import startup_card
    dismiss_splash = startup_card(app) if not smoke else (lambda: None)
    def startup_phase(number):
        if not smoke:
            dismiss_splash.phase(number)
    startup_phase(1)

    from PySide6.QtTest import QTest
    from refracdraft.app import _check_rules, _smoke_test

    startup_phase(2)
    recovery = _check_rules("RefracDraft-Standard-smoke-error.txt" if smoke else None, before_dialog=dismiss_splash)
    startup_phase(3)

    from refracdraft.domain.models import Project
    from refracdraft.exporters.pdf import _find_pdf_font
    from refracdraft.importers.excel import import_project_xlsx
    from refracdraft.release import build_time_display
    from refracdraft.resources import resource_path
    from refracdraft.standard import ensure_standard_project
    from refracdraft.standard_sheet import COLUMN_SPECS, EQUAL_SEGMENTS
    from refracdraft.ui.about import AboutDialog
    from refracdraft.ui.board_face_dialog import BoardFaceDialog
    from refracdraft.ui.standard_window import COLUMN_INDEX, PROFILE_COLUMN, OperationProgress, StandardWindow

    approved_icon = resource_path("assets/RefracDraft-standard.webp")
    if approved_icon.is_file():
        from io import BytesIO
        from PIL import Image
        with Image.open(approved_icon) as source:
            image_bytes = BytesIO()
            source.convert("RGBA").resize((256, 256), Image.Resampling.LANCZOS).save(image_bytes, format="PNG")
        icon_pixmap = QPixmap()
        if not icon_pixmap.loadFromData(image_bytes.getvalue(), "PNG"):
            raise ValueError("无法加载模块加工图生成器图标")
        app.setWindowIcon(QIcon(icon_pixmap))
    else:
        app.setWindowIcon(QIcon(str(resource_path("assets/RefracDraft.png"))))
    app_font_path = resource_path("assets/fonts/SourceHanSansSC-Regular.otf")
    fallback_families = []
    if app_font_path.is_file():
        font_id = QFontDatabase.addApplicationFont(str(app_font_path))
        fallback_families = QFontDatabase.applicationFontFamilies(font_id)
    families = (
        ["Segoe UI Variable", "Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI"]
        if sys.platform == "win32" else []
    ) + fallback_families
    if families:
        font = QFont(app.font())
        font.setFamilies(families)
        app.setFont(font)
    startup_phase(4)
    window = StandardWindow()
    if recovery:
        window.setWindowTitle(window.windowTitle() + " · 本次使用默认规则")
        window._append_log("规则文件无效，本次使用默认规则。原文件保留，请修复并重启后复核图纸。", error=True)
    if smoke and os.environ.get("REFRACDRAFT_DPI_SMOKE") == "1":
        from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFrame, QPushButton
        import json
        errors = []
        metrics = []
        expected = float(os.environ.get("QT_SCALE_FACTOR", "1"))
        window.resize(1500, 900)
        window.show()
        app.processEvents()
        def inspect():
            dialog = app.activeModalWidget()
            try:
                if not isinstance(dialog, QDialog):
                    raise ValueError("Settings dialog did not open")
                mode = dialog.findChild(QComboBox, "appearanceMode")
                theme = dialog.findChild(QComboBox, "appearanceTheme")
                preview = dialog.findChild(QFrame, "appearancePreview")
                hint = dialog.findChild(QLabel, "advancedRulesHint")
                if dialog.findChild(QLabel, "advancedRulesWarning") is not None:
                    raise ValueError("高级设置仍显示常驻红色警告")
                edit = dialog.findChild(QPushButton, "editRulesButton")
                restore = dialog.findChild(QPushButton, "restoreRulesButton")
                buttons = dialog.findChild(QDialogButtonBox)
                if not all((mode, theme, preview, hint, edit, restore, buttons)):
                    raise ValueError("Missing settings controls")
                for appearance in ("light", "dark"):
                    mode.setCurrentIndex(mode.findData(appearance))
                    for index in range(theme.count()):
                        theme.setCurrentIndex(index)
                        dialog.resize(dialog.minimumSize())
                        dialog.layout().activate()
                        app.processEvents()
                        rows = (mode, theme, preview, hint, edit, buttons)
                        rects = [QRect(widget.mapTo(dialog, QPoint(0, 0)), widget.size()) for widget in rows]
                        for before, after in zip(rects, rects[1:]):
                            if before.bottom() >= after.top():
                                raise ValueError(f"Settings overlap: {appearance}/{theme.currentText()} {before} {after}")
                        for widget, rect in zip(rows, rects):
                            if not dialog.rect().contains(rect):
                                raise ValueError(f"Control outside dialog: {widget.objectName()}")
                            if widget.height() < widget.minimumSizeHint().height():
                                raise ValueError(f"Control too short: {widget.objectName()}")
                        if edit.geometry().intersects(restore.geometry()):
                            raise ValueError("Rule buttons overlap")
                        toolbar_metrics = _check_command_toolbar(window)
                        metrics.append({"mode": appearance, "theme": theme.currentText(),
                                        "dpi": dialog.logicalDpiX(), "dpr": dialog.devicePixelRatioF(),
                                        "width": dialog.width(), "height": dialog.height(),
                                        "toolbar": toolbar_metrics})
                if abs(dialog.devicePixelRatioF() - expected) > 0.05:
                    raise ValueError("Requested Qt scale was not applied")
                dialog.grab().save(f"appearance-{expected:g}x.png")
                window.main_toolbar.grab().save(f"appearance-toolbar-{expected:g}x.png")
            except Exception as exc:
                errors.append(str(exc))
            finally:
                if isinstance(dialog, QDialog):
                    dialog.reject()
        QTimer.singleShot(0, inspect)
        window._edit_appearance()
        Path(f"appearance-{expected:g}x.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
        if errors:
            Path("RefracDraft-Standard-smoke-error.txt").write_text("\n".join(errors), encoding="utf-8")
            return 1
        return 0
    if smoke:
        trace.write_text("window created\n", encoding="utf-8")
        try:
            expected_board = os.environ.get("REFRACDRAFT_EXPECTED_BOARD_PRESET")
            if expected_board and expected_board not in COLUMN_SPECS[COLUMN_INDEX["board_material"]].options:
                raise ValueError("便携版未读取 EXE 同目录 rules.toml 的夹板菜单")
            if window.windowIcon().pixmap(32, 32).isNull():
                raise ValueError("便携版缺少可加载的程序图标")
            progress = OperationProgress(window, "准备 PDF", 1, tracks_pdf=True)
            try:
                progress.advance("拆分页面")
                progress.advance("启动渲染")
                before_render = progress.bar.value()
                progress.update_pdf_pages(1, 2)
                halfway = progress.bar.value()
                progress.update_pdf_pages(2, 2)
                if not before_render < halfway < progress.bar.value() < progress.bar.maximum():
                    raise ValueError("PDF 进度条未随页数推进或在文件保存前已满")
                progress.finish("保存完成")
                if progress.bar.value() != progress.bar.maximum():
                    raise ValueError("PDF 保存完成后进度条未到达 100%")
            finally:
                progress.hide()
                progress.deleteLater()
            if (window.full_window_button.text() or window.full_window_button.icon().isNull()
                or not window.full_window_button.isEnabled()):
                raise ValueError("未生成图纸时，全窗口仍应显示可点击的无文字图标")
            window.full_window_button.click()
            if not window._full_window_active:
                raise ValueError("未生成图纸时全窗口按钮不能扩展")
            window.full_window_button.click()
            from tempfile import TemporaryDirectory
            from PySide6.QtCore import QSettings
            from PySide6.QtWidgets import QAbstractSpinBox, QCheckBox, QDialog, QDialogButtonBox
            if window.page_spin.buttonSymbols() != QAbstractSpinBox.ButtonSymbols.NoButtons:
                raise ValueError("页码输入框仍显示上下按钮")
            from refracdraft.ui.main_window import PageSpinBox
            from PySide6.QtTest import QTest
            from PySide6.QtCore import Qt
            from PySide6.QtWidgets import QLabel
            if any(label.text() == "页码" for label in window.page_controls.findChildren(QLabel)):
                raise ValueError("分页控件仍显示页码文字标签")
            pager = PageSpinBox()
            pager.setMinimum(1)
            pager.set_page_count(11)
            pager.setValue(1)
            if pager.text() != "1/11":
                raise ValueError("多页页码格式错误")
            pager.selectAll()
            QTest.keyClicks(pager, "11")
            QTest.keyClick(pager, Qt.Key.Key_Return)
            if pager.value() != 11 or pager.text() != "11/11":
                raise ValueError("页码手动输入跳转失败")
            pager.set_page_count(3)
            if pager.text() != "3/3":
                raise ValueError("总页数缩减后页码未同步")
            pager.set_page_count(1)
            if pager.text() != "1/1":
                raise ValueError("单页页码未重置")
            if window.parameter_table.verticalHeader().defaultAlignment() != Qt.AlignmentFlag.AlignCenter:
                raise ValueError("行号没有居中")
            from PySide6.QtWidgets import QPushButton
            if not window.output_project_button.property("primary") or window.preview_button.property("primary"):
                raise ValueError("预览和完整导出的按钮主次错误")
            if not window.preview_button.property("secondaryAccent"):
                raise ValueError("生成预览缺少次级背景")
            add = window.findChild(QPushButton, "addModuleButton")
            remove = window.findChild(QPushButton, "removeModuleButton")
            if add is None or not add.property("secondaryAccent") or remove is None or remove.property("semantic") != "softDanger":
                raise ValueError("模块增删按钮背景角色错误")
            for button in (window.output_dxf_button, window.output_pdf_button, window.output_project_button):
                if not button.icon().isNull():
                    raise ValueError("导出按钮应仅显示文字，不应显示图标")
            actions = [action.text() for action in window.main_toolbar.actions() if action.isVisible()]
            if actions[-2:] != ["设置", "关于"]:
                raise ValueError("设置按钮位置不正确")
            if window.caption_bar is not None:
                from refracdraft.ui.caption_bar import CAPTION_BUTTON_WIDTH, CAPTION_HEIGHT, resize_hit_test
                bar = window.caption_bar
                if bar.height() != CAPTION_HEIGHT or CAPTION_HEIGHT != 32 or CAPTION_BUTTON_WIDTH != 44:
                    raise ValueError("标题栏未采用参考图的 32×44 逻辑像素规格")
                if list(bar.buttons) != ["pin", "minimize", "maximize", "close"]:
                    raise ValueError("标题栏控制按钮顺序错误")
                if any(button.isWindow() or button.width() != CAPTION_BUTTON_WIDTH
                       or button.parentWidget() is not bar for button in bar.buttons.values()):
                    raise ValueError("标题栏按钮不在同一个窗口或宽度不一致")
                if window.stay_on_top_action.isVisible():
                    raise ValueError("工具栏仍有重复置顶入口")
                if [resize_hit_test(x, y, 800, 680, 5) for x, y in
                    ((1, 1), (799, 1), (1, 679), (799, 679), (400, 300))] != [13, 14, 16, 17, 0]:
                    raise ValueError("窗口边缘缩放命中测试错误")
            real_settings = window._settings
            real_print_filename = window._print_filename
            try:
                with TemporaryDirectory(prefix="refracdraft-title-settings-") as settings_dir:
                    settings_path = str(Path(settings_dir) / "settings.ini")
                    window._settings = QSettings(settings_path, QSettings.Format.IniFormat)

                    def accept_title():
                        dialog = app.activeModalWidget()
                        if isinstance(dialog, QDialog):
                            field = dialog.findChild(QLineEdit, "titleField_制图")
                            check = dialog.findChild(QCheckBox, "titlePrintFilenameCheck")
                            if field is not None and check is not None:
                                field.setText("记忆测试")
                                check.setChecked(True)
                                dialog.accept()
                            else:
                                dialog.reject()

                    QTimer.singleShot(0, accept_title)
                    window._edit_title_block()
                    if window._remembered_title_fields().get("制图") != "记忆测试":
                        raise ValueError("标题栏属性没有默认记忆")
                    window._settings = QSettings(settings_path, QSettings.Format.IniFormat)
                    if not window._settings.value("output/print_filename", False, type=bool) or not window._print_filename:
                        raise ValueError("标题栏文件名选项未保存")
                    window._saved_snapshot = window._project_snapshot()
                    window.new_project()
                    if window.project.metadata.title_block_fields.get("制图") != "记忆测试":
                        raise ValueError("新建项目未继承已记忆的标题栏属性")
            finally:
                window._settings = real_settings
                window._print_filename = real_print_filename
                window.project = Project()
                window._saved_snapshot = window._project_snapshot()
            # Exercise the export success dialog without launching a desktop app.
            from unittest.mock import patch
            from PySide6.QtWidgets import QMessageBox
            # Exercise advanced settings controls and cancellation in the actual frozen UI.
            captured = {}

            def inspect_advanced_settings():
                dialog = app.activeModalWidget()
                if isinstance(dialog, QDialog):
                    hint = dialog.findChild(QLabel, "advancedRulesHint")
                    edit = dialog.findChild(QPushButton, "editRulesButton")
                    restore = dialog.findChild(QPushButton, "restoreRulesButton")
                    captured["controls"] = bool(hint and edit and restore)
                    captured["warning_present"] = dialog.findChild(QLabel, "advancedRulesWarning") is not None
                    captured["hint"] = hint.text() if hint is not None else ""
                    if edit is not None and restore is not None:
                        captured["buttons"] = (edit.text(), restore.text())
                    dialog.reject()

            QTimer.singleShot(0, inspect_advanced_settings)
            window._edit_appearance()
            if not captured.get("controls") or captured.get("warning_present") or "重启" not in captured.get("hint", ""):
                raise ValueError("高级设置说明、规则操作或常驻警告状态异常")
            if captured.get("buttons") != ("编辑 rules.toml…", "恢复默认规则"):
                raise ValueError("高级设置操作文字异常")
            with patch("refracdraft.ui.standard_window.QMessageBox.warning", return_value=QMessageBox.StandardButton.Cancel):
                with patch("refracdraft.ui.standard_window.prepare_editable_rules") as edit:
                    window._edit_rules_file()
                    if edit.called:
                        raise ValueError("取消编辑规则后仍操作文件")
                with patch("refracdraft.ui.standard_window.restore_default_rules") as restore:
                    window._restore_rules_file()
                    if restore.called:
                        raise ValueError("取消恢复规则后仍操作文件")
            with TemporaryDirectory(prefix="refracdraft-export-prompt-") as prompt_dir:
                target_dir = Path(prompt_dir)
                targets = [(target_dir / "test.dxf", False),
                           (target_dir / "test.pdf", False), (target_dir, True)]
                for target, directory in targets:
                    if not directory:
                        target.touch()
                    for answer in (QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No):
                        def respond():
                            dialog = app.activeModalWidget()
                            if isinstance(dialog, QMessageBox):
                                dialog.button(answer).click()
                        with patch.object(window, "_open_export_target") as opener:
                            QTimer.singleShot(0, respond)
                            window._offer_open_export(target, directory=directory)
                            if answer == QMessageBox.StandardButton.Yes:
                                opener.assert_called_once_with(target, directory=directory)
                            else:
                                opener.assert_not_called()
            about = AboutDialog(window)
            about.show()
            app.processEvents()
            compact_height = about.height()
            if about.width() != 460 or about.minimumWidth() != 460 or about.maximumWidth() != 460:
                raise ValueError("关于窗口默认宽度不是 460 px")
            about.status.setText("发现新版本，正在下载更新包…")
            about.status.show()
            about.progress.show()
            app.processEvents()
            if about.width() != 460 or about.height() <= compact_height:
                raise ValueError("关于窗口未保持宽度并随更新状态展开")
            about.status.hide()
            about.progress.hide()
            app.processEvents()
            if about.width() != 460 or about.height() != compact_height:
                raise ValueError("关于窗口未恢复紧凑高度")
            about.hide()
            if not window.windowTitle().startswith("模块加工图生成器 · v") or "RefracDraft" in window.windowTitle():
                raise ValueError("主窗口标题仍包含英文产品名")
            title_label = about.findChild(QLabel, "aboutTitle")
            if title_label is None or title_label.text() != "模块加工图生成器":
                raise ValueError("关于窗口标题未中文化")
            from refracdraft.ui.components import ComponentsDialog
            if not isinstance(about.components, QPushButton) or about.components.text() != "组件与许可":
                raise ValueError("关于窗口缺少整行组件与许可按钮")
            if not isinstance(about.project_link, QPushButton) or about.project_link.text() != "项目主页":
                raise ValueError("关于窗口缺少项目主页按钮")
            if "https://github.com/EventHorizon-13" not in about.contributor_link.text():
                raise ValueError("关于窗口缺少主要贡献者个人主页链接")
            description = about.findChild(QLabel, "aboutDescription")
            if description is None or description.text() != "基于 Python 的参数化陶瓷纤维模块加工图生成器，采用 MIT 许可证发布。":
                raise ValueError("关于窗口简介仍含强制换行或旧文字")
            if title_label.font().weight() != QFont.Weight.DemiBold:
                raise ValueError("关于窗口标题字重异常")
            if len(about.info_separators) != 2 or not about.info_panel.isAncestorOf(about.components):
                raise ValueError("关于窗口信息面板布局异常")
            about_icon = about.findChild(QLabel, "aboutIcon")
            if about_icon is None or about_icon.width() != 64 or about_icon.height() != 64:
                raise ValueError("关于窗口图标尺寸异常")
            if about_icon.mapTo(about, about_icon.rect().topRight()).x() >= title_label.mapTo(about, title_label.rect().topLeft()).x():
                raise ValueError("关于窗口图标未置于标题左侧")
            if not about.components_arrow.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents):
                raise ValueError("组件与许可右侧箭头拦截鼠标事件")
            about.show()
            app.processEvents()
            with patch.object(about, "_show_components") as open_components:
                for x in (3, about.components.width() // 2, about.components.width() - 3):
                    QTest.mouseClick(about.components, Qt.MouseButton.LeftButton,
                                     pos=QPoint(x, about.components.height() // 2))
                about.components.setFocus()
                QTest.keyClick(about.components, Qt.Key.Key_Space)
                if open_components.call_count != 4:
                    raise ValueError("组件与许可未支持整行点击或键盘操作")
            about.hide()
            components = ComponentsDialog(about)
            if components.windowTitle() != "组件与许可" or components.components.count() < 3:
                raise ValueError("组件与许可独立页面缺少组件")
            license_body = components.details.toPlainText()
            if "中文许可说明" not in license_body or "MIT License" not in license_body or "仅供理解" not in license_body:
                raise ValueError("组件与许可缺少中文说明或许可原文")
            if license_body.index("中文许可说明") >= license_body.index("许可原文"):
                raise ValueError("中文许可说明未排列在原文之前")
            for index, record in enumerate(components.records):
                if record["name"] == "SHX PDF 渲染组件":
                    components.components.setCurrentRow(index)
                    shx_body = components.details.toPlainText()
                    if not all(term in shx_body for term in ("MLightCAD", "0BSD", "Node.js", "中文许可说明", "许可原文")):
                        raise ValueError("SHX PDF 渲染组件缺少中文许可说明")
                    if "未识别出可安全概述" in shx_body:
                        raise ValueError("SHX PDF 渲染组件仍使用未知许可提示")
                    components.components.setCurrentRow(0)
                    break
            else:
                if getattr(sys, "frozen", False):
                    raise ValueError("正式版缺少 SHX PDF 渲染组件许可记录")
            if components.component_title.text() != "模块加工图生成器":
                raise ValueError("组件详情未显示独立软件标题")
            if components.component_title.font().pointSizeF() <= components.details.font().pointSizeF():
                raise ValueError("组件详情标题字号未突出")
            from refracdraft.ui.fluent import THEME_ACCENTS
            from PySide6.QtGui import QPalette
            saved_appearance = (window._appearance_mode, window._appearance_theme)
            try:
                for mode in ("light", "dark"):
                    for theme in THEME_ACCENTS:
                        window._appearance_mode, window._appearance_theme = mode, theme
                        window._refresh_theme()
                        canonical = window._theme_palette
                        if window.styleSheet():
                            for view in (components.components, components.details):
                                if view.viewport().palette().base().color() != canonical.base().color():
                                    raise ValueError(f"组件页面背景未跟随主题：{theme}/{mode}")
                                if view.viewport().palette().text().color() != canonical.text().color():
                                    raise ValueError(f"组件页面文字未跟随主题：{theme}/{mode}")
                            for selector in ("QListWidget#componentRows", "QTextEdit#componentDetails"):
                                if selector not in components.styleSheet():
                                    raise ValueError("组件页面缺少明确主题样式")
            finally:
                window._appearance_mode, window._appearance_theme = saved_appearance
                window._refresh_theme()
            if getattr(sys, "frozen", False) and not resource_path("assets/components.json").is_file():
                raise ValueError("组件实际构建元数据未打包")
            components.deleteLater()
            from refracdraft.updater import can_install
            if getattr(sys, "frozen", False) and not can_install():
                raise ValueError("Windows 便携包未启用程序内更新")
            if hasattr(about, "release_notes") or not about.status.isHidden():
                raise ValueError("关于窗口仍保留更新日志或空白状态区")
            if about.download.text() != "下载并更新" or not about.progress.isHidden():
                raise ValueError("程序内更新控件初始化异常")
            expected_version = os.environ.get("REFRACDRAFT_EXPECTED_VERSION")
            version_label = about.findChild(QLabel, "versionLabel")
            if expected_version and (version_label is None or f"版本 {expected_version} " not in version_label.text()):
                raise ValueError("关于窗口没有显示本次构建的版本号")
            build_time = build_time_display()
            build_label = about.findChild(QLabel, "buildTimeLabel")
            if not build_time or build_label is None or build_time not in build_label.text():
                raise ValueError("关于窗口未显示便携版的编译时间")
            about.deleteLater()
            app.sendPostedEvents(about, QEvent.Type.DeferredDelete)
            if _find_pdf_font() != resource_path("assets/fonts/SourceHanSerifSC-Regular.otf"):
                raise ValueError("缺省 PDF 字体未使用随包思源宋体")
            example_excel = import_project_xlsx(resource_path("examples/standard_example_6_modules.xlsx"))
            if len(example_excel.modules) != 6:
                raise ValueError("随包标准版 Excel 示例无法导入六个模块")
            sample = Project.model_validate_json(
                resource_path("examples/b2_positive_tap.json").read_text(encoding="utf-8")
            )
            ensure_standard_project(sample)
            trace.write_text("sample loaded\n", encoding="utf-8")
            window.project = sample
            window._populate_tables()
            window.generate()
            if window._preview_pdf is None:
                raise ValueError("标准版未生成与导出同源的 PDF 预览")
            if not window.page_controls.isHidden():
                raise ValueError("单页预览仍显示分页控件")
            window.resize(1500, 900)
            window.show()
            app.processEvents()
            _check_command_toolbar(window)
            if window._uses_native_topmost():
                import ctypes
                from ctypes import wintypes
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                style = user32.GetWindowLongW
                style.argtypes = (wintypes.HWND, ctypes.c_int)
                style.restype = ctypes.c_long
                hwnd = int(window.winId())
                geometry = window.geometry()
                for enabled in (True, False):
                    window.stay_on_top_action.setChecked(enabled)
                    if (bool(style(hwnd, -20) & 8) != enabled or not window.isVisible()
                        or int(window.winId()) != hwnd or window.geometry() != geometry):
                        raise ValueError("Windows 置顶切换改变窗口句柄、可见状态或位置")
            else:
                from unittest.mock import patch
                with patch.object(window, "_uses_native_topmost", return_value=True), patch(
                    "refracdraft.ui.win_topmost.set_topmost"
                ) as native, patch.object(window, "setWindowFlag") as qt_flag:
                    for enabled in (True, False):
                        window.stay_on_top_action.setChecked(enabled)
                        native.assert_called_with(int(window.winId()), enabled)
                    qt_flag.assert_not_called()
            if window.caption_bar is not None:
                bar = window.caption_bar
                from unittest.mock import patch
                with patch.object(window, "_uses_native_topmost", return_value=True), patch(
                    "refracdraft.ui.win_topmost.set_topmost"
                ):
                    original_pin = window.stay_on_top_action.isChecked()
                    bar.buttons["pin"].click()
                    if window.stay_on_top_action.isChecked() == original_pin:
                        raise ValueError("标题栏置顶按钮未切换")
                    bar.buttons["pin"].click()
                    if bar.buttons["pin"].isChecked() != original_pin:
                        raise ValueError("置顶图标状态未同步")
                bar.buttons["maximize"].click()
                app.processEvents()
                if not window.isMaximized():
                    raise ValueError("标题栏最大化失败")
                bar.buttons["maximize"].click()
                app.processEvents()
                if window.isMaximized():
                    raise ValueError("标题栏还原失败")
            if not window.task_log.isReadOnly() or "图纸已生成" not in window.task_log.toPlainText():
                raise ValueError("运行日志未记录预览生成结果")
            window._append_log("测试警告", warning=True)
            if "[警告] 测试警告" not in window.task_log.toPlainText():
                raise ValueError("运行日志未正确记录警告")
            window._append_log("测试错误", error=True)
            if "[错误] 测试错误" not in window.task_log.toPlainText():
                raise ValueError("运行日志未记录错误")
            _smoke_test_log_timestamp_alignment(window)
            window.activateWindow()
            app.processEvents()
            if any(action.text() in ("预览", "生成预览") for action in window.main_toolbar.actions()):
                raise ValueError("主命令栏仍有重复的预览按钮")
            if window.preview_hint.isVisible():
                raise ValueError("生成后预览空白提示未隐藏")
            normal_size = window.size()
            window.full_window_button.click()
            app.processEvents()
            if (not window._full_window_active or not window.parameter_panel.isHidden()
                or not window.output_panel.isHidden() or not window.main_toolbar.isHidden()
                or window.isFullScreen() or window.size() != normal_size):
                raise ValueError("全窗口预览未在保留窗口大小的同时收起编辑面板")
            QTest.keyClick(window.preview, Qt.Key.Key_Escape)
            app.processEvents()
            if (window._full_window_active or window.parameter_panel.isHidden()
                or window.output_panel.isHidden() or window.main_toolbar.isHidden()
                or window.size() != normal_size):
                raise ValueError("Esc 未还原预览窗口布局")
            for _attempt in range(300):
                if 1 in window._preview_images or window._preview_workers_failed:
                    break
                QTest.qWait(50)
            if 1 not in window._preview_images:
                raise ValueError("后台进程未生成第一页 PDF 预览")
            window.resize(1280, 760)
            app.processEvents()
            window.grab().save("RefracDraft-Standard-ui.png")
            trace.write_text("editor populated\n", encoding="utf-8")
            if len(window.rows) != 1:
                raise ValueError("B2 示例未生成单个模块行")
            row = window.rows[0]
            table = window.parameter_table
            if not table.property("systemContrast"):
                for key in ("length_mm", "module_id", "taper_enabled"):
                    column = COLUMN_INDEX[key]
                    image = QImage(96, 28, QImage.Format.Format_RGB32)
                    image.fill(Qt.GlobalColor.magenta)
                    option = QStyleOptionViewItem()
                    option.initFrom(table)
                    option.rect = QRect(0, 0, 96, 28)
                    option.palette = table.palette()
                    option.widget = table
                    option.state |= QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_HasFocus
                    painter = QPainter(image)
                    try:
                        table.itemDelegate().paint(painter, option, table.model().index(row, column))
                    finally:
                        painter.end()
                    if image.pixelColor(1, 1) != table.palette().highlight().color():
                        raise ValueError(f"{key} 选中背景不是统一的平面色")
                    if image.pixelColor(0, 0) != table.palette().accent().color():
                        raise ValueError(f"{key} 选中边框不是统一的直角强调色")
            # Paper layout has a taller workspace and a dedicated preview toolbar.
            window.resize(800, 680)
            app.processEvents()
            if window.size().width() > 800 or window.size().height() > 680:
                raise ValueError(f"紧凑窗口未能缩小至 800 × 680：{window.size()}")
            for control in (
                window.browse_directory_button, window.open_directory_button,
                window.output_dxf_button, window.output_pdf_button, window.output_project_button,
                window.preview_button, window.full_window_button,
            ):
                if not control.isVisible() or not control.parentWidget().rect().contains(control.geometry()):
                    raise ValueError(f"紧凑窗口中的命令被裁切：{control.accessibleName() or control.text()}")
            log = window.task_log
            log_top = log.mapTo(window.output_panel, QPoint()).y()
            export_top = window.output_dxf_button.mapTo(window.output_panel, QPoint()).y()
            if (not log.isVisible() or log.height() < 48 or log_top + log.height() > export_top):
                raise ValueError(f"任务日志布局异常：visible={log.isVisible()}, "
                                 f"height={log.height()}, top={log_top}, export_top={export_top}")
            if window.output_dxf_button.y() != window.output_pdf_button.y():
                raise ValueError("DXF 和 PDF 导出按钮未并排")
            preview_top = window.preview.mapTo(window.preview_canvas, QPoint())
            command_top = window.preview_button.mapTo(window.preview_canvas, QPoint())
            if (command_top.y() + window.preview_button.height() > preview_top.y()
                or command_top.x() < preview_top.x()):
                raise ValueError("独立预览工具栏遮挡图纸视口")
            if window.preview.height() <= 0 or window.preview.width() <= 0:
                raise ValueError("图纸视口没有可用空间")
            from refracdraft.ui.win_appearance import colorref, apply_titlebar
            from unittest.mock import patch
            if colorref("#F9F5EE") != 0xEEF5F9 or colorref("#13110F") != 0x0F1113:
                raise ValueError("Windows 标题栏颜色转换错误")
            for mode, dark, bg, fg in (
                ("light", 0, 0xEEF5F9, 0x0F1113),
                ("dark", 1, 0x0F1113, 0xE9EDEF),
            ):
                from refracdraft.ui.fluent import editor_theme
                caption_palette, caption_style = editor_theme(app.palette(), mode=mode)
                with patch("refracdraft.ui.win_appearance._set_attribute", return_value=True) as set_attr:
                    apply_titlebar(123, caption_palette)
                    set_attr.assert_any_call(123, 20, dark)
                    set_attr.assert_any_call(123, 35, bg)
                    set_attr.assert_any_call(123, 36, fg)
                if "QComboBox::drop-down" not in caption_style or "QComboBox::down-arrow" not in caption_style:
                    raise ValueError("下拉框未使用扁平箭头")
                from refracdraft.resources import resource_path
                for suffix in ("", "-disabled"):
                    if not resource_path(f"assets/ui/chevron-{mode}{suffix}.svg").is_file():
                        raise ValueError("下拉箭头资源未打包")
            system_palette = app.palette()
            original_appearance = (window._appearance_mode, window._appearance_theme)
            if window.styleSheet():
                try:
                    from refracdraft.ui.fluent import THEME_ACCENTS, PIGMENT_RAMPS, pigment_surfaces
                    for appearance_mode in ("light", "dark"):
                        for appearance_theme, tokens in THEME_ACCENTS.items():
                            window._appearance_mode = appearance_mode
                            window._appearance_theme = appearance_theme
                            window._refresh_theme()
                            dark = appearance_mode == "dark"
                            fluent = appearance_theme == "fluent"
                            expected_base = ("#282828" if dark else "#ffffff") if fluent else ("#1E1C19" if dark else "#EFEDE9")
                            tinted = pigment_surfaces(appearance_theme, dark) if appearance_theme in PIGMENT_RAMPS else None
                            if tinted:
                                expected_base = tinted["surface"]
                                if window.preview.backgroundBrush().color() != QColor(tinted["workspace"]):
                                    raise ValueError("主题预览底板未同步")
                                if f'background: {tinted["header"]}' not in window.styleSheet():
                                    raise ValueError("主题表头未同步")
                            if table.palette().base().color() != QColor(expected_base):
                                raise ValueError(f"主题底板不一致：{appearance_theme}/{appearance_mode}")
                            expected_accent = tokens[4 if appearance_mode == "dark" else 0]
                            if f"background: {expected_accent}" not in window.styleSheet():
                                raise ValueError(f"主题强调背景未应用：{appearance_theme}/{appearance_mode}")
                            from refracdraft.ui.fluent import checkbox_colors, contrast_ratio
                            from refracdraft.ui.fluent import editor_theme
                            canonical_palette, _ = editor_theme(app.palette(), mode=appearance_mode, theme=appearance_theme)
                            check_fill, check_ink = checkbox_colors(canonical_palette, appearance_theme)
                            if table.property("checkFill") != check_fill or table.property("checkInk") != check_ink:
                                raise ValueError(f"参数表对勾主题颜色未同步：{appearance_theme}/{appearance_mode}，"
                                                 f"实际 {table.property('checkFill')}/{table.property('checkInk')}，"
                                                 f"预期 {check_fill}/{check_ink}")
                            if contrast_ratio(check_fill, check_ink) < 4.5:
                                raise ValueError("对勾颜色对比度不足")
                            if f"background: {check_fill}; border-color: {check_fill}; image:" not in window.styleSheet():
                                raise ValueError("普通复选框未使用主题色")
                            from PySide6.QtCore import QRect
                            from PySide6.QtGui import QImage, QPainter
                            from PySide6.QtWidgets import QStyleOptionViewItem, QStyle
                            check_col = COLUMN_INDEX["board_exists"]
                            check_item = table.item(0, check_col)
                            saved_check = check_item.checkState()
                            try:
                                check_item.setCheckState(Qt.CheckState.Checked)
                                check_opt = QStyleOptionViewItem()
                                check_opt.initFrom(table)
                                check_opt.rect = QRect(0, 0, 64, 28)
                                check_opt.palette = canonical_palette
                                check_opt.state = QStyle.StateFlag.State_Enabled
                                check_image = QImage(64, 28, QImage.Format.Format_RGB32)
                                check_image.fill(canonical_palette.base().color())
                                check_painter = QPainter(check_image)
                                try:
                                    table.itemDelegate().paint(check_painter, check_opt, table.model().index(0, check_col))
                                finally:
                                    check_painter.end()
                                if check_image.pixelColor(27, 9) != QColor(check_fill):
                                    raise ValueError(f"参数表复选框实际绘制色不正确：{appearance_theme}/{appearance_mode}")
                            finally:
                                check_item.setCheckState(saved_check)
                            if window.caption_bar is not None:
                                from refracdraft.ui.caption_bar import CAPTION_GLYPH_BOUNDS
                                bar = window.caption_bar
                                expected_bg = QColor(("#202020" if dark else "#f3f3f3") if fluent else ("#13110F" if dark else "#F9F5EE"))
                                if tinted:
                                    expected_bg = QColor(tinted["window"])
                                expected_fg = QColor(("#f5f5f5" if dark else "#1b1b1b") if fluent else ("#EFEDE9" if dark else "#13110F"))
                                if bar.colors.background != expected_bg or bar.colors.foreground != expected_fg:
                                    raise ValueError(f"标题栏主题色未同步：{appearance_theme}/{appearance_mode}")
                                title_image = bar.title.grab().toImage()
                                if title_image.pixelColor(0, 0) != expected_bg:
                                    raise ValueError("标题栏文字区域底色不一致")
                                pin = bar.buttons["pin"]
                                pin.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, False)
                                pin.clearFocus()
                                was_checked = pin.isChecked()
                                try:
                                    images = []
                                    for checked in (False, True):
                                        pin.setChecked(checked)
                                        rendered = pin.grab().toImage().scaled(pin.width(), pin.height())
                                        w, h = rendered.width(), rendered.height()
                                        for x, y in ((1, h//2), (w-2, h//2), (w//2, 1), (w//2, h-2)):
                                            if rendered.pixelColor(x, y) != expected_bg:
                                                raise ValueError("置顶色块未保留四边留白")
                                        tile_color = bar.colors.pin_tile if checked else expected_bg
                                        for x, y in ((7, h//2), (w-8, h//2), (w//2, 6), (w//2, h-7)):
                                            if rendered.pixelColor(x, y) != tile_color:
                                                raise ValueError("置顶圆角色块未正确绘制")
                                        if checked and rendered.pixelColor(4, 4) != expected_bg:
                                            raise ValueError("置顶色块缺少圆角")
                                        images.append(rendered)
                                    from refracdraft.ui.fluent import pin_accent, contrast_ratio
                                    if not 1.03 <= contrast_ratio(bar.colors.pin_tile, expected_bg) <= 1.35:
                                        raise ValueError(f"置顶衬底不够轻盈：{appearance_theme}/{appearance_mode}")
                                    if contrast_ratio(bar.colors.pin_ink, bar.colors.pin_tile) < 4.5:
                                        raise ValueError("置顶图标与衬底对比度不足")
                                    wanted = QColor(pin_accent(appearance_theme, dark))
                                    if contrast_ratio(wanted, expected_bg) >= 4.5 and contrast_ratio(wanted, bar.colors.pin_tile) >= 4.5 and bar.colors.pin_ink != wanted:
                                        raise ValueError("置顶图标颜色未匹配主题")
                                    if images[0] == images[1]:
                                        raise ValueError("置顶图标未随状态变色")
                                finally:
                                    pin.setChecked(was_checked)
                                for kind, button in bar.buttons.items():
                                    # Inspect actual rendering even if the OS palette differs.
                                    button.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, False)
                                    button.clearFocus()
                                    image = images[0] if kind == "pin" else button.grab().toImage().scaled(button.width(), button.height())
                                    bg = bar.colors.selected if button.isChecked() and kind != "pin" else expected_bg
                                    if image.pixelColor(1, 1) != bg or image.pixelColor(image.width()-2, 1) != bg:
                                        raise ValueError(f"{kind} 标题栏按钮背景不一致")
                                    points = []
                                    for y in range(5, image.height()-5):
                                        for x in range(5, image.width()-5):
                                            c = image.pixelColor(x, y)
                                            if max(abs(c.red()-bg.red()), abs(c.green()-bg.green()), abs(c.blue()-bg.blue())) > 45:
                                                points.append((x,y))
                                    if not points:
                                        raise ValueError(f"{kind} 标题栏图标不可见")
                                    width = max(x for x,y in points) - min(x for x,y in points) + 1
                                    target_width, target_height = CAPTION_GLYPH_BOUNDS[kind]
                                    height = max(y for x,y in points) - min(y for x,y in points) + 1
                                    if not target_width - 2 <= width <= target_width + 2:
                                        raise ValueError(f"{kind} 标题栏图标宽度异常：{width}")
                                    if not max(1, target_height - 2) <= height <= target_height + 2:
                                        raise ValueError(f"{kind} 标题栏图标高度异常：{height}")
                    window._appearance_mode = "system"
                    window._appearance_theme = "paper"
                    window._refresh_theme()
                    dark_palette = QPalette(system_palette)
                    dark_palette.setColor(QPalette.ColorRole.Window, QColor("#202020"))
                    app.setPalette(dark_palette)
                    QTest.qWait(30)
                    if table.palette().base().color().lightness() >= 128 or table.palette().text().color().lightness() < 128:
                        raise ValueError("深色主题未应用于参数表底色和文字")
                    if window.preview.backgroundBrush().color().lightness() >= 128:
                        raise ValueError("深色主题未应用于预览底板")
                finally:
                    app.setPalette(system_palette)
                    window._appearance_mode, window._appearance_theme = original_appearance
                    window._refresh_theme()
                    QTest.qWait(30)
            window.resize(900, 700)
            app.processEvents()
            scroll_bar = table.horizontalScrollBar()
            position = table.viewport().rect().center()
            scroll_bar.setValue(0)
            QApplication.sendEvent(table.viewport(), QWheelEvent(
                QPointF(position), QPointF(table.viewport().mapToGlobal(position)),
                QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.ShiftModifier, Qt.ScrollPhase.NoScrollPhase, False,
            ))
            if scroll_bar.value() <= 0:
                raise ValueError("Shift+滚轮未横向滚动参数表")
            from PySide6.QtWidgets import QAbstractItemView
            if table.horizontalScrollMode() != QAbstractItemView.ScrollMode.ScrollPerPixel:
                raise ValueError("参数表横向滚动不是像素模式")
            scroll_bar.setValue(0)
            if scroll_bar.maximum() < 16:
                raise ValueError("横向滚动验证的视口范围不足")
            first_before = table.horizontalHeader().sectionViewportPosition(0)
            scroll_bar.setValue(1)
            if table.horizontalHeader().sectionViewportPosition(0) != first_before - 1:
                raise ValueError("横向滚动条不能逐像素移动")
            scroll_bar.setValue(0)
            for pixel_delta, modifier, expected in (
                (QPoint(-7, 0), Qt.KeyboardModifier.NoModifier, 7),
                (QPoint(0, -9), Qt.KeyboardModifier.ShiftModifier, 9),
            ):
                before = scroll_bar.value()
                QApplication.sendEvent(table.viewport(), QWheelEvent(
                    QPointF(position), QPointF(table.viewport().mapToGlobal(position)),
                    pixel_delta, QPoint(), Qt.MouseButton.NoButton, modifier,
                    Qt.ScrollPhase.ScrollUpdate, False,
                ))
                if scroll_bar.value() != before + expected:
                    raise ValueError("触控板横向滚动未按原始像素距离移动")
            scroll_bar.setValue(scroll_bar.maximum())
            if table.horizontalHeader().length() - table.horizontalHeader().offset() > table.viewport().width():
                raise ValueError("参数表无法滚动至最右侧")
            scroll_bar.setValue(0)
            window.resize(normal_size)
            app.processEvents()
            for toggle, fields in (
                ("taper_enabled", ("big_head_mm", "small_head_mm", "taper_type")),
                ("board_exists", ("board_material", "show_upper_board", "show_lower_board")),
            ):
                checkbox = table.item(row, COLUMN_INDEX[toggle])
                original_state = checkbox.checkState()
                columns = [COLUMN_INDEX[field] for field in fields]
                checkbox.setCheckState(Qt.CheckState.Unchecked)
                if not all(table.isColumnHidden(column) for column in columns):
                    raise ValueError(f"{toggle} 未勾选时仍显示附加列")
                checkbox.setCheckState(Qt.CheckState.Checked)
                if any(table.isColumnHidden(column) for column in columns):
                    raise ValueError(f"{toggle} 勾选后没有恢复附加列")
                checkbox.setCheckState(original_state)
            if window._cell_text(row, "module_id") != "B2":
                raise ValueError("模块编号未载入")
            if (
                window._cell_text(row, "length_mm") != "300"
                or window._cell_text(row, "thickness_mm") != "230"
            ):
                raise ValueError("长度或厚度未按 B2 示例载入")
            if (
                not window._cell_bool(row, "taper_enabled")
                or window._cell_text(row, "big_head_mm") != "289"
                or window._cell_text(row, "taper_type") != "侧敲"
            ):
                raise ValueError("大小头参数未按 B2 示例载入")
            if not window._cell_bool(row, "anchor_enabled"):
                raise ValueError("锚固件参数未按 B2 示例载入")
            position_column = COLUMN_INDEX["anchor_position_mm"]
            position_item = table.item(row, position_column)
            saved_position = position_item.text()
            position_item.setText(EQUAL_SEGMENTS)
            display = QStyleOptionViewItem()
            table.itemDelegate().initStyleOption(display, table.model().index(row, position_column))
            if not display.text or not float(display.text) > 0 or position_item.text() != EQUAL_SEGMENTS:
                raise ValueError("均分应保留计算模式，但位置单元格只显示数值")
            position_item.setText(saved_position)
            if (
                window._cell_text(row, "material") != "1430"
                or window._cell_text(row, "production_quantity") != "26"
            ):
                raise ValueError("模块材质或数量未按 B2 示例载入")
            if window._cell_text(row, "board_material") != "9厘":
                raise ValueError("夹板类型未按 B2 示例载入")
            if (
                window._cell_text(row, "anchor_material") != "310"
                or window._cell_text(row, "thread_spec") != "M10"
                or window._cell_text(row, "pin_diameter_mm") != "8"
                or window._cell_text(row, "hose_spec") != "32"
            ):
                raise ValueError("锚固件材质、螺栓、插针或胶管未按 B2 示例载入")
            from PySide6.QtGui import QFontMetrics
            from refracdraft.ui.standard_window import _cell_text_rect, _preset_button_rect
            for key, samples in (("anchor_material", ("201", "304", "309", "310")),
                                 ("thread_spec", ("M8", "M10")), ("pin_diameter_mm", ("5", "6", "8")),
                                 ("hose_spec", ("25", "32"))):
                column = COLUMN_INDEX[key]
                cell_rect = QRect(0, 0, table.columnWidth(column) - 1, 28)
                text_rect = _cell_text_rect(cell_rect, True)
                if text_rect.right() >= _preset_button_rect(cell_rect).left():
                    raise ValueError(f"{key} 的文字与下拉箭头重叠")
                for italic in (False, True):
                    font = QFont(table.font())
                    font.setItalic(italic)
                    metrics = QFontMetrics(font)
                    for value in samples:
                        if metrics.horizontalAdvance(value) > text_rect.width():
                            raise ValueError(f"{key} 的预设值 {value} 显示不完整")
            if table.item(row, COLUMN_INDEX["anchor_enabled"]).text():
                raise ValueError("锚固件复选框仍显示是/否文字")
            headers = [table.horizontalHeaderItem(i).text() for i in range(table.columnCount())]
            if headers[COLUMN_INDEX["anchor_length_mm"]] != "插针长度":
                raise ValueError("参数表未显示简化后的插针长度表头")
            if not {"夹板", "上板图", "下板图"} <= set(headers):
                raise ValueError("参数表未区分夹板与上下板图")
            if any("(" in label or "mm" in label.lower() for label in headers):
                raise ValueError("参数表头仍包含单位")
            if COLUMN_INDEX["density_kg_m3"] > COLUMN_INDEX["production_quantity"]:
                raise ValueError("容重列未放到前面")
            if not (
                window._filename_stem().startswith("模块加工图_")
                and window._filename_stem().endswith("_")
            ):
                raise ValueError("默认文件名规则不正确")
            roundtrip = window._collect_project()
            module = roundtrip.modules[0]
            if module.front_width_mm != 300 or module.board_face_height_mm != 230:
                raise ValueError("单行参数未正确映射到模块尺寸")
            if module.front_left_height_mm != 289 or module.front_right_height_mm != 220:
                raise ValueError("大小头尺寸映射错误")
            if module.source_note != "侧敲":
                raise ValueError("缺少侧敲自动备注")
            if module.material != "1430材质" or module.production_quantity != 26:
                raise ValueError("模块材质或数量映射错误")
            if roundtrip.boards[0].material != "9厘夹板":
                raise ValueError("夹板类型映射错误")
            if (
                roundtrip.anchors[0].material != "310"
                or roundtrip.anchors[0].thread_spec != "M10"
                or roundtrip.anchors[0].diameter_mm != 8
                or roundtrip.anchors[0].hose_spec != "32胶管"
            ):
                raise ValueError("锚固件明细参数映射错误")
            trace.write_text("row mapping passed\n", encoding="utf-8")
            from refracdraft.drawing.generator import DrawingGenerator
            from refracdraft.drawing.layout import view_placement
            from refracdraft.reference.library import ReferenceLibrary

            generator = DrawingGenerator(ReferenceLibrary(window.reference_dxf))
            generator.generate(roundtrip)
            upper_check = table.item(row, COLUMN_INDEX["show_upper_board"])
            upper_check.setCheckState(Qt.CheckState.Checked)
            split = window._collect_project()
            plates = generator.build_module(split, split.modules[0])
            if not split.boards[0].show_upper_board or plates.upper_board_view is None:
                raise ValueError("上夹板勾选未保存或未单独绘制上夹板")
            if plates.lower_board_view is not None or plates.board_view.label != "夹板面":
                raise ValueError("上夹板勾选影响了下夹板或夹板面总图")
            table.item(row, COLUMN_INDEX["show_lower_board"]).setCheckState(Qt.CheckState.Checked)
            both = window._collect_project()
            plates = generator.build_module(both, both.modules[0])
            if not both.boards[0].show_lower_board or plates.lower_board_view is None:
                raise ValueError("下夹板未单独出图")
            placement = view_placement(plates)
            (upper_x, upper_y), (lower_x, lower_y) = placement.board_detail_origins
            if upper_x != lower_x or upper_y != placement.top_y - placement.board_y or lower_y != 0:
                raise ValueError("四视图没有按两行两列布置")
            window.undo()
            window.undo()
            if window._collect_project().boards[0].show_upper_board:
                raise ValueError("撤销上夹板勾选后状态仍启用")
            trace.write_text("mapped drawing passed\n", encoding="utf-8")

            length_cell = table.item(row, COLUMN_INDEX["length_mm"])
            length_cell.setText("301")
            window.undo()
            if window._cell_text(row, "length_mm") != "300":
                raise ValueError("Ctrl+Z 撤销未恢复参数")
            window.redo()
            if window._cell_text(row, "length_mm") != "301":
                raise ValueError("Ctrl+Y 重做未恢复参数")
            table.item(row, COLUMN_INDEX["length_mm"]).setText("300")
            trace.write_text("undo/redo passed\n", encoding="utf-8")

            profile_button = table.cellWidget(row, PROFILE_COLUMN)
            if (table.horizontalHeaderItem(PROFILE_COLUMN).text() != "异形"
                or profile_button is None or profile_button.text() != "非异形"):
                raise ValueError("异形列未正确显示普通模块")
            dialog_errors = []

            def edit_board_profile():
                dialog = app.activeModalWidget()
                try:
                    if not isinstance(dialog, BoardFaceDialog):
                        raise ValueError("异形模块按钮未打开编辑窗口")
                    cut = dialog.cuts[0]
                    initial_outline = dialog.preview.outline
                    cut.kind.setCurrentIndex(3)
                    cut.dimensions["a"].setText("0")
                    if not dialog.confirm.isEnabled() or dialog.profile.features[0].a != 0:
                        raise ValueError("斜切台阶未从弹窗读取 a=0")
                    point, scale = dialog.preview._transform()
                    zero, *remaining = dialog.preview.dimension_layout(point, scale)
                    if zero[0] != "a" or zero[1] != zero[2] or [entry[0] for entry in remaining] != ["b", "c"]:
                        raise ValueError("斜切台阶预览没有标出 a=0 所在的角点")
                    cut.kind.setCurrentIndex(2)
                    cut.dimensions["a"].setText("80")
                    cut.dimensions["b"].setText("60")
                    if not dialog.confirm.isEnabled() or dialog.profile.features[0].b != 60:
                        raise ValueError("斜切角未从弹窗读取 a、b")
                    for letter, dim in dialog.preview.dimensions:
                        start, end = (QPointF(x, -y) for x, y in (dim.start, dim.end))
                        first, last = dialog.preview.dimension_endpoints(dim, start, end, 1.0)
                        if (first.y() != last.y() if letter == "a" else first.x() != last.x()):
                            raise ValueError("斜切角预览未把 a、b 分别画成水平和竖向尺寸")
                    cut.kind.setCurrentIndex(1)
                    cut.dimensions["a"].setText("80")
                    cut.dimensions["d"].setText("-20")
                    cut.depth.setText("75")
                    cut.start.setCurrentText("上夹板")
                    cut.rotate.click()
                    cut.mirror.click()
                    if not dialog.confirm.isEnabled() or dialog.preview.outline == initial_outline:
                        raise ValueError("异形夹板面示意图未随切口参数改变")
                    point, scale = dialog.preview._transform()
                    labels = list(dialog.preview.dimension_layout(point, scale))
                    if [entry[0] for entry in labels] != list("abcd") or any(
                        entry[-1].intersects(other[-1]) for i, entry in enumerate(labels) for other in labels[i + 1:]
                    ):
                        raise ValueError("异形窗口的 a、b、c、d 缺失或互相重叠")
                    for tab, start in ((1, "背面"), (2, "右端")):
                        dialog.faces.setCurrentIndex(tab)
                        dialog._add_cut()
                        added = dialog.cuts[-1]
                        added.dimensions["a"].setText("45")
                        added.dimensions["b"].setText("55")
                        added.depth.setText("40")
                        added.start.setCurrentText(start)
                    dialog.confirm.click()
                    if dialog.isVisible():
                        raise ValueError(f"多面异形未通过弹窗验证：{dialog.status.text()}")
                except Exception as exc:
                    dialog_errors.append(exc)
                    if dialog is not None:
                        dialog.reject()

            QTimer.singleShot(0, edit_board_profile)
            profile_button.click()
            if dialog_errors:
                raise dialog_errors[0]
            if profile_button.text() != "异形 ✓":
                raise ValueError("异形列未反映切口编辑结果")
            edited = window._collect_project()
            profile = edited.modules[0].board_face_outline
            if (
                not profile or profile.features[0].rotation_deg != 90
                or not profile.features[0].mirror_x or profile.features[0].cut_depth_mm != 75
                or profile.features[0].cut_start != "上夹板"
                or profile.features[0].d != -20
                or [(cut.face.value, cut.cut_start.value) for cut in profile.features[1:]]
                != [("正面", "背面"), ("侧面", "右端")]
            ):
                raise ValueError("异形夹板面参数未进入项目数据")
            machined = DrawingGenerator().build_module(edited, edited.modules[0])
            if (not machined.side_view or not machined.front_view.leaders
                or not machined.side_view.leaders):
                raise ValueError("多面剪切三视图或盲切标注缺失")
            window.undo()
            if window._collect_project().modules[0].board_face_outline is not None:
                raise ValueError("撤销未清除异形轮廓")
            window.activateWindow()
            app.processEvents()
            trace.write_text("board profile editor passed\n", encoding="utf-8")

            anchor_cell = table.item(row, COLUMN_INDEX["anchor_enabled"])
            anchor_cell.setCheckState(Qt.CheckState.Unchecked)
            if not table.isColumnHidden(COLUMN_INDEX["anchor_position_mm"]):
                raise ValueError("取消锚固件后相关选项仍然显示")
            anchor_cell.setCheckState(Qt.CheckState.Checked)
            type_cell = table.item(row, COLUMN_INDEX["anchor_type"])
            type_cell.setText("菱形")
            if table.isColumnHidden(COLUMN_INDEX["embedment_depth_mm"]):
                raise ValueError("菱形锚固件未显示嵌入深度")
            if not table.isColumnHidden(COLUMN_INDEX["bolt_type"]):
                raise ValueError("非焊接锚固件仍显示螺栓形式")
            type_cell.setText("M型")
            if not table.isColumnHidden(COLUMN_INDEX["embedment_depth_mm"]):
                raise ValueError("非菱形锚固件仍显示嵌入深度")
            for label in ("焊接M型", "焊接菱形"):
                type_cell.setText(label)
                if table.isColumnHidden(COLUMN_INDEX["bolt_exposure_mm"]):
                    raise ValueError("焊接锚固件未显示螺栓外露长度")
                if table.isColumnHidden(COLUMN_INDEX["bolt_type"]):
                    raise ValueError("焊接锚固件未显示螺栓形式")
                if not table.item(row, COLUMN_INDEX["bolt_type"]).flags() & Qt.ItemFlag.ItemIsEditable:
                    raise ValueError("焊接锚固件的螺栓形式无法编辑")
                if not table.isColumnHidden(COLUMN_INDEX["hose_spec"]):
                    raise ValueError("焊接锚固件仍显示胶管")
                depth_column = COLUMN_INDEX["embedment_depth_mm"]
                if label == "焊接菱形" and (
                    table.isColumnHidden(depth_column)
                    or not table.item(row, depth_column).flags() & Qt.ItemFlag.ItemIsEditable
                ):
                    raise ValueError("焊接菱形嵌入深度无法编辑")
            type_cell.setText("M型")
            if not table.isColumnHidden(COLUMN_INDEX["bolt_exposure_mm"]):
                raise ValueError("普通锚固件仍显示螺栓外露长度")
            if not table.isColumnHidden(COLUMN_INDEX["bolt_type"]):
                raise ValueError("普通锚固件仍显示螺栓形式")
            if table.isColumnHidden(COLUMN_INDEX["hose_spec"]):
                raise ValueError("普通锚固件未恢复胶管列")
            trace.write_text("conditional fields passed\n", encoding="utf-8")
            check_column = COLUMN_INDEX["anchor_enabled"]
            table.setCurrentCell(row, check_column)
            table.setFocus()
            for expected, key in ((False, Qt.Key.Key_Return), (True, Qt.Key.Key_Enter)):
                QTest.keyClick(table, key, Qt.KeyboardModifier.ControlModifier)
                if window._cell_bool(row, "anchor_enabled") != expected or table.currentColumn() != check_column:
                    raise ValueError("Ctrl+Enter 未留在复选格切换勾选状态")

            table.item(row, COLUMN_INDEX["module_id"]).setText("B2X")
            added = window._add_module()
            table.setCurrentCell(row, 0)
            if window._cell_text(row, "module_id") != "B2X":
                raise ValueError("切换模块后编辑内容丢失")
            table.item(0, COLUMN_INDEX["module_id"]).setText("B2")
            table.clearSelection()
            table.setCurrentCell(added, 0)
            window._remove_selected_module()
            if len(window.rows) != 1:
                raise ValueError("添加与删除模块失败")
            trace.write_text("module add/remove passed\n", encoding="utf-8")
            _smoke_test_module_order_and_recent(window)
            trace.write_text("module order and recent saved passed\n", encoding="utf-8")

            added = window._add_module()
            length_column = COLUMN_INDEX["length_mm"]
            table.setFocus()
            table.setCurrentCell(row, length_column)
            QApplication.sendEvent(table, QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier
            ))
            if table.currentRow() != added:
                raise ValueError("选中单元格后方向键未切换到下一行")
            table.setCurrentCell(row, length_column)
            app.processEvents()
            length_point = table.visualItemRect(table.item(row, length_column)).center()
            QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=length_point)
            def type_in_cell(text, *, refresh_cell=False):
                for index, character in enumerate(text):
                    QTest.keyClicks(QApplication.focusWidget(), character)
                    if index == 0 and refresh_cell:
                        item = table.currentItem()
                        tooltip = item.toolTip()
                        item.setToolTip("验证正在编辑的单元格刷新")
                        item.setToolTip(tooltip)
                editor = QApplication.focusWidget()
                if not isinstance(editor, QLineEdit) or editor.text() != text:
                    raise ValueError(f"直接连续输入 {text} 后编辑器内容错误")
                return editor

            editor = type_in_cell("356", refresh_cell=True)
            QTest.keyClick(editor, Qt.Key.Key_Right)
            if (table.currentRow(), table.currentColumn()) != (row, COLUMN_INDEX["thickness_mm"]) or (
                window._cell_text(row, "length_mm") != "356"
            ):
                raise ValueError("光标在右端时，右键未保存 356 并跳过锁定的膨胀长度")

            table.setCurrentCell(row, length_column)
            direct_commit = QInputMethodEvent()
            direct_commit.setCommitString("3")
            QApplication.sendEvent(table, direct_commit)
            editor = QApplication.focusWidget()
            if not isinstance(editor, QLineEdit) or editor.text() != "3":
                raise ValueError("输入法直接提交时丢失了首位 3")
            QTest.keyClicks(editor, "57")
            if editor.text() != "357":
                raise ValueError("输入法首键后连续键入结果错误")
            for expected_position in (2, 1, 0):
                QTest.keyClick(editor, Qt.Key.Key_Left)
                if table.currentColumn() != length_column or editor.cursorPosition() != expected_position:
                    raise ValueError("左键在文本内未逐字符移动光标")
            QTest.keyClick(editor, Qt.Key.Key_Left)
            if table.currentColumn() != COLUMN_INDEX["module_id"] or window._cell_text(row, "length_mm") != "357":
                raise ValueError("光标在左端时，左键未保存并切换到左侧单元格")

            table.setCurrentCell(row, length_column)
            editor = type_in_cell("358")
            editor.setCursorPosition(1)
            QTest.keyClick(editor, Qt.Key.Key_Down)
            if (table.currentRow(), table.currentColumn()) != (added, length_column) or (
                window._cell_text(row, "length_mm") != "358"
            ):
                raise ValueError("编辑时下键未保存并切换到下一行")
            editor = type_in_cell("359")
            QTest.keyClick(editor, Qt.Key.Key_Down)
            if QApplication.focusWidget() is not editor or editor.text() != "359":
                raise ValueError("末行按下键时意外结束了编辑")
            QTest.keyClick(editor, Qt.Key.Key_Up)
            if (table.currentRow(), table.currentColumn()) != (row, length_column) or (
                window._cell_text(added, "length_mm") != "359"
            ):
                raise ValueError("编辑时上键未保存并切换到上一行")

            editor = type_in_cell("560")
            QTest.keyClick(editor, Qt.Key.Key_Return)
            if (
                table.currentRow() != added
                or table.currentColumn() != length_column
                or window._cell_text(row, "length_mm") != "560"
            ):
                raise ValueError("未提交完整的 560 或未移到同列下一行")
            structure = COLUMN_INDEX["structure_type"]
            table.setFocus(Qt.FocusReason.OtherFocusReason)
            table.setCurrentCell(row, structure)
            app.processEvents()
            center = table.visualRect(table.currentIndex()).center()
            global_center = table.viewport().mapToGlobal(center)
            for event_type, buttons in (
                (QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
                (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton),
            ):
                QApplication.sendEvent(table.viewport(), QMouseEvent(
                    event_type, QPointF(center), QPointF(global_center),
                    Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier,
                ))
            if not table._preset_list.isVisible() or not table.hasFocus():
                raise ValueError(
                    f"预设下拉菜单状态错误，visible={table._preset_list.isVisible()}, "
                    f"table_focus={table.hasFocus()}, active_window={window.isActiveWindow()}"
                )
            presets = table._preset_list
            original_value = table.currentItem().text()
            QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=center)
            if presets.isVisible() or table.currentIndex() != table.model().index(row, structure):
                raise ValueError("再次单击当前预设单元格未收起下拉菜单")
            if table.currentItem().text() != original_value:
                raise ValueError("收起下拉菜单时意外修改了单元格")
            QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=center)
            if not presets.isVisible():
                raise ValueError("收起后再次单击未重新展开下拉菜单")
            material = COLUMN_INDEX["material"]
            table.scrollToItem(table.item(row, material))
            app.processEvents()
            material_center = table.visualRect(table.model().index(row, material)).center()
            # Click the next cell rather than an item in the overlaid list.
            if presets.geometry().contains(material_center):
                presets.hide()
                table._show_cell_menu(row, structure)
            QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=material_center)
            if table.currentColumn() != material or not presets.isVisible():
                raise ValueError("切换至另一预设单元格未展开其菜单")
            table.setCurrentCell(row, structure)
            table.scrollToItem(table.item(row, structure))
            app.processEvents()
            center = table.visualRect(table.currentIndex()).center()
            QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=center)
            if not presets.isVisible():
                raise ValueError("返回原预设单元格无法展开菜单")
            underlay = QWidget(table.viewport())
            underlay.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
            underlay.setGeometry(presets.geometry())
            underlay.show()

            def capture_preset_area(color):
                underlay.setStyleSheet(f"background-color: {color};")
                return table.viewport().grab(presets.geometry()).toImage()

            try:
                presets.hide()
                if capture_preset_area("#ff00ff") == capture_preset_area("#00ffff"):
                    raise ValueError("下拉菜单背景测试无法绘制对比底层")
                presets.show()
                presets.raise_()
                panel = capture_preset_area("#ff00ff")
                if panel != capture_preset_area("#00ffff"):
                    raise ValueError("预设下拉菜单透出了底层表格")
                if window.styleSheet() and panel.pixelColor(panel.width() // 2, 0) != window.palette().accent().color():
                    raise ValueError("预设下拉菜单的主题强调色边框未绘制")
            finally:
                underlay.hide()
                underlay.deleteLater()
                app.sendPostedEvents(underlay, QEvent.Type.DeferredDelete)
            QTest.keyClick(table, Qt.Key.Key_Left)
            thickness = COLUMN_INDEX["thickness_mm"]
            if table.currentColumn() != thickness or presets.isVisible():
                raise ValueError("预设下拉展开时左键未切换到左侧单元格")
            QTest.keyClick(table, Qt.Key.Key_Right)
            if table.currentColumn() != structure or not presets.isVisible():
                raise ValueError("右键切换到预设单元格后未展开下拉")
            original_structure = table.currentItem().text()
            initial_choice = presets.currentRow()
            QTest.keyClick(table, Qt.Key.Key_Down)
            selected = presets.currentItem()
            if (
                table.currentRow() != row or not presets.isVisible() or selected is None
                or presets.currentRow() != initial_choice + 1
                or table.currentItem().text() != original_structure
            ):
                raise ValueError("下键未在当前单元格内高亮下一项")
            QTest.keyClick(table, Qt.Key.Key_Up)
            if presets.currentRow() != initial_choice:
                raise ValueError("上键未高亮上一项")
            QTest.keyClick(table, Qt.Key.Key_Down)
            selected_value = selected.data(Qt.ItemDataRole.UserRole)
            QTest.keyClick(table, Qt.Key.Key_Return)
            if (
                presets.isVisible() or (table.currentRow(), table.currentColumn()) != (row, structure)
                or table.currentItem().text() != selected_value
            ):
                raise ValueError("回车未确认预设并停留在当前单元格")
            table.currentItem().setText(original_structure)
            QTest.keyClick(table, Qt.Key.Key_Down)
            if (table.currentRow(), table.currentColumn()) != (added, structure) or not presets.isVisible():
                raise ValueError("下拉关闭时下键未切换到下一行并展开该行的下拉菜单")
            QTest.keyClick(table, Qt.Key.Key_Right)
            if table.currentColumn() != COLUMN_INDEX["material"] or not presets.isVisible():
                raise ValueError("预设下拉展开时右键未切换到右侧单元格")
            QTest.keyClick(table, Qt.Key.Key_Escape)
            table.setCurrentCell(row, structure)
            center = table.visualRect(table.currentIndex()).center()
            global_center = table.viewport().mapToGlobal(center)
            QApplication.sendEvent(table.viewport(), QMouseEvent(
                QEvent.Type.MouseButtonDblClick, QPointF(center), QPointF(global_center),
                Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
            ))
            editor = table.focusWidget()
            if not isinstance(editor, QLineEdit) or table._preset_list.isVisible():
                raise ValueError("双击预设单元格未直接进入自定义编辑")
            QApplication.sendEvent(editor, QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
            ))
            if window.preview.geometry() != window.preview.parentWidget().rect():
                raise ValueError("图纸没有占满预览视口")
            trace.write_text("table keyboard editing passed\n", encoding="utf-8")
            table.item(0, length_column).setText("456")
            table.item(added, length_column).setText("300")
            table._apply_fill((0, length_column, 0, length_column), (added, length_column))
            if table.item(added, length_column).text() != "456":
                raise ValueError("拖动填充未复制参数")
            table.clearSelection()
            table.setCurrentCell(added, 0)
            window._remove_selected_module()
            trace.write_text("fill handle passed\n", encoding="utf-8")
            _smoke_test(window)
            trace.write_text("exporters passed\n", encoding="utf-8")
            _smoke_test_welded_output(window)
            trace.write_text("welded anchors, blind cuts and mixed-scale exporters passed\n", encoding="utf-8")
            window.close()
            window.deleteLater()
            app.sendPostedEvents(window, QEvent.Type.DeferredDelete)
            app.setWindowIcon(QIcon())
        except Exception:
            import traceback

            Path("RefracDraft-Standard-smoke-error.txt").write_text(
                traceback.format_exc(), encoding="utf-8"
            )
            raise SystemExit(1)
        return
    startup_phase(5)
    window.show()
    # Deliver pending paints before dismissing the one native window. No artificial delay.
    window.repaint()
    app.processEvents()
    dismiss_splash()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
