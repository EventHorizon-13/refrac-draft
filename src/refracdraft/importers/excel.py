from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from refracdraft.domain.models import (
    AnchorParameters, AnchorType, BoardFaceFeature, BoardFaceProfile, BoardParameters, BoltType, CutFace, GeometryType, LayoutMode,
    ModuleParameters, Project,
)
from refracdraft.standard_sheet import (
    ANCHOR_TYPE_BY_LABEL, AUTOMATIC, AUTOMATIC_FALLBACK_KEYS, AUTOMATIC_SHEET, COLUMN_SPECS, DEFAULT_ROW, EXCEL_EMPTY_FIELDS,
    EXCEL_KEEP_EMPTY, PROFILE_COLUMNS,
    PROFILE_SHEET, STANDARD_LINK_VERSION, automatic_fields, build_standard_row, legacy_automatic_fields,
    legacy_source_note,
)


SHEET_ALIASES = {
    "modules": {"modules", "模块", "模块参数", "模块清单"},
    "boards": {"boards", "夹板", "夹板参数"},
    "anchors": {"anchors", "锚固件", "锚固件参数"},
}

FIELD_ALIASES = {
    "modules": {
        "module_id": {"模块编号", "编号", "型号", "模块型号"},
        "name": {"模块名称", "名称"},
        "structure_type": {"结构类型", "模块结构", "折叠方式"},
        "geometry_type": {"几何类型", "模块几何", "敲型"},
        "front_width_mm": {"正面宽度", "正面长度", "正面宽度mm", "宽度", "长度"},
        "front_height_mm": {"正面高度", "高度"},
        "expansion_length_mm": {"膨胀长度", "展开长度", "膨胀长度mm"},
        "front_left_height_mm": {"正面左高", "左端高度", "左侧高度", "大头高度", "大头", "长边"},
        "front_right_height_mm": {"正面右高", "右端高度", "右侧高度", "小头高度", "小头", "短边"},
        "side_length_mm": {"侧面长度", "侧面宽度"},
        "side_left_height_mm": {"侧面左高", "侧面左端高度", "侧面大头"},
        "side_right_height_mm": {"侧面右高", "侧面右端高度", "侧面小头"},
        "board_face_width_mm": {"夹板面宽度", "夹板面长度", "夹板宽度"},
        "board_face_height_mm": {"夹板面高度", "夹板高度"},
        "board_face_template_id": {"夹板面类型", "夹板面模板", "异形夹板面"},
        "material": {"材质", "模块材质"},
        "density_kg_m3": {"容重", "密度", "容重kgm3"},
        "production_quantity": {"模块数量", "生产数量", "数量"},
        "source_note": {"备注", "来源说明", "待确认事项"},
    },
    "boards": {
        "module_id": {"模块编号", "编号", "型号", "模块型号"},
        "exists": {"是否有夹板", "有无夹板", "夹板是否存在"},
        "show_upper_board": {"上板图", "上夹板", "单独绘制上夹板"},
        "show_lower_board": {"下板图", "下夹板", "单独绘制下夹板"},
        "material": {"夹板材质", "材质", "夹板"},
        "thickness_mm": {"夹板厚度", "厚度"},
        "opening_mode": {"开口模式", "快插开口", "开口类型"},
        "custom_opening": {"自定义开口坐标", "开口坐标"},
        "source_note": {"备注", "来源说明", "待确认事项"},
    },
    "anchors": {
        "module_id": {"模块编号", "编号", "型号", "模块型号"},
        "exists": {"是否有锚固件", "有无锚固件"},
        "anchor_type": {"锚固件类型", "锚固件形式", "锚固件", "类型"},
        "bolt_type": {"螺栓形式", "焊接螺栓", "螺栓形状", "螺栓类型", "螺栓型式", "焊钉形式"},
        "custom_type_label": {"自定义锚固件名称"},
        "material": {"锚固件材质", "材质"},
        "thread_spec": {"螺纹规格", "规格", "螺纹"},
        "diameter_mm": {"直径", "锚固件直径"},
        "length_mm": {"锚固件长度", "长度"},
        "bolt_exposure_mm": {"螺栓外露长度", "螺栓外露", "外露长度"},
        "embedment_depth_mm": {"嵌入深度", "埋入深度", "锚固件嵌入深度"},
        "count": {"锚固件数量", "锚固件个数", "数量"},
        "layout_mode": {"布置方式", "排列方式"},
        "positions": {"锚固件坐标", "坐标", "位置坐标"},
        "edge_offset_mm": {"端部留边", "边距", "锚固件位置", "位置"},
        "spacing_mm": {"锚固件间距", "间距"},
        "hose_spec": {"胶管规格", "胶管"},
        "dimension_horizontal": {"标注水平定位尺寸", "水平定位尺寸", "是否标注水平定位"},
        "dimension_vertical": {"标注垂直定位尺寸", "垂直定位尺寸", "是否标注垂直定位"},
        "source_note": {"备注", "来源说明", "待确认事项"},
    },
}


