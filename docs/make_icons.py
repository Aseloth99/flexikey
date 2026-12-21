"""FlexiKey 2.0 icons: the 1.x outline keyboard with its cable, cyan → blue.

Large sizes (64 px and up) use the detailed drawing; 16-48 px use a simpler one with strokes of at least 1.5 px
and fewer, bigger keys, so the tray and the small exe icon stay crisp instead of a faint blur. The tray gets one
PNG per Windows small-icon size (16, 20, 24, 32, 40, 48 = 100 %-300 % scaling), normal and grey (paused).

    py -3 docs/make_icons.py src-tauri/icons
"""

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw

TOP, BOTTOM = (45, 226, 214), (59, 130, 246)
GREY_TOP, GREY_BOTTOM = (176, 176, 176), (140, 140, 140)
SS = 16  # supersampling


def bez(p0, p1, p2, p3, n=120):
    for i in range(n + 1):
        t = i / n
        a, b, c, e = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t**3
        yield (a * p0[0] + b * p1[0] + c * p2[0] + e * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + e * p3[1])


# 16 and 20 px are drawn on the pixel grid (1 px lines), like the hand-made small frames of 1.x:
# body outline columns/rows, key rows, key columns of the top row, then (key, bar, key) of the bottom row.
PIXEL = {
    16: dict(body=(0, 6, 14, 14), rows=((8, 9), (11, 12)), keys=((2, 3), (5, 6), (8, 9), (11, 12)),
             bottom=((2, 3), (5, 9), (11, 12)), cable=((7.5, 6.2), (7.5, 2.6), (10.5, 3.6), (14.8, 1.2))),
    20: dict(body=(0, 8, 18, 18), rows=((10, 12), (14, 16)), keys=((2, 4), (6, 8), (10, 12), (14, 16)),
             bottom=((2, 4), (6, 12), (14, 16)), cable=((9.5, 8.2), (9.5, 3.4), (13.0, 4.6), (18.8, 1.3))),
    # 150 % scaling: 2 px lines
    24: dict(body=(0, 10, 20, 22), rows=((13, 15), (17, 19)), keys=((3, 5), (7, 9), (11, 13), (15, 17)),
             bottom=((3, 5), (7, 13), (15, 17)), cable=((10.5, 10.3), (10.5, 4.2), (15.0, 5.4), (22.6, 1.6)), w=2),
}


def pixel_mask(size: int) -> Image.Image:
    g = PIXEL[size]
    S = size * SS
    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    x0, y0, x1, y1 = g["body"]
    w = g.get("w", 1)
    d.rounded_rectangle(
        (x0 * SS, y0 * SS, (x1 + 1) * SS - 1, (y1 + 1) * SS - 1), radius=round((1.5 + w) * SS), outline=255, width=w * SS
    )
    (r1a, r1b), (r2a, r2b) = g["rows"]
    for ca, cb in g["keys"]:
        d.rectangle((ca * SS, r1a * SS, (cb + 1) * SS - 1, (r1b + 1) * SS - 1), fill=255)
    for ca, cb in g["bottom"]:
        d.rectangle((ca * SS, r2a * SS, (cb + 1) * SS - 1, (r2b + 1) * SS - 1), fill=255)
    pts = list(bez(*g["cable"], n=200))
    rad = SS * 0.55 * w
    for x, y in pts:
        d.ellipse((x * SS - rad, y * SS - rad, x * SS + rad, y * SS + rad), fill=255)
    return m.resize((size, size), Image.BOX)


