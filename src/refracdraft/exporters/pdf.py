from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, ThreadPoolExecutor, as_completed, wait
from contextlib import closing, nullcontext
from dataclasses import dataclass, replace
import json
from multiprocessing import get_context
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import Callable

import ezdxf
import pymupdf
from ezdxf import bbox as ezdxf_bbox
from ezdxf.addons.drawing import Frontend, RenderContext, layout
from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration
from ezdxf.addons.drawing.pymupdf import PyMuPdfBackend
from ezdxf.fonts import fonts
from ezdxf.fonts.shapefile import GlyphCache, ShapeFileException, readfile as read_shx
from ezdxf.math import BoundingBox2d

from refracdraft.drawing.layout import (
    DETAIL_TEXT_SIZE_MM, PAGE_WIDTH_MM, PAGE_HEIGHT_MM, PAGE_STRIDE_MM, detail_lines, page_model_origins,
)
from refracdraft.drawing.model import DrawingDocument, SheetPage
from refracdraft.exporters.dxf import build_dxf_document
from refracdraft.resources import resource_path


MODEL_SCALE = 10.0
PDF_FONT_CANDIDATES = (
    Path(os.environ.get("REFRACDRAFT_CJK_FONT", "")),
    resource_path("assets/fonts/SourceHanSerifSC-Regular.otf"),
    Path(r"C:\Windows\Fonts\simsun.ttc"),
    Path(r"C:\Windows\Fonts\simhei.ttf"),
    Path(r"C:\Windows\Fonts\msyh.ttc"),
    resource_path("assets/fonts/SourceHanSansSC-Regular.otf"),
    resource_path("assets/fonts/SourceHanSansSC-Regular.ttf"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/System/Library/Fonts/PingFang.ttc"),
)
PDF_FONT_SUFFIXES = {".otf", ".ttf", ".ttc"}
PDF_FONT_PREFERRED_STEMS = (
    "sourcehansanssc",
    "notosanscjk",
    "sourcehansans",
    "microsoftyahei",
    "msyh",
    "simhei",
    "simsun",
)


@dataclass(frozen=True)
class ShxFontInfo:
    name: str
    path: Path
    is_bigfont: bool


def _is_bigfont_shx(path: Path) -> bool:
    try:
        header = path.read_bytes()[:128].lower()
    except OSError:
        return False
    return b"bigfont" in header


def list_shx_fonts(directory: str | Path | None) -> list[ShxFontInfo]:
    if not directory:
        return []
    root = Path(directory).expanduser()
    if not root.is_dir():
        return []
    found: dict[str, ShxFontInfo] = {}
    try:
        paths = root.rglob("*")
        for path in paths:
            if not path.is_file() or path.suffix.lower() != ".shx":
                continue
            name = path.name
            key = name.lower()
            info = ShxFontInfo(name, path, _is_bigfont_shx(path))
            previous = found.get(key)
            if previous is None or len(path.parts) < len(previous.path.parts):
                found[key] = info
    except OSError:
        return []
    return sorted(found.values(), key=lambda info: info.name.lower())


def _resolve_shx_fonts(
    directory: str | Path | None,
    font_name: str | None,
    bigfont_name: str | None,
) -> tuple[ShxFontInfo | None, ShxFontInfo | None]:
    infos = list_shx_fonts(directory)
    if not infos:
        return None, None
    by_name = {info.name.lower(): info for info in infos}
    main = by_name.get((font_name or "").lower())
    if main is None:
        main = by_name.get("gbenor.shx")
    if main is None:
        main = next((info for info in infos if not info.is_bigfont), infos[0])

    if bigfont_name is not None and not bigfont_name.strip():
        return main, None
    bigfont = by_name.get((bigfont_name or "").lower()) if bigfont_name else None
    if bigfont is None and bigfont_name is None:
        bigfont = by_name.get("gbcbig.shx")
    if bigfont is None and bigfont_name is None:
        bigfont = next((info for info in infos if info.is_bigfont), None)
    return main, bigfont


def shx_detail_measure(directory: str | Path | None) -> Callable[[str], float] | None:
    main, big = _resolve_shx_fonts(directory, None, None)
    if main is None or big is None or (main.name.casefold(), big.name.casefold()) != ("gbenor.shx", "gbcbig.shx"):
        return None
    try:
        glyphs = GlyphCache(read_shx(str(main.path)))
    except (OSError, ShapeFileException):
        return None
    advances = {}

    def measure(text: str) -> float:
        for char in set(text) - advances.keys():
            if ord(char) in glyphs.font.shapes:
                advances[char] = 1.05 * glyphs.get_text_length(char, DETAIL_TEXT_SIZE_MM)
            else:
                # The plotted GB bigfont has a square cell. Allow clearance for non-GB fallback glyphs.
                advances[char] = DETAIL_TEXT_SIZE_MM * (1.08 if char.encode("gbk", errors="ignore") else 1.39)
        return sum(advances[char] for char in text)

    return measure


def _font_score(path: Path) -> tuple[int, str]:
    stem = path.stem.lower().replace("-", "").replace("_", "").replace(" ", "")
    for index, preferred in enumerate(PDF_FONT_PREFERRED_STEMS):
        if preferred in stem:
            return index, str(path).lower()
    return len(PDF_FONT_PREFERRED_STEMS), str(path).lower()


def _fonts_in_directory(directory: Path | None) -> list[Path]:
    if directory is None or not directory.is_dir():
        return []
    found: list[Path] = []
    for root in (directory, *directory.glob("*")):
        try:
            if root.is_file() and root.suffix.lower() in PDF_FONT_SUFFIXES:
                found.append(root)
            elif root.is_dir():
                found.extend(
                    path
                    for path in root.rglob("*")
                    if path.is_file() and path.suffix.lower() in PDF_FONT_SUFFIXES
                )
        except OSError:
            continue
    return sorted(set(found), key=_font_score)


def _find_pdf_font(
    font_directory: str | Path | None = None,
    font_path: str | Path | None = None,
) -> Path | None:
    if font_path:
        explicit = Path(font_path).expanduser()
        if explicit.is_file():
            return explicit
    if font_directory:
        external = _fonts_in_directory(Path(font_directory).expanduser())
        if external:
            return external[0]
    for path in PDF_FONT_CANDIDATES:
        if path and path.is_file():
            return path
    return None


def _reference_dxf_path(reference_dxf: str | Path | None) -> Path | None:
    if reference_dxf:
        path = Path(reference_dxf)
        if path.is_file():
            return path
    bundled = resource_path("references/示例.dxf")
    return bundled if bundled.is_file() else None


def _pdf_exporter_paths() -> tuple[Path, Path, Path] | None:
    candidates: list[Path] = []
    override = os.environ.get("REFRACDRAFT_PDF_EXPORTER_DIR", "").strip()
    if override:
        candidates.append(Path(override).expanduser().resolve())
    candidates.append(resource_path("assets/pdf-exporter").resolve())
    for directory in candidates:
        if not directory.is_dir():
            continue
        script = directory / "pdf-exporter.bundle.mjs"
        if not script.is_file():
            continue
        node = directory / ("node.exe" if os.name == "nt" else "node")
        if not node.is_file():
            executable = shutil.which("node")
            if not executable:
                continue
            node = Path(executable)
        return node, script, directory
    return None


class PdfPageCache:
    def __init__(self, byte_limit: int = 48 * 1024 * 1024):
        self.byte_limit = byte_limit
        self.context: tuple | None = None
        self.pages: dict[int, tuple[tuple, bytes]] = {}
        self.reused_page_indices: tuple[int, ...] = ()
        self.finished_pdf: bytes | None = None

    @property
    def reused_page_count(self) -> int:
        return len(self.reused_page_indices)


def _pdf_page_keys(document: DrawingDocument) -> tuple[tuple[SheetPage, tuple, float], ...]:
    return tuple((
        replace(page, modules=tuple(replace(placed, measure_detail=None) for placed in page.modules)),
        tuple(tuple(detail_lines(placed)) for placed in page.modules),
        origin,
    ) for page, origin in zip(document.pages, page_model_origins(document)))


def _render_input_stamp(path: Path | None):
    if path is None:
        return None
    info = path.stat()
    return path.resolve(), info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _pdf_cache_context(document, reference, font, font_directory, main_shx, bigfont_shx, exporter):
    external_fonts = _fonts_in_directory(font_directory) if font_directory else ()
    files = (reference, font, main_shx.path if main_shx else None, bigfont_shx.path if bigfont_shx else None)
    renderer = exporter[:2] if main_shx and exporter else ()
    return ("plot-weights-v1", document.project_name, document.filename_label, document.title_block_fields, len(document.pages), font_directory,
            tuple(_render_input_stamp(path) for path in (*files, *external_fonts, *renderer)))


def _apply_shx_text_style(doc, has_bigfont: bool) -> None:
    for style in doc.styles:
        style.dxf.font = "gbenor.shx"
        style.dxf.bigfont = "gbcbig.shx" if has_bigfont else ""


_TITLE_INLINE_FONT = re.compile(r"(?<!\\)\\[fF][^;]*;")


def _normalize_title_fonts(doc) -> None:
    """Use the plot font in the template's title block and its nested logo."""
    pending = ["标题栏"]
    visited: set[str] = set()
    while pending:
        name = pending.pop()
        if name.casefold() in visited:
            continue
        visited.add(name.casefold())
        block = doc.blocks.get(name)
        if block is None:
            continue
        for entity in block.query("MTEXT INSERT"):
            if entity.dxftype() == "INSERT":
                pending.append(entity.dxf.name)
            else:
                entity.text = _TITLE_INLINE_FONT.sub("", entity.text).replace(r"\~", " ")


def _fit_fallback_template_text(doc, font_path: Path) -> None:
    """Fit reference MTEXT cells when the outline font is wider than the SHX font."""
    fonts.font_manager.scan_folder(font_path.parent)
    for name in ("图框-A4", "标题栏"):
        block = doc.blocks.get(name)
        if block is None:
            continue
        for entity in block.query("MTEXT"):
            width = entity.dxf.width
            if width <= 0:
                continue
            if name == "图框-A4":
                width = min(width, 166.0 - entity.dxf.insert.x) if r"\P" in entity.text else width
            if width <= 0:
                continue
            font = fonts.make_font(font_path.name, entity.dxf.char_height)
            needed = max(map(font.text_width, entity.plain_text(split=True)), default=0.0)
            if needed > width * 0.96:
                factor = width * 0.96 / needed
                paragraphs = entity.text.split(r"\P")
                entity.text = r"\P".join(rf"{{\W{factor:.5f};{text}}}" for text in paragraphs)


def _single_page_dxf(
    source_dxf: Path,
    page_index: int,
    target: Path,
    has_bigfont: bool,
    denominator: int = MODEL_SCALE,
    page_y: float | None = None,
) -> Path:
    doc = ezdxf.readfile(source_dxf)
    if page_y is None:
        page_y = -page_index * PAGE_STRIDE_MM * denominator
    return _write_shx_page_dxf(doc, target, has_bigfont, denominator, page_y, _dxf_vertical_bounds(doc))


def _dxf_vertical_bounds(doc) -> dict[str, tuple[float, float]]:
    bounds = {}
    for entity in doc.modelspace():
        try:
            extents = ezdxf_bbox.extents([entity])
            bounds[entity.dxf.handle] = (extents.extmin.y, extents.extmax.y)
        except Exception:
            continue
    return bounds


def _write_shx_page_dxf(
    doc, target: Path, has_bigfont: bool, denominator: int, page_y: float,
    bounds: dict[str, tuple[float, float]] | None,
) -> Path:
    page_top = page_y + PAGE_HEIGHT_MM * denominator
    msp = doc.modelspace()
    if bounds is not None:
        for entity in list(msp):
            extent = bounds.get(entity.dxf.handle)
            if extent is not None and (extent[1] < page_y - 1.0 or extent[0] > page_top + 1.0):
                msp.delete_entity(entity)
    if page_y:
        for entity in list(msp):
            entity.translate(0.0, -page_y, 0.0)
    # The SHX renderer reads MTEXT's direction vector. A translated page already
    # has it, but unshifted DXF dimension blocks can store only the rotation angle.
    for dimension in msp.query("DIMENSION"):
        block = dimension.get_geometry_block()
        if block is None:
            continue
        for text in block.query("MTEXT"):
            text.convert_rotation_to_text_direction()
    # Some SHX plot backends do not draw attached INSERT attributes. Convert
    # only the title-block attributes in the temporary plot document to TEXT.
    # The deliverable DXF retains the original editable ATTRIB entities.
    from ezdxf.explode import attrib_to_text
    for title in msp.query("INSERT"):
        if title.dxf.name != "标题栏":
            continue
        for attribute in title.attribs:
            if attribute.dxf.text.strip() and not attribute.is_invisible:
                msp.add_entity(attrib_to_text(attribute.copy()))
        title.delete_all_attribs()
    _apply_shx_text_style(doc, has_bigfont)
    _normalize_title_fonts(doc)
    target.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(target)
    return target


_PDF_NUMBER = rb"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_SHX_PAGE_TRANSFORM = re.compile(rb"\A\s*q\s+(" + rb"\s+".join([_PDF_NUMBER] * 6) + rb")\s+cm\b")


# Paper-space pen weights in millimetres, independent of the model scale.
_PLOT_MIN_MM = {
    b"OUTLINE": 0.25, b"ANCHORS": 0.18, b"LAYER_MARKS": 0.18,
    b"DIMENSIONS": 0.13, b"LEADERS": 0.13, b"CENTER": 0.13,
    b"HIDDEN": 0.13, b"TEXT": 0.13, b"FRAME": 0.18,
}
_PLOT_TEXT_MM = 0.13
_PLOT_DEFAULT_MM = 0.18
_PLOT_OUTER_FRAME_MM = 0.25
_SHX_LAYER_BEGIN = re.compile(rb"^\s*/OC\s+/lyr_([^\s]+)\s+BDC\s*$")
_SHX_MARK_BEGIN = re.compile(rb"\b(?:BDC|BMC)\s*$")
_SHX_STROKE_WIDTH = re.compile(rb"(?<!\S)(" + _PDF_NUMBER + rb")\s+w(?=\s|$)")


def _shx_plot_weights(stream: bytes, denominator: float) -> bytes:
    """Fix the controlled MLightCAD vector stream, not the deliverable DXF.

    The renderer emits one uniform thin fallback pen for many distinct layers.
    Its page CTM is model units -> PDF points; use the paper-space minimum
    multiplied by the denominator before that CTM. Preserve wider explicit
    pens, colors, geometry, text metadata, and fills.
    """
    if denominator <= 0:
        raise ValueError("PDF 图纸比例必须大于零")
    stack: list[bytes | None] = []
    output = []
    for line in stream.splitlines(keepends=True):
        stripped = line.strip()
        layer = _SHX_LAYER_BEGIN.fullmatch(stripped)
        if layer:
            stack.append(layer[1])
        elif _SHX_MARK_BEGIN.search(stripped):
            stack.append(b"@TEXT" if b"/ActualText" in stripped else None)
        elif stripped == b"EMC":
            if stack:
                stack.pop()
        elif _SHX_STROKE_WIDTH.search(stripped):
            if b"@TEXT" in stack or b"TEXT" in stack:
                minimum = _PLOT_TEXT_MM
            else:
                minimum = next((_PLOT_MIN_MM[key] for key in reversed(stack)
                                if key in _PLOT_MIN_MM), _PLOT_DEFAULT_MM)
                # Imported A4 frame outlines are nested on layer 9. The
                # inter-module separator remains the ordinary FRAME weight.
                if b"FRAME" in stack and b"9" in stack:
                    minimum = _PLOT_OUTER_FRAME_MM
            def replace_width(match):
                old = float(match[1])
                return f"{max(old, minimum * denominator):.9g} w".encode("ascii")
            line = _SHX_STROKE_WIDTH.sub(replace_width, line)
        output.append(line)
    return b"".join(output)


def _prepare_fallback_plot_weights(doc) -> None:
    """Set layer pen floors on the in-memory PDF rendering copy only."""
    for layer in doc.layers:
        key = layer.dxf.name.upper().encode("utf-8")
        floor = round(_PLOT_MIN_MM.get(key, _PLOT_DEFAULT_MM) * 100)
        if layer.dxf.get("lineweight", -3) < floor:
            layer.dxf.lineweight = floor
    for block in doc.blocks:
        for entity in block:
            if not entity.dxf.is_supported("lineweight"):
                continue
            current = entity.dxf.get("lineweight", -1)
            if current >= 0:
                key = entity.dxf.get("layer", "0").upper().encode("utf-8")
                floor = round(_PLOT_MIN_MM.get(key, _PLOT_TEXT_MM if entity.dxftype() in
                                  ("TEXT", "MTEXT", "ATTRIB", "ATTDEF") else _PLOT_DEFAULT_MM) * 100)
                if current < floor:
                    entity.dxf.lineweight = floor


def _fix_shx_page_scale(page: pymupdf.Page, denominator: int = MODEL_SCALE) -> None:
    """Keep the model-space A4 origin and scale even if MLightCAD fits the artwork."""
    for xref in page.get_contents():
        stream = page.parent.xref_stream(xref)
        transform = _SHX_PAGE_TRANSFORM.match(stream)
        if transform is None:
            continue
        sx, skew_y, skew_x, sy, _, _ = map(float, transform[1].split())
        if sx <= 0 or sx != sy or skew_x or skew_y:
            break
        scale = 72 / 25.4 / denominator
        fixed = f"{scale:.12f} 0 0 {scale:.12f} 0 0".encode("ascii")
        # Change the vector stream before merging so off-page content can be recovered.
        start, end = transform.span(1)
        corrected = stream[:start] + fixed + stream[end:]
        page.parent.update_stream(xref, _shx_plot_weights(corrected, denominator))
        return
    raise RuntimeError("无法确认 SHX PDF 的图纸比例")


def _export_pdf_with_shx(
    document: DrawingDocument,
    output_path: Path,
    source_dxf: Path | ezdxf.document.Drawing | None,
    temp_dir: Path,
    exporter: tuple[Path, Path, Path],
    main_font: ShxFontInfo,
    bigfont: ShxFontInfo | None,
    built_in_font: Path | None,
    progress: Callable[[str], None],
    workers: int,
    page_progress: Callable[[int, int], None],
    cached_pages: dict[int, bytes] | None = None,
    keep_page: Callable[[int, bytes], None] | None = None,
    *,
    page_builder: Callable[[int], ezdxf.document.Drawing] | None = None,
    previous_pdf: bytes | None = None,
) -> Path:
    node, script, exporter_dir = exporter
    reused = cached_pages or {}
    origins = page_model_origins(document)
    page_count = len(origins)
    missing = [index for index in range(page_count) if index not in reused]

    def prepare_pages():
        if not missing:
            return
        staged_fonts = temp_dir / "fonts"
        staged_fonts.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(main_font.path, staged_fonts / "gbenor.shx")
        if bigfont is not None:
            shutil.copyfile(bigfont.path, staged_fonts / "gbcbig.shx")
        bounds = None
        if page_builder is None:
            assert source_dxf is not None
            if isinstance(source_dxf, Path):
                progress("正在分析 DXF 图元范围…")
                page_doc = ezdxf.readfile(source_dxf)
                bounds = _dxf_vertical_bounds(page_doc)
            else:
                if len(missing) != 1:
                    raise ValueError("内存 DXF 必须对应单个待渲染页")
                page_doc = source_dxf
        for offset, index in enumerate(missing):
            number = index + 1
            progress(f"正在准备第 {number} 页 DXF（待渲染页 {offset + 1}/{len(missing)}）…")
            if page_builder is not None:
                page_doc = page_builder(index)
            elif offset:
                page_doc = ezdxf.readfile(source_dxf)
            denominator = document.pages[index].scale_denominator
            page_dxf = _write_shx_page_dxf(
                page_doc, temp_dir / f"page-{number}.dxf", bigfont is not None,
                denominator, origins[index] if bounds is not None else 0.0, bounds,
            )
            page_pdf = temp_dir / f"page-{number}.pdf"
            manifest_path = temp_dir / f"page-{number}.json"
            manifest = {
                "inputs": [str(page_dxf)],
                "output": str(page_pdf),
                "fontDirectory": str(staged_fonts),
                "builtInFont": str(built_in_font) if built_in_font else "",
                "fitBox": {
                    "min": {"x": 0.0, "y": 0.0},
                    "max": {
                        "x": PAGE_WIDTH_MM * denominator,
                        "y": PAGE_HEIGHT_MM * denominator,
                    },
                },
            }
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            yield index, manifest_path, page_pdf

    def render(job):
        _index, manifest_path, page_pdf = job
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        result = subprocess.run(
            [str(node), str(script), "--manifest", str(manifest_path)],
            cwd=exporter_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
            check=False,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            raise RuntimeError(f"PDF 渲染器执行失败：{detail or '未知错误'}")
        if not page_pdf.is_file() or page_pdf.stat().st_size < 8:
            raise RuntimeError("PDF 渲染器没有生成有效文件")

    jobs = {}
    completed = len(reused)
    if not missing:
        page_progress(completed, page_count)
    elif workers > 1 and len(missing) > 1:
        with ThreadPoolExecutor(max_workers=min(workers, len(missing))) as pool:
            pending = set()
            for job in prepare_pages():
                if not jobs:
                    page_progress(completed, page_count)
                if pending:
                    done, pending = wait(
                        pending, timeout=None if len(pending) >= workers else 0, return_when=FIRST_COMPLETED
                    )
                    for future in done:
                        future.result()
                        completed += 1
                        page_progress(completed, page_count)
                jobs[job[0]] = job[2]
                pending.add(pool.submit(render, job))
            for future in as_completed(pending):
                future.result()
                completed += 1
                page_progress(completed, page_count)
    else:
        for job in prepare_pages():
            if not jobs:
                page_progress(completed, page_count)
            jobs[job[0]] = job[2]
            render(job)
            completed += 1
            page_progress(completed, page_count)

    progress("正在合并并保存 PDF…")
    temporary_pdf = temp_dir / "rendered-shx.pdf"
    incremental = previous_pdf is not None
    with (pymupdf.open(stream=previous_pdf, filetype="pdf") if incremental else pymupdf.open()) as merged:
        for index, page in enumerate(document.pages):
            if incremental and index in reused:
                continue
            if index in reused:
                one_page = pymupdf.open(stream=reused[index], filetype="pdf")
            elif keep_page is not None:
                data = jobs[index].read_bytes()
                keep_page(index, data)
                one_page = pymupdf.open(stream=data, filetype="pdf")
            else:
                one_page = pymupdf.open(jobs[index])
            with one_page:
                _fix_shx_page_scale(one_page[0], page.scale_denominator)
                _insert_or_replace_page(merged, one_page, index, incremental)
        merged.set_metadata({
            "title": document.project_name,
            "author": "RefracDraft",
            "creator": "RefracDraft SHX renderer",
            "producer": "MLightCAD / PDF",
        })
        merged.save(str(temporary_pdf), garbage=4, deflate=True)
    temporary_pdf.replace(output_path)
    return output_path


def _configure_cjk_fonts(context: RenderContext, font_path: Path | None) -> None:
    if font_path is None:
        return
    # A user-selected PDF font should own every text style in the plot. This
    # avoids mixed glyphs when the title block carries its own style table.
    font_face = fonts.FontFace(filename=font_path.name)
    for style_name in tuple(context.fonts):
        context.fonts[style_name] = font_face
    context.fonts["standard"] = font_face


def _insert_or_replace_page(merged, one_page, index: int, replace_page: bool) -> None:
    if replace_page:
        # Save a fresh file with garbage collection, not an append-only PDF
        # revision containing obsolete engineering details.
        merged.insert_pdf(one_page, start_at=index)
        merged.delete_page(index + 1)
    else:
        merged.insert_pdf(one_page)


def _render_page(
    doc,
    page_index: int,
    font_path: Path | None,
    font_directory: Path | None = None,
    denominator: int = MODEL_SCALE,
    page_y: float | None = None,
) -> bytes:
    if page_y is None:
        page_y = -page_index * PAGE_STRIDE_MM * denominator
    render_box = BoundingBox2d(
        [(0, page_y), (PAGE_WIDTH_MM * denominator, page_y + PAGE_HEIGHT_MM * denominator)]
    )
    backend = PyMuPdfBackend()
    for folder in (font_directory, font_path.parent if font_path else None):
        if folder and folder.is_dir():
            fonts.font_manager.scan_folder(folder)
    # Export mode honors each layer's plot flag, so text/geometry on a
    # non-printing layer (for example the source DXF's 不打印 layer) stays out
    # of the PDF while remaining visible and editable in the DXF.
    _prepare_fallback_plot_weights(doc)
    context = RenderContext(doc, export_mode=True)
    _configure_cjk_fonts(context, font_path)
    frontend = Frontend(
        context,
        backend,
        config=Configuration(
            background_policy=BackgroundPolicy.WHITE,
            color_policy=ColorPolicy.COLOR,
            # ezdxf expresses the minimum in 1/300 inch, not millimetres.
            min_lineweight=_PLOT_TEXT_MM * 300 / 25.4,
        ),
    )
    frontend.draw_layout(doc.modelspace(), finalize=True)
    return backend.get_pdf_bytes(
        layout.Page(
            PAGE_WIDTH_MM,
            PAGE_HEIGHT_MM,
            layout.Units.mm,
            margins=layout.Margins(0, 0, 0, 0),
        ),
        settings=layout.Settings(
            fit_page=True,
            scale=1.0,
            crop_at_margins=True,
            page_alignment=layout.PageAlignment.TOP_LEFT,
        ),
        render_box=render_box,
    )


def _add_searchable_text_layer(page, document: DrawingDocument, page_index: int,
                               font_path: Path | None) -> None:
    """Keep the DXF plot paths visual while exposing source text in PDF search."""
    if font_path is None or page_index >= len(document.pages):
        return
    sheet = document.pages[page_index]
    lines = [line for placed in sheet.modules for line in placed.drawing.details]
    # Text is intentionally invisible; the visible glyphs come from the DXF plot.
    y = 8.0
    for line in lines:
        if y > page.rect.height - 8.0:
            break
        try:
            page.insert_text(
                (6.0, y),
                line,
                fontsize=5.5,
                fontname="RefracDraftCJK",
                fontfile=str(font_path),
                color=None,
                render_mode=3,
            )
        except Exception:
            # A missing glyph in a user-supplied font must not break the plot.
            break
        y += 7.0


def _load_render_dxf(source_dxf: Path | ezdxf.document.Drawing, font_path: Path | None):
    dxf = ezdxf.readfile(source_dxf) if isinstance(source_dxf, Path) else source_dxf
    _normalize_title_fonts(dxf)
    if font_path is not None:
        _fit_fallback_template_text(dxf, font_path)
    return dxf


_FALLBACK_DXF = None


def _init_fallback_worker(source_dxf, font_path):
    global _FALLBACK_DXF
    _FALLBACK_DXF = _load_render_dxf(source_dxf, font_path)


def _render_fallback_page(font_path, font_directory, page, scratch, source=None):
    page_index, denominator, page_y = page
    doc = _FALLBACK_DXF if source is None else _load_render_dxf(source, font_path)
    destination = scratch / f"fallback-page-{page_index + 1}.pdf"
    destination.write_bytes(_render_page(doc, page_index, font_path, font_directory, denominator, page_y))
    return destination


def _render_fallback_pages(source_dxf, font_path, font_directory, pages, workers, page_progress, scratch):
    """Generated pages are isolated; arbitrary external DXFs retain their original plot path."""
    page_progress(0, len(pages))
    isolated = callable(source_dxf)
    if workers < 2 or len(pages) < 2:
        shared = None if isolated else _load_render_dxf(source_dxf, font_path)
        for completed, (page_index, denominator, page_y) in enumerate(pages, 1):
            doc = _load_render_dxf(source_dxf(page_index), font_path) if isolated else shared
            page_bytes = _render_page(doc, page_index, font_path, font_directory, denominator,
                                      0.0 if isolated else page_y)
            page_progress(completed, len(pages))
            yield page_bytes
        return
    workers = min(workers, len(pages))
    options = {} if isolated else dict(initializer=_init_fallback_worker, initargs=(source_dxf, font_path))
    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn"), **options) as pool:
        futures = []
        for page in pages:
            source = None
            if isolated:
                index, denominator, _ = page
                source = scratch / f"fallback-source-{index + 1}.dxf"
                source_dxf(index).saveas(source)
                page = (index, denominator, 0.0)
            futures.append(pool.submit(_render_fallback_page, font_path, font_directory, page, scratch, source))
        for completed, future in enumerate(as_completed(futures), 1):
            future.result()
            page_progress(completed, len(pages))
        for future in futures:
            yield future.result().read_bytes()



def export_pdf(
    document: DrawingDocument,
    output_path: str | Path,
    reference_pdf: str | Path | None = None,
    *,
    reference_dxf: str | Path | None = None,
    dxf_path: str | Path | None = None,
    font_directory: str | Path | None = None,
    font_path: str | Path | None = None,
    shx_font: str | Path | None = None,
    shx_bigfont: str | Path | None = None,
    progress: Callable[[str], None] | None = None,
    page_progress: Callable[[int, int], None] | None = None,
    workers: int = 1,
    page_cache: PdfPageCache | None = None,
    reference_document: ezdxf.document.Drawing | None = None,
    generated_dxf: bool = False,
) -> Path:
    """Render a PDF from the same DXF that is exported to the customer.

    ``reference_pdf`` is retained as a compatibility argument for callers from
    earlier releases. The PDF is no longer assembled by overlaying a reference
    PDF; the frame and title block come from the generated DXF block references.
    """
    del reference_pdf
    report = progress or (lambda _text: None)
    report_page = page_progress or (lambda done, total: report(f"正在渲染 PDF {done}/{total}…"))
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    external_font_directory = (
        Path(font_directory).expanduser() if font_directory else None
    )
    selected_font_path = _find_pdf_font(external_font_directory, font_path)
    source_dxf: Path | ezdxf.document.Drawing | None = Path(dxf_path) if dxf_path is not None else None
    bigfont_argument = None if shx_bigfont is None else str(shx_bigfont)
    main_shx, bigfont_shx = _resolve_shx_fonts(
        external_font_directory,
        str(shx_font) if shx_font else None,
        bigfont_argument,
    )
    exporter = _pdf_exporter_paths()
    if main_shx is not None and exporter is None:
        raise RuntimeError("PDF SHX 渲染器未随程序打包，请完整解压便携版后重试。")

    reference = _reference_dxf_path(reference_dxf) if source_dxf is None else (
        Path(reference_dxf) if generated_dxf and reference_dxf and Path(reference_dxf).is_file() else None
    )
    context = None
    keys = ()
    reused = {}
    saved = {}
    saved_bytes = 0
    if page_cache is not None:
        page_cache.reused_page_indices = ()
    if page_cache is not None and (source_dxf is None or generated_dxf):
        try:
            context = _pdf_cache_context(
                document, reference, selected_font_path, external_font_directory, main_shx, bigfont_shx, exporter
            )
        except OSError:
            page_cache = None
        else:
            keys = _pdf_page_keys(document)
            if context == page_cache.context:
                for index, key in enumerate(keys):
                    entry = page_cache.pages.get(index)
                    if entry is not None and entry[0] == key:
                        reused[index] = entry[1]
                        saved[index] = entry
                        saved_bytes += len(entry[1])
    else:
        page_cache = None

    def retain(index: int, data: bytes) -> None:
        nonlocal saved_bytes
        if page_cache is not None and saved_bytes + len(data) <= page_cache.byte_limit:
            saved[index] = keys[index], data
            saved_bytes += len(data)

    page_count = len(document.pages)
    missing_pages = tuple(index for index in range(page_count) if index not in reused)
    if page_cache is not None:
        report(f"复用 {len(reused)} 页 PDF，待渲染 {page_count - len(reused)} 页…")

    # An unchanged internally generated drawing needs neither CAD preparation nor
    # renderer startup, PDF normalization, merging or font embedding a second time.
    if source_dxf is not None and not source_dxf.is_file():
        raise FileNotFoundError(f"DXF 文件不存在: {source_dxf}")
    if (page_cache is not None and context == page_cache.context
            and not missing_pages and page_cache.finished_pdf is not None):
        with TemporaryDirectory(prefix="refracdraft-pdf-", dir=output_path.parent) as directory:
            temporary = Path(directory) / "cached.pdf"
            temporary.write_bytes(page_cache.finished_pdf)
            temporary.replace(output_path)
        report_page(page_count, page_count)
        page_cache.pages = saved
        page_cache.reused_page_indices = tuple(reused)
        return output_path

    # Internally generated pages can be built at the origin directly.
    # Only arbitrary caller-supplied DXFs require full-document spatial splitting.
    direct_pages = source_dxf is None or generated_dxf
    page_builder = None
    if direct_pages and missing_pages:
        shared_reference = reference_document
        if shared_reference is None and reference is not None and reference.is_file():
            shared_reference = ezdxf.readfile(reference)

        # The fallback outline font can be wider than GB bigfont. Refit only
        # temporary PDF detail text to the allocated panel; keep DXF geometry,
        # scale and editable dimension style identical to the deliverable.
        plot_measure = None
        if main_shx is None and selected_font_path is not None:
            try:
                fonts.font_manager.scan_folder(selected_font_path.parent)
                plot_font = fonts.make_font(selected_font_path.name, DETAIL_TEXT_SIZE_MM)
                from functools import lru_cache
                plot_measure = lru_cache(maxsize=4096)(plot_font.text_width)
            except (OSError, ValueError, RuntimeError):
                plot_measure = None

        def page_builder(index):
            plot_document = document
            if plot_measure is not None:
                pages = list(document.pages)
                page = pages[index]
                pages[index] = replace(page, modules=tuple(
                    replace(placed, measure_detail=plot_measure) for placed in page.modules
                ))
                plot_document = replace(document, pages=tuple(pages))
            return build_dxf_document(
                plot_document, reference, page_indices=(index,), page_at_origin=True,
                reference_document=shared_reference,
            )

    # Reuse the assembled PDF only when the rendering context and pagination match.
    previous_pdf = (page_cache.finished_pdf if page_cache is not None
                    and context == page_cache.context and reused and missing_pages else None)
    with TemporaryDirectory(prefix="refracdraft-pdf-", dir=output_path.parent) as temp_dir:
        if main_shx is not None and exporter is not None:
            _export_pdf_with_shx(
                document,
                output_path,
                source_dxf,
                Path(temp_dir),
                exporter,
                main_shx,
                bigfont_shx,
                selected_font_path,
                report,
                workers,
                report_page,
                reused,
                retain if page_cache is not None else None,
                page_builder=page_builder,
                previous_pdf=previous_pdf,
            )
        else:
            pages = [(index, document.pages[index].scale_denominator, page_y)
                     for index, page_y in enumerate(page_model_origins(document)) if index not in reused]
            if pages:
                render_source = page_builder if page_builder is not None else source_dxf
                assert render_source is not None
                render_context = closing(_render_fallback_pages(
                    render_source, selected_font_path, external_font_directory, pages, workers,
                    lambda done, _total: report_page(done + len(reused), page_count), Path(temp_dir),
                ))
            else:
                report_page(len(reused), page_count)
                render_context = nullcontext(iter(()))
            temporary_pdf = Path(temp_dir) / "rendered.pdf"
            incremental = previous_pdf is not None
            with render_context as rendered, (pymupdf.open(stream=previous_pdf, filetype="pdf") if incremental else pymupdf.open()) as merged:
                for index in range(page_count):
                    if incremental and index in reused:
                        continue
                    if index in reused:
                        page_bytes = reused[index]
                    else:
                        page_bytes = next(rendered)
                        retain(index, page_bytes)
                    with pymupdf.open(stream=page_bytes, filetype="pdf") as one_page:
                        _insert_or_replace_page(merged, one_page, index, incremental)
                report("正在保存 PDF…")
                for page_index in (missing_pages if incremental else range(page_count)):
                    _add_searchable_text_layer(merged[page_index], document, page_index, selected_font_path)
                merged.set_metadata({
                    "title": document.project_name,
                    "author": "RefracDraft",
                    "creator": "RefracDraft DXF renderer",
                    "producer": "ezdxf / PyMuPDF",
                })
                merged.save(str(temporary_pdf), garbage=4, deflate=True)
            temporary_pdf.replace(output_path)

    if page_cache is not None:
        page_cache.context = context
        page_cache.pages = saved
        page_cache.reused_page_indices = tuple(reused)
        page_cache.finished_pdf = (output_path.read_bytes()
                                   if len(saved) == page_count and saved_bytes + output_path.stat().st_size <= page_cache.byte_limit
                                   else None)
    return output_path
