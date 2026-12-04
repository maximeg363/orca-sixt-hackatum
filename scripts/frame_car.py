"""Frames a cut-out car photo like the SIXT pictures the booking stage was built for.

The stage expects a 1.75:1 canvas with the car about 78 % wide and the wheels at 76 % of the height,
the rest transparent. Needs Pillow (pip install pillow), only for this script.

Run: python scripts/frame_car.py <cutout.png> static/cars/<ACRISS>.png
"""

import sys

from PIL import Image


def frame(src: str, dst: str):
    car = Image.open(src).convert("RGBA")
    car.thumbnail((900, 900))
    w = round(car.width / 0.78)
    h = round(w / 1.75)
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    canvas.paste(car, ((w - car.width) // 2, round(0.76 * h) - car.height), car)
    canvas.save(dst, optimize=True)


if __name__ == "__main__":
    frame(sys.argv[1], sys.argv[2])
