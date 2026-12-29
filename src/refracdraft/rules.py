from __future__ import annotations

from functools import cache
import os
from pathlib import Path
import re
from string import Formatter
import tomllib
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator, model_validator

from refracdraft.domain.models import AnchorType, WELDED_ANCHOR_TYPES
from refracdraft.resources import application_directory


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]
Nonnegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Coordinate = Annotated[float, Field(allow_inf_nan=False)]
Length = Annotated[int, Field(gt=0)]
Aci = Annotated[int, Field(ge=1, le=255)]

WELD_FIELDS = {
    "bolt_length_mm": 1.0, "exposure_mm": 1.0, "embedment_mm": 1.0,
    "thread": "M10", "anchor_type": "焊接M型", "module_id": "M1",
}


def _validate_template(template: str, fields: dict[str, object]) -> str:
    for _, name, spec, conversion in Formatter().parse(template):
        if name is None:
            continue
        if name not in fields:
            raise ValueError(f"未知占位符 {{{name}}}，可用：{', '.join(fields)}")
        if conversion or (spec and (isinstance(fields[name], str) or not re.fullmatch(r"g|\.[0-9]f", spec))):
            raise ValueError(f"占位符 {{{name}}} 格式有误，数值可用 :g 或 :.0f 至 :.9f")
    return template


class RuleConfigError(ValueError):
    pass


class RuleSection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Menus(RuleSection):
    module_materials: tuple[Name, ...]
    board_types: tuple[Name, ...]
    anchor_materials: tuple[Name, ...]
    thread_specs: tuple[Name, ...]
    pin_diameters_mm: tuple[Positive, ...]
    hose_specs: tuple[Name, ...]
    m_anchor_lengths_mm: tuple[Length, ...]
    diamond_anchor_lengths_mm: tuple[Length, ...]
    insert_anchor_lengths_mm: tuple[Length, ...]
    welded_m_anchor_lengths_mm: tuple[Length, ...] | None = None
    welded_diamond_anchor_lengths_mm: tuple[Length, ...] = ()
    embedment_depths_mm: tuple[Positive, ...] = ()
    bolt_exposures_mm: tuple[Positive, ...] = ()

    @field_validator("*")
    @classmethod
    def distinct_options(cls, options, info):
        optional = {"welded_m_anchor_lengths_mm", "welded_diamond_anchor_lengths_mm", "embedment_depths_mm", "bolt_exposures_mm"}
        if (not options and info.field_name not in optional) or (options and len(set(options)) != len(options)):
            raise ValueError("必选列表必须非空，选项不能重复")
        return options


class Defaults(RuleSection):
    module_material: Name
    board_type: Name
    anchor_material: Name
    thread_spec: Name
    pin_diameter_mm: Positive
    hose_spec: Name
    length_mm: Positive
    expansion_length_mm: Positive
    thickness_mm: Positive
    density_kg_m3: Positive
    production_quantity: Length
    taper_enabled: bool
    big_head_mm: Positive
    small_head_mm: Positive
    taper_type: Literal["正常敲", "侧敲", "反敲"]
    board_exists: bool
    show_upper_board: bool
    show_lower_board: bool
    anchor_enabled: bool
    anchor_type: Name
    anchor_position_mm: Positive | Literal["均分"]
    anchor_spacing_mm: Positive
    anchor_count: Length
    anchor_length_mm: Positive
    bolt_exposure_mm: Positive | None = None
    automatic_fields: tuple[Literal[
        "structure_type", "board_material", "anchor_material", "hose_spec", "anchor_length_mm", "source_note",
    ], ...]

    @model_validator(mode="after")
    def check_taper(self) -> Defaults:
        if self.big_head_mm <= self.small_head_mm:
            raise ValueError("big_head_mm 必须大于 small_head_mm")
        return self


