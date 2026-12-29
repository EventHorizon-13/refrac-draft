from __future__ import annotations

from dataclasses import dataclass, replace
from functools import cached_property
import json
from math import copysign, hypot, isclose, radians, tan
from pathlib import Path
from typing import Literal

import ezdxf
from ezdxf.disassemble import recursive_decompose
from ezdxf.path import make_path

from refracdraft.geometry.primitives import Polyline


BOARD_FACE_BLOCKS: dict[str, str] = {
    "m-anchor": "动态模块-M形锚固件-夹板面",
    "diamond-anchor": "动态模块-菱形锚固件-夹板面",
    "no-anchor": "动态模块-无锚固件-夹板面",
    "side-insert": "动态模块-旁插锚固件-夹板面",
    "side-insert-irregular-1": "动态模块-旁插锚固件-异形1-夹板面",
    "side-insert-irregular-2": "动态模块-旁插锚固件-异形2-夹板面",
    "side-insert-irregular-3": "动态模块-旁插锚固件-异形3-夹板面",
    "side-insert-irregular-4": "动态模块-旁插锚固件-异形4-夹板面",
    "irregular-2": "动态模块-异形2-夹板面",
    "irregular-3": "动态模块-异形3-夹板面",
    "irregular-4": "动态模块-异形4-夹板面",
    "irregular-5": "动态模块-异形5-夹板面",
    "irregular-7": "动态模块-异形7-夹板面",
    "no-anchor-irregular-5": "动态模块-无锚固件-异形5-夹板面",
    "welded-diamond": "动态模块-焊接菱形锚固件2-夹板面",
}

ANCHOR_SYMBOL_BLOCKS: dict[str, str] = {
    # These two nested block representations are currently mapped to visible plan-view
    # symbols. Other candidate blocks contain patterns/profile geometry that still need
    # confirmation before they can be treated as a single anchor symbol.
    "m-shaped": "动态模块-M形锚固件-夹板面",
    "diamond": "动态模块-菱形锚固件-夹板面",
}

INSERT_ANCHOR_NAMES = frozenset(("旁插", "快插"))


def _anchor_polyline(entity) -> Polyline | None:
    """Keep source circular edges editable as DXF polyline bulges."""
    kind = entity.dxftype()
    if kind == "LWPOLYLINE":
        points = tuple((p.x, p.y) for p in entity.vertices_in_wcs())
        sign = -1 if entity.dxf.extrusion.z < 0 else 1
        bulges = tuple(sign * float(bulge) for (bulge,) in entity.get_points("b"))
        return Polyline(points, entity.closed, bulges if any(bulges) else ())
    if kind == "CIRCLE":
        center = entity.ocs().to_wcs(entity.dxf.center)
        radius = entity.dxf.radius
        return Polyline(((center.x - radius, center.y), (center.x + radius, center.y)), True, (1.0, 1.0))
    if kind == "ARC":
        start, end = entity.start_point, entity.end_point
        sweep = (entity.dxf.end_angle - entity.dxf.start_angle) % 360
        sign = -1 if entity.dxf.extrusion.z < 0 else 1
        bulge = sign * tan(radians(sweep) / 4)
        return Polyline(((start.x, start.y), (end.x, end.y)), False, (bulge, 0.0))
    return None


@dataclass(frozen=True)
class SymbolGeometry:
    polylines: tuple[Polyline, ...]
    colors: tuple[int, ...] = ()
    lineweights: tuple[int, ...] = ()
    linetypes: tuple[str, ...] = ()


def _resize_pin(symbol: SymbolGeometry, length_mm: float | None, *, diamond: bool = False) -> SymbolGeometry:
    if length_mm is None or not symbol.polylines:
        return symbol
    half = max(abs(y) for line in symbol.polylines for _, y in line.points)
    target = length_mm / 2
    if half == 0 or isclose(half, target, rel_tol=0, abs_tol=1e-8):
        return symbol

    core = min(46.0, half / 2, target * 0.8)

    def move_y(y: float) -> float:
        distance = abs(y)
        if not diamond:
            # M profiles have straight pins from fixed roots to two end caps.
            return copysign(target, y) if isclose(distance, half, rel_tol=0, abs_tol=1e-5) else y
        # The diamond block integrates the pin and its end contours. Keep the
        # central housing and adjust the outer profiles to meet the pin tips.
        if distance <= core:
            return y
        return copysign(core + (distance - core) / (half - core) * (target - core), y)

    return replace(symbol, polylines=tuple(
        replace(line, points=tuple((x, move_y(y)) for x, y in line.points))
        for line in symbol.polylines
    ))


