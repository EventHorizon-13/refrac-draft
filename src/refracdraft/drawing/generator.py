from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from itertools import accumulate
from pathlib import Path

from ezdxf import DXFError
from ezdxf.math import Vec2

from refracdraft.domain.models import (
    AnchorParameters,
    AnchorType,
    BoardFaceFeature,
    BoardFaceProfile,
    CutFace,
    CutStart,
    GeometryType,
    LayoutMode,
    OpeningMode,
    OutlineKind,
    Project,
    WELDED_ANCHOR_TYPES,
)
from refracdraft.drawing.board_profiles import board_cut_edges, build_board_profile, machining_dimensions, profiles_by_face
from refracdraft.drawing.multiface import (
    Projection, clip_layer_marks, is_through_cut, machined_module, mounting_sections, plate_contours, project_module,
)
from refracdraft.drawing.model import (
    INSERT_ANCHOR_ACI, Dimension, DrawingDocument, LeaderNote, ModuleDrawing, SheetPage, PlacedModule, ViewDrawing,
)
from refracdraft.drawing.layout import (
    TITLE_BLOCK_LEFT_MM,
    PAGE_CONTENT_WIDTH_MM,
    PAGE_LEFT_MM,
    PANEL_GAP_MM,
    fits_sheet_height,
    geometry_width,
    module_required_width,
    panel_content_left,
    panel_gap,
    place_bolt_note,
    place_cut_notes,
    place_machining_dimensions,
    view_placement,
)
from refracdraft.geometry.primitives import (
    Polyline, anchor_spacing_span, board_anchor_top_offset, equal_anchor_positions, equal_segment_layout,
    module_front_outline, module_side_outline, parametric_outline, point_in_outline, rectangle, scale_template,
)
from refracdraft.reference.library import ReferenceLibrary, SymbolGeometry
from refracdraft.rules import CustomAnchor, active_rules, rule_file_path, welded_remark
from refracdraft.drawing.welded_anchors import welded_bolt_symbol, welded_side_symbol


ANCHOR_SYMBOL_ID = {
    AnchorType.M_SHAPE: "m-shaped",
    AnchorType.DIAMOND: "diamond",
}

_RULES = active_rules()
_LABELS = _RULES.labels
_ANCHORS = _RULES.anchors

INSERT_ANCHOR_TYPES = (AnchorType.SIDE_INSERT, AnchorType.QUICK_INSERT)

def _anchor_x_positions(anchor: AnchorParameters, width: float) -> list[float]:
    if not anchor.exists or anchor.anchor_type == AnchorType.NONE or anchor.count == 0:
        return []
    if anchor.layout_mode == LayoutMode.EXPLICIT:
        return [p.x_mm for p in anchor.positions]
    if anchor.layout_mode == LayoutMode.EQUAL:
        return [p.x for p in equal_anchor_positions(width, 1.0, anchor.count, anchor.edge_offset_mm)]
    if anchor.layout_mode == LayoutMode.EQUAL_SEGMENTS:
        start, spacing = equal_segment_layout(width, anchor.count)
        return [start + i * spacing for i in range(anchor.count)]
    spacing = anchor.spacing_mm or 0.0
    start = anchor.edge_offset_mm
    if start + anchor_spacing_span(spacing, anchor.count) > width:
        raise ValueError("锚固件端部留边与间距超出夹板面宽度")
    if isinstance(spacing, tuple):
        return [start + offset for offset in accumulate(spacing, initial=0.0)]
    return [start + i * spacing for i in range(anchor.count)]


def _anchor_positions(
    anchor: AnchorParameters,
    width: float,
    height: float,
    board_face: bool = False,
):
    if board_face and anchor.layout_mode == LayoutMode.EXPLICIT and anchor.positions:
        return [(p.x_mm, p.y_mm) for p in anchor.positions]
    xs = _anchor_x_positions(anchor, width)
    if board_face:
        offset = board_anchor_top_offset(anchor.anchor_type, anchor.embedment_depth_mm)
        y = max(0.0, height - offset)
    else:
        y = height / 2.0
    return [(x, y) for x in xs]


def _translate_symbol(symbol: tuple[Polyline, ...], x: float, y: float) -> tuple[Polyline, ...]:
    return tuple(line.transformed(tx=x, ty=y) for line in symbol)


def _small_head_contour_lines(width: float, overall_height: float, small_height: float) -> tuple[Polyline, ...]:
    if small_height <= 0 or small_height >= overall_height:
        return ()
    bottom = (overall_height - small_height) / 2.0
    top = (overall_height + small_height) / 2.0
    return (
        Polyline(((0.0, bottom), (width, bottom)), closed=False),
        Polyline(((0.0, top), (width, top)), closed=False),
    )


def _section_intersections(outline: Polyline, station: float) -> tuple[float, ...]:
    """Return the contour intersections along the vertical section at station."""
    depths = set()
    for (x1, y1), (x2, y2) in zip(outline.points, outline.points[1:] + outline.points[:1]):
        if x1 == x2:
            if station == x1:
                depths.update((y1, y2))
        elif min(x1, x2) <= station <= max(x1, x2):
            depths.add(y1 + (y2 - y1) * (station - x1) / (x2 - x1))
    return tuple(sorted(depths))


def _anchor_mount_height(outline: Polyline, x: float, left: float, right: float) -> float:
    """Find the lowest upper face crossed by the anchor's mounting footprint."""
    x_min, _, x_max, _ = outline.bounds
    start = max(x_min, x + min(left, -1e-6))
    stop = min(x_max, x + max(right, 1e-6))
    stations = sorted({start, stop, *(px for px, _ in outline.points if start < px < stop)})
    edges = tuple((a, b) for a, b in zip(outline.points, outline.points[1:] + outline.points[:1]) if a[0] != b[0])

    def height_at(edge, px):
        (x1, y1), (x2, y2) = edge
        return y1 + (y2 - y1) * (px - x1) / (x2 - x1)

    heights = []
    for a, b in zip(stations, stations[1:]):
        mid = (a + b) / 2
        spanning = [edge for edge in edges if min(edge[0][0], edge[1][0]) < mid < max(edge[0][0], edge[1][0])]
        if spanning:
            upper = max(spanning, key=lambda edge: height_at(edge, mid))
            heights.append(min(height_at(upper, a), height_at(upper, b)))
    return min(heights) if heights else _section_intersections(outline, x)[-1]


def _add_board_projection(view: ViewDrawing, board: Polyline) -> ViewDrawing:
    """Project each edge using the exposed boundary from that view's direction."""
    left, _, right, _ = view.outline.bounds
    board_left, _, board_right, _ = board.bounds
    corners: dict[float, list[float]] = {}
    for x, depth in board.points:
        if board_left < x < board_right:
            corners.setdefault(x, []).append(depth)
    visible = []
    hidden = []
    for station, depths in sorted(corners.items()):
        x = left + (station - board_left) * (right - left) / (board_right - board_left)
        section = _section_intersections(board, station)
        if view.view_type == "front":
            exposed = min(depths) - section[0] < 1e-6
        else:
            exposed = section[-1] - max(depths) < 1e-6
        lines = visible if exposed else hidden
        intersections = _section_intersections(view.outline, x)
        for bottom, top in zip(intersections, intersections[1:]):
            if top - bottom > 1e-6 and point_in_outline(view.outline, (x, (bottom + top) / 2)):
                lines.append(Polyline(((x, bottom), (x, top)), closed=False))
    # Board-cut projections supplement the existing taper contours; they
    # must not replace the hidden edges of a reverse-taper module.
    visible_lines = tuple(dict.fromkeys((*view.internal_lines, *visible)))
    visible_set = set(visible_lines)
    hidden_lines = tuple(line for line in dict.fromkeys((*view.hidden_lines, *hidden))
                         if line not in visible_set)
    return replace(view, internal_lines=visible_lines, hidden_lines=hidden_lines)


