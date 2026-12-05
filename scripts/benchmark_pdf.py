"""Compare PDF stages under the same rules, font, input and worker count."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rules-directory", type=Path, required=True)
    parser.add_argument("--font", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--pages", type=int, default=12)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.pages < 2:
        parser.error("--pages must be at least 2")
    import refracdraft.rules as rules
    rules.application_directory = lambda: args.rules_directory.resolve()
    from refracdraft.domain.models import Project
    from refracdraft.drawing.generator import DrawingGenerator
    from refracdraft.exporters import pdf as pdf_module
    from refracdraft.exporters.dxf import export_dxf
    from refracdraft.standard import StandardModuleValues, build_standard_module
    import pymupdf

    parts = [build_standard_module(None, StandardModuleValues(f"P{i:03}", 4700, 300, 230))
             for i in range(args.pages)]
    generator = DrawingGenerator()
    drawing = generator.generate(Project(modules=parts))
    assert len(drawing.pages) == args.pages
    changed = list(parts)
    changed[len(parts) // 2] = changed[len(parts) // 2].model_copy(update={"source_note": "单页变更"})
    revised = generator.generate(Project(modules=changed))
    assert len(revised.pages) == args.pages
    output = {}

    with TemporaryDirectory(prefix="refrac-bench-") as temporary:
        root = Path(temporary)
        cache = pdf_module.PdfPageCache()
        stage = {}

        def timed(name, function):
            def wrapper(*a, **kw):
                start = perf_counter()
                try:
                    return function(*a, **kw)
                finally:
                    entry = stage.setdefault(name, {"seconds": 0.0, "calls": 0})
                    entry["seconds"] += perf_counter() - start
                    entry["calls"] += 1
            return wrapper

        from contextlib import ExitStack
        def render(label, doc, cache):
            stage.clear()
            path = root / f"{label}.pdf"
            with ExitStack() as stack:
                for name in ("build_dxf_document", "export_dxf", "_render_page", "_add_searchable_text_layer", "_fit_fallback_template_text", "_insert_or_replace_page"):
                    fn = getattr(pdf_module, name, None)
                    if fn is not None:
                        stack.enter_context(patch.object(pdf_module, name, timed(name, fn)))
                start = perf_counter()
                pdf_module.export_pdf(doc, path, reference_dxf=args.reference,
                                      font_path=args.font, workers=1, page_cache=cache)
                elapsed = perf_counter() - start
            with pymupdf.open(path) as result:
                assert len(result) == len(doc.pages)
                assert all(page.get_drawings() for page in result)
            return {"seconds": elapsed, "stages": dict(stage),
                    "reused_pages": cache.reused_page_count,
                    "bytes": path.stat().st_size}

        warm = generator.generate(Project(modules=parts[:1]))
        render("warmup", warm, pdf_module.PdfPageCache())
        start = perf_counter()
        export_dxf(drawing, root / "all.dxf", args.reference)
        output["full_dxf_export"] = {"seconds": perf_counter() - start}
        output["cold_pdf"] = render("cold", drawing, cache)
        output["single_page_change"] = render("incremental", revised, cache)
        assert output["single_page_change"]["reused_pages"] == args.pages - 1
        output["unchanged_pdf"] = render("unchanged", revised, cache)
        assert output["unchanged_pdf"]["reused_pages"] == args.pages
        output["pages"] = args.pages

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2), encoding="utf-8")
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
