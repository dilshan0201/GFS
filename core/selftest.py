"""Headless smoke test (no internet needed): renders a short video with a silent stand-in voice."""
import sys, os, tempfile, traceback, json
from pathlib import Path


def sample_script():
    from .schema import sanitize_script
    raw = {"title": "Self test", "scenes": [
        {"text": "Japan invents the instant noodle in nineteen fifty eight.",
         "camera": {"focus": ["Japan"]},
         "elements": [{"type": "invention", "country": "Japan", "verb": "invents", "item": "Instant noodles", "emoji": "🍜", "year": "1958"}]},
        {"text": "Canada and the United States share the longest border.",
         "camera": {"focus": ["Canada", "United States of America"]},
         "elements": [{"type": "country", "name": "Canada", "style": "fill"},
                      {"type": "country", "name": "United States of America", "style": "fill"},
                      {"type": "distance", "a": [49, -123], "b": [45, -67], "label": "8,891 km"},
                      {"type": "label", "lat": 61, "lon": -105, "text": "CANADA", "style": "big"}]},
        {"text": "A route from Pakistan to Antarctica crosses the whole planet.",
         "camera": {"lat": -10, "lon": 60, "span": 130},
         "elements": [{"type": "route", "points": [[25, 67], [-12, 45], [-35, 20], [-60, -40], [-70, -100]], "persist": True},
                      {"type": "label", "lat": -25, "lon": 70, "text": "Indian Ocean", "style": "ocean"},
                      {"type": "parallel", "lat": 0, "label": "Equator"}]},
        {"text": "And that is the whole world.", "mode": "globe", "camera": {"lat": 10, "lon": 20},
         "elements": [{"type": "country", "name": "Brazil", "style": "fill"}, {"type": "pin", "lat": 48.8, "lon": 2.3, "label": "Paris"}]},
    ], "materials": []}
    return sanitize_script(raw, "general")


def run(out_dir=None, short=480) -> int:
    from .render import Renderer
    out_dir = Path(out_dir or tempfile.mkdtemp())
    out = out_dir / "selftest.mp4"
    opts = dict(ratio="9:16", quality="1080p", short_side=short, fps=12, voice="Andrew (US male)", speed="Normal", target=60,
                fake=True, imagery="vector", sub_on=True, sub_font="Poppins", sub_size=56, sub_color="White",
                sub_style="Shadow", sub_pos="Lower", out_path=str(out), user_images={})
    msgs = []
    r = Renderer(sample_script(), opts, lambda s, f, m: msgs.append(m))
    path, total = r.run()
    ok = os.path.getsize(path) > 10000 and os.path.exists(Path(path).with_suffix(".srt"))
    print(f"selftest {'OK' if ok else 'FAILED'}: {path} {total:.1f}s")
    return 0 if ok else 1


def main() -> int:
    from .paths import user_dir
    log = user_dir() / "selftest.txt"
    try:
        code = run(tempfile.mkdtemp())
        log.write_text("OK" if code == 0 else "FAILED", encoding="utf8")
        return code
    except Exception:
        log.write_text(traceback.format_exc(), encoding="utf8")
        return 2


if __name__ == "__main__":
    sys.exit(main())