def _project_profile_cuts(view: ViewDrawing, width: float, height: float, profile: BoardFaceProfile,
                          outline: Polyline, through_outline: Polyline | None) -> ViewDrawing:
    side = view.view_type == "side"

    def orient(points):
        return tuple((-y, -x) for x, y in points) if side else points

    if through_outline is not None:
        view = _add_board_projection(view, Polyline(orient(through_outline.points)))

    visible = list(view.internal_lines)
    hidden = list(view.hidden_lines)
    dimensions = list(view.dimensions)
    left, _, right, _ = view.outline.bounds
    board_left, board_right = (-height, 0.0) if side else (0.0, width)
    section_outline = Polyline(orient(outline.points))

    def projected(station):
        x = left + (station - board_left) / (board_right - board_left) * (right - left)
        section = _section_intersections(view.outline, x)
        return x, section[0], section[-1]

    def is_exposed(station, transverse):
        section = _section_intersections(section_outline, station)
        outer = section[-1] if side else section[0]
        return abs(outer - transverse) < 1e-6

    for feature in profile.features:
        depth = feature.cut_depth_mm
        if depth is None:
            continue
        upper = feature.cut_start == CutStart.UPPER

        def cut_limits(bottom: float, top: float) -> tuple[float, float]:
            return (max(bottom, top - depth), top) if upper else (bottom, min(top, bottom + depth))

        edges = tuple(orient(edge) for edge in board_cut_edges(width, height, feature))
        corners: dict[float, bool] = {}
        for edge in edges:
            for station, transverse in edge:
                if board_left < station < board_right:
                    corners[station] = corners.get(station, False) or is_exposed(station, transverse)
        for station, exposed in sorted(corners.items()):
            x, bottom, top = projected(station)
            cut_bottom, cut_top = cut_limits(bottom, top)
            line = Polyline(((x, cut_bottom), (x, cut_top)), closed=False)
            (visible if exposed else hidden).append(line)

        stations = {point[0] for edge in edges for point in edge}
        floors = {}
        for (a, ya), (b, yb) in edges:
            if a == b:
                continue
            breaks = sorted({a, b, *(x for x in stations if min(a, b) < x < max(a, b))})
            for start, end in zip(breaks, breaks[1:]):
                mid = (start + end) / 2
                transverse = ya + (yb - ya) * (mid - a) / (b - a)
                floors[start, end] = floors.get((start, end), False) or is_exposed(mid, transverse)
        for (start, end), exposed in floors.items():
            x1, bottom1, top1 = projected(start)
            x2, bottom2, top2 = projected(end)
            if bottom1 + depth >= top1 - 1e-6 and bottom2 + depth >= top2 - 1e-6:
                continue
            lines = visible if exposed else hidden
            floor_end = 0 if upper else 1
            lines.append(Polyline(((x1, cut_limits(bottom1, top1)[floor_end]),
                                   (x2, cut_limits(bottom2, top2)[floor_end])), closed=False))
        if floors and not side:
            start, end = max(floors, key=lambda span: span[1] - span[0])
            toward_left = (start + end) / 2 <= (board_left + board_right) / 2
            x, bottom, top = projected(start if toward_left else end)
            cut_bottom, cut_top = cut_limits(bottom, top)
            dimensions.append(Dimension(
                (x, cut_bottom), (x, cut_top), f"{depth:g}", "vertical",
                30 if toward_left else -30, machining=True,
            ))
    # A projection line visible in any of the cuts should be plotted once.
    visible_lines = tuple(dict.fromkeys(visible))
    visible_set = set(visible_lines)
    return replace(view, internal_lines=visible_lines,
                   hidden_lines=tuple(line for line in dict.fromkeys(hidden) if line not in visible_set),
                   dimensions=tuple(dimensions))


def _anchor_chain_endpoints(
    board: Polyline, first: tuple[float, float], last: tuple[float, float],
) -> tuple[tuple[float, float], tuple[float, float]]:
    """Locate the dimension chain on the two outer edges around the anchors."""
    left, bottom, right, top = board.bounds
    section = Polyline(tuple((y, x) for x, y in board.points))
    top_edges = _section_intersections(section, top)
    top_left, top_right = top_edges[0], top_edges[-1]

    def datum(top_edge: float, outer_edge: float, anchor: tuple[float, float], is_left: bool):
        x, y = anchor
        if (is_left and top_edge > x) or (not is_left and top_edge < x):
            return (_section_intersections(section, y)[0 if is_left else -1], y)
        if top_edge == outer_edge:
            # A lower step can supply an actual extension-line origin without shifting the width datum.
            shoulder = max(
                (py for px, py in board.points if px == outer_edge and bottom < py < top),
                default=top,
            )
            return (outer_edge, shoulder)
        return (top_edge, top)

    return datum(top_left, left, first, True), datum(top_right, right, last, False)


def _details(module, board, anchor) -> tuple[str, ...]:
    name = module.custom_structure_label or module.name or module.structure_type.value
    display_name = name if module.module_id in name else f"{name}{module.module_id}"
    material = module.material.strip().removesuffix("材质").strip()
    lines = [_LABELS.name.format(name=display_name), _LABELS.material.format(material=material or _LABELS.missing)]
    if not anchor.exists or anchor.anchor_type == AnchorType.NONE:
        lines.extend((_LABELS.anchor.format(anchor=_LABELS.no_anchor),
                      _LABELS.anchor_length.format(length=_LABELS.no_anchor)))
    else:
        spec = anchor.thread_spec
        if anchor.diameter_mm:
            spec += f"φ{anchor.diameter_mm:g}"
        anchor_name = {
            AnchorType.M_SHAPE: "M型", AnchorType.DIAMOND: "菱形", AnchorType.SIDE_INSERT: "旁插",
            AnchorType.QUICK_INSERT: "快插", AnchorType.WELDED_DIAMOND: "焊接菱形",
            AnchorType.WELDED_M: "焊接M型",
            AnchorType.CUSTOM: anchor.custom_type_label or "自定义",
        }.get(anchor.anchor_type, "")
        length = f"{anchor.length_mm:g}mm" if anchor.length_mm is not None else ""
        descriptor = f"{anchor.material}{anchor_name.removesuffix('锚固件')}{spec}"
        lines.extend((_LABELS.anchor.format(anchor=descriptor), _LABELS.anchor_length.format(length=length)))
    lines.append(_LABELS.quantity.format(quantity=module.production_quantity))
    density = f"{module.density_kg_m3:g} kg/m³" if module.density_kg_m3 else _LABELS.missing
    lines.append(_LABELS.density.format(density=density))
    board_text = board.material if board.exists else _LABELS.no_board
    if anchor.exists and anchor.anchor_type in WELDED_ANCHOR_TYPES:
        lines.append(_LABELS.supplies_no_hose.format(board=board_text))
    else:
        hose = anchor.hose_spec if anchor.exists else _LABELS.no_hose
        lines.append(_LABELS.supplies.format(hose=hose or _LABELS.missing_hose, board=board_text))
    if module.source_note:
        lines.append(_LABELS.remark.format(remark=module.source_note))
    return tuple(filter(None, lines))


