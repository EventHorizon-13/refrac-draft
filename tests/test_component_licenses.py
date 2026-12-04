import pytest

pytest.importorskip("PySide6")

from refracdraft.ui.components import license_summary


@pytest.mark.parametrize("declaration, expected", [
    ("MIT", "MIT 许可证"),
    ("Apache-2.0", "Apache 许可证"),
    ("BSD-3-Clause", "BSD 许可证"),
    ("SIL Open Font License 1.1", "SIL 开放字体许可证"),
    ("LGPL-3.0-only", "GNU 宽通用公共许可证"),
    ("AGPL-3.0-only OR commercial", "GNU Affero 通用公共许可证"),
    ("GPL-3.0-only", "GNU 通用公共许可证"),
    ("HPND", "HPND 许可"),
])
def test_known_license_summary(declaration, expected):
    title, body = license_summary(declaration)
    assert expected in title
    assert body


def test_unknown_license_is_not_guessed():
    title, body = license_summary("以运行时随附许可为准")
    assert "未识别" in title
    assert "原文" in body


def test_multiple_license_alternatives_not_asserted_as_cumulative():
    title, body = license_summary("LGPL-3.0-only OR GPL-3.0-only")
    assert "LGPL" in title and "GPL" in title
    assert "以许可表达式和原文为准" in body
