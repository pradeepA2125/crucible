#!/usr/bin/env python3
"""Draws Crucible's icon and writes every copy of it in the repository.

The icon is the letter C as a crucible seen from above, with a molten core. All copies come
from here so they cannot drift apart: change the drawing, run this, commit the results.
Needs macOS (iconutil) and rsvg-convert (brew install librsvg).
"""

import math
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXTENSION = ROOT / "apps/vscode-extension"
SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}">{body}</svg>\n'

DEFS = """<defs>
<linearGradient id="tile" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#3a3560"/><stop offset="1" stop-color="#15141f"/></linearGradient>
<linearGradient id="rim" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".38"/><stop offset=".35" stop-color="#fff" stop-opacity=".08"/><stop offset="1" stop-color="#fff" stop-opacity=".12"/></linearGradient>
<linearGradient id="ring" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#f4f1ff"/><stop offset=".5" stop-color="#c3b8fa"/><stop offset="1" stop-color="#8674e8"/></linearGradient>
<linearGradient id="melt" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffe9b8"/><stop offset=".45" stop-color="#ffb45e"/><stop offset="1" stop-color="#f0692f"/></linearGradient>
<radialGradient id="glow"><stop offset=".25" stop-color="#ff8a3d" stop-opacity=".6"/><stop offset=".6" stop-color="#ff8a3d" stop-opacity=".2"/><stop offset="1" stop-color="#ff8a3d" stop-opacity="0"/></radialGradient>
</defs>"""

# Apple's icon grid: an 824 px tile centered on a 1024 px canvas.
TILE = 824
CORNER = 185.4


def tile_path(inset: float = 0) -> str:
    """The tile with Apple's continuous corners, centered on (512, 512)."""
    r = CORNER
    half = TILE / 2 - inset
    # One corner as (distance from the side edge, distance from the top edge), in radii.
    corner = [
        (1.52866483, 0), (1.08849323, 0), (0.86840689, 0), (0.66993427, 0.065496),
        (0.63149399, 0.074911), (0.37282392, 0.16905899), (0.16906013, 0.37282401),
        (0.07491176, 0.63149399), (0, 0.86840701), (0, 1.08849299), (0, 1.52866483),
    ]
    points = [(half - a * r, -half + b * r) for a, b in corner]
    path = []
    for turn in range(4):
        cos, sin = [(1, 0), (0, 1), (-1, 0), (0, -1)][turn]
        p = [f"{512 + x * cos - y * sin:.1f} {512 + x * sin + y * cos:.1f}" for x, y in points]
        path.append(
            f"{'L' if turn else 'M'}{p[0]}C{p[1]} {p[2]} {p[3]}L{p[4]}"
            f"C{p[5]} {p[6]} {p[7]}C{p[8]} {p[9]} {p[10]}"
        )
    return "".join(path) + "Z"


def ring_path(radius: float, opening: float) -> str:
    """The C: a circle left open by `opening` degrees either side of three o'clock."""
    x = 512 + radius * math.cos(math.radians(opening))
    dy = radius * math.sin(math.radians(opening))
    return f"M{x:.1f} {512 - dy:.1f}A{radius} {radius} 0 1 0 {x:.1f} {512 + dy:.1f}"


def mark(radius: float = 222, width: float = 104, core: float = 92, opening: float = 42, glow: bool = True) -> str:
    halo = '<circle cx="512" cy="512" r="300" fill="url(#glow)"/>' if glow else ""
    return (
        f'{halo}<path d="{ring_path(radius, opening)}" fill="none" stroke="url(#ring)" '
        f'stroke-width="{width}" stroke-linecap="round"/>'
        f'<circle cx="512" cy="512" r="{core}" fill="url(#melt)"/>'
    )


def tile(content: str) -> str:
    # The opening leaves the C looking left of center, so nudge it right.
    return (
        f'<path d="{tile_path()}" fill="url(#tile)"/><g transform="translate(12)">{content}</g>'
        f'<path d="{tile_path(3)}" fill="none" stroke="url(#rim)" stroke-width="6"/>'
    )


# With the tile's margin, for macOS. Without it, for everywhere that adds its own spacing.
APP = SVG.format(box="0 0 1024 1024", body=DEFS + tile(mark()))
# At 16 px the glow turns to mud and the gap closes, so the smallest size is drawn bolder.
APP_SMALL = SVG.format(box="0 0 1024 1024", body=DEFS + tile(mark(250, 116, 108, 46, glow=False)))
ICON = SVG.format(box="100 100 824 824", body=DEFS + tile(mark()))
# No tile: for the website, whose own background is already dark.
MARK = SVG.format(box="232 232 560 560", body=DEFS + mark(glow=False))


def one_color(color: str) -> str:
    """VS Code's toolbar icons are 16 px and one color per theme."""
    return SVG.format(
        box="192 192 640 640",
        body=f'<path d="{ring_path(250, 46)}" fill="none" stroke="{color}" stroke-width="76" stroke-linecap="round"/>'
        f'<circle cx="512" cy="512" r="104" fill="{color}"/>',
    )


def render(svg: str, size: int, target: Path) -> None:
    subprocess.run(["rsvg-convert", "-w", str(size), "-h", str(size), "-o", str(target)], input=svg.encode(), check=True)


def write_icns(target: Path) -> None:
    with tempfile.TemporaryDirectory() as folder:
        iconset = Path(folder) / "crucible.iconset"
        iconset.mkdir()
        for points in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                name = f"icon_{points}x{points}{'@2x' if scale == 2 else ''}.png"
                render(APP_SMALL if points == 16 else APP, points * scale, iconset / name)
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(target)], check=True)


def main() -> None:
    for path, svg in {
        EXTENSION / "webview-ui/src/assets/crucible-icon.svg": ICON,
        EXTENSION / "resources/crucible-light.svg": one_color("#424242"),
        EXTENSION / "resources/crucible-dark.svg": one_color("#c5c5c5"),
        ROOT / "landing/public/crucible.svg": ICON,
        ROOT / "landing/src/assets/crucible-mark.svg": MARK,
        ROOT / "docs/media/crucible.svg": ICON,
    }.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(svg)
    render(ICON, 256, EXTENSION / "resources/icon.png")
    write_icns(ROOT / "apps/desktop/resources/crucible.icns")


if __name__ == "__main__":
    main()