def _feature_dimensions(spec, width: float) -> tuple[Dimension, Dimension]:
    """Dimension the feature dimensions from the same values that make the contour."""
    fw, fh = spec.feature_width_mm, spec.feature_height_mm
    if spec.kind == OutlineKind.EDGE_NOTCH:
        left, right = spec.offset_mm, spec.offset_mm + fw
    else:
        left, right = width - fw, width
    if spec.mirror_x:
        left, right = width - right, width - left
    return (
        Dimension((left, fh), (right, fh), f"{fw:g}", "horizontal", -18, machining=True),
        Dimension((left, 0), (left, fh), f"{fh:g}", "vertical", 18, machining=True),
    )


def _place_annotations(drawing: ModuleDrawing, denominator: int) -> ModuleDrawing:
    board = place_machining_dimensions(drawing.board_view, denominator)
    return replace(
        drawing,
        scale_denominator=denominator,
        front_view=place_cut_notes(
            place_machining_dimensions(drawing.front_view, denominator), denominator, drawing.module_id,
        ),
        board_view=place_cut_notes(place_bolt_note(board, denominator), denominator, drawing.module_id),
        upper_board_view=place_cut_notes(place_machining_dimensions(drawing.upper_board_view, denominator),
                                        denominator, drawing.module_id)
        if drawing.upper_board_view is not None else None,
        lower_board_view=place_cut_notes(place_machining_dimensions(drawing.lower_board_view, denominator),
                                        denominator, drawing.module_id)
        if drawing.lower_board_view is not None else None,
        side_view=place_cut_notes(
            place_machining_dimensions(drawing.side_view, denominator), denominator, drawing.module_id,
        )
        if drawing.side_view is not None else None,
    )


def _cut_annotations(module, face: CutFace, profile: BoardFaceProfile | None, projection: Projection, *,
                     omitted_starts: tuple[CutStart, ...] = ()):
    if profile is None:
        return (), ()
    width, height, _ = module.cut_face_dimensions(face)
    retained, dimensions = build_board_profile(width, height, profile)
    dimensions += machining_dimensions(retained, dimensions)
    cuts = tuple(cut for cut in profile.features if cut.cut_start not in omitted_starts)
    return dimensions, _blind_cut_notes(module, face, cuts, projection)


def _blind_cut_notes(module, face: CutFace, cuts: tuple[BoardFaceFeature, ...], projection: Projection, *,
                     depth_only: bool = False) -> tuple[LeaderNote, ...]:
    width, height, _ = module.cut_face_dimensions(face)
    notes = []
    edges = [(Vec2(a), Vec2(b)) for path in (projection.outline, *projection.holes, *projection.visible, *projection.hidden)
             for a, b in zip(path.points, path.points[1:] + path.points[:1] if path.closed else path.points[1:])]
    if not edges:
        return ()
    for cut in cuts:
        if is_through_cut(module, cut):
            continue
        matches = []
        cut_edges = board_cut_edges(width, height, cut)
        for a, b in cut_edges:
            origin = Vec2(a)
            length = (Vec2(b) - origin).magnitude
            direction = (Vec2(b) - origin).normalize()
            for p, q in edges:
                if abs(direction.det(p - origin)) > 1e-5 or abs(direction.det(q - origin)) > 1e-5:
                    continue
                lo, hi = sorted(((p - origin).dot(direction), (q - origin).dot(direction)))
                lo, hi = max(0, lo), min(length, hi)
                if hi > lo + 1e-5:
                    matches.append((hi - lo, origin + direction * (lo + hi) / 2))
        if matches:
            tip = max(matches, key=lambda item: item[0])[1]
        else:
            a, b = max(cut_edges, key=lambda edge: (Vec2(edge[1]) - Vec2(edge[0])).magnitude)
            target = Vec2(a).lerp(Vec2(b))
            tip = min((p.lerp(q) for p, q in edges), key=lambda point: (point - target).magnitude)
        caption = f"剪切深{cut.cut_depth_mm:g}" if depth_only else f"{cut.cut_start.value}起切 深{cut.cut_depth_mm:g}"
        notes.append(LeaderNote(tuple(tip), caption, (4, 6), machining=True))
    return tuple(notes)


def _annotate_plate_depths(view: ViewDrawing, module, profile: BoardFaceProfile, start: CutStart) -> ViewDrawing:
    cuts = tuple(cut for cut in profile.features if cut.cut_start == start)
    projection = Projection(view.outline, view.cutouts, (), ())
    return replace(view, leaders=_blind_cut_notes(module, CutFace.BOARD, cuts, projection, depth_only=True))


def _machined_view(view: ViewDrawing, projection: Projection, dimensions, notes) -> ViewDrawing:
    return replace(view, outline=projection.outline, internal_lines=projection.visible,
                   hidden_lines=projection.hidden, cutouts=(*view.cutouts, *projection.holes),
                   dimensions=(*view.dimensions, *dimensions), leaders=(*view.leaders, *notes))


def _plate_view(
    name: str, contours: tuple[Polyline, ...], datum: Polyline, *, openings: tuple[Polyline, ...] = (),
) -> ViewDrawing:
    if not contours:
        left, bottom, right, top = datum.bounds
        empty = Polyline((((left + right) / 2, (bottom + top) / 2),), closed=False)
        return ViewDrawing("board-face", name, empty, note=f"{name}无剩余板面")
    points = [point for path in contours for point in path.points]
    left = min(points, key=lambda point: (point[0], point[1]))
    right = min(points, key=lambda point: (-point[0], point[1]))
    bottom = min(points, key=lambda point: (point[1], point[0]))
    top = min(points, key=lambda point: (-point[1], point[0]))
    overall = (
        Dimension(left, right, f"{right[0] - left[0]:g}", "horizontal", bottom[1] - max(left[1], right[1]) - 68),
        Dimension(bottom, top, f"{top[1] - bottom[1]:g}", "vertical", min(bottom[0], top[0]) - left[0] + 65),
    )
    dimensions = tuple(dim for path in contours for dim in machining_dimensions(path, overall))
    return ViewDrawing("board-face", name, contours[0], dimensions=(*overall, *dict.fromkeys(dimensions)),
                       note=name, cutouts=(*contours[1:], *openings))


def _finish_view_linework(view: ViewDrawing, anchor_type: AnchorType) -> ViewDrawing:
    colors = view.anchor_symbol_colors
    if anchor_type in INSERT_ANCHOR_TYPES:
        colors = (INSERT_ANCHOR_ACI,) * len(view.anchor_symbols)
    return replace(view, anchor_symbol_colors=colors,
                   layer_marks=clip_layer_marks(view.layer_marks, view.outline, view.cutouts))


