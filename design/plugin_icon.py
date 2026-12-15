"""Draw the plugin's listing icon: the station board reduced to three lanes, the time limit, and
dye still on the answer lane past the limit, ending in a sighting. Colours are DESIGN.md's dark
tokens. Needs Pillow, which is not a dependency of the kit:

    python design/plugin_icon.py plugin/.claude-plugin/icon.png
"""

from __future__ import annotations

import sys

from PIL import Image, ImageDraw

PAGE, LINE, PRE, DYE = "#101318", "#353c47", "#6b7584", "#ff5cc8"
SCALE = 4  # drawn at 4x and reduced, for smooth edges


def mix(a: str, b: str, t: float) -> tuple[int, int, int]:
    x = [int(a[i : i + 2], 16) for i in (1, 3, 5)]
    y = [int(b[i : i + 2], 16) for i in (1, 3, 5)]
    r, g, bl = (round(p + (q - p) * t) for p, q in zip(x, y, strict=True))
    return r, g, bl


def u(v: float) -> int:
    return int(v * SCALE)


def draw(path: str) -> None:
    img = Image.new("RGB", (1024 * SCALE, 1024 * SCALE), PAGE)
    d = ImageDraw.Draw(img)
    x0, x1, w, limit = 168, 856, 60, 424
    lanes = (336, 512, 688)
    for y in lanes:
        d.rounded_rectangle([u(x0), u(y - w / 2), u(x1), u(y + w / 2)], radius=u(w / 2), fill=LINE)
    top = lanes[0]
    d.rectangle([u(limit), u(top - w / 2), u(760), u(top + w / 2)], fill=mix(PAGE, DYE, 0.45))
    d.rounded_rectangle([u(limit - 9), u(236), u(limit + 9), u(788)], radius=u(9), fill=PRE)
    d.ellipse([u(760 - 96), u(top - 96), u(760 + 96), u(top + 96)], fill=DYE)
    img.resize((1024, 1024), Image.Resampling.LANCZOS).save(path, optimize=True)


if __name__ == "__main__":
    draw(sys.argv[1])