def _is_blank(value: Any) -> bool:
    return value is None or isinstance(value, str) and not value.strip()


class _NoStandardRows(ValueError):
    pass


def _has_body_formulas(path: str | Path, sheet_name: str) -> bool:
    wb = load_workbook(path, data_only=False, read_only=True)
    try:
        return any(cell.data_type == "f" for row in wb[sheet_name].iter_rows(min_row=2) for cell in row)
    finally:
        wb.close()


def _rows(ws):
    rows = ws.iter_rows(values_only=True)
    headers = [str(value).strip() if value is not None else "" for value in next(rows, ())]
    for number, row in enumerate(rows, 2):
        if any(not _is_blank(value) for value in row):
            yield number, {header: value for header, value in zip(headers, row) if header}


def _number(value: Any) -> Any:
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "")
        match = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*(?:mm|毫米|kg/m3|kg/m³)?", cleaned, re.I)
        if match:
            return float(match.group(1))
    return value


def _bool(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().lower()
        if v in {"有", "是", "√", "yes", "true", "1", "存在"}:
            return True
        if v in {"无", "否", "×", "no", "false", "0", "不存在"}:
            return False
    return value


def _enum_value(field: str, value: Any) -> Any:
    if not isinstance(value, str):
        return value
    v = value.strip()
    if field == "anchor_type":
        for token, normalized in (("无", "无"), ("焊接M型", "焊接M型"), ("焊接M形", "焊接M型"),
                                  ("焊接菱形", "焊接菱形"), ("M型", "M型"), ("M形", "M型"),
                                  ("菱形", "菱形"), ("旁插", "旁插"), ("快插", "快插")):
            if token in v:
                return normalized
    if field == "bolt_type":
        if "六角" in v:
            return BoltType.HEX.value
        if "直" in v:
            return BoltType.STRAIGHT.value
        if "L" in v.upper() or "弯" in v:
            return BoltType.L.value
        return v
    if field == "geometry_type":
        if "反敲" in v:
            return GeometryType.REVERSE_TAPER
        if "侧敲" in v:
            return "侧敲"
        if "正常敲" in v or "正敲" in v:
            return "正敲"
        if "普通" in v:
            return "普通"
    if field == "structure_type":
        if "半折叠" in v:
            return "半折叠模块"
        if "折叠" in v:
            return "折叠模块"
        if "层叠" in v:
            return "层叠模块"
        if "自定义" in v:
            return "自定义"
    if field == "layout_mode":
        if "均布" in v:
            return "均布"
        if "间距" in v:
            return "指定间距"
        if "坐标" in v:
            return "指定坐标"
    if field == "opening_mode":
        if "标准" in v:
            return "标准开口"
        if "自定义" in v:
            return "自定义开口"
        if "无" in v:
            return "无开口"
    return v


def _normalize_row(row: dict[str, Any], group: str) -> dict[str, Any]:
    aliases = FIELD_ALIASES[group]
    reverse = {alias: field for field, values in aliases.items() for alias in values}
    normalized: dict[str, Any] = {}
    for key, value in row.items():
        if _is_blank(value):
            continue
        key_clean = str(key).strip()
        field = key_clean if key_clean in aliases else reverse.get(key_clean)
        if not field:
            continue
        if field == "module_id":
            value = str(value).strip()
        elif field in {"exists", "show_upper_board", "show_lower_board", "dimension_horizontal", "dimension_vertical"}:
            value = _bool(value)
        elif field == "spacing_mm" and isinstance(value, str):
            if value.strip().startswith("["):
                value = json.loads(value)
            else:
                parts = value.replace("，", ",").split(",")
                value = _number(parts[0]) if len(parts) == 1 else [_number(part) for part in parts]
        elif field in {"front_width_mm", "front_height_mm", "expansion_length_mm", "front_left_height_mm", "front_right_height_mm",
                       "side_length_mm", "side_left_height_mm", "side_right_height_mm", "board_face_width_mm",
                       "board_face_height_mm", "density_kg_m3", "production_quantity", "thickness_mm",
                       "diameter_mm", "length_mm", "embedment_depth_mm", "bolt_exposure_mm", "count", "edge_offset_mm"}:
            value = _number(value)
        elif field in {"geometry_type", "structure_type", "anchor_type", "bolt_type", "layout_mode", "opening_mode"}:
            label = value.strip() if field == "anchor_type" and isinstance(value, str) else ""
            if label != AnchorType.CUSTOM and ANCHOR_TYPE_BY_LABEL.get(label) == AnchorType.CUSTOM:
                normalized["custom_type_label"] = label
                value = AnchorType.CUSTOM
            elif field == "geometry_type" and key_clean != "geometry_type" and isinstance(value, str):
                # Human-facing spreadsheet labels follow the manufacturing names;
                # machine-readable geometry_type columns keep stable legacy IDs.
                label = value.strip()
                if label in ("正常敲", "正敲", "侧敲"):
                    value = GeometryType.FRONT_TAPER if label == "侧敲" else GeometryType.SIDE_TAPER
                else:
                    value = _enum_value(field, value)
            else:
                value = _enum_value(field, value)
        elif field in {"positions", "custom_opening"} and isinstance(value, str):
            value = json.loads(value) if value.strip().startswith("[") else value
        normalized[field] = value
    # Explicit legacy end-height columns take precedence over historical names.
    if group == "modules" and normalized.get("geometry_type") in (
        GeometryType.FRONT_TAPER, GeometryType.SIDE_TAPER,
    ):
        headers = {str(key).strip() for key in row}
        explicit_front = bool(headers & {"front_left_height_mm", "front_right_height_mm", "正面左高", "正面右高", "正面左端高度", "正面右端高度"})
        explicit_side = bool(headers & {"side_left_height_mm", "side_right_height_mm", "侧面左高", "侧面右高", "侧面左端高度", "侧面右端高度", "侧面大头", "侧面小头"})
        if explicit_front != explicit_side:
            normalized["geometry_type"] = GeometryType.FRONT_TAPER if explicit_front else GeometryType.SIDE_TAPER
    if group == "modules" and normalized.get("geometry_type") in (
        GeometryType.FRONT_TAPER, GeometryType.SIDE_TAPER, GeometryType.REVERSE_TAPER,
    ) and (
        normalized.get("geometry_type") in (GeometryType.SIDE_TAPER, GeometryType.REVERSE_TAPER)
        or "side_length_mm" in normalized
    ):
        header_names = {str(name).strip() for name in row}
        for front_field, side_field, generic_headers in (
            ("front_left_height_mm", "side_left_height_mm", {"大头", "大头高度", "长边"}),
            ("front_right_height_mm", "side_right_height_mm", {"小头", "小头高度", "短边"}),
        ):
            if side_field not in normalized and front_field in normalized and header_names & generic_headers:
                target = side_field
                if normalized.get("geometry_type") == GeometryType.REVERSE_TAPER:
                    target = "side_right_height_mm" if side_field == "side_left_height_mm" else "side_left_height_mm"
                normalized[target] = normalized.pop(front_field)
    return normalized


def _profiles(ws) -> dict[str, BoardFaceProfile]:
    features: dict[str, list[BoardFaceFeature]] = {}
    for number, row in _rows(ws):
        try:
            module_id, kind, a, b, c, d, angle, mirror, depth, cut_start, face = (row.get(key) for key in PROFILE_COLUMNS)
            if module_id is None or not str(module_id).strip():
                raise ValueError("缺少编号")
            cuts = features.setdefault(str(module_id).strip(), [])
            face = CutFace(str(face or "").strip() or CutFace.BOARD)
            cut_start = str(cut_start or row.get("起切夹板") or "").strip() or face.starts[0]
            cuts.append(BoardFaceFeature(type=kind, a=a, b=b, c=c, d=d,
                                         cut_depth_mm=_number(depth) if depth not in (None, "", "贯通") else None,
                                         face=face, cut_start=cut_start,
                                         rotation_deg=angle or 0, mirror_x=_bool(mirror) if mirror is not None else False))
        except ValueError as exc:
            raise ValueError(f"「{PROFILE_SHEET}」第 {number} 行：{exc}") from exc
    return {key: BoardFaceProfile(features=value) for key, value in features.items()}


def _import_standard_sheet(
    ws, headers: list[str], profiles: dict[str, BoardFaceProfile],
    fallbacks: dict[str, dict[str, str | bool]] | None, legacy_notes: bool,
    taper_label_versions: dict[str, int] | None = None,
) -> Project:
    aliases = {"模块编号": "编号", "上夹板": "上板图", "下夹板": "下板图"}
    columns = {aliases.get(label, label): index for index, label in enumerate(headers)}
    expected = {spec.label for spec in COLUMN_SPECS}
    if "编号" not in columns or len(columns) != len(headers) or not columns.keys() <= expected:
        raise ValueError("「标准版」表头须包含编号，且不得有未知或重复的列")
    modules = []
    boards = []
    anchors = []
    auto_fields = {}
    for number, row in enumerate(ws.iter_rows(min_row=2, max_col=len(headers)), start=2):
        cells = tuple(cell.value for cell in row)
        if not any(not _is_blank(value) for value in cells):
            continue
        for index in columns.values():
            if row[index].data_type == "e":
                raise ValueError(
                    f"「标准版」{row[index].coordinate} 的公式结果为 {cells[index]}。"
                    "请在 Excel 或 WPS 修正并重新计算、保存后再导入。"
                )
        if _is_blank(cells[columns["编号"]]):
            raise ValueError(f"Excel 第 {number} 行：模块编号不能为空")
        values = DEFAULT_ROW.copy()
        supplied = set()
        cleared = set()
        for spec in COLUMN_SPECS:
            if spec.label not in columns:
                continue
            value = cells[columns[spec.label]]
            if _is_blank(value):
                continue
            supplied.add(spec.key)
            if spec.kind == "check":
                parsed = _bool(value)
                if not isinstance(parsed, bool):
                    raise ValueError(f"Excel 第 {number} 行「{spec.label}」应填 TRUE/FALSE 或是/否")
                values[spec.key] = parsed
            else:
                text = str(value).strip()
                if spec.key in EXCEL_EMPTY_FIELDS and text == EXCEL_KEEP_EMPTY:
                    cleared.add(spec.key)
                    text = ""
                values[spec.key] = text
        version = (taper_label_versions or {}).get(str(values["module_id"]))
        if values["taper_enabled"] and version is not None and "taper_type" in supplied:
            if version < 2:
                # Version 1 used the same physical directions as version 3.
                values["taper_type"] = {"正敲": "正常敲"}.get(values["taper_type"], values["taper_type"])
            elif version == 2:
                # Preserve the physical geometry of previously exported files.
                values["taper_type"] = {"正敲": "侧敲", "正常敲": "侧敲",
                                        "侧敲": "正常敲"}.get(values["taper_type"], values["taper_type"])
        fallback = values.copy() if fallbacks is None else fallbacks.get(values["module_id"], {})
        if fallbacks is None:
            values.update(dict.fromkeys(
                (key for key in legacy_automatic_fields(values) if key in supplied and key not in cleared), AUTOMATIC
            ))
        if legacy_notes and "source_note" not in cleared:
            values["source_note"] = legacy_source_note(values)
        try:
            module, board, anchor = build_standard_row(
                values, board_face_profile=profiles.get(values["module_id"]), fallback=fallback,
            )
        except ValueError as exc:
            raise ValueError(f"Excel 第 {number} 行：{exc}") from exc
        modules.append(module)
        boards.append(board)
        anchors.append(anchor)
        auto_fields[module.module_id] = automatic_fields(values)
    if not modules:
        raise _NoStandardRows("「标准版」工作表没有模块数据")
    missing = profiles.keys() - {module.module_id for module in modules}
    if missing:
        raise ValueError(f"「{PROFILE_SHEET}」包含未知模块：{'，'.join(sorted(missing))}")
    return Project(modules=modules, boards=boards, anchors=anchors, standard_auto_fields=auto_fields,
                   standard_link_version=STANDARD_LINK_VERSION)


def _legacy_defaults(row: dict[str, Any], group: str) -> dict[str, Any]:
    if group == "modules":
        row = ModuleParameters.preserve_saved_taper_geometry(row)
        row.setdefault("front_width_mm", float(DEFAULT_ROW["length_mm"]))
        row.setdefault("front_height_mm", row.get("expansion_length_mm", float(DEFAULT_ROW["expansion_length_mm"])))
        row.setdefault("board_face_width_mm", row["front_width_mm"])
        row.setdefault("board_face_height_mm", float(DEFAULT_ROW["thickness_mm"]))
        if row.get("geometry_type") == GeometryType.FRONT_TAPER:
            row.setdefault("front_left_height_mm", float(DEFAULT_ROW["big_head_mm"]))
            row.setdefault("front_right_height_mm", float(DEFAULT_ROW["small_head_mm"]))
        elif row.get("geometry_type") in (GeometryType.SIDE_TAPER, GeometryType.REVERSE_TAPER):
            reverse = row.get("geometry_type") == GeometryType.REVERSE_TAPER
            row.setdefault("side_length_mm", row["board_face_height_mm"])
            row.setdefault("side_left_height_mm", float(DEFAULT_ROW["small_head_mm" if reverse else "big_head_mm"]))
            row.setdefault("side_right_height_mm", float(DEFAULT_ROW["big_head_mm" if reverse else "small_head_mm"]))
    elif group == "anchors":
        row.setdefault("exists", len(row) > 1)
        positions = row.get("positions")
        if isinstance(positions, list) and positions:
            row.setdefault("count", len(positions))
        row.setdefault("layout_mode", LayoutMode.EXPLICIT if positions else
                       LayoutMode.FIXED_SPACING if "spacing_mm" in row else LayoutMode.EQUAL_SEGMENTS)
        if row["layout_mode"] == LayoutMode.FIXED_SPACING:
            row.setdefault("spacing_mm", float(DEFAULT_ROW["anchor_spacing_mm"]))
    return row


def _import_legacy_sheets(wb) -> Project:
    found = {"modules": [], "boards": [], "anchors": []}
    models = {"modules": ModuleParameters, "boards": BoardParameters, "anchors": AnchorParameters}
    for ws in wb.worksheets:
        name = ws.title.strip().lower()
        for group, aliases in SHEET_ALIASES.items():
            if name in aliases:
                rows = []
                for number, raw in _rows(ws):
                    try:
                        row = _normalize_row(raw, group)
                        if "module_id" not in row:
                            raise ValueError("模块编号不能为空")
                        rows.append(models[group].model_validate(_legacy_defaults(row, group)))
                    except ValueError as exc:
                        raise ValueError(f"「{ws.title}」第 {number} 行：{exc}") from exc
                found[group] = rows
                break
    if not found["modules"]:
        raise ValueError("Excel 中未找到「模块参数」工作表")
    return Project(**found)


def import_project_xlsx(path: str | Path) -> Project:
    wb = load_workbook(path, data_only=True, read_only=True)
    try:
        labels = {spec.label for spec in COLUMN_SPECS}
        for ws in wb.worksheets:
            row = next(ws.iter_rows(max_row=1, values_only=True), ())
            headers = [str(value).strip() if value is not None else "" for value in row]
            while headers and not headers[-1]:
                headers.pop()
            standard_headers = {
                frozenset(labels),
                frozenset(labels - {"螺栓外露长度"}),
                frozenset(labels - {"螺栓形式"}),
                frozenset(labels - {"螺栓外露长度", "螺栓形式"}),
            }
            if ws.title.strip() == "标准版" or frozenset(headers) in standard_headers:
                profiles = _profiles(wb[PROFILE_SHEET]) if PROFILE_SHEET in wb.sheetnames else {}
                fallbacks = None
                legacy_notes = True
                taper_label_versions = {}
                if AUTOMATIC_SHEET in wb.sheetnames:
                    automatic_sheet = wb[AUTOMATIC_SHEET]
                    settings_headers = next(automatic_sheet.iter_rows(max_row=1, values_only=True), ())
                    legacy_notes = "standard_link_version" not in settings_headers
                    version_index = (settings_headers.index("taper_label_version")
                                     if "taper_label_version" in settings_headers else None)
                    fallbacks = {}
                    for row in automatic_sheet.iter_rows(min_row=2, values_only=True):
                        if not row or row[0] is None:
                            continue
                        module_id = str(row[0])
                        fallbacks[module_id] = {key: str(value) for key, value in zip(AUTOMATIC_FALLBACK_KEYS, row[1:])
                                                if value is not None}
                        taper_label_versions[module_id] = (int(row[version_index])
                            if version_index is not None and version_index < len(row)
                            and row[version_index] is not None else 1)
                try:
                    return _import_standard_sheet(ws, headers, profiles, fallbacks, legacy_notes, taper_label_versions)
                except _NoStandardRows as exc:
                    if _has_body_formulas(path, ws.title):
                        raise ValueError(
                            f"「{ws.title}」包含公式，但没有可导入的计算结果。"
                            "请在 Excel 或 WPS 确认编号和尺寸已显示，重新计算并保存后再导入；"
                            "若仍有 #VALUE! 等错误，请先修正公式。"
                        ) from exc
                    raise
        return _import_legacy_sheets(wb)
    finally:
        wb.close()