class DrawingGenerator:
    def __init__(self, reference_library: ReferenceLibrary | None = None, *, reuse_modules: bool = False):
        self.reference_library = reference_library
        self._custom_anchors = {rule.name: rule for rule in active_rules().custom_anchors}
        self._custom_libraries: dict[Path, ReferenceLibrary] = {}
        self._custom_profiles: dict[str, dict[str, SymbolGeometry]] = {}
        self._module_cache: dict[str, tuple[tuple[str, str, str], ModuleDrawing]] | None = {} if reuse_modules else None
        self.reused_module_count = 0

    def _custom_anchor_profiles(self, rule: CustomAnchor, module_id: str) -> dict[str, SymbolGeometry]:
        cached = self._custom_profiles.get(rule.name)
        if cached is not None:
            return cached
        try:
            library = self.reference_library
            if rule.dxf:
                path = rule_file_path(rule.dxf)
                library = self._custom_libraries.get(path)
                if library is None:
                    library = self._custom_libraries[path] = ReferenceLibrary(path)
            if library is None:
                raise ValueError("缺少参考 DXF，请在配置里指定 dxf")
            profiles = {}
            for view, placement in (("board", rule.board), ("front", rule.front), ("side", rule.side)):
                if placement is not None:
                    symbol = library.symbol_from_block(placement.block, preserve_arcs=True,
                                                       origin=placement.origin_mm or "base_point")
                    if not symbol.polylines:
                        raise ValueError(f"图块 {placement.block} 没有可绘制的二维线条")
                    profiles[view] = symbol
        except (KeyError, ValueError, OSError, DXFError) as exc:
            raise ValueError(f"{module_id}: 自定义锚固件 {rule.name} · {exc}") from exc
        self._custom_profiles[rule.name] = profiles
        return profiles

    def build_module(self, project: Project, module) -> ModuleDrawing:
        board = project.board_for(module.module_id)
        draw_upper = board.exists and board.show_upper_board
        draw_lower = board.exists and board.show_lower_board
        detailed_starts = tuple(start for start, enabled in ((CutStart.UPPER, draw_upper), (CutStart.LOWER, draw_lower))
                                if enabled)
        anchor = project.anchor_for(module.module_id)
        custom = (self._custom_anchors.get(anchor.custom_type_label)
                  if anchor.exists and anchor.count and anchor.anchor_type == AnchorType.CUSTOM else None)
        custom_profiles = self._custom_anchor_profiles(custom, module.module_id) if custom else {}
        pin_length = anchor.length_mm if anchor.anchor_type in (AnchorType.M_SHAPE, AnchorType.DIAMOND) else None
        warnings: list[str] = []
        # Manufacturing notes are drawing content, not validation diagnostics.
        profile = module.board_face_outline
        faces = profiles_by_face(profile) if isinstance(profile, BoardFaceProfile) else {}
        solid = None
        if any(face != CutFace.BOARD for face in faces):
            try:
                solid = machined_module(module, profile)
            except ValueError as exc:
                raise ValueError(f"{module.module_id}: {exc}") from exc

        welded = anchor.exists and anchor.count and anchor.anchor_type in WELDED_ANCHOR_TYPES
        front_anchor_type = {
            AnchorType.WELDED_M: AnchorType.M_SHAPE,
            AnchorType.WELDED_DIAMOND: AnchorType.DIAMOND,
        }.get(anchor.anchor_type, anchor.anchor_type)
        bolt = None
        embedded = 0.0
        exposure = anchor.bolt_exposure_mm
        if welded:
            if anchor.anchor_type == AnchorType.WELDED_DIAMOND:
                if anchor.embedment_depth_mm is None:
                    raise ValueError(f"{module.module_id}: 请填写焊接菱形的嵌入深度")
                embedded = anchor.embedment_depth_mm
            if self.reference_library is None:
                raise ValueError(f"{module.module_id}: 焊接锚固件需要参考 DXF 中的锚固件图块")
            try:
                bolt = welded_bolt_symbol(self.reference_library, anchor, exposure, embedded)
            except (KeyError, ValueError) as exc:
                raise ValueError(f"{module.module_id}: {exc}") from exc

        front = module_front_outline(module)
        if module.geometry_type == GeometryType.FRONT_TAPER:
            left_h = module.front_left_height_mm or module.front_height_mm
            right_h = module.front_right_height_mm or module.front_height_mm
            overall_h = max(left_h, right_h)
            left_bottom = (overall_h - left_h) / 2.0
            right_bottom = (overall_h - right_h) / 2.0
            top_left = left_bottom + left_h
            top_right = right_bottom + right_h
            front_dims = (
                Dimension((0, top_left), (module.front_width_mm, top_right), f"{module.front_width_mm:g}", "horizontal", 32),
                Dimension((0, left_bottom), (0, top_left), f"{left_h:g}", "vertical", 40),
                Dimension((module.front_width_mm, right_bottom), (module.front_width_mm, top_right), f"{right_h:g}", "vertical", -40),
            )
        else:
            front_dims = (
                Dimension((0, module.front_height_mm), (module.front_width_mm, module.front_height_mm),
                          f"{module.front_width_mm:g}", "horizontal", 32),
                Dimension((0, 0), (0, module.front_height_mm), f"{module.front_height_mm:g}", "vertical", 40),
            )
        if module.front_outline:
            front_dims += _feature_dimensions(module.front_outline, module.front_width_mm)
        front_symbols: list[Polyline] = []
        front_symbol_colors: list[int] = []
        front_symbol_lineweights: list[int] = []
        front_symbol_linetypes: list[str] = []
        front_internal_lines: list[Polyline] = []
        front_hidden_lines: list[Polyline] = []
        if module.geometry_type in (GeometryType.SIDE_TAPER, GeometryType.REVERSE_TAPER):
            small_head = min(
                module.side_left_height_mm or module.front_height_mm,
                module.side_right_height_mm or module.front_height_mm,
            )
            contours = _small_head_contour_lines(module.front_width_mm, module.front_height_mm, small_head)
            if module.geometry_type == GeometryType.REVERSE_TAPER:
                front_hidden_lines.extend(contours)
            else:
                front_internal_lines.extend(contours)
        positions = _anchor_positions(anchor, module.board_face_width_mm, module.board_face_height_mm)
        if module.front_outline:
            for x, _y in positions:
                front_point = (x * module.front_width_mm / module.board_face_width_mm,
                               module.front_height_mm / 2.0)
                if not point_in_outline(front, front_point):
                    raise ValueError(f"{module.module_id}: 锚固件正面投影位于模块轮廓之外")
        if positions and ("front" in custom_profiles or (custom is None and self.reference_library)):
            try:
                front_profile = (custom_profiles["front"] if custom else
                                 self.reference_library.front_anchor_symbol(front_anchor_type.value, pin_length))
                count = len(front_profile.polylines)
                profile_colors = front_profile.colors if len(front_profile.colors) == count else (7,) * count
                profile_lineweights = front_profile.lineweights if len(front_profile.lineweights) == count else (25,) * count
                profile_linetypes = front_profile.linetypes if len(front_profile.linetypes) == count else ("CONTINUOUS",) * count
                for x, _y in positions:
                    fx = x * module.front_width_mm / module.board_face_width_mm
                    front_symbols.extend(_translate_symbol(front_profile.polylines, fx, module.front_height_mm / 2.0))
                    front_symbol_colors.extend(profile_colors)
                    front_symbol_lineweights.extend(profile_lineweights)
                    front_symbol_linetypes.extend(("CONTINUOUS",) * count if welded else profile_linetypes)
            except KeyError as exc:
                warnings.append(str(exc))
        front_marks = ()
        if not positions and self.reference_library:
            ends = ((module.front_left_height_mm, module.front_right_height_mm)
                    if module.geometry_type == GeometryType.FRONT_TAPER else ())
            front_marks = self.reference_library.stacked_front_lines(
                module.front_width_mm, module.front_height_mm, *ends,
            )
        front_points = tuple((x * module.front_width_mm / module.board_face_width_mm,
                              module.front_height_mm / 2.0) for x, _y in positions) if positions else ()
        if front_symbols and (custom or welded or anchor.anchor_type in INSERT_ANCHOR_TYPES):
            front_points = ()
        front_view = ViewDrawing(
            "front", "正面", front, front_dims, tuple(front_symbols), front_points,
            internal_lines=tuple(front_internal_lines), hidden_lines=tuple(front_hidden_lines), layer_marks=front_marks,
            anchor_symbol_colors=tuple(front_symbol_colors),
            anchor_symbol_lineweights=tuple(front_symbol_lineweights),
            anchor_symbol_linetypes=tuple(front_symbol_linetypes),
            anchor_marker_style="cross" if anchor.anchor_type == AnchorType.QUICK_INSERT else "target",
        )

        side_view = None
        side = module_side_outline(module)
        if side is None and solid is not None:
            side = rectangle(module.board_face_height_mm, module.maximum_view_height_mm)
        if side is not None:
            side_length = module.side_length_mm or module.board_face_height_mm
            side_left_h = module.side_left_height_mm or module.maximum_view_height_mm
            side_right_h = module.side_right_height_mm or module.maximum_view_height_mm
            side_overall_h = max(side_left_h, side_right_h)
            side_left_bottom = (side_overall_h - side_left_h) / 2.0
            side_right_bottom = (side_overall_h - side_right_h) / 2.0
            side_top_left = side_left_bottom + side_left_h
            side_top_right = side_right_bottom + side_right_h
            side_dims = (
                Dimension((0, side_top_left),
                          (side_length, side_top_right),
                          f"{side_length:g}", "horizontal", 32),
                Dimension((0, side_left_bottom), (0, side_top_left),
                          f"{side_left_h:g}", "vertical", 40),
                Dimension((side_length, side_right_bottom),
                          (side_length, side_top_right),
                          f"{side_right_h:g}", "vertical", -55),
            )
            side_symbols: list[Polyline] = []
            side_symbol_colors: list[int] = []
            side_symbol_lineweights: list[int] = []
            side_symbol_linetypes: list[str] = []
            side_marks: tuple[Polyline, ...] = ()
            if positions and bolt is None and ("side" in custom_profiles or (custom is None and self.reference_library)):
                try:
                    side_profile = (custom_profiles["side"] if custom else
                                    self.reference_library.side_anchor_symbol(front_anchor_type.value, pin_length))
                    profile_colors = side_profile.colors if len(side_profile.colors) == len(side_profile.polylines) else (7,) * len(side_profile.polylines)
                    profile_lineweights = side_profile.lineweights if len(side_profile.lineweights) == len(side_profile.polylines) else (25,) * len(side_profile.polylines)
                    profile_linetypes = side_profile.linetypes if len(side_profile.linetypes) == len(side_profile.polylines) else ("CONTINUOUS",) * len(side_profile.polylines)
                    side_width = module.side_length_mm or module.board_face_width_mm
                    symbol_xs = [point[0] for line in side_profile.polylines for point in line.points]
                    min_x = min(symbol_xs) if symbol_xs else 0.0
                    max_x = max(symbol_xs) if symbol_xs else 0.0
                    left_edge = (
                        anchor.embedment_depth_mm or _ANCHORS.diamond_embedment_mm
                        if anchor.anchor_type == AnchorType.DIAMOND
                        else 0.0
                    )
                    if custom is None and left_edge + (max_x - min_x) > side_width:
                        raise ValueError(f"{module.module_id}: 锚固件侧面符号超出侧面宽度")
                    side_left, _, side_right, _ = side.bounds
                    sx = (side_left + custom.board_depth_mm / module.board_face_height_mm * (side_right - side_left)
                          if custom else left_edge - min_x)
                    side_symbols.extend(_translate_symbol(side_profile.polylines, sx, side_overall_h / 2.0))
                    side_symbol_colors.extend(profile_colors)
                    side_symbol_lineweights.extend(profile_lineweights)
                    side_symbol_linetypes.extend(profile_linetypes)
                except KeyError as exc:
                    warnings.append(str(exc))
            elif not positions and self.reference_library:
                side_marks = self.reference_library.side_expansion_lines(
                    side_length,
                    side_overall_h,
                    side_left_h,
                    side_right_h,
                )
            # The source side blocks contain their own center marks. A second target marker
            # would cover the actual profile and is not present in the reference drawing.
            side_view = ViewDrawing("side", "侧面", side, side_dims, tuple(side_symbols), (),
                                    anchor_symbol_colors=tuple(side_symbol_colors),
                                    anchor_symbol_lineweights=tuple(side_symbol_lineweights),
                                    anchor_symbol_linetypes=tuple(side_symbol_linetypes),
                                    layer_marks=side_marks)

        profile_dimensions = ()
        cut_lines: list[Polyline] = []
        hidden_cut_lines: list[Polyline] = []
        cut_notes: list[LeaderNote] = []
        near_board_outline = None
        board_holes = ()
        upper_profile = lower_profile = None
        if solid is not None:
            result = {face: project_module(solid, module, face) for face in CutFace}
            front_dims, front_notes = _cut_annotations(module, CutFace.FRONT, faces.get(CutFace.FRONT), result[CutFace.FRONT])
            side_dims, side_notes = _cut_annotations(module, CutFace.SIDE, faces.get(CutFace.SIDE), result[CutFace.SIDE])
            front_view = _machined_view(front_view, result[CutFace.FRONT], front_dims, front_notes)
            if side_left_h == side_right_h:
                side_view = replace(side_view, dimensions=side_view.dimensions[:2])
            side_view = _machined_view(side_view, result[CutFace.SIDE], side_dims, side_notes)
            board_projection = result[CutFace.BOARD]
            board_outline = board_projection.outline
            board_holes = board_projection.holes
            cut_lines.extend(board_projection.visible)
            hidden_cut_lines.extend(board_projection.hidden)
            profile_dimensions, notes = _cut_annotations(
                module, CutFace.BOARD, faces.get(CutFace.BOARD), board_projection, omitted_starts=detailed_starts,
            )
            cut_notes.extend(notes)
            if draw_upper:
                upper_profile = plate_contours(solid, module, upper=True)
            if draw_lower:
                lower_profile = plate_contours(solid, module, upper=False)
        elif isinstance(profile, BoardFaceProfile):
            width, height = module.board_face_width_mm, module.board_face_height_mm
            _, front_bottom, _, front_top = front.bounds
            max_depth = front_top - front_bottom
            if side_view is not None:
                _, side_bottom, _, side_top = side_view.outline.bounds
                max_depth = max(max_depth, side_top - side_bottom)
            profile = BoardFaceProfile(features=tuple(
                feature.model_copy(update={"cut_depth_mm": None})
                if feature.cut_depth_mm is not None and feature.cut_depth_mm >= max_depth else feature
                for feature in profile.features
            ))
            try:
                cut_outline, profile_dimensions = build_board_profile(width, height, profile)
                profile_dimensions += machining_dimensions(cut_outline, profile_dimensions)

                def outline_for(features):
                    if features == profile.features:
                        return cut_outline
                    return build_board_profile(width, height, BoardFaceProfile(features=features))[0]

                through = tuple(feature for feature in profile.features if feature.cut_depth_mm is None)
                upper = tuple(feature for feature in profile.features
                              if feature.cut_depth_mm is None or feature.cut_start == CutStart.UPPER)
                through_outline = outline_for(through) if through else None
                # From the upper plate, blind openings leave the far plate's silhouette intact.
                board_outline = through_outline or rectangle(width, height)
                near_board_outline = outline_for(upper) if upper != through else board_outline
                if draw_upper:
                    upper_profile = (near_board_outline,)
                if draw_lower:
                    lower = tuple(feature for feature in profile.features
                                  if feature.cut_depth_mm is None or feature.cut_start == CutStart.LOWER)
                    lower_outline = outline_for(lower) if lower != through else board_outline
                    lower_profile = (lower_outline,)
                for feature in profile.features:
                    if feature.cut_depth_mm is not None:
                        lines = cut_lines if feature.cut_start == CutStart.UPPER else hidden_cut_lines
                        edges = board_cut_edges(width, height, feature)
                        lines.extend(Polyline(edge, closed=False) for edge in edges)
                        if board.exists and edges and feature.cut_start not in detailed_starts:
                            start, end = max(edges, key=lambda edge: sum(
                                (a - b) ** 2 for a, b in zip(*edge)
                            ))
                            tip = tuple((a + b) / 2 for a, b in zip(start, end))
                            cut_notes.append(LeaderNote(tip, f"{feature.cut_start.value}切缺口", (4.0, 6.0), machining=True))
            except ValueError as exc:
                raise ValueError(f"{module.module_id}: {exc}") from exc
            front_view = _project_profile_cuts(front_view, width, height, profile, cut_outline, through_outline)
            if side_view is not None:
                side_view = _project_profile_cuts(side_view, width, height, profile, cut_outline, through_outline)
        elif module.board_face_outline:
            board_outline = parametric_outline(module.board_face_width_mm, module.board_face_height_mm,
                                               module.board_face_outline)
            profile_dimensions = _feature_dimensions(module.board_face_outline, module.board_face_width_mm)
        elif module.board_face_template_id == "rectangular":
            board_outline = rectangle(module.board_face_width_mm, module.board_face_height_mm)
        elif self.reference_library:
            source_outline = self.reference_library.board_outline(module.board_face_template_id)
            board_outline = scale_template(source_outline.points, module.board_face_width_mm, module.board_face_height_mm)
        else:
            warnings.append(f"未加载参考 DXF，夹板面模板 {module.board_face_template_id} 暂以矩形代替")
            board_outline = rectangle(module.board_face_width_mm, module.board_face_height_mm)

        if module.board_face_outline is not None and not isinstance(profile, BoardFaceProfile):
            front_view = _add_board_projection(front_view, board_outline)
            if side_view is not None:
                # First-angle projection places the left view to the right of the front view.
                side_board = Polyline(tuple((-y, -x) for x, y in board_outline.points))
                side_view = _add_board_projection(side_view, side_board)

        symbol_lines: list[Polyline] = []
        symbol_colors: list[int] = []
        symbol_lineweights: list[int] = []
        symbol_linetypes: list[str] = []
        symbol_id = ANCHOR_SYMBOL_ID.get(anchor.anchor_type) if anchor.exists else None
        symbol = None
        positions = _anchor_positions(
            anchor,
            module.board_face_width_mm,
            module.board_face_height_mm,
            board_face=True,
        )
        anchor_outline = near_board_outline or board_outline
        if bolt is not None:
            symbol = bolt
            if anchor.anchor_type == AnchorType.WELDED_M:
                body = self.reference_library.anchor_symbol("m-shaped")
                body_top = max(line.bounds[3] for line in body.polylines)
                symbol = SymbolGeometry(
                    bolt.polylines + tuple(line.transformed(ty=-body_top) for line in body.polylines),
                    bolt.colors + body.colors,
                    bolt.lineweights + body.lineweights,
                    bolt.linetypes + body.linetypes,
                )
        elif custom:
            symbol = custom_profiles["board"]
        elif positions and self.reference_library:
            if anchor.anchor_type in INSERT_ANCHOR_TYPES:
                symbol = self.reference_library.insert_anchor_board_symbol()
            elif symbol_id:
                symbol = self.reference_library.anchor_symbol(symbol_id)
        board_height = module.board_face_height_mm
        symbol_bounds = [line.bounds for line in symbol.polylines] if symbol is not None else []
        symbol_left = min((box[0] for box in symbol_bounds), default=0.0)
        symbol_right = max((box[2] for box in symbol_bounds), default=0.0)
        symbol_top = max((box[3] for box in symbol_bounds), default=0.0)
        min_x, _, max_x, _ = anchor_outline.bounds
        sections = mounting_sections(solid, module.front_height_mm / 2) if solid is not None and positions else ()
        mounts = {}
        seated = []
        for x, y in positions:
            if not min_x <= x <= max_x:
                raise ValueError(f"{module.module_id}: 锚固件坐标 ({x:g}, {y:g}) 位于夹板面轮廓之外")
            seat_outline = anchor_outline
            seat_holes = ()
            if solid is not None:
                candidates = [(path, holes) for path, *holes in sections
                              if path.bounds[0] <= x <= path.bounds[2] and _section_intersections(path, x)]
                if not candidates:
                    raise ValueError(f"{module.module_id}: 多面剪切已移除锚固件横向位置 {x:g} 的安装材料")
                seat_outline, seat_holes = max(candidates, key=lambda item: _section_intersections(item[0], x)[-1])
            mounting_y = _anchor_mount_height(seat_outline, x, symbol_left, symbol_right)
            mounts[x] = mounting_y
            if bolt is not None:
                y = mounting_y
            elif custom and anchor.layout_mode != LayoutMode.EXPLICIT:
                y = mounting_y - custom.board_depth_mm
            elif anchor.anchor_type == AnchorType.DIAMOND and anchor.embedment_depth_mm:
                y = mounting_y - anchor.embedment_depth_mm - symbol_top
            elif custom is None and mounting_y < board_height - 1e-6:
                nominal_offset = board_anchor_top_offset(anchor.anchor_type)
                y = min(y, mounting_y - max(symbol_top, nominal_offset))
            checks = {(x, y), (x, y - embedded), (x, y - embedded / 2)}
            if any(not point_in_outline(seat_outline, point)
                   or any(point_in_outline(hole, point) for hole in seat_holes) for point in checks):
                raise ValueError(f"{module.module_id}: 锚固件坐标 ({x:g}, {y:g}) 位于夹板面轮廓之外")
            seated.append((x, y))
        positions = seated

        if side_view is not None and positions:
            left, bottom, right, top = side_view.outline.bounds
            mounting_x = (1 - mounts[min(mounts)] / board_height) * (right - left)
            if solid is not None:
                left, bottom, top = 0.0, 0.0, module.maximum_view_height_mm
                mounting_x = board_height - mounts[min(mounts)]
            if bolt is not None:
                side_symbol = welded_side_symbol(
                    self.reference_library, anchor, left + mounting_x, (bottom + top) / 2, exposure, embedded,
                )
                left_size = side_view.dimensions[1]
                tip = left + mounting_x - exposure if exposure is not None else None
                side_dimensions = side_view.dimensions
                if tip is not None and tip <= left_size.line_position + 10:
                    side_dimensions = (side_dimensions[0], replace(left_size, offset=left - tip + 18), *side_dimensions[2:])
                side_view = replace(
                    side_view, dimensions=side_dimensions, anchor_symbols=side_symbol.polylines,
                    anchor_symbol_colors=side_symbol.colors,
                    anchor_symbol_lineweights=side_symbol.lineweights,
                    anchor_symbol_linetypes=side_symbol.linetypes,
                )
            elif mounting_x > 1e-6 and side_view.anchor_symbols:
                side_view = replace(side_view, anchor_symbols=tuple(
                    line.transformed(tx=mounting_x) for line in side_view.anchor_symbols
                ))
        if positions and symbol is not None:
            profile_colors = symbol.colors if len(symbol.colors) == len(symbol.polylines) else (5,) * len(symbol.polylines)
            profile_lineweights = symbol.lineweights if len(symbol.lineweights) == len(symbol.polylines) else (13,) * len(symbol.polylines)
            profile_linetypes = symbol.linetypes if len(symbol.linetypes) == len(symbol.polylines) else ("CONTINUOUS",) * len(symbol.polylines)
            for x, y in positions:
                symbol_lines.extend(_translate_symbol(symbol.polylines, x, y))
                symbol_colors.extend(profile_colors)
                symbol_lineweights.extend(profile_lineweights)
                symbol_linetypes.extend(profile_linetypes)
        elif positions and anchor.anchor_type not in (AnchorType.NONE, AnchorType.CUSTOM):
            warnings.append(f"锚固件类型 {anchor.anchor_type.value} 的参考符号尚未加载")
        cutouts: list[Polyline] = list(board_holes)
        if board.exists and board.opening_mode == OpeningMode.CUSTOM and board.custom_opening:
            opening = Polyline(tuple((p.x, p.y) for p in board.custom_opening), closed=True)
            opening_positions = positions or [(module.board_face_width_mm / 2.0, module.board_face_height_mm / 2.0)]
            for x, y in opening_positions:
                cutouts.append(_translate_symbol((opening,), x, y)[0])
        elif board.exists and board.opening_mode == OpeningMode.STANDARD:
            warnings.append(f"尚未建立 {anchor.anchor_type.value} 锚固件的标准夹板开口模板。")

        left_cut_dim = min(
            (dim.line_position for dim in profile_dimensions if dim.orientation == "vertical"),
            default=0.0,
        )
        board_dims = [
            Dimension((0, 0), (module.board_face_width_mm, 0), f"{module.board_face_width_mm:g}",
                      "horizontal", -102 if profile_dimensions else -68),
            Dimension((0, 0), (0, module.board_face_height_mm), f"{module.board_face_height_mm:g}", "vertical",
                      max(70, -left_cut_dim + 44) if profile_dimensions else 40),
        ]
        board_dims.extend(profile_dimensions)
        leaders = tuple(cut_notes)
        if bolt is not None and exposure is not None and positions:
            x, y = max(positions, key=lambda point: (point[1], -point[0]))
            shank_y = y + min(exposure / 2, 16.0)
            text = welded_remark(anchor.anchor_type, exposure, embedded, anchor.thread_spec, module.module_id,
                                 leader=True)
            if text:
                leaders = (*leaders, LeaderNote((x, shank_y), text, _ANCHORS.weld_leader_offset_mm))
        if bolt is not None and anchor.anchor_type == AnchorType.WELDED_DIAMOND and positions:
            # Place axial sizes between the first bolt and the outer callout,
            # away from the central cutting and chain dimension labels.
            x, y = min(positions)
            seam = (x, y)
            base = (x, y - embedded)
            board_dims.append(Dimension(base, seam, f"{embedded:g}", "vertical", 54))
            if exposure is not None:
                tip = (x, y + exposure)
                board_dims.extend((
                    Dimension(seam, tip, f"{exposure:g}", "vertical", 54),
                    Dimension(base, tip, f"{anchor.bolt_length_mm:g}", "vertical", 144),
                ))
        if anchor.dimension_horizontal and positions:
            ordered = sorted(positions)
            top = module.board_face_height_mm
            cut_dim_top = max(
                (dim.line_position for dim in profile_dimensions if dim.orientation == "horizontal"),
                default=top,
            )
            chain_offset = _ANCHORS.positioning_chain_offset_mm
            if cut_dim_top > top:
                chain_offset = max(chain_offset, cut_dim_top - top + 62)
            left, right = _anchor_chain_endpoints(
                anchor_outline, (ordered[0][0], mounts[ordered[0][0]]), (ordered[-1][0], mounts[ordered[-1][0]]),
            )
            if bolt is not None and exposure is not None:
                cut_dim_top = max(cut_dim_top, max(y + exposure for _, y in ordered))
                chain_offset = max(chain_offset, cut_dim_top - top + 28)
                stations = ((x, y + exposure) for x, y in ordered)
            else:
                stations = ((x, mounts[x]) for x, _ in ordered)
            chain = [left, *stations, right]
            for start, end in zip(chain, chain[1:]):
                distance = end[0] - start[0]
                if distance > 0.01:
                    offset = top + chain_offset - max(start[1], end[1])
                    board_dims.append(Dimension(start, end, f"{distance:g}", "horizontal", offset))
        if anchor.dimension_vertical and bolt is None:
            seen_offsets: set[float] = set()
            for x, y in positions:
                offset = round(mounts[x] - y, 3)
                if 0 < offset < board_height and offset not in seen_offsets:
                    board_dims.append(Dimension((x, y), (x, mounts[x]),
                                                f"{offset:g}", "vertical", -50))
                    seen_offsets.add(offset)
        if anchor.anchor_type == AnchorType.DIAMOND and anchor.embedment_depth_mm and positions:
            embed_x = positions[0][0]
            datum = mounts[embed_x]
            depth = anchor.embedment_depth_mm
            if depth > board_height:
                raise ValueError(f"{module.module_id}: 菱形锚固件嵌入深度不能大于夹板面厚度")
            board_dims.append(
                Dimension(
                    (embed_x, datum),
                    (embed_x, datum - depth),
                    f"{depth:g}",
                    "vertical",
                    80,
                )
            )
        board_note = ""
        if not board.exists:
            board_note = _LABELS.no_board
        elif not anchor.exists or anchor.anchor_type == AnchorType.NONE or not anchor.count:
            board_note = _LABELS.plain_board
        # The source board-face blocks already contain their own center marks and end marks.
        # Do not add a second marker at the insertion point (which sits on the board edge).
        board_view = ViewDrawing(
            "board-face", "夹板面", board_outline, tuple(board_dims),
            tuple(symbol_lines), (), board_note, tuple(cutouts),
            internal_lines=tuple(cut_lines), hidden_lines=tuple(hidden_cut_lines),
            anchor_symbol_colors=tuple(symbol_colors),
            anchor_symbol_lineweights=tuple(symbol_lineweights),
            anchor_symbol_linetypes=tuple(symbol_linetypes),
            leaders=leaders,
        )
        nominal_plate = (board_outline, *board_holes)
        upper_board_view = _plate_view(
            _LABELS.top_board, upper_profile if upper_profile is not None else nominal_plate, board_outline,
        ) if draw_upper else None
        lower_board_view = _plate_view(
            _LABELS.bottom_board, lower_profile if lower_profile is not None else nominal_plate, board_outline,
            openings=tuple(cutouts[len(board_holes):]),
        ) if draw_lower else None
        board_profile = faces.get(CutFace.BOARD)
        if solid is not None and board_profile is not None:
            if upper_board_view is not None:
                upper_board_view = _annotate_plate_depths(upper_board_view, module, board_profile, CutStart.UPPER)
            if lower_board_view is not None:
                lower_board_view = _annotate_plate_depths(lower_board_view, module, board_profile, CutStart.LOWER)
        return ModuleDrawing(
            module.module_id, module.name or module.structure_type.value,
            _details(module, board, anchor),
            _finish_view_linework(front_view, anchor.anchor_type),
            _finish_view_linework(side_view, anchor.anchor_type) if side_view is not None else None,
            _finish_view_linework(board_view, anchor.anchor_type), tuple(warnings),
            upper_board_view=upper_board_view, lower_board_view=lower_board_view,
        )

    def generate(
        self,
        project: Project,
        *,
        on_module_drawn: Callable[[int], None] | None = None,
        measure_detail: Callable[[str], float] | None = None,
    ) -> DrawingDocument:
        drawings = []
        previous = self._module_cache
        current = {}
        reused = 0
        for count, module in enumerate(project.modules, start=1):
            if previous is None:
                original = self.build_module(project, module)
            else:
                key = (
                    module.model_dump_json(),
                    project.board_for(module.module_id).model_dump_json(),
                    project.anchor_for(module.module_id).model_dump_json(),
                )
                entry = previous.get(module.module_id)
                if entry is not None and entry[0] == key:
                    original = entry[1]
                    reused += 1
                else:
                    original = self.build_module(project, module)
                current[module.module_id] = (key, original)
            drawing = _place_annotations(original, 10)
            width = module_required_width(drawing, measure_detail)
            if width > PAGE_CONTENT_WIDTH_MM + 1e-6 or not fits_sheet_height(drawing):
                drawing = _place_annotations(original, 20)
                width = module_required_width(drawing, measure_detail)
                if width > PAGE_CONTENT_WIDTH_MM + 1e-6 or not fits_sheet_height(drawing):
                    raise ValueError(f"{module.module_id}: 模块视图及标注超出 A4 1:20 的可用范围")
            drawings.append(drawing)
            if on_module_drawn is not None:
                on_module_drawn(count)
        required_widths = [module_required_width(drawing, measure_detail) for drawing in drawings]
        compact_widths = [module_required_width(drawing, measure_detail, compact=True) for drawing in drawings]
        footer_limit = TITLE_BLOCK_LEFT_MM - PAGE_LEFT_MM - 2.0
        footer_drawings: list[ModuleDrawing | None] = []
        footer_widths = required_widths.copy()
        compact_footer_widths = compact_widths.copy()
        for index, drawing in enumerate(drawings):
            candidate = None
            if drawing.scale_denominator == 10 and view_placement(drawing).detail_on_side:
                lowered = replace(drawing, use_left_footer_space=True)
                width = module_required_width(lowered, measure_detail)
                if not view_placement(lowered).detail_on_side and width < min(footer_limit, footer_widths[index]):
                    candidate = lowered
                    footer_widths[index] = width
                    compact_footer_widths[index] = module_required_width(lowered, measure_detail, compact=True)
            footer_drawings.append(candidate)
        gaps = [panel_gap(left, right) for left, right in zip(drawings, drawings[1:])]
        pages: list[SheetPage] = []
        # Keep the conventional small-module packing and give each 1:20 module its own page.
        groups = []
        start = 0
        for i, drawing in enumerate(drawings):
            if drawing.scale_denominator == 20:
                groups.extend((start + a, start + b) for a, b in
                              _page_groups_with_compaction(
                                  required_widths[start:i], compact_widths[start:i],
                                  compact_footer_widths[start:i], gaps[start:i - 1],
                              ))
                groups.append((i, i + 1))
                start = i + 1
        groups.extend((start + a, start + b) for a, b in
                      _page_groups_with_compaction(
                          required_widths[start:], compact_widths[start:],
                          compact_footer_widths[start:], gaps[start:],
                      ))

        for page_number, (start, end) in enumerate(groups, start=1):
            group = drawings[start:end]
            group_widths = required_widths[start:end]
            gap_width = sum(gaps[start:end - 1])
            available_width = PAGE_CONTENT_WIDTH_MM - gap_width
            if sum(group_widths) > available_width + 1e-6:
                first_lowered = footer_drawings[start]
                footer_group = [footer_widths[start], *group_widths[1:]]
                compact_footer_group = [compact_footer_widths[start], *compact_widths[start + 1:end]]
                if first_lowered is not None and sum(footer_group) <= available_width + 1e-6:
                    group[0] = first_lowered
                    group_widths = footer_group
                elif sum(compact_widths[start:end]) <= available_width + 1e-6:
                    group_widths = compact_widths[start:end]
                elif first_lowered is not None:
                    group[0] = first_lowered
                    group_widths = compact_footer_group
            extra_width = max(0.0, available_width - sum(group_widths))
            # Allocate spare width to panels whose preferred (uncompressed) text
            # width was reduced by the compact packing pass before sharing the rest.
            preferred = [module_required_width(drawing, measure_detail) for drawing in group]
            deficits = [max(0.0, target - width) for target, width in zip(preferred, group_widths)]
            if group[0].use_left_footer_space:
                deficits[0] = min(deficits[0], max(0.0, footer_limit - group_widths[0]))
            total_deficit = sum(deficits)
            ratio = min(1.0, extra_width / total_deficit) if total_deficit else 0.0
            distributed = [amount * ratio for amount in deficits]
            remaining = max(0.0, extra_width - sum(distributed))
            share = remaining / len(group)
            if group[0].use_left_footer_space and len(group) > 1:
                first_share = min(share, max(0.0, footer_limit - group_widths[0] - distributed[0]))
                distributed[0] += first_share
                remaining_share = (remaining - first_share) / (len(group) - 1)
                distributed[1:] = [amount + remaining_share for amount in distributed[1:]]
            else:
                distributed = [amount + share for amount in distributed]
            placed: list[PlacedModule] = []
            panel_x = PAGE_LEFT_MM
            for panel_index, (drawing, required, extra) in enumerate(zip(group, group_widths, distributed)):
                panel_width = required + extra
                content_x = panel_x + panel_content_left(
                    drawing, panel_width, geometry_width(drawing, measure_detail), measure_detail,
                )
                placed.append(
                    PlacedModule(
                        drawing=drawing,
                        x_mm=panel_x,
                        panel_width_mm=panel_width,
                        panel_index=panel_index,
                        content_x_mm=content_x,
                        measure_detail=measure_detail,
                    )
                )
                if panel_index + 1 < len(group):
                    panel_x += panel_width + gaps[start + panel_index]
            pages.append(SheetPage(page_number, tuple(placed), len(group), group[0].scale_denominator))
        warnings = tuple(w for drawing in drawings for w in drawing.warnings)
        if previous is not None:
            self._module_cache = current
        self.reused_module_count = reused
        return DrawingDocument(project.metadata.project_name, tuple(pages), warnings,
                               title_block_fields=tuple(sorted(project.metadata.title_block_fields.items())))


