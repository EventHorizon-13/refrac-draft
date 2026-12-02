import pymupdf
import pytest

from refracdraft.exporters.pdf import _fix_shx_page_scale, _shx_plot_weights


@pytest.mark.parametrize("denominator", [5, 10, 20])
def test_shx_paper_lineweights(denominator):
    scale = 72 / 25.4 / denominator
    parts = [b"q\n" + f"{scale} 0 0 {scale} 0 0 cm\n".encode()]
    cases = [
        ("OUTLINE", 0.25, False), ("DIMENSIONS", 0.13, False),
        ("ANCHORS", 0.18, False), ("CENTER", 0.13, False),
        ("HIDDEN", 0.13, False), ("FRAME", 0.18, False),
        ("TEXT", 0.13, True), ("OUTLINE", 0.35, False),
    ]
    for i, (layer, mm, text) in enumerate(cases):
        old = (0.35 if i == 7 else 0.084) * denominator
        parts.append(f"/OC /lyr_{layer} BDC\n".encode())
        if text:
            parts.append(b"/Span << /ActualText <FEFF0041> >> BDC\n")
        parts.append(f"q\n0 0 0 RG {old} w 1 J 1 j\n10 {20+i*20} m 200 {20+i*20} l\nS\nQ\n".encode())
        if text:
            parts.append(b"EMC\n")
        parts.append(b"EMC\n")
    parts.append(b"Q\n")
    original = b"".join(parts)
    with pymupdf.open() as doc:
        page = doc.new_page(width=297*72/25.4, height=210*72/25.4)
        xref = doc.get_new_xref()
        doc.update_object(xref, "<<>>")
        doc.update_stream(xref, original)
        page.set_contents(xref)
        _fix_shx_page_scale(page, denominator)
        widths = [d["width"]*25.4/72 for d in page.get_drawings()]
        assert widths == pytest.approx([c[1] for c in cases], abs=0.001)
        assert b"/ActualText <FEFF0041>" in doc.xref_stream(xref)
        assert b"0 0 0 RG" in doc.xref_stream(xref)


def test_frame_and_dimension_text_keep_layer_and_metadata():
    source = (b"/OC /lyr_FRAME BDC\n/OC /lyr_9 BDC\n"
              b"q\n0 0 0 RG 1.5 w 1 J 1 j\nQ\nEMC\nEMC\n"
              b"/OC /lyr_DIMENSIONS BDC\n/Span << /ActualText <FEFF0031> >> BDC\n"
              b"q\n0 1 0 RG 0.84 w 1 J 1 j\nQ\nEMC\nEMC\n")
    result = _shx_plot_weights(source, 10)
    assert b"0 0 0 RG 2.5 w" in result
    assert b"0 1 0 RG 1.3 w" in result
    assert b"/ActualText <FEFF0031>" in result
