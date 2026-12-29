"""Render both faces of the Standard splash at build time, not on the launch path."""
from pathlib import Path
import tomllib

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
SIZE = (480, 208)
S = 2  # crisp up through 200% Windows display scaling
STATUSES = (
    "正在初始化界面", "正在读取加工规则", "正在载入绘图组件",
    "正在构建工作台", "正在显示主界面",
)
STATUS_BOX = (42, 176, 330, 25)


def render(mode, version, font_path):
    dark = mode == "dark"
    paper, ink, muted, accent, edge, grid, wire = (
        ("#192330", "#f1f5fb", "#a7b7ca", "#81bdff", "#344556", "#273747", "#52789b")
        if dark else ("#f5f8fc", "#192c41", "#536a82", "#266aa6", "#cad7e3", "#dfebf4", "#8eaac3")
    )
    im = Image.new("RGB", (SIZE[0]*S, SIZE[1]*S), paper)
    d = ImageDraw.Draw(im)
    def line(pts, color, w=1):
        d.line([(round(x*S), round(y*S)) for x,y in pts], fill=color, width=round(w*S))
    def txt(x,y,text,px,fill):
        font = ImageFont.truetype(str(font_path), px*S)
        d.text((x*S,y*S),text,fill=fill,font=font,anchor="lt")
    # A quiet drafting field: an axonometric folded module with a dimension line.
    for x in range(304,467,14):
        for y in range(22,161,14):
            d.point((x*S,y*S), fill=grid)
    a,b,c,e = (311,73),(389,34),(449,66),(371,105)
    def down(p,dy): return p[0],p[1]+dy
    for dy in (0,8,16,24,32):
        line([down(a,dy),down(e,dy),down(c,dy)],wire)
    line([a,b,c,e,a],wire)
    line([a,down(a,32)],wire); line([e,down(e,32)],wire); line([c,down(c,32)],wire)
    line([(375,150),(453,111)],grid)
    for x,y in ((375,150),(453,111)): line([(x-2,y-3),(x+2,y+3)],wire)
    # Brand mark and label are aligned on one baseline block.
    with Image.open(ROOT/"assets/RefracDraft-standard.webp") as icon:
        icon=icon.convert("RGBA").resize((36*S,36*S),Image.Resampling.LANCZOS)
        im.paste(icon,(26*S,23*S),icon)
    txt(72,27,"RefracDraft",14,ink); txt(73,47,"STANDARD",8,muted)
    txt(28,83,"模块加工图生成器",27,ink)
    txt(30,129,"二维加工图工作台",13,muted)
    line([(28,164),(452,164)],edge)
    # Blank track: the actual live splash paints its indeterminate indicator.
    d.ellipse((29*S,184*S,34*S,189*S),fill=accent)
    txt(43,179,"正在启动",12,muted)
    font=ImageFont.truetype(str(font_path),12*S)
    d.text((452*S,179*S),"v"+version,fill=muted,font=font,anchor="rt")
    d.rounded_rectangle((0,0,im.width-1,im.height-1),radius=12*S,outline=edge,width=S)
    return im


def render_status(mode, text, font_path):
    paper, muted = ("#192330", "#a7b7ca") if mode == "dark" else ("#f5f8fc", "#536a82")
    x, y, width, height = STATUS_BOX
    im = Image.new("RGB", (width*S,height*S), paper)
    d = ImageDraw.Draw(im)
    font = ImageFont.truetype(str(font_path),12*S)
    d.text(((43-x)*S,(179-y)*S),text,fill=muted,font=font,anchor="lt")
    return im


def main():
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--font",type=Path,default=ROOT/"assets/fonts/SourceHanSansSC-Regular.otf")
    args=parser.parse_args()
    version=tomllib.loads((ROOT/"pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    build=ROOT/"build/splash"
    build.mkdir(parents=True,exist_ok=True)
    for mode in ("light","dark"):
        art=render(mode,version,args.font)
        art.save(ROOT/f"assets/splash-{mode}.png",optimize=True)
        art.save(build/f"{mode}.bmp")
        for phase, text in enumerate(STATUSES, 1):
            status = render_status(mode, text, args.font)
            status.save(ROOT/f"assets/splash-phase-{mode}-{phase}.png", optimize=True)
            status.save(build/f"{mode}-{phase}.bmp")

if __name__ == "__main__":
    main()
