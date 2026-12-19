"""Draws the app icon — the amber lamp on a dark tile, like the app's favicon:
build/minutara.ico for Windows and build/minutara.icns for the Mac.

Generated at build time (needs Pillow) so the repo stays text-only.
"""

from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
SIZE = 1024
K = SIZE / 256   # drawn at 1024 px, proportioned as the original 256 px design


def lamp(pad: float = 0.0) -> Image.Image:
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    m = pad * SIZE
    ImageDraw.Draw(img).rounded_rectangle((m, m, SIZE - 1 - m, SIZE - 1 - m),
                                          radius=56 * K * (1 - 2 * pad), fill=(38, 38, 36, 255))
    r = 44 * K * (1 - 2 * pad)
    c = SIZE / 2
    glow = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for i in range(18, 0, -1):  # soft halo, like the lamp's glow in the app
        g = i * 2 * K * (1 - 2 * pad)
        gd.ellipse((c - r - g, c - r - g, c + r + g, c + r + g), fill=(232, 147, 58, 6))
    img = Image.alpha_composite(img, glow)
    ImageDraw.Draw(img).ellipse((c - r, c - r, c + r, c + r), fill=(232, 147, 58, 255))
    return img


lamp().save(HERE / "minutara.ico",
            sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print(f"wrote {HERE / 'minutara.ico'}")
try:
    # Mac icons leave a margin around the tile (Apple's icon grid).
    lamp(pad=0.1).save(HERE / "minutara.icns")
    print(f"wrote {HERE / 'minutara.icns'}")
except Exception as e:   # older Pillow without ICNS writing: the Mac app gets the default icon
    print(f"no .icns ({e})")
