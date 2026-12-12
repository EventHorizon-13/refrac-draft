from __future__ import annotations

from dataclasses import dataclass
from math import degrees, hypot
from typing import Iterable

from ezdxf.math import ConstructionArc, bulge_to_arc

from refracdraft.domain.models import (
    AnchorSpacing, AnchorType, GeometryType, ModuleParameters, OutlineKind, OutlineSpec, Point2D,
)
from refracdraft.rules import active_rules


def board_anchor_top_offset(anchor_type: AnchorType, embedment_depth_mm: float | None = None) -> float:
    rules = active_rules().anchors
    if anchor_type == AnchorType.DIAMOND:
        return embedment_depth_mm if embedment_depth_mm is not None else rules.diamond_embedment_mm
    return {
        AnchorType.SIDE_INSERT: rules.side_insert_board_depth_mm,
        AnchorType.QUICK_INSERT: rules.quick_insert_board_depth_mm,
        AnchorType.WELDED_M: 0.0,
        AnchorType.WELDED_DIAMOND: 0.0,
    }.get(anchor_type, rules.m_board_depth_mm)


def anchor_spacing_span(spacing: AnchorSpacing, count: int) -> float:
    return sum(spacing) if isinstance(spacing, tuple) else spacing * max(0, count - 1)


@dataclass(frozen=True)
class Polyline:
    points: tuple[tuple[float, float], ...]
    closed: bool = True
    bulges: tuple[float, ...] = ()

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        xs = [p[0] for p in self.points]
        ys = [p[1] for p in self.points]
        return min(xs), min(ys), max(xs), max(ys)

    def transformed(self, sx: float = 1.0, sy: float = 1.0, tx: float = 0.0, ty: float = 0.0) -> "Polyline":
        bulges = self.bulges
        if bulges and abs(sx) != abs(sy):
            raise ValueError("圆弧轮廓不支持非等比缩放")
        if sx * sy < 0:
            bulges = tuple(-bulge for bulge in bulges)
        return Polyline(tuple((x * sx + tx, y * sy + ty) for x, y in self.points), self.closed, bulges)

    def flattened_points(self, sagitta: float = 0.2) -> tuple[tuple[float, float], ...]:
        if not any(self.bulges):
            return self.points
        points = []
        ends = self.points[1:] + (self.points[:1] if self.closed else ())
        for start, end, bulge in zip(self.points, ends, self.bulges):
            points.append(start)
            if bulge:
                center, first, last, radius = bulge_to_arc(start, end, bulge)
                arc = ConstructionArc(center, radius, degrees(first), degrees(last))
                interiors = tuple((p.x, p.y) for p in arc.flattening(sagitta))[1:-1]
                points.extend(reversed(interiors) if bulge < 0 else interiors)
        if not self.closed:
            points.append(self.points[-1])
        return tuple(points)


def rectangle(width: float, height: float) -> Polyline:
    return Polyline(((0.0, 0.0), (width, 0.0), (width, height), (0.0, height)))


def trapezoid(width: float, left_height: float, right_height: float) -> Polyline:
    """A centered end-height taper with both long edges sloped.

    The left and right vertical edges retain their specified lengths. Their
    midpoints share a common horizontal centerline, matching the 正敲/侧敲
    profiles in the supplied manufacturing drawings.
    """
    overall_height = max(left_height, right_height)
    left_bottom = (overall_height - left_height) / 2.0
    right_bottom = (overall_height - right_height) / 2.0
    return Polyline((
        (0.0, left_bottom),
        (width, right_bottom),
        (width, right_bottom + right_height),
        (0.0, left_bottom + left_height),
    ))


