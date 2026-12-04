"""Prepare the approved Standard edition icon without changing its artwork."""
from pathlib import Path
import hashlib
from PIL import Image

assets = Path(__file__).resolve().parents[1] / "assets"
source_path = assets / "RefracDraft-standard.webp"
source_bytes = source_path.read_bytes()
source_blob = hashlib.sha1(b"blob " + str(len(source_bytes)).encode("ascii") + b"\0" + source_bytes).hexdigest()
if source_blob != "11d79f6a95578b17d4b40aa9948fe6bd4377cc0a":
    raise RuntimeError("The approved v0.8.7 icon does not match the verified source.")
with Image.open(source_path) as source:
    icon = source.convert("RGBA").resize((256, 256), Image.Resampling.LANCZOS)
    icon.save(assets / "RefracDraft.png", optimize=True)
    icon.save(assets / "RefracDraft.ico", sizes=[
        (16, 16), (20, 20), (24, 24), (32, 32), (40, 40),
        (48, 48), (64, 64), (128, 128), (256, 256),
    ])
with Image.open(assets / "RefracDraft.ico") as verified:
    assert (256, 256) in verified.ico.sizes()
