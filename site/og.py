# SPDX-License-Identifier: MIT
"""Render the product page's link-preview cards: `uv run python site/og.py`.

Writes site/media/og.ko.jpg and og.en.jpg (1200x630): the mark and wordmark, the page headline
and the Playground recording's poster in a window frame. Run it again when the headline or that
poster changes. Fonts come from ui/node_modules (run `pnpm install` in ui/ first); Chromium from
Playwright, as in scripts/brand_assets.py.
"""

from __future__ import annotations

import base64
import io
import json
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent
MEDIA = ROOT / "media"
NODE_MODULES = ROOT.parent / "ui" / "node_modules" / ".pnpm"
HEADLINE = ("흩어진 회사 데이터를,", "AI가 믿고 쓰는 지식으로.")
MARK = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0.25 24 24" width="52" height="52">'
    '<g fill="none" stroke-width="2.2" stroke-linecap="round">'
    '<path d="M12 3A7 7 0 0 0 12 17" stroke="#EDEDED"/>'
    '<path d="M12 3A7 7 0 0 1 12 17" stroke="#0072F5"/>'
    '<path d="M12 17v4.5" stroke="#EDEDED"/></g></svg>'
)


def data_url(path: Path, mime: str) -> str:
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode()


def font(pattern: str) -> str:
    found = sorted(NODE_MODULES.glob(pattern))
    if not found:
        sys.exit(f"font not found: ui/node_modules/.pnpm/{pattern} (run `pnpm install` in ui/)")
    return data_url(found[0], "font/woff2")


def card(lang: str, lines: tuple[str, str]) -> str:
    geist = font(
        "@fontsource-variable+geist@*/node_modules/@fontsource-variable/geist/files/"
        "geist-latin-wght-normal.woff2"
    )
    pretendard = font(
        "pretendard@*/node_modules/pretendard/dist/web/variable/woff2/PretendardVariable.woff2"
    )
    shot = data_url(MEDIA / f"tour-playground.{lang}.jpg", "image/jpeg")
    return f"""<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><style>
@font-face {{ font-family: "Geist"; src: url({geist}) format("woff2"); font-weight: 100 900; }}
@font-face {{ font-family: "Pretendard"; src: url({pretendard}) format("woff2"); font-weight: 45 920; }}
html, body {{ margin: 0; }}
body {{ width: 1200px; height: 630px; overflow: hidden; position: relative; background: #0A0A0A;
  font-family: "Geist", "Pretendard"; color: #EDEDED; }}
.brand {{ position: absolute; left: 72px; top: 68px; display: flex; align-items: center; gap: 14px;
  font: 600 38px/1 "Geist"; letter-spacing: -0.04em; }}
h1 {{ position: absolute; left: 72px; top: 252px; margin: 0; white-space: nowrap;
  font: 700 54px/1.2 "Geist", "Pretendard"; letter-spacing: -0.035em; }}
h1 span {{ display: block; }}
:lang(en) h1 {{ font-size: 48px; }}
h1 span + span {{ color: #0A84FF; }}
.win {{ position: absolute; left: 668px; top: 132px; width: 900px; border-radius: 16px;
  overflow: hidden; border: 1px solid #2E2E2E; background: #fff;
  box-shadow: 0 40px 80px -20px rgba(0, 0, 0, .9), 0 0 120px rgba(0, 114, 245, .22); }}
.win img {{ display: block; width: 100%; }}
</style></head><body>
<div class="brand">{MARK}Ontology</div>
<h1><span>{lines[0]}</span><span>{lines[1]}</span></h1>
<div class="win"><img src="{shot}" alt=""></div>
</body></html>"""


def main() -> None:
    from playwright.sync_api import sync_playwright

    en = json.loads((ROOT / "src" / "en.json").read_text())
    cards = {"ko": HEADLINE, "en": (en[HEADLINE[0]], en[HEADLINE[1]])}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for lang, lines in cards.items():
            page = browser.new_page(viewport={"width": 1200, "height": 630}, device_scale_factor=2)
            page.set_content(card(lang, lines))
            page.evaluate("document.fonts.ready")
            page.wait_for_function("document.images[0].complete && document.images[0].naturalWidth")
            missing = page.evaluate(
                "['Geist','Pretendard'].filter(f => !document.fonts.check('600 40px ' + f, '가A'))"
            )
            if missing:
                sys.exit(f"fonts did not load: {missing}")
            if page.evaluate("document.querySelector('h1').getBoundingClientRect().right") > 644:
                sys.exit(f"{lang}: the headline runs under the window")
            image = Image.open(io.BytesIO(page.screenshot())).convert("RGB").reduce(2)
            out = MEDIA / f"og.{lang}.jpg"
            image.save(out, format="JPEG", quality=88, optimize=True, progressive=True)
            print(f"{out.relative_to(ROOT.parent)} {out.stat().st_size} bytes")
            page.close()
        browser.close()


if __name__ == "__main__":
    main()
