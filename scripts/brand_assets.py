# SPDX-License-Identifier: MIT
"""Generate the brand assets in ui/public/brand/ (active mark: concept 7-O1 "Two-half O").

The mark lives on a 24-unit grid: a left half (structured data, foreground colour) and a right
half (documents, accent colour) close into one O, which continues as one stem (the ontology).
Every file is derived from that geometry here, so the set is reproducible:

    uv run python scripts/brand_assets.py            # writes ui/public/brand/* and ui/public/favicon.svg
    uv run python scripts/brand_assets.py --mark grid --out /tmp/grid   # an alternative concept

`--mark` picks the geometry (`o1`, the active brand, or `grid`, concept 5 "Index Grid", kept
for comparison); `--out` writes the set into another directory (ui/public/favicon.svg is only
written for the default directory).

PNGs are rasterised by headless Chromium (Playwright, a dev dependency) at 8x (4x for the large
icons) and box-downscaled with Pillow, which is exact supersampling. og.png is rendered from HTML
with Geist Sans and Pretendard embedded from ui/node_modules (run `pnpm install` in ui/ first).
The in-app mark (ui/src/components/brand-mark.tsx) uses the same paths.
"""

from __future__ import annotations

import argparse
import base64
import io
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

REPO = Path(__file__).resolve().parent.parent
PUBLIC = REPO / "ui" / "public"
BRAND = PUBLIC / "brand"
NODE_MODULES = REPO / "ui" / "node_modules" / ".pnpm"

# Colours: Geist gray-1000 (light/dark), blue-700, background-100 (dark) for the tile.
FG_LIGHT = "#171717"
FG_DARK = "#EDEDED"
ACCENT = "#0072F5"
TILE = "#0A0A0A"
TAGLINE = "회사의 지식을, 바로 실행으로"


@dataclass(frozen=True)
class Mark:
    """A mark on the 24-unit grid: its drawing, the centre and height of what it draws."""

    name: str
    center: tuple[float, float]
    draw: Callable[[str, str, bool], str]  # (fg, accent, small) -> SVG elements
    height: Callable[[bool], float]  # drawn height in grid units (small: favicon weight)


# 7-O1 "Two-half O": left half (tables, FG), right half (documents, ACCENT), one stem (FG).
O1_LEFT = "M12 3A7 7 0 0 0 12 17"
O1_RIGHT = "M12 3A7 7 0 0 1 12 17"
O1_STEM = "M12 17v4.5"
O1_STROKE = 2.2  # the master stroke width
O1_STROKE_SMALL = 2.4  # favicons (16-48 px): slightly heavier so the O does not thin out at 16 px


def o1_stroke(small: bool) -> float:
    return O1_STROKE_SMALL if small else O1_STROKE


def o1_draw(fg: str, accent: str, small: bool) -> str:
    return (
        f'<g fill="none" stroke-width="{o1_stroke(small):g}" stroke-linecap="round">'
        f'<path d="{O1_LEFT}" stroke="{fg}"/>'
        f'<path d="{O1_RIGHT}" stroke="{accent}"/>'
        f'<path d="{O1_STEM}" stroke="{fg}"/>'
        "</g>"
    )


# 5 "Index Grid": a 3x3 dot grid; FG line from (6,18) to the centre, ACCENT line on to (18,6).
GRID_LINE = 1.8


def grid_draw(fg: str, accent: str, small: bool) -> str:
    dots = []
    for y in (6, 12, 18):
        for x in (6, 12, 18):
            if (x, y) == (18, 6):
                continue
            radius = 2.1 if (x, y) in {(6, 18), (12, 12)} else 1.35
            dots.append(f'<circle cx="{x}" cy="{y}" r="{radius:g}" fill="{fg}"/>')
    return (
        "".join(dots) + f'<g fill="none" stroke-width="{GRID_LINE:g}" stroke-linecap="round">'
        f'<path d="M6 18L12 12" stroke="{fg}"/><path d="M12 12L18 6" stroke="{accent}"/></g>'
        f'<circle cx="18" cy="6" r="2.1" fill="{accent}"/>'
    )


