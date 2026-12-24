"""Specialized Voice-Text Interpreter's icon, drawn in code (app/.exe icon, desktop shortcut, tray states).

A rounded square with a violet -> cyan gradient and a white sound wave. Tray variants keep the same
shape and swap the colors so you can see the state at a glance (blue-green = recording, amber = thinking,
grey with a slash = off).
"""
from PIL import Image, ImageDraw, ImageFilter

PALETTES = {
    "app":       ((120, 86, 255), (0, 200, 255)),
    "idle":      ((120, 86, 255), (0, 200, 255)),
    "recording": ((0, 170, 255), (0, 225, 170)),
    "working":   ((255, 170, 0), (255, 214, 10)),
    "loading":   ((110, 110, 120), (160, 160, 170)),
    "paused":    ((70, 70, 78), (110, 110, 120)),
}

BARS = (0.34, 0.62, 0.92, 0.62, 0.34)  # wave shape (bar heights as a fraction of the tile)


def _gradient(size, c1, c2):
    """Diagonal gradient, top-left c1 -> bottom-right c2."""
    g = Image.new("RGB", (size, size))
    px = g.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * (size - 1))
            px[x, y] = tuple(int(a + (b - a) * t) for a, b in zip(c1, c2))
    return g


def draw_icon(size=256, state="app"):
    big = 512  # draw large, then downsample = smooth edges at every size
    c1, c2 = PALETTES.get(state, PALETTES["app"])
    tile = _gradient(64, c1, c2).resize((big, big), Image.BICUBIC)
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle((8, 8, big - 8, big - 8), radius=int(big * 0.23), fill=255)
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    img.paste(tile, (0, 0), mask)

    # soft highlight in the top half
    gloss = Image.new("L", (big, big), 0)
    ImageDraw.Draw(gloss).ellipse((-big * 0.3, -big * 0.75, big * 1.3, big * 0.42), fill=46)
    gloss = Image.composite(gloss, Image.new("L", (big, big), 0), mask)
    img = Image.alpha_composite(img, Image.merge("RGBA", (Image.new("L", (big, big), 255),) * 3 + (gloss,)))

    # the sound wave: five rounded bars with a faint shadow
    wave = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(wave)
    bw, gap = big * 0.085, big * 0.055
    total = len(BARS) * bw + (len(BARS) - 1) * gap
    x = (big - total) / 2
    for h in BARS:
        hh = big * 0.62 * h
        d.rounded_rectangle((x, (big - hh) / 2, x + bw, (big + hh) / 2), radius=bw / 2, fill=(255, 255, 255, 255))
        x += bw + gap
    shadow = wave.split()[3].filter(ImageFilter.GaussianBlur(big * 0.02))
    shadow_rgba = Image.merge("RGBA", (Image.new("L", (big, big), 20),) * 3 + (shadow.point(lambda v: v * 0.35),))
    img = Image.alpha_composite(img, shadow_rgba.transform((big, big), Image.AFFINE, (1, 0, 0, 0, 1, -big * 0.012)))
    img = Image.alpha_composite(img, wave)

    if state == "paused":  # light strike-through = "off"
        d = ImageDraw.Draw(img)
        d.line((big * 0.2, big * 0.8, big * 0.8, big * 0.2), fill=(28, 28, 30, 255), width=int(big * 0.13))
        d.line((big * 0.2, big * 0.8, big * 0.8, big * 0.2), fill=(235, 235, 240, 255), width=int(big * 0.075))
    return img.resize((size, size), Image.LANCZOS)


def save_ico(path):
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    imgs = [draw_icon(s) for s in sizes]
    imgs[-1].save(path, format="ICO", sizes=[(s, s) for s in sizes], append_images=imgs[:-1])


if __name__ == "__main__":
    import sys
    out = sys.argv[1] if len(sys.argv) > 1 else "app.ico"
    save_ico(out)
    print("wrote", out)
