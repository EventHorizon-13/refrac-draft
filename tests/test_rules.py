from pathlib import Path
import os
import subprocess
import sys

import ezdxf
import pytest

from refracdraft.domain.models import AnchorType, GeometryType, Project
from refracdraft.drawing.generator import DrawingGenerator
from refracdraft.exporters.dxf import export_dxf
from refracdraft.reference.library import ReferenceLibrary
from refracdraft.rules import RuleConfigError, default_rules, load_rules
from refracdraft.standard import StandardAnchorValues, StandardModuleValues, build_standard_anchor, build_standard_module


@pytest.mark.parametrize(("content", "error"), [
    ("[drawing]\ndimention_text_mm = 4\n", r"drawing.dimention_text_mm"),
    ('[automatic]\nhose_by_thread = { M8 = "80" }\n', r"automatic.hose_by_thread.M8"),
    ('[remarks]\nwelded_m = "{unknown}"\n', r"remarks.welded_m.*未知占位符"),
    ('[remarks]\nwelded_diamond_leader = "{thread:.1f}"\n', r"remarks.welded_diamond_leader.*格式有误"),
    ('[[custom_anchors]]\nname = "M型"\nboard = { block = "A", origin_mm = [0, 0] }\n', "名称重复"),
])
def test_external_rules_point_to_invalid_fields(tmp_path, content, error):
    path = tmp_path / "rules.toml"
    path.write_text(content, encoding="utf-8-sig")
    with pytest.raises(RuleConfigError, match=error):
        load_rules(path)


def test_partial_rules_keep_other_defaults(tmp_path):
    path = tmp_path / "rules.toml"
    path.write_text("[drawing]\ndimension_text_mm = 4\n", encoding="utf-8-sig")
    rules = load_rules(path)
    assert rules.drawing.dimension_text_mm == 4
    assert rules.menus == default_rules().menus
    assert rules.drawing.dimension_arrow_mm == default_rules().drawing.dimension_arrow_mm


def test_shipped_rules_comment_every_active_setting():
    template = Path(__file__).resolve().parents[1] / "src/refracdraft/default_rules.toml"
    previous = ""
    for line in template.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith(("#", "[")) and "=" in line:
            assert "#" in line or previous.startswith("#"), line
        previous = line


