# SPDX-License-Identifier: MIT
"""Regenerate the product page's media and the documentation screenshots from a running
instance.

    .venv/bin/python scripts/site_media.py --base http://127.0.0.1:7800
    .venv/bin/python scripts/site_media.py --base ... --only stills,docs --lang ko
    .venv/bin/python scripts/site_media.py --base ... --only first-run --fresh-project shots

What it writes (file names, sizes and encodings are what `site/src/index.html`, the README
and the guides already reference):

- `site/media/hero.<lang>.mp4|jpg` and `tour-<stop>.<lang>.mp4|jpg`: 1280x800 recordings
  (H.264 High, 25 fps, yuv420p, no sound) in the app's light theme, with their posters, and
  the caption times in `site/media/marks.json`.
- `site/media/hero-<answer|concept|review|eval>.<lang>.<light|dark>.png`: the four stills
  around the hero recording, at 2x, in both app themes.
- `docs/screenshots/*.png` (English) and `*.ko.png` (Korean): 1280x800, light theme.

The instance must have the quickstart sample built (`onto demo --set quickstart --fast`),
review items still pending, one finished evaluation run and a working chat model (the
Workbench recording asks one question per language). Never point it at an instance with real
data: what is on screen ends up in public files. `--only first-run` shoots `home-start` and
`home-building` in `--fresh-project`, an existing project with no source yet (`onto project
create <slug>`); it starts "Try with sample data" there. Needs Playwright's Chromium
(`uv run playwright install chromium`) and `ffmpeg` on PATH. Run `python3 site/build.py`
afterwards, and look at every file before you commit it.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from playwright.sync_api import Browser, Page, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
MEDIA = ROOT / "site" / "media"
SHOTS = ROOT / "docs" / "screenshots"
VIEW = {"width": 1280, "height": 800}
QUESTION = "연체는 언제 되나요?"
SEARCH = "계약"
STATS = "window.__ontologyGraphStats"

# A dot that follows the pointer: a recording does not show the real cursor.
CURSOR = """
(() => {
  const add = () => {
    if (document.getElementById('__cursor')) return;
    const c = document.createElement('div'); c.id = '__cursor';
    c.style.cssText = 'position:fixed;z-index:2147483647;left:0;top:0;width:20px;height:20px;' +
      'margin:-10px 0 0 -10px;border-radius:50%;background:rgba(0,114,245,.25);' +
      'border:1.5px solid rgba(0,114,245,.9);pointer-events:none;' +
      'transform:translate(-100px,-100px);transition:width .12s,height .12s,margin .12s';
    document.documentElement.appendChild(c);
    const size = (px) => { c.style.width = c.style.height = px + 'px';
      c.style.margin = (-px / 2) + 'px 0 0 ' + (-px / 2) + 'px'; };
    addEventListener('mousemove', (e) => {
      c.style.transform = 'translate(' + e.clientX + 'px,' + e.clientY + 'px)'; }, true);
    addEventListener('mousedown', () => size(13), true);
    addEventListener('mouseup', () => size(20), true);
  };
  if (document.documentElement) add(); else addEventListener('DOMContentLoaded', add);
})();
"""


def context(browser: Browser, lang: str, theme: str, *, scale: int = 1, video: Path | None = None):
    extra = {}
    if video:
        extra = {"record_video_dir": str(video), "record_video_size": VIEW}
    ctx = browser.new_context(
        viewport=VIEW,
        device_scale_factor=scale,
        color_scheme=theme,
        locale="ko-KR" if lang == "ko" else "en-US",
        reduced_motion="no-preference" if video else "reduce",
        **extra,
    )
    ctx.add_init_script(
        f"localStorage.setItem('theme','{theme}');localStorage.setItem('ontology.lang','{lang}')"
    )
    if video:
        ctx.add_init_script(CURSOR)
    return ctx


class Take:
    """One recording: the scene marks its caption moments and the stretches to cut out."""

    def __init__(self, browser: Browser, lang: str, url: str):
        self.dir = Path(tempfile.mkdtemp(prefix="site-media-"))
        self.ctx = context(browser, lang, "light", video=self.dir)
        self.page = self.ctx.new_page()
        self.t0 = time.monotonic()
        self.url = url
        self.pos = (640.0, 400.0)
        self.begin = 0.0
        self.marks: list[float] = []
        self.cuts: list[list[float]] = []

    def now(self) -> float:
        return time.monotonic() - self.t0

    def open(self, path: str, ready: str | None = None):
        self.page.goto(self.url + path)
        if ready:
            self.page.locator(ready).first.wait_for(timeout=60000)
        self.page.mouse.move(*self.pos)

    def start(self):
        self.pause(0.6)
        self.begin = self.now()
        self.pause(0.5)

    def mark(self):
        self.marks.append(self.now())

    def pause(self, seconds: float):
        self.page.wait_for_timeout(int(seconds * 1000))

    def cut_from(self):
        self.cuts.append([self.now()])

    def cut_to(self):
        self.cuts[-1].append(self.now())

    def glide(self, x: float, y: float):
        self.page.mouse.move(x, y, steps=24)
        self.pos = (x, y)
        self.pause(0.25)

    def over(self, selector: str, nth: int = 0, dx: float = 0.5, dy: float = 0.5):
        box = self.page.locator(selector).nth(nth).bounding_box()
        self.glide(box["x"] + box["width"] * dx, box["y"] + box["height"] * dy)

    def click(self, selector: str, nth: int = 0, dx: float = 0.5, dy: float = 0.5):
        self.over(selector, nth, dx, dy)
        self.page.mouse.click(*self.pos)

    def wheel(self, total: int, step: int = 40):
        for _ in range(abs(total) // step):
            self.page.mouse.wheel(0, step if total > 0 else -step)
            self.pause(0.03)

    def _shift(self, t: float) -> float:
        cut = sum(min(t, b) - a for a, b in self.cuts if t > a)
        return round(t - self.begin - cut, 2)

    def finish(self, name: str, lang: str) -> list[float]:
        end = self.now()
        self.ctx.close()  # writes the video
        source = next(self.dir.glob("*.webm"))
        keep = f"between(t,{self.begin:.3f},{end:.3f})"
        for a, b in self.cuts:
            keep += f"*not(between(t,{a:.3f},{b:.3f}))"
        out = MEDIA / f"{name}.{lang}.mp4"
        ffmpeg(
            ["-i", str(source), "-vf", f"fps=25,select='{keep}',setpts=N/25/TB"]
            + ["-r", "25", "-an", "-c:v", "libx264", "-profile:v", "high", "-preset", "slow"]
            + ["-crf", "27", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
        )
        # the poster: the hero's opening graph, a tour clip's last scene
        at = 1.0 if name == "hero" else self._shift(end) - 0.6
        poster = ["-ss", f"{at:.2f}", "-i", str(out), "-frames:v", "1", "-q:v", "4"]
        ffmpeg(poster + [str(MEDIA / f"{name}.{lang}.jpg")])
        shutil.rmtree(self.dir, ignore_errors=True)
        marks = [self._shift(t) for t in self.marks]
        if marks:
            marks[0] = 0.5
        print(f"  {out.name}: {out.stat().st_size // 1024} KB, marks {marks}")
        return marks


def mask_paths(page: Page):
    """Show the sample folders as `~/ontology/samples/...`: the real path names this machine."""
    page.evaluate(
        """() => {
          const short = (t) => t.replace(/\\S*\\/samples\\//g, '~/ontology/samples/');
          const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
          for (let n = walk.nextNode(); n; n = walk.nextNode())
            if (n.nodeValue.includes('/samples/')) n.nodeValue = short(n.nodeValue);
          for (const el of document.querySelectorAll('[title*="/samples/"]'))
            el.title = short(el.title);
        }"""
    )


def ffmpeg(args: list[str]):
    done = subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", *args], capture_output=True, text=True
    )
    if done.returncode:
        sys.exit(f"ffmpeg failed: {done.stderr.strip()}")


# --- graph helpers ---------------------------------------------------------------------


def graph_ready(page: Page, view: str = "explore"):
    page.wait_for_function(f"{STATS} && {STATS}.view === '{view}' && {STATS}.nodes > 0")
    page.wait_for_timeout(3000)  # the layout has settled


def graph_nodes(page: Page) -> list[dict]:
    """The Explore view's nodes with their positions on the page."""
    return page.evaluate(
        """() => {
          const el = document.querySelector('[data-testid=explore-cy]');
          const r = el.getBoundingClientRect();
          const center = window.__ontologyGraphStats.center;
          return el.__cy.nodes().map((n) => ({
            id: n.id(), center: n.id() === center, term: n.id().startsWith('term-'),
            x: n.renderedPosition().x + r.x, y: n.renderedPosition().y + r.y }));
        }"""
    )


def recenter(take: Take, seen: set[str]):
    """Double-click a neighbour not visited yet (a table term if there is one) and wait until
    it is the centre."""
    nodes = graph_nodes(take.page)
    seen.update(n["id"] for n in nodes if n["center"])
    nodes = [n for n in nodes if n["id"] not in seen]
    nodes.sort(key=lambda n: (not n["term"], n["id"]))
    target = nodes[0]
    take.glide(target["x"], target["y"])
    take.page.mouse.dblclick(target["x"], target["y"])
    take.page.wait_for_function(f"{STATS} && {STATS}.center === '{target['id']}'")
    take.pause(2.6)


# --- the recordings --------------------------------------------------------------------


def scene_hero(t: Take):
    t.open("/graph")
    graph_ready(t.page)
    t.start()
    center = next(n for n in graph_nodes(t.page) if n["center"])
    t.glide(center["x"], center["y"])
    t.pause(1.0)
    seen: set[str] = set()
    recenter(t, seen)
    recenter(t, seen)
    t.click("#graph-views [data-view='3d']")
    t.page.wait_for_function(f"{STATS} && {STATS}.view === '3d' && {STATS}.nodes > 0")
    t.pause(2.5)
    box = t.page.locator("#graph-canvas").bounding_box()
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    for dx in (220, -160):
        t.glide(cx - dx / 2, cy + 40)
        t.page.mouse.down()
        t.page.mouse.move(cx + dx / 2, cy - 30, steps=45)
        t.page.mouse.up()
        t.pause(1.2)
    t.pause(1.0)


def scene_overview(t: Take):
    t.open("/", "#ops-freshness [data-source]")
    t.page.locator("#ops-trust-bar").wait_for()
    t.start()
    t.over("#ops-notices", dx=0.2)
    t.mark()
    t.pause(1.4)
    t.over("#ops-trust-bar")
    t.mark()
    t.pause(1.9)
    t.over("#ops-review", dx=0.5, dy=0.3)
    t.mark()
    t.wheel(360)
    t.pause(2.4)


def scene_sources(t: Take):
    t.open("/sources", "#sources-table tr[data-source]")
    mask_paths(t.page)
    t.start()
    t.over("#sources-table tr[data-source]:has([data-kind=structured])", dx=0.3)
    t.mark()
    t.pause(1.7)
    t.over("#sources-table tr[data-source]:has([data-kind=documents])", dx=0.3)
    t.mark()
    t.pause(1.7)
    t.over("#btn-new-source")
    t.mark()
    t.page.mouse.click(*t.pos)
    t.page.locator("#form-source").wait_for()
    t.pause(2.6)


def scene_ontology(t: Take):
    t.open("/ontology", "#concept-list [data-concept]")
    t.start()
    t.click("#concept-q")
    t.mark()
    t.page.keyboard.type(SEARCH, delay=220)
    t.pause(2.0)
    t.over("#concept-list [data-concept][data-origin=aligned]", dx=0.3)
    t.mark()
    t.page.mouse.click(*t.pos)
    t.page.locator("[role=dialog] [data-section=definition]").wait_for()
    t.pause(2.2)
    t.over("[role=dialog] [data-section=definition]")
    t.mark()
    for _ in range(40):
        if t.page.locator("#evidence-list").evaluate(
            "e => e.getBoundingClientRect().top < innerHeight * 0.45"
        ):
            break
        t.wheel(80)
    t.pause(2.4)


def scene_graph(t: Take):
    t.open("/graph")
    graph_ready(t.page)
    t.start()
    center = next(n for n in graph_nodes(t.page) if n["center"])
    t.glide(center["x"], center["y"])
    t.mark()
    t.pause(1.2)
    nodes = [n for n in graph_nodes(t.page) if not n["center"]]
    nodes.sort(key=lambda n: (not n["term"], n["id"]))
    t.glide(nodes[0]["x"], nodes[0]["y"])
    t.mark()
    t.page.mouse.dblclick(*t.pos)
    t.page.wait_for_function(f"{STATS} && {STATS}.center === '{nodes[0]['id']}'")
    t.pause(3.0)
    t.over("#graph-views [data-view=mindmap]")
    t.mark()
    t.page.mouse.click(*t.pos)
    t.page.wait_for_function(f"{STATS} && {STATS}.view === 'mindmap'")
    t.pause(3.0)


def scene_playground(t: Take):
    t.open("/playground", "#chat-input")
    t.start()
    t.click("#chat-input")
    t.mark()
    t.page.keyboard.type(QUESTION, delay=110)
    t.pause(0.6)
    t.page.keyboard.press("Enter")
    t.pause(1.2)
    t.cut_from()  # the model's thinking time
    t.page.locator("#chat-messages [data-citations]").wait_for(timeout=240000)
    t.pause(0.4)
    t.cut_to()
    t.pause(2.6)
    t.over("#chat-messages [data-citation]")
    t.mark()
    t.page.mouse.click(*t.pos)
    t.page.locator("#inspector-empty").wait_for(state="detached", timeout=15000)
    t.pause(1.2)
    t.over("#playground-inspector", dy=0.3)
    t.mark()
    t.pause(3.2)


def scene_review(t: Take):
    t.open("/review", "#review-list [data-review-item]")
    t.start()
    t.over("#review-tabs [data-tab]")
    t.mark()
    t.pause(1.6)
    t.over("#review-list [data-review-item]", dx=0.35, dy=0.45)
    t.mark()
    t.pause(2.6)
    t.over("#review-list [data-review-item] [data-action=accept]")
    t.mark()
    t.page.mouse.click(*t.pos)
    t.page.locator("#apply-banner").wait_for()
    t.pause(1.0)
    t.over("#btn-apply")
    t.pause(2.2)


def undo_review(page: Page):
    """Take back the decision the Review recording made, so nothing is left to apply."""
    undo = page.locator("#review-list [data-action=undo]")
    if undo.count():
        undo.first.click()
        page.locator("#apply-banner").wait_for(state="detached", timeout=15000)


def scene_eval(t: Take):
    t.open("/eval", "#eval-accuracy")
    t.page.locator("#eval-results [data-result]").first.wait_for()
    t.start()
    t.over("#eval-accuracy")
    t.mark()
    t.pause(2.0)
    t.over("#eval-results [data-result]", dx=0.25)
    t.mark()
    t.page.mouse.click(*t.pos)
    t.pause(3.0)
    t.over("#eval-results-h ~ * [data-filter=wrong], [data-filter=wrong]")
    t.mark()
    t.page.mouse.click(*t.pos)
    t.pause(2.8)


SCENES = {
    "hero": scene_hero,
    "tour-overview": scene_overview,
    "tour-sources": scene_sources,
    "tour-ontology": scene_ontology,
    "tour-graph": scene_graph,
    "tour-playground": scene_playground,
    "tour-review": scene_review,
    "tour-eval": scene_eval,
}


def record(browser: Browser, url: str, langs: list[str], names: list[str]):
    marks_file = MEDIA / "marks.json"
    marks = json.loads(marks_file.read_text(encoding="utf-8")) if marks_file.exists() else {}
    for lang in langs:
        for name in names:
            print(f"recording {name} ({lang})")
            take = Take(browser, lang, url)
            try:
                SCENES[name](take)
                if name == "tour-review":
                    end = take.now()
                    undo_review(take.page)
                    take.cuts.append([end, take.now() + 0.2])
                    take.pause(0.3)
            except BaseException:
                take.ctx.close()
                raise
            times = take.finish(name, lang)
            if name.startswith("tour-"):
                marks.setdefault(lang, {})[name.removeprefix("tour-")] = times
                marks_file.write_text(json.dumps(marks, indent=1) + "\n", encoding="utf-8")


# --- stills and screenshots ------------------------------------------------------------


def open_answer(page: Page, url: str, cite: bool = False):
    """The saved Workbench conversation that asked QUESTION (the recording made it)."""
    page.goto(url + "/playground")
    page.locator("#playground-history [data-conversation]").first.wait_for(timeout=30000)
    page.locator("#playground-history [data-conversation]", has_text=QUESTION).first.click()
    page.locator("#chat-messages [data-citations]").wait_for(timeout=30000)
    if cite:
        page.locator("#chat-messages [data-citation]").first.click()
        page.locator("#inspector-empty").wait_for(state="detached", timeout=15000)
    page.mouse.move(640, 790)
    page.wait_for_timeout(800)


def open_concept(page: Page, url: str):
    page.goto(url + "/ontology")
    page.locator("#concept-list [data-concept]").first.wait_for(timeout=30000)
    page.fill("#concept-q", SEARCH)
    page.wait_for_timeout(1200)
    page.locator("#concept-list [data-concept][data-origin=aligned]").first.click()
    page.locator("[role=dialog] [data-section=definition]").wait_for()
    page.wait_for_timeout(900)


def fit(page: Page, selector: str, width: int, height: int) -> dict:
    """Give the first matching element *width*, and return a *width* x *height* clip of it."""
    for el in page.locator(selector).all():
        el.evaluate(f"e => {{ e.style.width = '{width}px'; e.style.minHeight = '{height}px' }}")
        el.scroll_into_view_if_needed()
        page.wait_for_timeout(300)
        box = el.bounding_box()
        if box["height"] <= height + 1:
            return {"x": box["x"], "y": box["y"], "width": width, "height": height}
        el.evaluate("e => { e.style.width = ''; e.style.minHeight = '' }")
    sys.exit(f"no {selector} fits {width}x{height}")


def stills(browser: Browser, url: str, langs: list[str]):
    for lang in langs:
        for theme in ("light", "dark"):
            ctx = context(browser, lang, theme, scale=2)
            page = ctx.new_page()

            def shoot(name: str, clip: dict, page: Page = page, lang: str = lang, theme=theme):
                out = MEDIA / f"hero-{name}.{lang}.{theme}.png"
                page.screenshot(path=str(out), clip=clip)
                print(f"  {out.name}: {out.stat().st_size // 1024} KB")

            open_answer(page, url)
            pane = page.locator("#thread-pane").bounding_box()
            shoot("answer", {"x": pane["x"], "y": pane["y"], "width": 352, "height": 470})

            open_concept(page, url)
            sheet = page.locator("[role=dialog]").bounding_box()
            shoot("concept", {"x": sheet["x"], "y": sheet["y"], "width": 512, "height": 345})

            page.goto(url + "/review")
            page.locator("#review-list [data-review-item]").first.wait_for(timeout=30000)
            shoot("review", fit(page, "#review-list [data-review-item]", 640, 292))

            page.goto(url + "/eval")
            page.locator("#eval-accuracy").wait_for(timeout=30000)
            page.wait_for_timeout(500)
            card = page.locator("#eval-latest").bounding_box()  # its left part: the scores
            shoot("eval", {"x": card["x"], "y": card["y"], "width": 560, "height": 204})
            ctx.close()


def docs(browser: Browser, url: str, langs: list[str]):
    def home(page: Page):
        page.goto(url + "/setup")
        page.locator("[data-step=export]:not([data-state=checking])").wait_for(timeout=60000)
        page.locator("[data-step=models][data-state=done]").wait_for(timeout=60000)

    def overview(page: Page):
        page.goto(url + "/")
        page.locator("#ops-trust-bar").wait_for(timeout=30000)
        page.locator("#ops-freshness [data-source]").first.wait_for(timeout=60000)

    def sources(page: Page):
        page.goto(url + "/sources")
        page.locator("#sources-table tr[data-source]").first.wait_for(timeout=30000)
        page.wait_for_timeout(600)
        mask_paths(page)

    def ontology(page: Page):
        page.goto(url + "/ontology")
        page.locator("#concept-list [data-concept]").first.wait_for(timeout=30000)

    def graph(page: Page):
        page.goto(url + "/graph")
        graph_ready(page)
        page.locator("#graph-detail[data-node]").wait_for(timeout=30000)

    def review(page: Page):
        page.goto(url + "/review")
        page.locator("#review-list [data-review-item]").first.wait_for(timeout=30000)

    def evaluation(page: Page):
        page.goto(url + "/eval")
        page.locator("#eval-accuracy").wait_for(timeout=30000)
        page.locator("#eval-results [data-result]").first.wait_for(timeout=30000)

    def tour_eval(page: Page):
        evaluation(page)
        page.locator("#eval-results [data-result]").first.click()

    shots = {
        "home": home,
        "overview": overview,
        "ontology": ontology,
        "graph": graph,
        "review": review,
        "eval": evaluation,
        "tour-overview": overview,
        "tour-sources": sources,
        "tour-ontology": lambda page: open_concept(page, url),
        "tour-graph": graph,
        "tour-playground": lambda page: open_answer(page, url, cite=True),
        "tour-review": review,
        "tour-eval": tour_eval,
    }
    for lang in langs:
        ctx = context(browser, lang, "light")
        page = ctx.new_page()
        for name, prepare in shots.items():
            prepare(page)
            page.wait_for_timeout(900)
            shoot_doc(page, name, lang)
        ctx.close()


def shoot_doc(page: Page, name: str, lang: str):
    out = SHOTS / (f"{name}.png" if lang == "en" else f"{name}.{lang}.png")
    page.screenshot(path=str(out))
    size = out.stat().st_size
    print(f"  {out.name}: {size // 1024} KB" + (" (over 300 KB)" if size > 300 * 1024 else ""))


def first_run(browser: Browser, base: str, slug: str, langs: list[str]):
    """`home-start` (no source yet), then `home-building` while "Try with sample data" runs.
    One browser context for both languages: the progress card belongs to the browser that
    pressed the button."""
    url = f"{base}/ui/p/{slug}"
    if httpx.get(f"{base}/api/projects/{slug}/sources").json()["sources"]:
        sys.exit(f"project {slug} already has a source: --fresh-project needs an empty one")
    ctx = context(browser, langs[0], "light")
    page = ctx.new_page()
    for lang in reversed(langs):  # ends on the first language, where the button is pressed
        page.goto(f"{url}/setup?lang={lang}")
        page.locator("[data-step=models][data-state=done]").wait_for(timeout=60000)
        page.locator("[data-step=sources][data-state=active]").wait_for(timeout=30000)
        page.locator("#btn-try-sample").wait_for()
        page.wait_for_timeout(900)
        shoot_doc(page, "home-start", lang)
    page.locator("#btn-try-sample").click()
    for lang in langs:  # a replayed build can end within seconds: do not linger
        if lang != langs[0]:
            page.goto(f"{url}/setup?lang={lang}")
        page.locator("#try-progress #try-elapsed").wait_for(timeout=30000)
        page.wait_for_timeout(1500 if lang == langs[0] else 400)
        if not page.locator("#try-progress").count():
            sys.exit("the sample build ended before the shot: use a new empty project")
        shoot_doc(page, "home-building", lang)
    ctx.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base", required=True, help="the instance, e.g. http://127.0.0.1:7800")
    parser.add_argument("--project", default="default", help="project with the sample built")
    parser.add_argument("--lang", default="ko,en", help="ko, en or both (default)")
    parser.add_argument(
        "--only",
        default="videos,stills,docs",
        help="videos, stills, docs, first-run, or a recording name such as tour-eval",
    )
    parser.add_argument("--fresh-project", help="an empty project, for --only first-run")
    args = parser.parse_args()
    base = args.base.rstrip("/")
    url = f"{base}/ui/p/{args.project}"
    langs = [part for part in args.lang.split(",") if part in ("ko", "en")]
    only = args.only.split(",")
    names = list(SCENES) if "videos" in only else [name for name in only if name in SCENES]
    if names and not shutil.which("ffmpeg"):
        sys.exit("ffmpeg not found on PATH")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        if names:
            record(browser, url, langs, names)
        if "stills" in only:
            stills(browser, url, langs)
        if "docs" in only:
            docs(browser, url, langs)
        if "first-run" in only:
            if not args.fresh_project:
                sys.exit("--only first-run needs --fresh-project <slug>")
            first_run(browser, base, args.fresh_project, langs)
        browser.close()


if __name__ == "__main__":
    main()
