"""Script data model: constants + sanitising whatever the AI returns."""
from __future__ import annotations
import re

VERBS = ["invents", "discovers", "creates", "finds", "builds", "designs", "develops",
         "produces", "launches", "pioneers", "introduces", "founds", "perfects", "grows"]
VIDEO_TYPES = {"inventions": "Inventions by country", "general": "World facts, routes & maps"}
RATIOS = {"9:16": (9, 16), "16:9": (16, 9), "1:1": (1, 1), "4:5": (4, 5)}
QUALITY = {"1080p": 1080, "2K": 1440}          # size of the shorter side
FONTS = {  # name -> (file, variation axes by name or None)
    "Poppins": ("Poppins-Bold.ttf", None),
    "Montserrat": ("Montserrat-VF.ttf", {"Weight": 800}),
    "Roboto": ("Roboto-VF.ttf", {"Weight": 800, "Width": 100}),
    "Bebas Neue": ("BebasNeue-Regular.ttf", None),
    "Anton": ("Anton-Regular.ttf", None),
}
VOICES = {
    "Andrew (US male)": "en-US-AndrewNeural",
    "Ava (US female)": "en-US-AvaNeural",
    "Ryan (UK male)": "en-GB-RyanNeural",
    "Sonia (UK female)": "en-GB-SoniaNeural",
}
SPEEDS = {"Slow": "-10%", "Normal": "+0%", "Fast": "+10%"}
SUB_COLORS = {"White": (255, 255, 255), "Yellow": (255, 230, 60), "Cyan": (90, 230, 255), "Lime": (170, 255, 90)}
PALETTE = ["#ff4d4d", "#ffd93b", "#35e0c0", "#c84dff", "#4da6ff", "#ff9a3c", "#7dff4d", "#ff5cae"]
WORDS_PER_SEC = 2.35


def pick_ratio_size(ratio: str, quality: str) -> tuple[int, int]:
    a, b = RATIOS[ratio]
    short = QUALITY[quality]
    if a == b:
        w = h = short
    elif a < b:
        w, h = short, int(round(short * b / a))
    else:
        h, w = short, int(round(short * a / b))
    return w - w % 2, h - h % 2


def _f(v, default=None, lo=None, hi=None):
    try:
        v = float(v)
    except Exception:
        return default
    if lo is not None: v = max(lo, v)
    if hi is not None: v = min(hi, v)
    return v


def _pt(p):
    try:
        la, lo = float(p[0]), float(p[1])
        if -90 <= la <= 90 and -540 <= lo <= 540:
            return [la, lo]
    except Exception:
        pass
    return None


def _color(c):
    return c if isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c) else None


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "_", str(s).lower()).strip("_")[:30] or "item"


