"""Draws the side-view car illustrations for the offline demo into static/cars/<ACRISS>.svg.

The real car photos came from the SIXT server, which is gone. These drawings are our own, so the demo
can ship them. One body shape per car group, the paint color per model comes from demo/sixt.json.

Run: python scripts/make_car_art.py
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "static" / "cars"

# Outline of each body, car facing right, ground at y=150. Points run from the rear bottom over the roof to the
# front bottom. "glass" is the side window area, "wheels" the x positions of the wheel centers, "r" the wheel radius.
SHAPES = {
    "HATCHBACK": {"body": [(58, 128), (56, 98), (66, 74), (112, 50), (218, 48), (270, 84), (344, 94), (360, 106), (358, 128)],
                  "glass": [(80, 80), (116, 56), (212, 54), (256, 84)], "pillar": 150, "wheels": (104, 300), "r": 24},
    "STATION_WAGON": {"body": [(42, 128), (40, 92), (52, 62), (90, 48), (226, 46), (284, 84), (352, 94), (368, 106), (366, 128)],
                      "glass": [(58, 80), (92, 54), (220, 52), (270, 84)], "pillar": 168, "wheels": (100, 310), "r": 24},
    "SEDAN": {"body": [(42, 126), (40, 98), (52, 88), (100, 84), (140, 52), (232, 50), (288, 84), (354, 92), (370, 104), (368, 126)],
              "glass": [(112, 84), (146, 58), (226, 56), (274, 84)], "pillar": 190, "wheels": (100, 310), "r": 24},
    "SUV": {"body": [(46, 126), (44, 86), (56, 54), (100, 40), (226, 38), (282, 76), (350, 84), (366, 96), (366, 126)],
            "glass": [(62, 74), (102, 48), (220, 46), (268, 76)], "pillar": 166, "wheels": (104, 306), "r": 28},
    "VAN": {"body": [(40, 128), (38, 50), (50, 34), (240, 32), (300, 70), (358, 84), (372, 98), (370, 128)],
            "glass": [(56, 66), (60, 42), (234, 40), (286, 72)], "pillar": 132, "wheels": (96, 316), "r": 25},
    "COUPE": {"body": [(48, 122), (46, 96), (60, 84), (120, 70), (168, 50), (236, 50), (292, 82), (356, 90), (372, 102), (370, 122)],
              "glass": [(132, 72), (172, 56), (230, 56), (278, 82)], "pillar": 999, "wheels": (104, 306), "r": 24},
    "CONVERTIBLE": {"body": [(46, 124), (44, 96), (58, 86), (150, 84), (214, 60), (226, 62), (262, 84), (354, 92), (370, 104), (368, 124)],
                    "glass": [(214, 64), (220, 64), (252, 84), (232, 84)], "pillar": 999, "wheels": (102, 308), "r": 24},
}
SHAPES["SEDAN_LARGE"] = SHAPES["SEDAN"]

PAINT = {"white": ("#f4f5f7", "#b9bec6"), "silver": ("#d7dade", "#878d96"), "grey": ("#7d838c", "#3c4047"),
         "black": ("#3a3d43", "#121316"), "blue": ("#3f6fb5", "#1d3a66"), "red": ("#c8352e", "#6e1512"),
         "green": ("#5d7f6b", "#2c4234")}


def rounded(points: list[tuple[int, int]], r: float = 10) -> str:
    """Closed SVG path through the points with every corner rounded by a quadratic curve."""
    n, d = len(points), []
    for i, (x, y) in enumerate(points):
        px, py = points[i - 1]
        nx, ny = points[(i + 1) % n]
        a = _toward((x, y), (px, py), r)
        b = _toward((x, y), (nx, ny), r)
        d.append(f"{'M' if i == 0 else 'L'}{a[0]:.1f},{a[1]:.1f} Q{x},{y} {b[0]:.1f},{b[1]:.1f}")
    return " ".join(d) + " Z"


def _toward(p, q, r):
    dx, dy = q[0] - p[0], q[1] - p[1]
    length = max((dx * dx + dy * dy) ** 0.5, 1e-6)
    k = min(r, length / 2) / length
    return p[0] + dx * k, p[1] + dy * k


def wheel(cx: int, r: int) -> str:
    rim = r * 0.62
    spokes = "".join(
        f'<rect x="{cx - 1.6:.1f}" y="{126 - rim + 3:.1f}" width="3.2" height="{rim - 4:.1f}" rx="1.6" fill="#8b9098" '
        f'transform="rotate({a} {cx} {126})"/>' for a in range(0, 360, 72))
    return (f'<circle cx="{cx}" cy="126" r="{r + 4}" fill="#0b0c0e"/>'
            f'<circle cx="{cx}" cy="126" r="{r}" fill="#1b1d21"/>'
            f'<circle cx="{cx}" cy="126" r="{rim:.1f}" fill="url(#rim)"/>{spokes}'
            f'<circle cx="{cx}" cy="126" r="{r * 0.16:.1f}" fill="#2a2d33"/>')


def draw(group: str, color: str) -> str:
    s = SHAPES[group]
    light, dark = PAINT[color]
    body = rounded(s["body"], 12)
    glass = rounded(s["glass"], 6)
    front, rear = s["body"][-2], s["body"][1]
    # The door pillar splits the side window; clipped to the glass so it never pokes out above the roof
    pillar = (f'<rect x="{s["pillar"]}" y="0" width="7" height="120" fill="url(#paint)" clip-path="url(#win)"/>' if s["pillar"] < 999 else "")
    # The headlight sits on the front face, the tail light on the rear face, both just under the beltline
    lamps = (f'<rect x="{front[0] - 16}" y="{front[1] - 2}" width="16" height="6" rx="3" fill="#fff6d8" opacity=".95"/>'
             f'<rect x="{rear[0] - 1}" y="{rear[1] + 2}" width="9" height="8" rx="3" fill="#d2232a"/>')
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 410 170" width="410" height="170">
  <defs>
    <clipPath id="win"><path d="{glass}"/></clipPath>
    <linearGradient id="paint" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="{light}"/><stop offset=".55" stop-color="{light}"/><stop offset="1" stop-color="{dark}"/>
    </linearGradient>
    <linearGradient id="glass" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#9fb4c8"/><stop offset=".5" stop-color="#2c3a48"/><stop offset="1" stop-color="#151c24"/>
    </linearGradient>
    <radialGradient id="rim" cx=".4" cy=".35" r=".8">
      <stop offset="0" stop-color="#eef0f3"/><stop offset="1" stop-color="#8d939c"/>
    </radialGradient>
    <radialGradient id="shadow" cx=".5" cy=".5" r=".5">
      <stop offset="0" stop-color="#000" stop-opacity=".55"/><stop offset="1" stop-color="#000" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <ellipse cx="205" cy="152" rx="190" ry="14" fill="url(#shadow)"/>
  <path d="{body}" fill="url(#paint)"/>
  <path d="{glass}" fill="url(#glass)"/>
  {pillar}
  <path d="{body}" fill="none" stroke="#fff" stroke-opacity=".18" stroke-width="1.5"/>
  {lamps}
  {wheel(s["wheels"][0], s["r"])}
  {wheel(s["wheels"][1], s["r"])}
</svg>
'''


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    fleet = json.loads((ROOT / "demo" / "sixt.json").read_text())["fleet"]
    for car in fleet:
        (OUT / f"{car['acriss']}.svg").write_text(draw(car["group"], car.get("color", "silver")))
    print(f"Drew {len(fleet)} cars into {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