def parametric_outline(width: float, height: float, spec: OutlineSpec) -> Polyline:
    """Construct a closed contour from feature dimensions, without block scaling."""
    fw, fh = spec.feature_width_mm, spec.feature_height_mm
    if fw >= width or fh >= height:
        raise ValueError("异形特征尺寸必须小于所在面的宽度和高度")
    if spec.kind == OutlineKind.CORNER_CUT:
        points = ((0, 0), (width - fw, 0), (width, fh), (width, height), (0, height))
    elif spec.kind == OutlineKind.STEP:
        points = ((0, 0), (width - fw, 0), (width - fw, fh),
                  (width, fh), (width, height), (0, height))
    elif spec.kind == OutlineKind.EDGE_NOTCH:
        start = spec.offset_mm
        if start <= 0 or start + fw >= width:
            raise ValueError("开槽起点和槽宽必须位于轮廓顶边内部")
        points = ((0, 0), (start, 0), (start, fh), (start + fw, fh),
                  (start + fw, 0), (width, 0), (width, height), (0, height))
    else:
        raise ValueError(f"未知异形类型: {spec.kind}")
    if spec.mirror_x:
        points = tuple((width - x, y) for x, y in reversed(points))
    return Polyline(tuple((float(x), float(y)) for x, y in points))


def point_in_outline(outline: Polyline, point: tuple[float, float]) -> bool:
    """Include the boundary; reject anchor centres in removed material."""
    x, y = point
    pts = outline.points
    inside = False
    for a, b in zip(pts, pts[1:] + pts[:1]):
        ax, ay = a
        bx, by = b
        cross = (x - ax) * (by - ay) - (y - ay) * (bx - ax)
        if abs(cross) < 1e-8 and min(ax, bx) - 1e-8 <= x <= max(ax, bx) + 1e-8 and min(ay, by) - 1e-8 <= y <= max(ay, by) + 1e-8:
            return True
        if (ay > y) != (by > y):
            hit_x = ax + (y - ay) * (bx - ax) / (by - ay)
            if x < hit_x:
                inside = not inside
    return inside


def module_front_outline(module: ModuleParameters) -> Polyline:
    if module.front_outline:
        return parametric_outline(module.front_width_mm, module.front_height_mm, module.front_outline)
    if module.geometry_type == GeometryType.FRONT_TAPER:
        return trapezoid(module.front_width_mm, module.front_left_height_mm or module.front_height_mm,
                         module.front_right_height_mm or module.front_height_mm)
    return rectangle(module.front_width_mm, module.front_height_mm)


def module_side_outline(module: ModuleParameters) -> Polyline | None:
    if module.geometry_type not in (GeometryType.SIDE_TAPER, GeometryType.REVERSE_TAPER):
        return None
    return trapezoid(
        module.side_length_mm or module.front_width_mm,
        module.side_left_height_mm or module.front_height_mm,
        module.side_right_height_mm or module.front_height_mm,
    )


def scale_template(points: Iterable[tuple[float, float]], width: float, height: float) -> Polyline:
    pts = tuple(points)
    if len(pts) < 3:
        raise ValueError("模板轮廓至少需要 3 个点")
    min_x = min(p[0] for p in pts)
    min_y = min(p[1] for p in pts)
    max_x = max(p[0] for p in pts)
    max_y = max(p[1] for p in pts)
    if max_x <= min_x or max_y <= min_y:
        raise ValueError("模板轮廓边界无效")
    sx, sy = width / (max_x - min_x), height / (max_y - min_y)
    return Polyline(tuple(((x - min_x) * sx, (y - min_y) * sy) for x, y in pts))


def equal_segment_layout(length: float, count: int) -> tuple[float, float]:
    """Return the first center and spacing when each anchor centers in its segment."""
    spacing = length / count
    return spacing / 2.0, spacing


def equal_anchor_positions(width: float, height: float, count: int, edge_offset: float = 50.0) -> list[Point2D]:
    if count <= 0:
        return []
    if count == 1:
        return [Point2D(x=width / 2.0, y=height / 2.0)]
    usable = width - 2.0 * edge_offset
    if usable < 0:
        raise ValueError("锚固件两端留边之和大于夹板面宽度")
    step = usable / (count - 1)
    return [Point2D(x=edge_offset + i * step, y=height / 2.0) for i in range(count)]

