from __future__ import annotations

import re

from refracdraft.domain.models import AnchorParameters, AnchorType, BoltType
from refracdraft.geometry.primitives import Polyline, rectangle
from refracdraft.reference.library import ReferenceLibrary, SymbolGeometry


def _bolt_diameter(anchor: AnchorParameters) -> float:
    thread = re.match(r"M(\d+(?:\.\d+)?)", anchor.thread_spec, flags=re.IGNORECASE)
    return float(thread[1]) if thread else 8.0


def _center_line(foot_y: float, exposure: float) -> tuple[Polyline, int, int, str]:
    return (
        Polyline(((0.0, foot_y), (0.0, exposure)), closed=False),
        1,
        13,
        "CENTER2",
    )


def _welded_l_parts(
    reference: ReferenceLibrary, anchor: AnchorParameters, exposure: float, embedded: float,
) -> tuple[Polyline, ...]:
    """Place the source L-foot and tip at their specified axial positions."""
    foot_y = -embedded
    size = _bolt_diameter(anchor) / 8.0
    profile = reference.welded_bolt_profile
    source_tip = min(y for line in profile for _, y in line.points)
    # Between the bend tangent and the start of the tip, the shaft is straight.
    bend_end, tip_start = 10.25, 78.0
    span = exposure - foot_y
    minimum_span = (bend_end - source_tip - tip_start) * size
    if span <= minimum_span:
        raise ValueError("螺栓长度不足以容纳 L 形折弯和端部")

    def axial(y: float) -> float:
        y = -y
        if y <= bend_end:
            return foot_y + y * size
        if y >= tip_start:
            return exposure - (-source_tip - y) * size
        return foot_y + bend_end * size + (y - bend_end) / (tip_start - bend_end) * (span - minimum_span)

    # Both coordinates are reversed (a 180° rotation). The bend bulge and end
    # proportions survive, including when the exterior length changes.
    return tuple(
        Polyline(tuple((-x * size, axial(y)) for x, y in line.points), line.closed, line.bulges)
        for line in profile
    )


def _welded_hex_parts(
    reference: ReferenceLibrary, anchor: AnchorParameters, exposure: float, embedded: float,
) -> tuple[Polyline, ...]:
    size = _bolt_diameter(anchor) / 8.0
    symbol = reference.welded_hex_bolt_symbol
    ys = [point[1] for line in symbol.polylines for point in line.points]
    if not ys:
        raise ValueError("参考 DXF 的六角头螺栓图块没有可用轮廓")
    source_top, source_bottom = max(ys), min(ys)
    if source_top - source_bottom <= 14.0:
        raise ValueError("参考 DXF 的六角头螺栓图块长度无效")
    # Keep the source head (6 mm) and tip (6.26 mm at M8) proportions and
    # stretch the straight shank between them.
    source_head = source_top - 6.0
    source_tip = source_bottom + 6.26
    foot_y = -embedded
    span = exposure - foot_y
    head_height = (source_top - source_head) * size
    tip_height = (source_tip - source_bottom) * size
    if span <= head_height + tip_height:
        raise ValueError("螺栓长度不足以容纳六角头和端部")
    shank_span = span - head_height - tip_height

    def axial(y: float) -> float:
        if y >= source_head:
            return foot_y + (source_top - y) * size
        if y <= source_tip:
            return exposure - (y - source_bottom) * size
        proportion = (source_head - y) / (source_head - source_tip)
        return foot_y + head_height + proportion * shank_span

    # axial() mirrors the source Y axis, so any circular bulges flip sign.
    return tuple(
        Polyline(
            tuple((x * size, axial(y)) for x, y in line.points),
            line.closed,
            tuple(-bulge for bulge in line.bulges),
        )
        for line in symbol.polylines
    )


