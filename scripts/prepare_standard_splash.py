"""Prepare the PyInstaller boot splash for the Standard Windows build."""
from pathlib import Path
import tomllib

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
WIDTH, HEIGHT = 440, 220


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = ASSETS / "fonts" / "SourceHanSansSC-Regular.otf"
    if path.is_file():
        return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def main() -> Path:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    image = Image.new("RGB", (WIDTH, HEIGHT), "#1e1f22")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, WIDTH - 1, HEIGHT - 1), radius=12, outline="#3a3d42", width=1)

    icon_path = ASSETS / "RefracDraft.ico"
    if icon_path.is_file():
        with Image.open(icon_path) as source:
            icon = source.convert("RGBA").resize((88, 88), Image.Resampling.LANCZOS)
        image.paste(icon, (28, 42), icon)

    draw.text((134, 46), "模块加工图生成器", fill="#f3f4f6", font=_font(24))
    draw.text((134, 84), f"RefracDraft Standard  v{version}", fill="#9ca3af", font=_font(13))
    draw.text((134, 122), "正在启动…", fill="#d1d5db", font=_font(14))

    track = (28, HEIGHT - 34, WIDTH - 28, HEIGHT - 30)
    draw.rounded_rectangle(track, radius=2, fill="#303338")
    draw.rounded_rectangle((50, track[1], 176, track[3]), radius=2, fill="#3b82f6")
    target = ASSETS / "RefracDraft-splash.png"
    image.save(target, format="PNG", optimize=True)
    return target


if __name__ == "__main__":
    print(main())
