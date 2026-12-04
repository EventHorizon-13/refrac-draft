"""Prepare the approved Standard edition icon without changing its artwork."""
from pathlib import Path
from PIL import Image

assets = Path(__file__).resolve().parents[1] / "assets"
with Image.open(assets / "RefracDraft-standard.webp") as source:
    icon = source.convert("RGBA").resize((256, 256), Image.Resampling.LANCZOS)
    icon.save(assets / "RefracDraft.png", optimize=True)
    icon.save(assets / "RefracDraft.ico", sizes=[
        (16, 16), (20, 20), (24, 24), (32, 32), (40, 40),
        (48, 48), (64, 64), (128, 128), (256, 256),
    ])
with Image.open(assets / "RefracDraft.ico") as verified:
    assert (256, 256) in verified.ico.sizes()