class Automatic(RuleSection):
    half_fold_above_mm: Positive
    board_density_at_most_kg_m3: Positive
    board_at_or_below: Name
    board_above: Name
    anchor_grade_at_least: Positive
    anchor_material_at_or_above: Name
    anchor_material_below: Name
    hose_by_thread: dict[Name, Name]
    pin_allowance_mm: Nonnegative
    insert_allowance_mm: Nonnegative
    insert_standard_length_below_mm: Positive
    insert_note: str
    other_front_allowance_mm: Nonnegative
    other_min_allowance_mm: Nonnegative
    other_max_allowance_mm: Nonnegative
    other_default_allowance_mm: Nonnegative

    @field_validator("hose_by_thread")
    @classmethod
    def normalize_thread_keys(cls, mapping: dict[str, str]) -> dict[str, str]:
        upper = {key.upper(): value for key, value in mapping.items()}
        if len(upper) != len(mapping):
            raise ValueError("螺栓规格重复")
        return upper

    @model_validator(mode="after")
    def check_allowance(self) -> Automatic:
        if self.other_min_allowance_mm > self.other_max_allowance_mm:
            raise ValueError("other_min_allowance_mm 不得大于 other_max_allowance_mm")
        return self


class Remarks(RuleSection):
    welded_m: str
    welded_diamond: str
    welded_m_leader: str
    welded_diamond_leader: str
    front_taper: str
    side_taper: str
    reverse_taper: str = "反敲"
    separator: str
    by_anchor: dict[Name, str] = Field(default_factory=dict)

    @field_validator("welded_m", "welded_diamond", "welded_m_leader", "welded_diamond_leader")
    @classmethod
    def validate_welded_template(cls, value: str) -> str:
        return _validate_template(value, WELD_FIELDS)


class Labels(RuleSection):
    name: str
    material: str
    anchor: str
    anchor_length: str
    quantity: str
    density: str
    supplies: str
    supplies_no_hose: str = "7、{board}"
    remark: str
    missing: Name
    no_anchor: Name
    no_hose: Name
    missing_hose: Name
    no_board: Name
    plain_board: Name
    top_board: Name
    bottom_board: Name
    page_number: str
    footer_separator: str

    @field_validator("name", "material", "anchor", "anchor_length", "quantity", "density", "supplies", "supplies_no_hose", "remark", "page_number")
    @classmethod
    def validate_labels(cls, value, info):
        samples = {
            "name": {"name": "M1"}, "material": {"material": "1430"},
            "anchor": {"anchor": "310M型M10φ8"}, "anchor_length": {"length": "230mm"},
            "quantity": {"quantity": 1}, "density": {"density": "220 kg/m³"},
            "supplies": {"hose": "32胶管", "board": "9厘夹板"},
            "supplies_no_hose": {"board": "9厘夹板"},
            "remark": {"remark": "侧敲"},
            "page_number": {"page": 1, "pages": 2},
        }
        return _validate_template(value, samples[info.field_name])


class Anchors(RuleSection):
    m_board_depth_mm: Nonnegative
    side_insert_board_depth_mm: Nonnegative
    quick_insert_board_depth_mm: Nonnegative
    diamond_embedment_mm: Positive
    positioning_chain_offset_mm: Nonnegative
    weld_leader_offset_mm: tuple[Coordinate, Coordinate]