def _welded_straight_parts(exposure: float, embedded: float, diameter: float) -> tuple[Polyline, ...]:
    foot_y = -embedded
    if exposure - foot_y <= 0:
        raise ValueError("螺栓长度必须大于 0")
    shaft = rectangle(diameter, exposure - foot_y).transformed(tx=-diameter / 2.0, ty=foot_y)
    return (shaft,)


def welded_bolt_symbol(
    reference: ReferenceLibrary, anchor: AnchorParameters, exposure: float | None, embedded: float,
) -> SymbolGeometry:
    """Place the selected welded bolt form while keeping the anchor body independent."""
    foot_y = -embedded
    parts: list[Polyline] = []
    if anchor.anchor_type == AnchorType.WELDED_DIAMOND:
        shoe = reference.welded_diamond_shoe.polylines
        shoe_top = max(line.bounds[3] for line in shoe)
        parts.extend(line.transformed(ty=foot_y - shoe_top) for line in shoe)

    if exposure is None:
        # The actual shaft length is unknown, not zero. Keep only known body geometry.
        return SymbolGeometry(tuple(parts), (7,) * len(parts), (13,) * len(parts),
                              ("CONTINUOUS",) * len(parts))
    if anchor.bolt_type == BoltType.HEX:
        parts.extend(_welded_hex_parts(reference, anchor, exposure, embedded))
    elif anchor.bolt_type == BoltType.STRAIGHT:
        parts.extend(_welded_straight_parts(exposure, embedded, _bolt_diameter(anchor)))
    else:
        parts.extend(_welded_l_parts(reference, anchor, exposure, embedded))

    center = _center_line(foot_y, exposure)
    return SymbolGeometry(
        (*parts, center[0]),
        (7,) * len(parts) + (center[1],),
        (13,) * len(parts) + (center[2],),
        ("CONTINUOUS",) * len(parts) + (center[3],),
    )


def welded_side_symbol(
    reference: ReferenceLibrary, anchor: AnchorParameters, mounting_x: float, center_y: float,
    exposure: float | None, embedded: float,
) -> SymbolGeometry:
    """Project the anchor body and the independently selected bolt form."""
    shape = AnchorType.DIAMOND if anchor.anchor_type == AnchorType.WELDED_DIAMOND else AnchorType.M_SHAPE
    body = reference.side_anchor_symbol(shape.value)
    start = min(line.bounds[0] for line in body.polylines)
    bottom = min(line.bounds[1] for line in body.polylines)
    top = max(line.bounds[3] for line in body.polylines)
    scale_y = anchor.length_mm / (top - bottom) if anchor.length_mm else 1.0
    joint = mounting_x + embedded
    body_lines = tuple(line.transformed(
        sy=scale_y, tx=joint - start, ty=center_y - (bottom + top) / 2 * scale_y,
    ) for line in body.polylines)

    if exposure is None:
        return SymbolGeometry(body_lines, body.colors, body.lineweights, body.linetypes)
    diameter = _bolt_diameter(anchor)
    tip = mounting_x - exposure
    shank = rectangle(exposure + embedded, diameter).transformed(tx=tip, ty=center_y - diameter / 2)
    center = Polyline(((tip, center_y), (joint, center_y)), closed=False)
    extra_polylines: tuple[Polyline, ...] = ()
    if anchor.bolt_type == BoltType.HEX:
        size = diameter / 8.0
        head_length = min(6.0 * size, max(0.0, (exposure + embedded) * 0.45))
        head_height = 13.0 * size
        if head_length > 0:
            extra_polylines = (
                rectangle(head_length, head_height).transformed(
                    tx=joint - head_length, ty=center_y - head_height / 2.0,
                ),
            )
    return SymbolGeometry(
        (*body_lines, shank, *extra_polylines, center),
        (*body.colors, 7, *(7,) * len(extra_polylines), 1),
        (*body.lineweights, 13, *(13,) * len(extra_polylines), 13),
        (*body.linetypes, "CONTINUOUS", *("CONTINUOUS",) * len(extra_polylines), "CENTER2"),
    )