MARKS = {
    # bbox x 4.9-19.1, y 1.9-22.6 at stroke 2.2: centre (12, 12.25)
    "o1": Mark("o1", (12.0, 12.25), o1_draw, lambda small: 21.5 - 3 + o1_stroke(small)),
    # bbox 3.9-20.1 on both axes
    "grid": Mark("grid", (12.0, 12.0), grid_draw, lambda small: 16.2),
}


def square_box(mark: Mark, fraction: float, small: bool = False) -> tuple[float, float, float]:
    """A square viewBox (x, y, side) in which the mark is centred and fills `fraction` of the height."""
    side = mark.height(small) / fraction
    return (
        round(mark.center[0] - side / 2, 3),
        round(mark.center[1] - side / 2, 3),
        round(side, 3),
    )


def bare_box(mark: Mark) -> tuple[float, float, float]:
    """The 24-unit square centred on the mark (for O1: viewBox 0 0.25 24 24)."""
    return mark.center[0] - 12, mark.center[1] - 12, 24


def svg(view: tuple[float, float, float], body: str, extra: str = "") -> str:
    x, y, side = view
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x:g} {y:g} {side:g} {side:g}"{extra}>'
        f"{body}</svg>"
    )


def tile_svg(mark: Mark, fraction: float, small: bool = False, radius: float = 0.0) -> str:
    """The mark on a #0a0a0a tile (radius as a fraction of the side; 0 = full bleed)."""
    x, y, side = square_box(mark, fraction, small)
    rect = f'<rect x="{x:g}" y="{y:g}" width="{side:g}" height="{side:g}"'
    if radius:
        rect += f' rx="{round(side * radius, 3):g}"'
    rect += f' fill="{TILE}"/>'
    return svg((x, y, side), rect + mark.draw(FG_DARK, ACCENT, small))


def favicon_svg(mark: Mark) -> str:
    """Transparent mark whose foreground (currentColor) follows the browser's colour scheme."""
    style = (
        f"<style>svg{{color:{FG_LIGHT}}}"
        f"@media (prefers-color-scheme:dark){{svg{{color:{FG_DARK}}}}}</style>"
    )
    return svg(bare_box(mark), style + mark.draw("currentColor", ACCENT, True))


def mark_svg(mark: Mark) -> str:
    """The bare mark: foreground currentColor, accent blue."""
    return svg(
        bare_box(mark),
        mark.draw("currentColor", ACCENT, False),
        ' role="img" aria-label="Ontology"',
    )


# Favicons (16/32/48 PNG + ICO): rounded #0a0a0a tile with the dark-theme mark. A transparent
# #171717 mark disappears on dark tab strips (#1f1f1f: contrast 1.09:1); the tile reads on both.
FAVICON_TILE = {"fraction": 0.8, "small": True, "radius": 0.22}
# App icons: full-bleed tile. Apple touch icon 60 %; 192/512 at 56 % so the whole mark stays
# inside the maskable safe zone (a centred circle of 40 % radius; O1 reaches 34 %).
APPLE_TILE = {"fraction": 0.6}
APP_TILE = {"fraction": 0.56}


def font_data_url(pattern: str) -> str:
    found = sorted(NODE_MODULES.glob(pattern))
    if not found:
        sys.exit(f"font not found: ui/node_modules/.pnpm/{pattern} (run `pnpm install` in ui/)")
    return "data:font/woff2;base64," + base64.b64encode(found[0].read_bytes()).decode()


def og_html(mark: Mark) -> str:
    geist = font_data_url(
        "@fontsource-variable+geist@*/node_modules/@fontsource-variable/geist/files/"
        "geist-latin-wght-normal.woff2"
    )
    pretendard = font_data_url(
        "pretendard@*/node_modules/pretendard/dist/web/variable/woff2/PretendardVariable.woff2"
    )
    art = svg(square_box(mark, 1.0), mark.draw(FG_DARK, ACCENT, False), ' width="280" height="280"')
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
@font-face {{ font-family: "Geist"; src: url({geist}) format("woff2"); font-weight: 100 900; }}
@font-face {{ font-family: "Pretendard"; src: url({pretendard}) format("woff2"); font-weight: 45 920; }}
html, body {{ margin: 0; }}
body {{ width: 1200px; height: 630px; background: {TILE}; display: flex; align-items: center;
  gap: 64px; padding: 0 112px; box-sizing: border-box; }}