def sanitize_element(e: dict):
    if not isinstance(e, dict):
        return None
    t = str(e.get("type", "")).lower()
    out = {"type": t, "at": _f(e.get("at"), None, 0, 0.9), "persist": bool(e.get("persist", False)),
           "color": _color(e.get("color"))}
    if t == "country":
        if not e.get("name"): return None
        out.update(name=str(e["name"]), style=e.get("style") if e.get("style") in ("fill", "flag", "outline") else "fill")
    elif t in ("route", "distance"):
        if t == "route":
            pts = [_pt(p) for p in (e.get("points") or [])]
            places = [str(p) for p in (e.get("places") or [])]
            pts = [p for p in pts if p]
            if len(pts) < 2 and len(places) < 2: return None
            out.update(points=pts, places=places, dashed=bool(e.get("dashed", False)))
        else:
            a, b = _pt(e.get("a") or []), _pt(e.get("b") or [])
            if not (a and b) and not (e.get("place_a") and e.get("place_b")): return None
            out.update(a=a, b=b, place_a=e.get("place_a"), place_b=e.get("place_b"),
                       label=str(e.get("label", "")), dashed=bool(e.get("dashed", True)))
    elif t == "pin":
        p = _pt([e.get("lat"), e.get("lon")])
        if not p and not e.get("place"): return None
        out.update(lat=p[0] if p else None, lon=p[1] if p else None, place=e.get("place"), label=str(e.get("label", "")))
    elif t == "label":
        p = _pt([e.get("lat"), e.get("lon")])
        if not e.get("text"): return None
        if not p and not e.get("place"): return None
        out.update(lat=p[0] if p else None, lon=p[1] if p else None, place=e.get("place"), text=str(e["text"]),
                   style=e.get("style") if e.get("style") in ("callout", "ocean", "big") else "callout",
                   angle=_f(e.get("angle"), -10, -80, 80))
    elif t == "parallel":
        la = _f(e.get("lat"), None, -85, 85)
        if la is None: return None
        out.update(lat=la, label=str(e.get("label", "")))
    elif t == "icon":
        p = _pt([e.get("lat"), e.get("lon")])
        if not p and not e.get("place"): return None
        out.update(lat=p[0] if p else None, lon=p[1] if p else None, place=e.get("place"), emoji=str(e.get("emoji", "")),
                   material=e.get("material"), size=_f(e.get("size"), 1.0, 0.4, 3), label=str(e.get("label", "")))
    elif t == "invention":
        if not e.get("country") or not e.get("item"): return None
        verb = str(e.get("verb", "invents")).lower().strip()
        out.update(country=str(e["country"]), verb=verb if verb in VERBS else "invents", item=str(e["item"]),
                   emoji=str(e.get("emoji", "")), year=str(e.get("year", "")), material=e.get("material"))
    elif t == "image":
        if not e.get("material"): return None
        p = _pt([e.get("lat"), e.get("lon")])
        out.update(material=str(e["material"]), lat=p[0] if p else None, lon=p[1] if p else None, size=_f(e.get("size"), 1.0, 0.3, 3))
    else:
        return None
    return out


def sanitize_script(raw: dict, vtype: str) -> dict:
    if not isinstance(raw, dict): raise ValueError("AI did not return an object")
    scenes = []
    for s in raw.get("scenes") or []:
        if not isinstance(s, dict): continue
        text = re.sub(r"\s+", " ", str(s.get("text", ""))).strip()
        if not text: continue
        cam = s.get("camera") or {}
        focus = cam.get("focus")
        if isinstance(focus, str): focus = [focus]
        focus = [str(x) for x in focus] if isinstance(focus, list) else None
        c = {"focus": focus or None,
             "lat": _f(cam.get("lat"), None, -85, 85), "lon": _f(cam.get("lon"), None, -540, 540),
             "span": _f(cam.get("span"), None, 0.5, 330)}
        mode = "globe" if str(s.get("mode", "")).lower() == "globe" else "map"
        els = [x for x in (sanitize_element(e) for e in (s.get("elements") or [])) if x]
        scenes.append({"text": text, "mode": mode, "camera": c, "elements": els})
    if not scenes: raise ValueError("AI returned no usable scenes")
    mats, seen = [], set()
    for m in raw.get("materials") or []:
        if not isinstance(m, dict): continue
        k = _slug(m.get("key") or m.get("label"))
        if k in seen: continue
        seen.add(k)
        mats.append({"key": k, "label": str(m.get("label") or k), "optional": bool(m.get("optional", True))})
    keys = {m["key"] for m in mats}
    for s in scenes:                      # drop references to undeclared materials
        for e in s["elements"]:
            if e.get("material") and _slug(e["material"]) not in keys:
                e["material"] = None
            elif e.get("material"):
                e["material"] = _slug(e["material"])
    return {"title": str(raw.get("title") or "Untitled")[:100], "type": vtype, "scenes": scenes, "materials": mats}


def scene_summary(s: dict) -> str:
    bits = []
    cam = s["camera"]
    if s["mode"] == "globe": bits.append("globe")
    elif cam.get("focus"): bits.append("focus: " + ", ".join(cam["focus"]))
    names = {"country": "country highlight", "route": "route line", "distance": "distance", "pin": "pin", "label": "label",
             "parallel": "glow line", "icon": "icon", "invention": "invention card", "image": "your image"}
    for e in s["elements"]:
        bits.append(names.get(e["type"], e["type"]))
    return " • ".join(bits) or "map"
