from __future__ import annotations

import sys


def _check_rules(smoke_error: str | None = None, *, before_dialog=None) -> bool:
    """Resolve bad configuration before any rule-dependent modules are imported."""
    from pathlib import Path
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QMessageBox

    from refracdraft.resources import application_directory
    from refracdraft.rules import (
        RuleConfigError, active_rules, restore_default_rules,
        use_default_rules_for_session, using_default_rules_session,
    )

    path = application_directory() / "rules.toml"
    while True:
        try:
            active_rules()
            return using_default_rules_session()
        except RuleConfigError as exc:
            if smoke_error:
                Path(smoke_error).write_text(str(exc), encoding="utf-8")
                raise SystemExit(1) from exc

            if before_dialog is not None:
                before_dialog()
            dialog = QMessageBox()
            dialog.setIcon(QMessageBox.Icon.Warning)
            dialog.setWindowTitle("规则配置有误")
            dialog.setText("无法加载当前 rules.toml。请选择恢复方式。")
            dialog.setInformativeText("仅本次使用默认规则会保留原文件；恢复默认规则会先备份。"
                                      "使用默认规则后请重新核对加工图。")
            dialog.setDetailedText(str(exc))
            edit = dialog.addButton("编辑规则", QMessageBox.ButtonRole.ActionRole)
            retry = dialog.addButton("重新校验", QMessageBox.ButtonRole.ActionRole)
            restore = dialog.addButton("恢复默认规则", QMessageBox.ButtonRole.DestructiveRole)
            temporary = dialog.addButton("仅本次使用默认规则", QMessageBox.ButtonRole.AcceptRole)
            cancel = dialog.addButton(QMessageBox.StandardButton.Cancel)
            dialog.setDefaultButton(cancel)
            dialog.setEscapeButton(cancel)
            dialog.exec()
            choice = dialog.clickedButton()
            if choice is edit:
                if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve()))):
                    QMessageBox.warning(None, "无法打开规则文件", str(path))
                else:
                    QMessageBox.information(None, "编辑规则", "请在文本编辑器中修改并保存规则，然后点击重新校验。")
            elif choice is retry:
                pass
            elif choice is restore:
                answer = QMessageBox.warning(
                    None, "恢复默认规则",
                    "当前规则将备份为 rules.toml.bak，并由内置默认规则替换。是否继续？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel,
                )
                if answer == QMessageBox.StandardButton.Yes:
                    try:
                        restore_default_rules()
                    except (OSError, RuleConfigError) as error:
                        QMessageBox.warning(None, "恢复规则失败", str(error))
            elif choice is temporary:
                try:
                    use_default_rules_for_session()
                except RuleConfigError as error:
                    QMessageBox.critical(None, "内置规则有误", str(error))
                    raise SystemExit(1) from error
                return True
            else:
                raise SystemExit(1) from exc
            active_rules.cache_clear()


def _smoke_test(window) -> None:
    """Exercise the frozen reference files and both vector exporters on Windows."""
    from pathlib import Path
    from tempfile import TemporaryDirectory

    import ezdxf
    import fitz

    from refracdraft.domain.models import Project
    from refracdraft.drawing.generator import DrawingGenerator
    from refracdraft.exporters.dxf import export_dxf
    from refracdraft.exporters.pdf import export_pdf
    from refracdraft.reference.library import ReferenceLibrary
    from refracdraft.resources import resource_path

    input_path = resource_path("examples/b2_positive_tap.json")
    for path in (input_path, window.reference_dxf, window.reference_pdf):
        if not path.is_file():
            raise FileNotFoundError(f"便携版缺少资源文件: {path}")
    project = Project.model_validate_json(input_path.read_text(encoding="utf-8"))
    drawing = DrawingGenerator(ReferenceLibrary(window.reference_dxf)).generate(project)
    with TemporaryDirectory(prefix="refracdraft-smoke-") as temp_dir:
        dxf_path = export_dxf(drawing, Path(temp_dir) / "smoke.dxf", window.reference_dxf)
        pdf_path = export_pdf(
            drawing,
            Path(temp_dir) / "smoke.pdf",
            window.reference_pdf,
            reference_dxf=window.reference_dxf,
        )
        if not list(ezdxf.readfile(dxf_path).modelspace()):
            raise ValueError("DXF 无可编辑实体")
        with fitz.open(pdf_path) as pdf:
            if len(pdf) != 1 or not pdf[0].get_drawings():
                raise ValueError("PDF 未生成矢量图纸")


def main() -> None:
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as exc:
        raise SystemExit("桌面界面需要安装 PySide6：pip install 'refrac-draft[ui]' ") from exc
    smoke = "--smoke-test" in sys.argv
    app = QApplication([sys.argv[0]] if smoke else sys.argv)
    app.setApplicationName("RefracDraft")
    recovery = _check_rules("RefracDraft-smoke-error.txt" if smoke else None)
    from refracdraft.ui.main_window import MainWindow

    window = MainWindow()
    if recovery:
        window.setWindowTitle(window.windowTitle() + " · 本次使用默认规则")
    if smoke:
        try:
            _smoke_test(window)
        except Exception:
            from pathlib import Path
            import traceback

            Path("RefracDraft-smoke-error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            raise SystemExit(1)
        return
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