def _page_groups_with_compaction(
    preferred: list[float], compact: list[float], footer: list[float], gaps: list[float],
) -> list[tuple[int, int]]:
    usual = _balanced_page_groups(preferred, gaps)
    alternate = _balanced_page_groups(compact, gaps, first_widths=[min(a, b) for a, b in zip(compact, footer)])
    return alternate if len(alternate) < len(usual) else usual


def _balanced_page_groups(
    required_widths: list[float], gaps: list[float] | None = None,
    first_widths: list[float] | None = None,
) -> list[tuple[int, int]]:
    """Partition modules into the fewest pages, then balance the used width per page."""
    count = len(required_widths)
    if count == 0:
        return []
    if gaps is None:
        gaps = [PANEL_GAP_MM] * (count - 1)
    # State: page count, highest fill ratio, squared unused capacity, page start.
    best: list[tuple[int, float, float, int] | None] = [None] * (count + 1)
    best[0] = (0, 0.0, 0.0, 0)
    prefix = [0.0]
    for width in required_widths:
        prefix.append(prefix[-1] + width)
    gap_prefix = [0.0]
    for gap in gaps:
        gap_prefix.append(gap_prefix[-1] + gap)
    for end in range(1, count + 1):
        for start in range(end - 1, -1, -1):
            used = prefix[end] - prefix[start] + gap_prefix[end - 1] - gap_prefix[start]
            if used - required_widths[start] > PAGE_CONTENT_WIDTH_MM + 1e-6:
                break
            if first_widths is not None:
                used += first_widths[start] - required_widths[start]
            if used > PAGE_CONTENT_WIDTH_MM + 1e-6:
                continue
            previous = best[start]
            if previous is None:
                continue
            fill = used / PAGE_CONTENT_WIDTH_MM
            candidate = (
                previous[0] + 1,
                max(previous[1], fill),
                previous[2] + (1.0 - fill) ** 2,
                start,
            )
            if best[end] is None or candidate < best[end]:
                best[end] = candidate

    groups = []
    end = count
    while end:
        page = best[end]
        if page is None:
            raise ValueError("模块宽度超出单页可用宽度")
        start = page[3]
        groups.append((start, end))
        end = start
    return list(reversed(groups))

