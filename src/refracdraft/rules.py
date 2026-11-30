from __future__ import annotations

from functools import cache
from pathlib import Path
import tomllib
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator, model_validator

from refracdraft.domain.models import AnchorType
from refracdraft.resources import application_directory


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]
Nonnegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Coordinate = Annotated[float, Field(allow_inf_nan=False)]
Length = Annotated[int, Field(gt=0)]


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

    @field_validator("*")
    @classmethod
    def distinct_options(cls, options):
        if not options or len(set(options)) != len(options):
            raise ValueError("选项列表必须非空且不能重复")
        return options


class Defaults(RuleSection):
    module_material: Name
    board_type: Name
    anchor_material: Name
    thread_spec: Name
    pin_diameter_mm: Positive
    hose_spec: Name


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

    @field_validator("hose_by_thread")
    @classmethod
    def normalize_thread_keys(cls, mapping: dict[str, str]) -> dict[str, str]:
        upper = {key.upper(): value for key, value in mapping.items()}
        if len(upper) != len(mapping):
            raise ValueError("螺栓规格重复")
        return upper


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
    frame_dxf: Name | None = None

    @model_validator(mode="after")
    def check_view_gaps(self) -> Drawing:
        if self.min_view_gap_mm > self.view_gap_mm:
            raise ValueError("min_view_gap_mm 不得大于 view_gap_mm")
        return self


class AnchorBlock(RuleSection):
    block: Name
    origin_mm: tuple[Coordinate, Coordinate]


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


@cache
def active_rules() -> Rules:
    path = application_directory() / "rules.toml"
    return load_rules(path) if path.exists() else default_rules()


def rule_file_path(filename: str) -> Path:
    return (application_directory() / filename).resolve()