def test_portable_rules_feed_menus_matching_dxf_and_custom_anchor_origins(tmp_path):
    dxf = ezdxf.new()
    for block_name, origin in [("Board", (10, 20)), ("Front", (7, 11)), ("Side", (9, 12))]:
        block = dxf.blocks.new(block_name, base_point=(99, 99) if block_name == "Front" else origin)
        block.add_line(origin, (origin[0] + 10, origin[1]))
        block.add_circle(origin, 3)
    frame = dxf.blocks.new("图框-A4")
    frame.add_line((0, 0), (297, 210))
    title = dxf.blocks.new("标题栏")
    title.add_text("TEST-RULE-FRAME")
    title.add_attdef("设计", (10, 10))
    dxf.saveas(tmp_path / "库.dxf")
    (tmp_path / "rules.toml").write_text('''
[menus]
board_types = ["9厘", "8厘", "6厘", "10厘"]
hose_specs = ["25", "32", "40"]
m_anchor_lengths_mm = [120, 245, 200]
welded_m_anchor_lengths_mm = [256, 200]
bolt_exposures_mm = [60, 80]
[defaults]
length_mm = 450
bolt_exposure_mm = 80
[automatic]
board_density_at_most_kg_m3 = 205
board_at_or_below = "10厘"
hose_by_thread = { M8 = "25", M10 = "40" }
pin_allowance_mm = 40
[remarks]
welded_m = "M{module_id}-{thread}-L{bolt_length_mm:g}"
welded_diamond = "菱焊总{bolt_length_mm:.1f} 内{embedment_mm:g} 外{exposure_mm:g}"
welded_m_leader = "M引线{thread}/{exposure_mm:g}"
welded_diamond_leader = "菱引线{bolt_length_mm:g}"
side_taper = "侧向敲型"
separator = " / "
by_anchor = { "测试锚固" = "定制件要求" }
[labels]
remark = "工艺 {remark}"
page_number = "页 {page}/{pages}"
[anchors]
diamond_embedment_mm = 65
[drawing]
dimension_text_mm = 4.2
dimension_arrow_mm = 1.8
dimension_line_aci = 6
title_block_fields = { "设计" = "测试员" }
frame_dxf = "库.dxf"
[[custom_anchors]]
name = "测试锚固"
dxf = "库.dxf"
board_depth_mm = 18
board = { block = "Board" }
front = { block = "Front", origin_mm = [7, 11] }
side = { block = "Side" }
''', encoding="utf-8")
    source = Path(__file__).resolve().parents[1] / "src"
    code = '''
from pathlib import Path
from math import isclose
import sys
import pymupdf
import refracdraft.rules as rules

root = Path(sys.argv[1])
rules.application_directory = lambda: root
from refracdraft.domain.models import AnchorType, Project
from refracdraft.drawing.generator import DrawingGenerator
from refracdraft.exporters.dxf import build_dxf_document, export_dxf
from refracdraft.exporters.pdf import export_pdf
from refracdraft.importers.excel import _normalize_row
from refracdraft.reference.library import ReferenceLibrary
from refracdraft.standard_sheet import AUTOMATIC, COLUMN_SPECS, DEFAULT_ROW, build_standard_row

menus = {spec.key: spec.options for spec in COLUMN_SPECS}
assert '测试锚固' in menus['anchor_type'] and '10厘' in menus['board_material']
assert menus['bolt_exposure_mm'] == ('60', '80')
assert DEFAULT_ROW['length_mm'] == '450' and DEFAULT_ROW['bolt_exposure_mm'] == '80'
legacy = _normalize_row({'锚固件类型': '测试锚固'}, 'anchors')
assert legacy == {'anchor_type': AnchorType.CUSTOM, 'custom_type_label': '测试锚固'}
values = dict(DEFAULT_ROW, length_mm='450', density_kg_m3='200', board_material=AUTOMATIC,
              hose_spec=AUTOMATIC, anchor_length_mm=AUTOMATIC, anchor_enabled=True,
              taper_enabled=True, taper_type='正常敲', big_head_mm='310', small_head_mm='280',
              anchor_position_mm='70', anchor_count='2', anchor_spacing_mm='120')
_, board, anchor = build_standard_row(values)
assert board.material == '10厘夹板' and anchor.hose_spec == '40胶管' and anchor.length_mm == 245
_, _, diamond = build_standard_row(dict(values, anchor_type='菱形'))
assert diamond.embedment_depth_mm == 65
module, board, anchor = build_standard_row(dict(values, anchor_type='测试锚固'))
assert anchor.anchor_type == AnchorType.CUSTOM and anchor.custom_type_label == '测试锚固'
project = Project(modules=[module], boards=[board], anchors=[anchor])
document = DrawingGenerator().generate(project)
drawing = document.pages[0].modules[0].drawing
assert drawing.details[-1] == '工艺 侧向敲型 / 定制件要求'
assert drawing.board_view.anchor_symbols[0].points == ((70, 212), (80, 212))
assert drawing.board_view.anchor_symbols[2].points == ((190, 212), (200, 212))
assert drawing.board_view.anchor_symbols[1].bulges == (1, 1)
assert drawing.front_view.anchor_symbols[0].points[0] == (70, 155)
assert drawing.side_view.anchor_symbols[0].points[0] == (18, 155)
cad = build_dxf_document(document)
style = cad.dimstyles.get('_10').dxf
assert isclose(style.dimtxt * style.dimscale / 10, 4.2)
assert isclose(style.dimasz * style.dimscale / 10, 1.8)
assert style.dimclrd == 6
assert cad.blocks['标题栏'].query('TEXT')[0].dxf.text == 'TEST-RULE-FRAME'
title = next(entity for entity in cad.modelspace().query('INSERT') if entity.dxf.name == '标题栏')
assert title.get_attrib_text('设计') == '测试员'
dxf_path = export_dxf(document, root / 'custom.dxf')
pdf_path = export_pdf(document, root / 'custom.pdf', dxf_path=dxf_path)
with pymupdf.open(pdf_path) as pdf:
    assert len(pdf) == 1 and pdf[0].get_drawings()

engine = DrawingGenerator(ReferenceLibrary('references/示例.dxf'))
for kind, remark, leader in (
    ('焊接M型', 'MM1-M10-L80', 'M引线M10/80'),
    ('焊接菱形', '菱焊总130.0 内50 外80', '菱引线130'),
):
    row = dict(values, anchor_type=kind, embedment_depth_mm='50')
    mod, board, bolt = build_standard_row(row)
    assert mod.source_note == f'侧向敲型 / {remark}'
    if kind == '焊接M型':
        assert bolt.length_mm == 256
    view = engine.build_module(Project(modules=[mod], boards=[board], anchors=[bolt]), mod).board_view
    assert any(note.text == leader for note in view.leaders)
    manual, _, _ = build_standard_row(dict(row, source_note='手填保持原字'))
    assert manual.source_note == '手填保持原字'
'''
    proc = subprocess.run([sys.executable, "-c", code, str(tmp_path)], capture_output=True, text=True,
                          env={**os.environ, "PYTHONPATH": str(source)}, timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.fixture(scope="module")
def reference():
    return ReferenceLibrary("references/示例.dxf")


@pytest.mark.parametrize("anchor_type", [AnchorType.M_SHAPE, AnchorType.DIAMOND])
def test_pin_geometry_matches_row_length_and_leaves_board_symbol_alone(tmp_path, reference, anchor_type):
    module = build_standard_module(None, StandardModuleValues("P", 350, 330, 230, True, 330, 300,
                                                             GeometryType.SIDE_TAPER))
    engine = DrawingGenerator(reference)
    drawings = []
    for length in (120, 230, 275):
        anchor = build_standard_anchor(None, "P", 350, StandardAnchorValues(True, anchor_type=anchor_type,
                                                                            length_mm=length))
        project = Project(modules=[module], anchors=[anchor])
        drawing = engine.build_module(project, module)
        drawings.append(drawing)
        for view in (drawing.front_view, drawing.side_view):
            positions = [y for line in view.anchor_symbols for _, y in line.points]
            assert max(positions) - min(positions) == pytest.approx(length)
    assert all(drawing.board_view.anchor_symbols == drawings[0].board_view.anchor_symbols for drawing in drawings)
    path = export_dxf(engine.generate(project), tmp_path / "pins.dxf")
    lines = list(ezdxf.readfile(path).modelspace().query('LWPOLYLINE[layer=="ANCHORS"]'))
    front_count = len(drawing.front_view.anchor_symbols)
    side_count = len(drawing.side_view.anchor_symbols)
    for view_lines in (lines[:front_count], lines[front_count:front_count + side_count]):
        ys = [y for line in view_lines for (y,) in line.get_points("y")]
        assert max(ys) - min(ys) == pytest.approx(275)


def test_invalid_rules_can_use_defaults_without_overwriting_file(tmp_path):
    # Test the same environment inheritance used by spawn-mode PDF workers.
    source = Path(__file__).resolve().parents[1] / "src"
    path = tmp_path / "rules.toml"
    original = b"[drawing]\ndimension_text_mm = -1\n"
    path.write_bytes(original)
    code = """
from pathlib import Path
import os, subprocess, sys
import refracdraft.rules as rules
rules.application_directory = lambda: Path(sys.argv[1])
try:
    rules.active_rules()
except rules.RuleConfigError:
    pass
else:
    raise AssertionError("invalid rules accepted")
assert rules.use_default_rules_for_session() == rules.default_rules()
assert rules.active_rules() == rules.default_rules()
assert rules.using_default_rules_session()
from refracdraft.drawing.layout import DIMENSION_TEXT_SIZE_MM
assert DIMENSION_TEXT_SIZE_MM == rules.default_rules().drawing.dimension_text_mm
subprocess.run([sys.executable, "-c", "from refracdraft.rules import active_rules, default_rules; assert active_rules() == default_rules()"], check=True)
"""
    env = {**os.environ, "PYTHONPATH": str(source)}
    env.pop("REFRACDRAFT_DEFAULT_RULES_SESSION", None)
    result = subprocess.run([sys.executable, "-c", code, str(tmp_path)], env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert path.read_bytes() == original
