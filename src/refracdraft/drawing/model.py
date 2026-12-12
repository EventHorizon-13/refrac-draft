from __future__ import annotations

from collections.abc import Callable

from dataclasses import dataclass, field
import re

from refracdraft.geometry.primitives import Polyline
from refracdraft.rules import active_rules


_RULES = active_rules()
LAYER_MARK_ACI = _RULES.drawing.layer_mark_aci
LAYER_MARK_LINEWEIGHT = 18
LEADER_ACI = _RULES.drawing.leader_aci
INSERT_ANCHOR_ACI = _RULES.drawing.insert_anchor_aci
_TAPER_TEXT = {text for text in ("正常敲", "正敲", "侧敲", "反敲", _RULES.remarks.front_taper, _RULES.remarks.side_taper, _RULES.remarks.reverse_taper) if text}
TAPER_LABEL_PATTERN = re.compile("|".join(map(re.escape, sorted(_TAPER_TEXT, key=lambda text: (-len(text), text)))))
_REMARK_PREFIX = _RULES.labels.remark.partition("{remark}")[0]
TAPER_LABEL_SCALE = _RULES.drawing.taper_note_scale


def taper_remark_labels(line: str) -> tuple[re.Match[str], ...]:
    return tuple(TAPER_LABEL_PATTERN.finditer(line)) if _RULES.labels.remark and line.startswith(_REMARK_PREFIX) else ()


def linetype_role(value: str | None) -> str:
    """Classify imported CAD line styles for both preview and export."""
    name = (value or "").upper()
    if any(token in name for token in ("DASHDOT", "CENTER", "中心", "点划")):
        return "center"
    if any(token in name for token in ("DASH", "HIDDEN", "隐藏", "虚线")):
        return "hidden"
    return "continuous"


@dataclass(frozen=True)
class Dimension:
    start: tuple[float, float]
    end: tuple[float, float]
    label: str
    orientation: str = "horizontal"
    offset: float = 8.0
    machining: bool = False
    short_witness_mm: float | None = None

    @property
    def line_position(self) -> float:
        if self.orientation == "horizontal":
            return max(self.start[1], self.end[1]) + self.offset
        return min(self.start[0], self.end[0]) - self.offset


@dataclass(frozen=True)
class LeaderNote:
    tip: tuple[float, float]
    text: str
    offset_mm: tuple[float, float]
    interruptions: tuple[tuple[float, float], ...] = ()
    machining: bool = False
    align_right: bool = False

    @property
    def vertices_mm(self) -> tuple[tuple[float, float], ...]:
        return ((0.0, 0.0), self.offset_mm)

    @property
    def paths_mm(self) -> tuple[tuple[tuple[float, float], ...], ...]:
        vertices = self.vertices_mm
        if not self.interruptions:
            return (vertices,)
        dx, dy = vertices[1]
        # All visible segments stay collinear and leave the dimensions intact.
        paths = []
        start = 0.0
        for end, restart in self.interruptions:
            if end > start:
                paths.append(((dx * start, dy * start), (dx * end, dy * end)))
            start = max(start, restart)
        if start < 1.0:
            paths.append(((dx * start, dy * start), vertices[1]))
        return tuple(paths)


@dataclass(frozen=True)
class ViewDrawing:
    view_type: str
    label: str
    outline: Polyline
    dimensions: tuple[Dimension, ...] = ()
    anchor_symbols: tuple[Polyline, ...] = ()
    anchor_points: tuple[tuple[float, float], ...] = ()
    note: str = ""
    cutouts: tuple[Polyline, ...] = ()
    internal_lines: tuple[Polyline, ...] = ()
    # ACI color for each corresponding anchor polyline; preserves source-DXF layer colors.
    anchor_symbol_colors: tuple[int, ...] = ()
    # DXF lineweight in hundredths of a millimetre for each anchor polyline.
    anchor_symbol_lineweights: tuple[int, ...] = ()
    # Source-DXF linetype for each corresponding anchor polyline.
    anchor_symbol_linetypes: tuple[str, ...] = ()
    anchor_marker_style: str = "target"
    hidden_lines: tuple[Polyline, ...] = ()
    leaders: tuple[LeaderNote, ...] = ()
    layer_marks: tuple[Polyline, ...] = ()


@dataclass(frozen=True)
class ModuleDrawing:
    module_id: str
    name: str
    details: tuple[str, ...]
    front_view: ViewDrawing
    side_view: ViewDrawing | None
    board_view: ViewDrawing
    warnings: tuple[str, ...] = ()
    scale_denominator: int = 10
    use_left_footer_space: bool = False
    upper_board_view: ViewDrawing | None = None
    lower_board_view: ViewDrawing | None = None

    @property
    def board_details(self) -> tuple[ViewDrawing, ...]:
        return tuple(view for view in (self.upper_board_view, self.lower_board_view) if view is not None)


@dataclass(frozen=True)
class PlacedModule:
    drawing: ModuleDrawing
    x_mm: float
    panel_width_mm: float
    panel_index: int
    # Shared left edge of the front and board-face views.
    content_x_mm: float = 0.0
    measure_detail: Callable[[str], float] | None = None


@dataclass(frozen=True)
class SheetPage:
    page_number: int
    modules: tuple[PlacedModule, ...]
    column_count: int
    scale_denominator: int = 10


@dataclass(frozen=True)
class DrawingDocument:
    project_name: str
    pages: tuple[SheetPage, ...]
    warnings: tuple[str, ...] = field(default_factory=tuple)
    filename_label: str = ""
    title_block_fields: tuple[tuple[str, str], ...] = ()