svg {{ flex: none; display: block; }}
h1 {{ margin: 0; font: 600 120px/1 "Geist"; letter-spacing: -0.045em; color: {FG_DARK}; }}
p {{ margin: 28px 0 0; font: 500 44px/1.2 "Pretendard"; letter-spacing: -0.02em; color: #A1A1A1;
  word-break: keep-all; }}
</style></head><body>{art}<div><h1>Ontology</h1><p>{TAGLINE}</p></div></body></html>"""


class Renderer:
    def __init__(self, browser) -> None:
        self.page = browser.new_page(device_scale_factor=1)

    def svg_png(self, markup: str, size: int, scale: int | None = None) -> Image.Image:
        """Rasterise `markup` at size*scale px with a transparent background, box-downscaled."""
        scale = scale or (8 if size <= 64 else 4)
        px = size * scale
        sized = markup.replace("<svg ", f'<svg width="{px}" height="{px}" ', 1)
        self.page.set_viewport_size({"width": px, "height": px})
        self.page.set_content(
            f'<html><body style="margin:0;background:transparent">{sized}</body></html>'
        )
        shot = self.page.locator("svg").screenshot(omit_background=True)
        return Image.open(io.BytesIO(shot)).convert("RGBA").reduce(scale)

    def html_png(self, html: str, width: int, height: int, scale: int = 2) -> Image.Image:
        page = self.page.context.browser.new_page(
            viewport={"width": width, "height": height}, device_scale_factor=scale
        )
        page.set_content(html)
        page.evaluate("document.fonts.ready")
        missing = page.evaluate(
            "['Geist','Pretendard'].filter(f => !document.fonts.check('600 40px ' + f, '가A'))"
        )
        if missing:
            sys.exit(f"fonts did not load: {missing}")
        shot = page.screenshot(clip={"x": 0, "y": 0, "width": width, "height": height})
        page.close()
        return Image.open(io.BytesIO(shot)).convert("RGB").reduce(scale)


def save_png(image: Image.Image, path: Path) -> None:
    image.save(path, format="PNG", optimize=True)


def generate(mark: Mark, out: Path) -> None:
    from playwright.sync_api import sync_playwright

    out.mkdir(parents=True, exist_ok=True)
    favicon = favicon_svg(mark) + "\n"
    (out / "favicon.svg").write_text(favicon)
    if out.resolve() == BRAND.resolve():
        (PUBLIC / "favicon.svg").write_text(favicon)  # /ui/favicon.svg, for tabs that cached it
    (out / "mark.svg").write_text(mark_svg(mark) + "\n")
    (out / "icon.svg").write_text(tile_svg(mark, **APP_TILE) + "\n")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        render = Renderer(browser)
        favicons = {s: render.svg_png(tile_svg(mark, **FAVICON_TILE), s) for s in (16, 32, 48)}
        for size, image in favicons.items():
            save_png(image, out / f"favicon-{size}.png")
        favicons[48].save(
            out / "favicon.ico",
            format="ICO",
            sizes=[(16, 16), (32, 32), (48, 48)],
            append_images=[favicons[16], favicons[32]],
        )
        apple = render.svg_png(tile_svg(mark, **APPLE_TILE), 180).convert("RGB")
        save_png(apple, out / "apple-touch-icon.png")
        for size in (192, 512):
            icon = render.svg_png(tile_svg(mark, **APP_TILE), size).convert("RGB")
            save_png(icon, out / f"icon-{size}.png")
        save_png(render.html_png(og_html(mark), 1200, 630), out / "og.png")
        browser.close()
    for path in sorted(out.iterdir()):
        print(f"wrote {path} ({path.stat().st_size} bytes)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--mark", choices=sorted(MARKS), default="o1")
    parser.add_argument("--out", type=Path, default=BRAND)
    args = parser.parse_args()
    generate(MARKS[args.mark], args.out)


if __name__ == "__main__":
    main()