def mask_for(size: int) -> Image.Image:
    """The shape at `size` px (white on black), drawn at SS x and reduced."""
    if size in PIXEL:
        return pixel_mask(size)
    S = size * SS
    small = size <= 48
    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    u = S / 1024  # design units: a 1024 box

    def R(*v):
        return [round(x * u) for x in v]

    if small:
        # stroke: 1.5 px at 16, 2 px at 24, 3 px at 48
        stroke_px = max(1.5, size / 14)
        W = round(stroke_px * SS)
        half = W / 2 / u
        body = (40 + half, 380 + half, 984 - half, 984 - half)
        d.rounded_rectangle(R(*body), radius=round(150 * u), outline=255, width=W)
        # inside the outline: a row of four keys, then key, space bar, key
        top, bottom = body[1] + half, body[3] - half
        avail = bottom - top
        kh = avail * 0.27
        gap = (avail - 2 * kh) / 3
        left, right = body[0] + half + gap, body[2] - half - gap
        kw = (right - left - 3 * gap) / 4
        y1 = top + gap
        for i in range(4):
            x = left + i * (kw + gap)
            d.rounded_rectangle(R(x, y1, x + kw, y1 + kh), radius=round(kh * 0.25 * u), fill=255)
        y2 = y1 + kh + gap
        for x0, x1 in ((left, left + kw), (left + kw + gap, right - kw - gap), (right - kw, right)):
            d.rounded_rectangle(R(x0, y2, x1, y2 + kh), radius=round(kh * 0.25 * u), fill=255)
        cable = list(bez((512, body[1]), (512, 250), (660, 300), (720, 190))) + list(
            bez((720, 190), (760, 110), (840, 80), (930, 110))
        )[1:]
        rad = W / 2 / u
    else:
        W = round(54 * u)
        d.rounded_rectangle(R(96, 392, 928, 860), radius=round(110 * u), outline=255, width=W)
        kw, kh, gap = 88, 66, 30
        x0 = 96 + 92
        for y in (482, 584):
            for i in range(6):
                x = x0 + i * (kw + gap)
                d.rounded_rectangle(R(x, y, x + kw, y + kh), radius=round(18 * u), fill=255)
        y = 686
        d.rounded_rectangle(R(x0, y, x0 + kw, y + kh), radius=round(18 * u), fill=255)
        d.rounded_rectangle(R(x0 + kw + gap, y, x0 + 5 * (kw + gap) - gap, y + kh), radius=round(18 * u), fill=255)
        d.rounded_rectangle(R(x0 + 5 * (kw + gap), y, x0 + 5 * (kw + gap) + kw, y + kh), radius=round(18 * u), fill=255)
        cable = list(bez((512, 392), (512, 250), (640, 300), (700, 200))) + list(
            bez((700, 200), (740, 130), (820, 120), (880, 150))
        )[1:]
        rad = 27
    for (xa, ya), (xb, yb) in zip(cable, cable[1:]):
        n = max(1, int(math.hypot(xb - xa, yb - ya) * u / 2))
        for i in range(n + 1):
            x, y = xa + (xb - xa) * i / n, ya + (yb - ya) * i / n
            d.ellipse(R(x - rad, y - rad, x + rad, y + rad), fill=255)
    return m.resize((size, size), Image.LANCZOS)


def paint(mask: Image.Image, top, bottom) -> Image.Image:
    size = mask.width
    grad = Image.new("RGBA", (size, size))
    gd = ImageDraw.Draw(grad)
    for y in range(size):
        t = y / max(1, size - 1)
        gd.line([(0, y), (size, y)], fill=tuple(round(top[j] + (bottom[j] - top[j]) * t) for j in range(3)) + (255,))
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(grad, (0, 0), mask)
    return out


def icon(size: int, grey: bool = False) -> Image.Image:
    return paint(mask_for(size), *((GREY_TOP, GREY_BOTTOM) if grey else (TOP, BOTTOM)))


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    icon(1024).save(out / "icon.png")
    for size, name in [(32, "32x32.png"), (64, "64x64.png"), (128, "128x128.png"), (256, "128x128@2x.png")]:
        icon(size).save(out / name)
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    frames = [icon(s) for s in sizes]
    frames[-1].save(out / "icon.ico", sizes=[(s, s) for s in sizes], append_images=frames[:-1])
    for s in (16, 20, 24, 32, 40, 48):
        icon(s).save(out / f"tray_{s}.png")
        icon(s, grey=True).save(out / f"tray_paused_{s}.png")
    for old in ("tray.png", "tray_paused.png"):
        (out / old).unlink(missing_ok=True)
    print("ok")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