class Drawing(RuleSection):
    dimension_text_mm: Positive
    dimension_arrow_mm: Positive
    detail_text_mm: Positive
    detail_line_spacing: Annotated[float, Field(ge=0.25, le=4.0)]
    panel_gap_mm: Nonnegative
    side_panel_gap_mm: Nonnegative
    view_gap_mm: Nonnegative
    min_view_gap_mm: Nonnegative
    detail_view_gap_mm: Nonnegative
    centered_module_max_length_mm: Nonnegative
    leader_text_mm: Positive
    view_label_text_mm: Positive
    large_page_annotation_scale: Positive
    side_view_gap_mm: Nonnegative
    panel_inner_margin_mm: Nonnegative
    panel_min_width_mm: Positive
    side_detail_gap_mm: Nonnegative
    side_detail_right_margin_mm: Nonnegative
    detail_title_gap_mm: Nonnegative
    detail_width_clearance_mm: Nonnegative
    dimension_lane_gap_mm: Nonnegative
    dimension_edge_gap_mm: Nonnegative
    dimension_text_edge_gap_mm: Nonnegative
    dimension_text_gap_mm: Nonnegative
    dimension_extension_offset_mm: Nonnegative
    dimension_extension_overshoot_mm: Nonnegative
    dimension_line_aci: Aci
    dimension_text_aci: Aci
    leader_aci: Aci
    layer_mark_aci: Aci
    insert_anchor_aci: Aci
    file_label_height_mm: Positive
    file_label_width_mm: Positive
    file_label_position_mm: tuple[Nonnegative, Nonnegative]
    title_block_position_mm: tuple[Nonnegative, Nonnegative]
    title_block_scale: Positive
    title_block_fields: dict[Name, str] = Field(default_factory=dict)
    page_margin_mm: Annotated[float, Field(ge=0, lt=105)]
    page_gap_mm: Nonnegative
    title_block_clearance_height_mm: Nonnegative
    footer_floor_mm: Nonnegative
    separator_margin_mm: Nonnegative
    taper_note_aci: Aci
    taper_note_scale: Positive
    frame_dxf: Name | None = None

    @model_validator(mode="after")
    def check_view_gaps(self) -> Drawing:
        if self.min_view_gap_mm > self.view_gap_mm:
            raise ValueError("min_view_gap_mm 不得大于 view_gap_mm")
        return self


class AnchorBlock(RuleSection):
    block: Name
    origin_mm: tuple[Coordinate, Coordinate] | None = None


class CustomAnchor(RuleSection):
    name: Name
    dxf: Name | None = None
    board_depth_mm: Nonnegative = 0.0
    board: AnchorBlock
    front: AnchorBlock | None = None
    side: AnchorBlock | None = None


class Rules(RuleSection):
    schema_version: Literal[1]
    menus: Menus
    defaults: Defaults
    automatic: Automatic
    remarks: Remarks
    labels: Labels
    anchors: Anchors
    drawing: Drawing
    custom_anchors: tuple[CustomAnchor, ...] = ()

    @model_validator(mode="after")
    def check_catalog_references(self) -> Rules:
        menus, defaults, automatic = self.menus, self.defaults, self.automatic
        references = (
            ("defaults.module_material", defaults.module_material, menus.module_materials),
            ("defaults.board_type", defaults.board_type, menus.board_types),
            ("defaults.anchor_material", defaults.anchor_material, menus.anchor_materials),
            ("defaults.thread_spec", defaults.thread_spec, menus.thread_specs),
            ("defaults.pin_diameter_mm", defaults.pin_diameter_mm, menus.pin_diameters_mm),
            ("defaults.hose_spec", defaults.hose_spec, menus.hose_specs),
            ("automatic.board_at_or_below", automatic.board_at_or_below, menus.board_types),
            ("automatic.board_above", automatic.board_above, menus.board_types),
            ("automatic.anchor_material_at_or_above", automatic.anchor_material_at_or_above, menus.anchor_materials),
            ("automatic.anchor_material_below", automatic.anchor_material_below, menus.anchor_materials),
        )
        for field, value, options in references:
            if value not in options:
                raise ValueError(f"{field} 的值 {value} 不在对应的下拉菜单里")
        thread_specs = {choice.upper() for choice in menus.thread_specs}
        for thread, hose in automatic.hose_by_thread.items():
            if thread not in thread_specs or hose not in menus.hose_specs:
                raise ValueError(f"automatic.hose_by_thread.{thread} 的螺栓或胶管规格不在下拉菜单里")
        names = {kind.value.casefold() for kind in AnchorType} | {"自定义…"}
        for anchor in self.custom_anchors:
            name = anchor.name.casefold()
            if name in names:
                raise ValueError(f"custom_anchors 名称重复或与内置类型冲突：{anchor.name}")
            names.add(name)
        available = {kind.value for kind in AnchorType if kind != AnchorType.NONE} | {a.name for a in self.custom_anchors}
        if defaults.anchor_type not in available:
            raise ValueError(f"defaults.anchor_type 未定义：{defaults.anchor_type}")
        welded_names = {kind.value for kind in WELDED_ANCHOR_TYPES}
        for name in self.remarks.by_anchor:
            if name not in available or name in welded_names:
                raise ValueError(f"remarks.by_anchor 不支持 {name}，焊接锚固件请使用专用模板")
        return self