class ReferenceLibrary:
    """Read-only extractor for the supplied reference DXF.

    The source file is never saved. ACAD dynamic-block metadata is not rewritten;
    visible source geometry is extracted for parameterized output.
    """

    def __init__(self, dxf_path: str | Path):
        self.path = Path(dxf_path)
        self.dxf_path = self.path
        if not self.path.exists():
            raise FileNotFoundError(self.path)
        self.doc = ezdxf.readfile(self.path)

    def _entity_aci_color(self, entity) -> int:
        color = int(entity.dxf.get("color", 256))
        if color in (0, 256):
            layer_name = entity.dxf.get("layer", "0")
            try:
                color = int(self.doc.layers.get(layer_name).dxf.color)
            except Exception:
                color = 7
        return abs(color) or 7

    def _entity_lineweight(self, entity) -> int:
        lineweight = int(entity.dxf.get("lineweight", -1))
        if lineweight < 0:
            layer_name = entity.dxf.get("layer", "0")
            try:
                lineweight = int(self.doc.layers.get(layer_name).dxf.lineweight)
            except Exception:
                lineweight = -1
        return 25 if lineweight < 0 else lineweight

    def _entity_linetype(self, entity) -> str:
        linetype = str(entity.dxf.get("linetype", "BYLAYER") or "BYLAYER").upper()
        if linetype in {"BYBLOCK", ""}:
            return "CONTINUOUS"
        if linetype == "BYLAYER":
            layer_name = entity.dxf.get("layer", "0")
            try:
                linetype = str(self.doc.layers.get(layer_name).dxf.get("linetype", "CONTINUOUS"))
            except Exception:
                linetype = "CONTINUOUS"
        return linetype.upper() or "CONTINUOUS"

    def board_outline(self, template_id: str) -> Polyline:
        block_name = BOARD_FACE_BLOCKS.get(template_id, template_id)
        if block_name not in self.doc.blocks:
            raise KeyError(f"参考 DXF 中不存在夹板面模板: {template_id}")
        block = self.doc.blocks[block_name]
        candidates: list[tuple[float, list[tuple[float, float]]]] = []
        for entity in block:
            if entity.dxftype() != "LWPOLYLINE":
                continue
            path = make_path(entity)
            pts = [(float(v.x), float(v.y)) for v in path.flattening(distance=0.25)]
            if len(pts) < 3:
                continue
            area = abs(sum(pts[i][0] * pts[(i + 1) % len(pts)][1] -
                           pts[(i + 1) % len(pts)][0] * pts[i][1]
                           for i in range(len(pts))) / 2.0)
            candidates.append((area, pts))
        if not candidates:
            raise ValueError(f"夹板面模板 {block_name} 中没有可用的 LWPOLYLINE 轮廓")
        _, points = max(candidates, key=lambda item: item[0])
        # The source includes one visually closed polyline whose DXF closed flag is false.
        if len(points) > 2 and hypot(points[0][0] - points[-1][0], points[0][1] - points[-1][1]) < 1e-5:
            points = points[:-1]
        return Polyline(tuple(points), closed=True)

    def anchor_symbol(self, symbol_id: str) -> SymbolGeometry:
        block_name = ANCHOR_SYMBOL_BLOCKS.get(symbol_id)
        if not block_name:
            raise KeyError(f"尚未建立锚固件符号映射: {symbol_id}")
        block = self.doc.blocks[block_name]
        inserts = [entity for entity in block if entity.dxftype() == "INSERT"]
        if not inserts:
            return SymbolGeometry(())
        symbol_entities = list(recursive_decompose(inserts))
        polylines: list[Polyline] = []
        colors: list[int] = []
        lineweights: list[int] = []
        linetypes: list[str] = []
        for entity in symbol_entities:
            try:
                path = make_path(entity)
                pts = [(float(v.x), float(v.y)) for v in path.flattening(distance=0.35)]
                if len(pts) >= 2:
                    closed = len(pts) > 2 and hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-4
                    if closed:
                        pts = pts[:-1]
                    polylines.append(Polyline(tuple(pts), closed=closed))
                    colors.append(self._entity_aci_color(entity))
                    lineweights.append(self._entity_lineweight(entity))
                    linetypes.append(self._entity_linetype(entity))
            except (TypeError, AttributeError, ValueError):
                continue
        if not polylines:
            return SymbolGeometry(())
        xs = [p[0] for line in polylines for p in line.points]
        ys = [p[1] for line in polylines for p in line.points]
        cx, cy = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
        normalized = tuple(line.transformed(tx=-cx, ty=-cy) for line in polylines)
        return SymbolGeometry(normalized, tuple(colors), tuple(lineweights), tuple(linetypes))


    def symbol_from_block(
        self, block_name: str, *, preserve_arcs: bool = False, rotate_left: bool = False,
        origin: tuple[float, float] | Literal["base_point"] | None = None,
        allowed_types: frozenset[str] | None = None, deduplicate: bool = False,
    ) -> SymbolGeometry:
        """Extract editable linework relative to a supplied point or the bounds center."""
        if block_name not in self.doc.blocks:
            raise KeyError(f"参考 DXF 中不存在图块: {block_name}")
        block = self.doc.blocks[block_name]
        entities = list(recursive_decompose(block))
        polylines: list[Polyline] = []
        colors: list[int] = []
        lineweights: list[int] = []
        linetypes: list[str] = []
        seen: set[tuple] = set()
        for entity in entities:
            if allowed_types is not None and entity.dxftype() not in allowed_types:
                continue
            try:
                polyline = _anchor_polyline(entity) if preserve_arcs else None
                if polyline is None:
                    path = make_path(entity)
                    pts = [(float(v.x), float(v.y)) for v in path.flattening(distance=0.35)]
                    if len(pts) < 2:
                        continue
                    closed = len(pts) > 2 and hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-4
                    polyline = Polyline(tuple(pts[:-1] if closed else pts), closed)
                if rotate_left:
                    polyline = Polyline(
                        tuple((-y, x) for x, y in polyline.points), polyline.closed, polyline.bulges,
                    )
                if deduplicate:
                    key = (polyline.points, polyline.closed, polyline.bulges)
                    if key in seen:
                        continue
                    seen.add(key)
                polylines.append(polyline)
                colors.append(self._entity_aci_color(entity))
                lineweights.append(self._entity_lineweight(entity))
                linetypes.append(self._entity_linetype(entity))
            except (TypeError, AttributeError, ValueError):
                continue
        if not polylines:
            return SymbolGeometry(())
        if origin == "base_point":
            base = block.block.dxf.base_point
            origin = (base.x, base.y)
        elif origin is None:
            xs = [p[0] for line in polylines for p in line.points]
            ys = [p[1] for line in polylines for p in line.points]
            origin = ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)
        cx, cy = origin
        return SymbolGeometry(tuple(line.transformed(tx=-cx, ty=-cy) for line in polylines),
                              tuple(colors), tuple(lineweights), tuple(linetypes))

    def stacked_front_lines(
        self, width_mm: float, height_mm: float,
        left_height_mm: float | None = None, right_height_mm: float | None = None,
    ) -> tuple[Polyline, ...]:
        """Position the source DXF marks without changing their lengths.

        Source block `动态模块-无锚固件-上` inserts `*U824` at (300, 0), scale 1.8.
        The source block uses a 300 x 300 local view with its top edge at y=0.
        """
        source = self.doc.blocks["*U824"]
        left_height = left_height_mm if left_height_mm is not None else height_mm
        right_height = right_height_mm if right_height_mm is not None else height_mm
        slope = (right_height - left_height) / width_mm
        result: list[Polyline] = []
        for entity in source:
            if entity.dxftype() != "LINE":
                continue
            start = entity.dxf.start
            end = entity.dxf.end
            length = 1.8 * hypot(end.x - start.x, end.y - start.y)
            inset = -1.8 * max(start.x, end.x)
            position = (300 + 1.8 * (start.y + end.y) / 2) / 300
            # Interpolate between the centered taper's lower and upper edges.
            inclination = (position - 0.5) * slope
            run = length / hypot(1, inclination)
            x = min(width_mm, max(run, width_mm - inset))
            y = height_mm / 2 + (position - 0.5) * (left_height + slope * x)
            points = ((x - run, y - inclination * run), (x, y))
            result.append(Polyline(points if start.x < end.x else points[::-1], closed=False))
        return tuple(result)

    def side_expansion_lines(
        self,
        width_mm: float,
        height_mm: float,
        left_height_mm: float,
        right_height_mm: float,
    ) -> tuple[Polyline, ...]:
        return self.stacked_front_lines(width_mm, height_mm, left_height_mm, right_height_mm)

    @cached_property
    def welded_bolt_profile(self) -> tuple[Polyline, ...]:
        # The two visible contours from the named block. Its hatch duplicates
        # the threaded outline and its red datum lines are construction geometry.
        return tuple(
            _anchor_polyline(entity)
            for entity in self.doc.blocks["动态螺栓-L形"].query("LWPOLYLINE")
        )

    @cached_property
    def welded_diamond_shoe(self) -> SymbolGeometry:
        # Visible nested shoe in 动态模块-焊接菱形锚固件2-夹板面 → *U298 → *U297.
        return self.symbol_from_block("G$C705DAB1D", preserve_arcs=True)

    @cached_property
    def welded_hex_bolt_symbol(self) -> SymbolGeometry:
        """Visible hex-head outlines without hatch boundaries or duplicate edges."""
        return self.symbol_from_block(
            "六角头螺栓",
            preserve_arcs=True,
            allowed_types=frozenset({"LINE", "LWPOLYLINE"}),
            deduplicate=True,
        )

    def front_anchor_symbol(self, anchor_type: str, pin_length_mm: float | None = None) -> SymbolGeometry:
        if anchor_type in INSERT_ANCHOR_NAMES:
            return self.symbol_from_block("旁插锚固件3", preserve_arcs=True)
        blocks = {"M型": "*U168", "菱形": "*U163"}
        if anchor_type not in blocks:
            raise KeyError(f"尚未确认 {anchor_type} 的正面锚固件图块")
        return _resize_pin(self.symbol_from_block(blocks[anchor_type]), pin_length_mm,
                           diamond=anchor_type == "菱形")

    def side_anchor_symbol(self, anchor_type: str, pin_length_mm: float | None = None) -> SymbolGeometry:
        if anchor_type in INSERT_ANCHOR_NAMES:
            return self.symbol_from_block("旁插锚固件-侧面", preserve_arcs=True, rotate_left=True)
        if anchor_type == "M型":
            # 动态模块-M形锚固件-膨胀面 uses *U324. The raw block is already in the
            # vertical expansion-face orientation, but the manufactured profile faces the
            # opposite direction from the accepted side view.
            source = _resize_pin(self.symbol_from_block("*U324"), pin_length_mm)
            return SymbolGeometry(
                tuple(line.transformed(sx=-1.0) for line in source.polylines),
                source.colors,
                source.lineweights,
                source.linetypes,
            )
        if anchor_type == "菱形":
            # 动态模块-菱形锚固件-膨胀面1 uses *U476 at scale .2291667. Its local
            # narrow-x/long-y orientation is already the required side profile.
            source = self.symbol_from_block("*U476")
            scale = 0.2291666666666666
            # The expansion-face view looks from the opposite side, so the side profile
            # is mirrored horizontally before placement. Only the two narrow central
            # axis lines stay dashed; the manufactured outer profile and end caps are solid.
            polylines = tuple(line.transformed(sx=-scale, sy=scale) for line in source.polylines)
            linetypes = []
            for line, linetype in zip(polylines, source.linetypes):
                xs = [point[0] for point in line.points]
                is_center_axis = (
                    len(line.points) == 2
                    and max(xs) - min(xs) < 0.05
                    and -0.6 <= min(xs) <= 1.5
                )
                linetypes.append(linetype if is_center_axis else "CONTINUOUS")
            return _resize_pin(SymbolGeometry(polylines, source.colors, source.lineweights, tuple(linetypes)),
                               pin_length_mm, diamond=True)
        raise KeyError(f"尚未确认 {anchor_type} 的膨胀面锚固件图块")

    def insert_anchor_board_symbol(self) -> SymbolGeometry:
        return self.symbol_from_block("旁插锚固件1", preserve_arcs=True)


    def standard_opening(self, anchor_type: str) -> tuple[Polyline, ...]:
        """Return the sample-derived standard board opening for an anchor type.

        The quick-insert contour is traced from the vector-rendered B10 board-face mark
        in the supplied PDF. It is explicitly marked as a candidate pending user confirmation.
        """
        if anchor_type != "快插":
            raise KeyError(f"尚未建立 {anchor_type} 锚固件的标准夹板开口")
        path = self.dxf_path.parent / "derived" / "quick_insert_opening_candidate.json"
        if not path.exists():
            raise FileNotFoundError(f"缺少标准开口模板：{path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        return tuple(Polyline(tuple((float(x), float(y)) for x, y in contour["points"]),
                              closed=bool(contour.get("closed", True)))
                     for contour in data["contours"])

    def board_face_catalog(self) -> list[dict[str, object]]:
        catalog = []
        for template_id, block_name in BOARD_FACE_BLOCKS.items():
            block = self.doc.blocks[block_name]
            outline = self.board_outline(template_id)
            min_x, min_y, max_x, max_y = outline.bounds
            catalog.append({
                "id": template_id,
                "block_name": block_name,
                "vertex_count": len(outline.points),
                "bounds_mm": [round(min_x, 3), round(min_y, 3), round(max_x, 3), round(max_y, 3)],
                "nested_inserts": [e.dxf.name for e in block if e.dxftype() == "INSERT"],
                "attdefs": [e.dxf.tag for e in block if e.dxftype() == "ATTDEF"],
            })
        return catalog
