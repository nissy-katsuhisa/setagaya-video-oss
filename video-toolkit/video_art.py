"""Draw the vertical opening overlay, diagram cards, and timed subtitles."""
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont
from instagram_treatment import CAPTION_COLORS

SIZE = (540, 960)
INK = "#18293f"
MUTED = "#386257"
ACCENT = "#24745f"
FILL = "#e6f2ee"
WHITE = "#ffffff"


@lru_cache(maxsize=24)
def font(path, size):
    return ImageFont.truetype(str(path), size)


def lines(draw, text, face, width):
    output, line = [], ""
    for paragraph in text.splitlines():
        for letter in paragraph:
            if line and draw.textlength(line + letter, font=face) > width:
                output.append(line)
                line = ""
            line += letter
        output.append(line)
        line = ""
    return "\n".join(output)


def fit(draw, text, path, size, width, max_lines=2):
    for size in range(size, 15, -1):
        face = font(path, size)
        display = lines(draw, text, face, width)
        wrapped = display.splitlines()
        if len(wrapped) <= max_lines and (len(wrapped) == 1 or len(wrapped[-1]) >= 3):
            return display, face
    raise ValueError("画面文字を短くしてください")


def panel(draw, bounds, text, path, *, size=30, fill=WHITE, color=INK, exact_size=False):
    x0, y0, x1, y1 = bounds
    display, face = fit(draw, text, path, size, x1 - x0 - 28)
    if exact_size and face.size != size:
        raise ValueError("実験で指定した字幕サイズに収まるよう字幕を短くしてください")
    draw.rounded_rectangle(bounds, radius=14, fill=fill)
    draw.multiline_text(((x0+x1)/2, (y0+y1)/2), display, font=face,
                        fill=color, anchor="mm", align="center", spacing=5)


def icon(draw, motif, cx, cy, scale):
    def polygon(points, fill):
        draw.polygon([(cx+x*scale, cy+y*scale) for x, y in points], fill=fill)

    def box(x, y, w, h, color):
        top = [(x-w, y), (x, y-w*.52), (x+w, y), (x, y+w*.52)]
        polygon([top[0], top[3], (x, y+w*.52+h), (x-w, y+h)], "#5b8a80")
        polygon([top[3], top[2], (x+w, y+h), (x, y+w*.52+h)], "#34705f")
        polygon(top, color)

    box(0, 18, 76, 9, "#cae4dc")
    if motif == "road":
        polygon([(-48, 0), (-12, -18), (48, 12), (12, 30)], "#496471")
        for i in range(5):
            x, y = -25 + i*11, 5 + i*5.5
            polygon([(x-9,y), (x-4,y-2.5), (x+6,y+2.5), (x+1,y+5)], WHITE)
        return
    if motif == "person":
        box(-26, 8, 19, 15, "#9dcbbc")
        box(26, 5, 19, 15, "#b3d9cc")
        for x, y in ((-26, -15), (26, -18)):
            draw.ellipse((cx+(x-11)*scale, cy+(y-11)*scale,
                          cx+(x+11)*scale, cy+(y+11)*scale), fill="#28675a")
        return
    if motif == "tray":
        box(0, -4, 56, 7, "#85bcad")
        for x, y, color in ((-19, -10, "#f6de9f"), (11, -6, "#fffdf3"), (30, -1, "#8ec5de")):
            draw.ellipse((cx+(x-9)*scale, cy+(y-6)*scale,
                          cx+(x+9)*scale, cy+(y+6)*scale), fill=color)
        return
    if motif == "building":
        for x, y in ((-26, 0), (27, -4)):
            box(x, y-30, 28, 26, "#a8ccc4")
        return
    if motif == "coin":
        for height in (8, 0, -8):
            box(0, height, 31, 8, "#f2d58e")
        return

    box(0, -8, 45, 6, "#fbfdfc")
    for y in (-17, -9, -1):
        polygon([(-18,y), (1,y-9.8), (8,y-6.2), (-11,y+3.6)], "#6d9f92")


ICONS = {"road", "person", "tray", "building", "coin", "document"}


def opening(draw, scene, t, path):
    draw.rounded_rectangle((30, 62, 185, 106), radius=10, fill=INK)
    draw.text((107, 84), scene.get("council_label", "世田谷区議会"), font=font(path, 20), fill=WHITE, anchor="mm")
    panel(draw, (30, 117, 510, 202), scene["title"], path, size=35)
    if t >= 1.6:
        move = min(1, (t - 1.6) / 1.35)
        scale = .3 + .85 * (1 - (1 - move)**3)
        icon(draw, scene.get("motif", "building"), 225 + 58*move, 452 + 41*move, scale)


def explanation(draw, scene, t, duration, path):
    panel(draw, (32, 60, 508, 146), scene["title"], path, size=35, fill=FILL)
    nodes = scene["diagram"]
    pitch = 245 if len(nodes) <= 2 else 190
    for i, item in enumerate(nodes):
        move = min(1, max(0, (t - i * duration / len(nodes) * .80) / .42))
        if not move:
            continue
        cy = 276 + i*pitch
        if i:
            draw.line((270, cy-117, 270, cy-64), fill=ACCENT, width=3)
            draw.polygon([(261,cy-71), (279,cy-71), (270,cy-59)], fill=ACCENT)
        icon(draw, item["icon"], 270 + 38*(1-move), cy, .82 + .33*move)
        panel(draw, (74, cy+76, 466, cy+127), item["label"], path, size=26, fill=FILL, color=MUTED)


def frame(scene, t, duration, path):
    is_diagram = "diagram" in scene and "clip" not in scene
    fill = WHITE if is_diagram or (scene["kind"] == "hook" and "opening_video" not in scene) else (0, 0, 0, 0)
    image = Image.new("RGBA", SIZE, fill)
    draw = ImageDraw.Draw(image)
    if scene["kind"] == "hook":
        opening(draw, scene, t, path)
    elif is_diagram:
        explanation(draw, scene, t, duration, path)
    subtitle = next((row["text"] for row in scene["subtitles"] if row["start_s"] <= t < row["end_s"]), None)
    if subtitle:
        y = 222 if scene.get("subtitle_position") == "top" else 848
        size = scene.get("subtitle_size", 26)
        color = CAPTION_COLORS.get(scene.get("subtitle_color"), WHITE)
        panel(draw, (25, y, 515, y+82), subtitle, path, size=size, fill=INK, color=color, exact_size=size != 26)
    return image