_DEFAULT_FILE = Path(__file__).with_name("default_rules.toml")


def _read_toml(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise RuleConfigError(f"无法读取规则文件 {path}\n{exc}") from exc


def _validate_rules(values: dict, path: Path) -> Rules:
    try:
        return Rules.model_validate(values)
    except ValidationError as exc:
        messages = [f"{'.'.join(map(str, error['loc'])) or '规则'} · {error['msg']}"
                    for error in exc.errors(include_url=False)]
        raise RuleConfigError(f"规则文件 {path} 有误\n" + "\n".join(messages)) from exc


@cache
def default_rules() -> Rules:
    return _validate_rules(_read_toml(_DEFAULT_FILE), _DEFAULT_FILE)


def load_rules(path: Path) -> Rules:
    overrides = _read_toml(path)
    values = default_rules().model_dump()
    for key, value in overrides.items():
        if isinstance(values.get(key), dict) and isinstance(value, dict):
            values[key].update(value)
        else:
            values[key] = value
    return _validate_rules(values, path)


_DEFAULT_SESSION_ENV = "REFRACDRAFT_DEFAULT_RULES_SESSION"


def using_default_rules_session() -> bool:
    return os.environ.get(_DEFAULT_SESSION_ENV) == "1"


def use_default_rules_for_session() -> Rules:
    """Explicit recovery choice, inherited by spawned PDF workers."""
    rules = default_rules()
    os.environ[_DEFAULT_SESSION_ENV] = "1"
    active_rules.cache_clear()
    return rules


@cache
def active_rules() -> Rules:
    if using_default_rules_session():
        return default_rules()
    path = application_directory() / "rules.toml"
    return load_rules(path) if path.exists() else default_rules()


def prepare_editable_rules(directory: Path | None = None) -> Path:
    """Create the editable configuration only if absent; back up before editing."""
    from shutil import copy2

    path = (directory if directory is not None else application_directory()) / "rules.toml"
    if path.exists():
        copy2(path, path.with_suffix(".toml.bak"))
    else:
        with path.open("xb") as target:
            target.write(_DEFAULT_FILE.read_bytes())
    return path


def restore_default_rules(directory: Path | None = None) -> Path:
    """Restore validated bundled defaults atomically, keeping a pre-reset backup."""
    from shutil import copy2
    from tempfile import NamedTemporaryFile

    default_rules()
    path = (directory if directory is not None else application_directory()) / "rules.toml"
    if path.exists():
        copy2(path, path.with_suffix(".toml.bak"))
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".rules-", suffix=".toml", delete=False) as target:
            temporary = Path(target.name)
            target.write(_DEFAULT_FILE.read_bytes())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return path


def rule_file_path(filename: str) -> Path:
    return (application_directory() / filename).resolve()


def welded_remark(anchor_type: AnchorType | str, exposure: float, embedment: float,
                  thread: str, module_id: str, *, leader: bool = False) -> str:
    remarks = active_rules().remarks
    field = "welded_diamond" if anchor_type == AnchorType.WELDED_DIAMOND else "welded_m"
    template = getattr(remarks, f"{field}_leader" if leader else field)
    return template.format(bolt_length_mm=exposure + embedment, exposure_mm=exposure,
                           embedment_mm=embedment, thread=thread, anchor_type=str(anchor_type), module_id=module_id)
