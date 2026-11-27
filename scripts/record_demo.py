"""Record a ~2 minute end-to-end demo video of SQLTexter.

    uv run python scripts/record_demo.py [--out demo/sqltexter_demo.mp4]

Needs the server on http://127.0.0.1:5000 (FalkorDB + LLM configured) and
ffmpeg. Drives the real UI with Playwright: connects a Spider database, asks a
question, shows SQL/results/schema highlight, then the benchmark page.
Captions are injected into the page and held long enough to read. Waits
(schema load, LLM calls) play in real time with narration; only a wait that
outlasts its narration is fast-forwarded, with an on-screen badge.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5000"
DB_ID = "pets_1"
DB_URL = f"sqlite:///spider_data/database/{DB_ID}/{DB_ID}.sqlite"
QUESTION = "What are the first names of students who have a cat as a pet?"
W, H = 1440, 900

CAPTION_JS = """
([text, sub]) => {
  let el = document.getElementById('__demo_caption');
  if (!el) {
    el = document.createElement('div');
    el.id = '__demo_caption';
    Object.assign(el.style, {
      position: 'fixed', left: '50%', bottom: '28px', transform: 'translateX(-50%)',
      zIndex: 2147483647, maxWidth: '1100px', padding: '14px 22px', borderRadius: '12px',
      background: 'rgba(17, 12, 34, 0.92)', color: '#fff', boxShadow: '0 8px 30px rgba(0,0,0,.35)',
      font: '600 22px/1.35 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
      textAlign: 'center', pointerEvents: 'none', border: '1px solid rgba(168,85,247,.6)'
    });
    document.body.appendChild(el);
  }
  el.innerHTML = text + (sub ? `<div style="font-weight:400;font-size:16px;opacity:.8;margin-top:4px">${sub}</div>` : '');
  el.style.display = text ? 'block' : 'none';
}
"""

BADGE_JS = """
(label) => {
  let el = document.getElementById('__demo_ff');
  if (!el) {
    el = document.createElement('div');
    el.id = '__demo_ff';
    Object.assign(el.style, {
      position: 'fixed', top: '18px', right: '22px', zIndex: 2147483647, padding: '6px 12px',
      borderRadius: '999px', background: '#a855f7', color: '#fff', pointerEvents: 'none',
      font: '700 15px/1 -apple-system, BlinkMacSystemFont, sans-serif'
    });
    document.body.appendChild(el);
  }
  el.textContent = label || '';
  el.style.display = label ? 'block' : 'none';
}
"""


class Timeline:
    """Marks fast-forward segments in recording time."""

    def __init__(self) -> None:
        self.t0 = time.monotonic()
        self.fast: list[tuple[float, float, float]] = []
        self._start: float | None = None
        self._speed = 1.0

    def now(self) -> float:
        return time.monotonic() - self.t0

    def begin_fast(self, page, speed: float) -> None:
        if STATE["captions"]:
            page.evaluate(BADGE_JS, f"▶▶ {speed:g}× (waiting on LLM)")
        self._start, self._speed = self.now(), speed

    def end_fast(self, page) -> None:
        if STATE["captions"]:
            page.evaluate(BADGE_JS, "")
        self.fast.append((self._start, self.now(), self._speed))
        self._start = None

    def to_output(self, t: float) -> float:
        """Map a recording time to its time in the rendered (fast-forwarded) video."""
        out = t
        for start, end, speed in self.fast:
            if t > start:
                out -= (min(t, end) - start) * (1 - 1 / speed)
        return out


# captions: draw on-screen text. cues: (recording time, text, sub) for the narration sheet.
STATE: dict = {"captions": True, "tl": None, "cues": []}


def caption(page, text: str, sub: str = "") -> None:
    if STATE["tl"] is not None:
        STATE["cues"].append((STATE["tl"].now(), text, sub))
    if STATE["captions"]:
        page.evaluate(CAPTION_JS, [text, sub])


def say(page, text: str, sub: str = "", hold_s: float = 5.0) -> None:
    """Show a caption and hold it long enough to read."""
    caption(page, text, sub)
    page.wait_for_timeout(int(hold_s * 1000))


def wait_narrated(page, tl: Timeline, done, lines: list[tuple[str, str]],
                  every_s: float = 5.5, ff_speed: float = 4.0, timeout_s: float = 240.0) -> None:
    """Wait for ``done()`` in real time while stepping through explanatory captions.

    Each caption is held ``every_s`` seconds. If the wait outlasts the captions
    (a slow gateway), the rest is fast-forwarded, with an on-screen badge, so a
    slow run cannot stretch the video.
    """
    start = time.monotonic()
    shown_at = start - every_s
    idx = 0
    fast = False
    while not done():
        if time.monotonic() - start > timeout_s:
            raise TimeoutError("demo step did not finish")
        if time.monotonic() - shown_at >= every_s:
            if idx < len(lines):
                caption(page, *lines[idx])
                idx += 1
                shown_at = time.monotonic()
            elif not fast:
                tl.begin_fast(page, ff_speed)
                fast = True
        page.wait_for_timeout(250)
    if fast:
        tl.end_fast(page)
    # Let the last caption finish its hold if the work ended early.
    remaining = every_s - (time.monotonic() - shown_at)
    if 0 < remaining and idx > 0:
        page.wait_for_timeout(int(remaining * 1000))


def record(raw_dir: Path) -> tuple[Path, Timeline]:  # pylint: disable=too-many-statements
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": W, "height": H}, record_video_dir=str(raw_dir),
                                  record_video_size={"width": W, "height": H}, color_scheme="dark")
        page = ctx.new_page()
        tl = Timeline()
        STATE["tl"], STATE["cues"] = tl, []

        query_done = {"flag": False}

        def on_finished(request) -> None:
            if request.method == "POST" and request.url.endswith(f"/graphs/{DB_ID}"):
                query_done["flag"] = True

        page.on("requestfinished", on_finished)

        # ---------------------------------------------------------------- intro
        page.goto(BASE)
        page.get_by_test_id("chat-interface").wait_for(timeout=30_000)
        say(page, "SQLTexter: ask a database questions in plain English",
            "Text2SQL with graph-powered schema understanding · SWM Team 25", 5.5)
        say(page, "The problem: turn a question into SQL that runs and returns the right answer",
            "Demo: connect a database → ask a question → benchmark results (Spider 1.0)", 6.5)

        # --------------------------------------------------------- 1. connect
        say(page, "Step 1 of 3 · Connect a database",
            f"We use {DB_ID}, a Spider database of students and their pets", 4)
        page.get_by_test_id("connect-database-btn").click()
        page.wait_for_timeout(1500)
        page.get_by_test_id("database-type-select").locator("button").click()
        page.wait_for_timeout(1200)
        page.get_by_test_id("sqlite-option").click()
        caption(page, "Choose SQLite and give the path to the database file",
                "SQLite databases are always opened read-only")
        page.wait_for_timeout(1200)
        # Typed via fill(): a global "/" shortcut steals focus from real key presses.
        url_input = page.get_by_test_id("connection-url-input")
        for k in range(2, len(DB_URL) + 2, 2):
            url_input.fill(DB_URL[:k])
            page.wait_for_timeout(40)
        page.wait_for_timeout(1500)
        page.get_by_test_id("connect-database-button").click()
        dialog = page.get_by_role("dialog")
        wait_narrated(page, tl, lambda: not dialog.is_visible(), [
            ("Loading the schema: tables, columns, primary and foreign keys",
             "Read directly from the database's own metadata"),
            ("Each table and column gets an LLM description and a vector embedding",
             "Stored as nodes in a FalkorDB graph, with foreign keys as edges"),
        ], every_s=5.5)
        say(page, f"{DB_ID} is connected and its schema graph is built", "", 3)
        caption(page, f"Select {DB_ID} as the active database", "")
        page.get_by_test_id("database-selector-trigger").click()
        page.wait_for_timeout(1500)
        page.get_by_test_id(f"database-option-{DB_ID}").click()
        page.wait_for_timeout(1800)

        # ------------------------------------------------------------ 2. ask
        say(page, "Step 2 of 3 · Ask a question in plain English",
            "The question names no tables or columns", 4)
        page.get_by_test_id("query-textarea").click()
        page.get_by_test_id("query-textarea").type(QUESTION, delay=50)
        page.wait_for_timeout(1200)
        page.get_by_test_id("send-query-btn").click()
        wait_narrated(page, tl, lambda: query_done["flag"], [
            ("① Relevancy check: can this database answer the question?", ""),
            ("② Schema selection in the graph",
             "Vector search finds matching tables and columns; foreign-key paths add the tables needed to join them"),
            ("③ The LLM writes SQL from that focused schema only", "Not the whole database"),
            ("④ Safety check, then execution",
             "sqlglot confirms the query only reads; if it fails, one repair call fixes it"),
        ], every_s=5)
        page.get_by_test_id("query-results-message").first.wait_for(timeout=30_000)
        page.wait_for_timeout(1500)

        sql_card = page.get_by_test_id("sql-query-message").last
        sql_card.scroll_into_view_if_needed()
        say(page, "The generated SQL: a 3-table join the question never spelled out",
            "Join conditions come from the real foreign keys: Student → Has_Pet → Pets", 8)
        page.get_by_test_id("query-results-message").last.scroll_into_view_if_needed()
        say(page, "The query ran on the database and returned the answer", "", 4.5)
        page.get_by_test_id("ai-message").last.scroll_into_view_if_needed()
        say(page, "…with a short plain-English explanation of the result", "", 4)

        sql_card.scroll_into_view_if_needed()
        page.get_by_test_id("sql-highlight-toggle").last.click()
        page.wait_for_timeout(1500)
        say(page, "The query's tables, highlighted in the schema graph",
            "The arrows are the foreign keys the join followed", 6.5)

        # -------------------------------------------------------- 3. benchmark
        page.get_by_test_id("results-button").click()
        page.get_by_test_id("results-table").wait_for(timeout=30_000)
        say(page, "Step 3 of 3 · How accurate is it? 500 Spider questions on unseen databases",
            "Execution accuracy: run predicted and correct SQL, compare the rows; errors count as wrong", 7.5)
        say(page, "Classical kNN template: 14.6%   ·   LLM with full schema: 72.6%   ·   Our graph pipeline: 69.6%",
            "Easy questions are mostly solved; extra-hard questions are where methods differ", 7.5)

        def scroll_main(dy: int) -> None:
            # The page scrolls inside <main>, not the window.
            page.evaluate("dy => document.querySelector('main').scrollBy({top: dy, behavior: 'smooth'})", dy)

        scroll_main(560)
        page.wait_for_timeout(1200)
        say(page, "Hypothesis: the graph pipeline beats the full-schema prompt by at least 5 points",
            "Result: −3.0 points, 95% CI [−6.0, 0.0], so the hypothesis is not supported", 7.5)
        say(page, "Why: Spider schemas are small, and 17 questions were wrongly refused as off-topic",
            "Schema selection should matter more on large real-world databases", 6.5)
        scroll_main(700)
        page.wait_for_timeout(1200)
        say(page, "Classical structure classifiers: predict the shape of the SQL from the question",
            "Join, GROUP BY, ORDER BY, nesting, aggregation and difficulty, all above the majority baseline", 7)
        say(page, "SQLTexter · Text2SQL with graph-powered schema understanding",
            "Thank you!", 4)

        video = page.video.path()
        ctx.close()
        browser.close()
    return Path(video), tl


def render(raw: Path, tl: Timeline, out: Path) -> None:
    """Fast-forward the marked segments and encode H.264 MP4."""
    segs: list[tuple[float, float | None, float]] = []
    cursor = 0.0
    for start, end, speed in tl.fast:
        segs.append((cursor, start, 1.0))
        segs.append((start, end, speed))
        cursor = end
    segs.append((cursor, None, 1.0))

    parts, labels = [], []
    for i, (a, b, speed) in enumerate(segs):
        trim = f"trim=start={a:.3f}" + (f":end={b:.3f}" if b is not None else "")
        parts.append(f"[0:v]{trim},setpts=(PTS-STARTPTS)/{speed}[v{i}]")
        labels.append(f"[v{i}]")
    graph = ";".join(parts) + f";{''.join(labels)}concat=n={len(segs)}:v=1:a=0,fps=30,format=yuv420p[out]"
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-filter_complex", graph,
                    "-map", "[out]", "-c:v", "libx264", "-preset", "slow", "-crf", "20",
                    "-movflags", "+faststart", str(out)], check=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="demo/sqltexter_demo.mp4")
    ap.add_argument("--no-captions", action="store_true",
                    help="clean video for a voice-over; pacing is unchanged and cue times are still written")
    args = ap.parse_args()
    STATE["captions"] = not args.no_captions
    out = Path(args.out)
    with tempfile.TemporaryDirectory() as tmp:
        raw, tl = record(Path(tmp))
        keep = out.with_suffix(".raw.webm")
        keep.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(raw, keep)
        render(raw, tl, out)
    cues = [{"t": round(tl.to_output(t), 1), "text": text, "sub": sub} for t, text, sub in STATE["cues"]]
    cue_path = out.with_suffix(".cues.json")
    cue_path.write_text(json.dumps(cues, indent=1, ensure_ascii=False))
    print(f"fast-forward segments (start, end, speed): {[(round(a, 1), round(b, 1), s) for a, b, s in tl.fast]}")
    print(f"wrote {out} and {cue_path}")


if __name__ == "__main__":
    main()
