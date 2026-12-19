"""Country shapes, name lookup, camera fitting, great-circle maths."""
from __future__ import annotations
import difflib, json, math, unicodedata
from dataclasses import dataclass
import numpy as np
from .paths import resource


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    out = "".join(c if c.isalnum() else " " for c in s)
    out = " ".join(out.split())
    for pre in ("the ", "republic of "):
        if out.startswith(pre): out = out[len(pre):]
    return out


ALIASES = {
    "usa": "United States of America", "us": "United States of America", "united states": "United States of America",
    "america": "United States of America", "uk": "United Kingdom", "great britain": "United Kingdom", "britain": "United Kingdom",
    "russian federation": "Russia", "czech republic": "Czechia", "ivory coast": "Ivory Coast", "cote d ivoire": "Ivory Coast",
    "uae": "United Arab Emirates", "drc": "Dem. Rep. Congo", "democratic republic of the congo": "Dem. Rep. Congo",
    "congo kinshasa": "Dem. Rep. Congo", "republic of the congo": "Congo", "congo brazzaville": "Congo",
    "holland": "Netherlands", "burma": "Myanmar", "swaziland": "eSwatini", "turkiye": "Turkey",
    "korea": "South Korea", "republic of korea": "South Korea", "dprk": "North Korea", "east timor": "Timor-Leste",
    "macedonia": "North Macedonia", "bosnia": "Bosnia and Herz.", "dominican republic": "Dominican Rep.",
    "central african republic": "Central African Rep.", "south sudan": "S. Sudan", "western sahara": "W. Sahara",
    "equatorial guinea": "Eq. Guinea", "solomon islands": "Solomon Is.", "cape verde": "Cabo Verde", "vatican": "Vatican",
    "palestine": "Palestine", "taiwan": "Taiwan", "hong kong": "Hong Kong", "czechoslovakia": "Czechia",
    "ireland": "Ireland", "republic of ireland": "Ireland", "falklands": "Falkland Is.", "falkland islands": "Falkland Is.",
}


@dataclass(eq=False)
class Poly:
    rings: list
    bbox: tuple
    area: float


@dataclass(eq=False)
class Feature:
    name: str
    long: str
    iso2: str
    cont: str
    unit: bool
    polys: list


def merc_deg(lat):
    lat = np.clip(np.asarray(lat, dtype=np.float64), -85.0, 85.0)
    return np.degrees(np.log(np.tan(np.pi / 4 + np.radians(lat) / 2)))


def inv_merc_deg(m):
    return np.degrees(2 * np.arctan(np.exp(np.radians(m))) - np.pi / 2)


def haversine_km(a, b) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371.0088 * math.asin(math.sqrt(h))


def gc_points(a, b, n: int = 80):
    """Great-circle path a->b as (lats, lons); longitudes are unwrapped (continuous)."""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    v1 = np.array([math.cos(la1) * math.cos(lo1), math.cos(la1) * math.sin(lo1), math.sin(la1)])
    v2 = np.array([math.cos(la2) * math.cos(lo2), math.cos(la2) * math.sin(lo2), math.sin(la2)])
    d = math.acos(max(-1.0, min(1.0, float(v1 @ v2))))
    if d < 1e-6:
        return np.array([a[0], b[0]]), np.array([a[1], b[1]])
    t = np.linspace(0, 1, n)[:, None]
    v = (np.sin((1 - t) * d) * v1 + np.sin(t * d) * v2) / math.sin(d)
    lat = np.degrees(np.arcsin(np.clip(v[:, 2], -1, 1)))
    lon = np.degrees(np.unwrap(np.arctan2(v[:, 1], v[:, 0])))
    lon += 360 * round((a[1] - lon[0]) / 360)
    return lat, lon


class Geo:
    def __init__(self):
        raw = json.load(open(resource("data/geo.json"), encoding="utf8"))
        self.feats: list[Feature] = []
        self.index: dict[str, Feature] = {}
        for f in raw:
            polys = []
            for poly in f["polys"]:
                rings = [np.asarray(r, np.float32) for r in poly]
                e = rings[0]
                bb = (float(e[:, 0].min()), float(e[:, 1].min()), float(e[:, 0].max()), float(e[:, 1].max()))
                polys.append(Poly(rings, bb, (bb[2] - bb[0]) * (bb[3] - bb[1])))
            ft = Feature(f["name"], f["long"], f["iso2"], f["cont"], f["unit"], polys)
            self.feats.append(ft)
            for k in (f["name"], f["long"]) + (() if f["unit"] else (f["admin"],)):
                self.index.setdefault(norm(k), ft)
        self.names = list(self.index.keys())

    def find(self, name: str):
        n = norm(name)
        if n in self.index: return self.index[n]
        a = ALIASES.get(n)
        if a and norm(a) in self.index: return self.index[norm(a)]
        for k, ft in self.index.items():
            if len(n) > 4 and (k.startswith(n) or n.startswith(k) and len(k) > 4): return ft
        m = difflib.get_close_matches(n, self.names, 1, 0.84)
        return self.index[m[0]] if m else None

    @staticmethod
    def main_bbox(ft: Feature, pad: float = 12.0):
        polys = sorted(ft.polys, key=lambda p: -p.area)
        cur = list(polys[0].bbox)
        rest = polys[1:]
        changed = True
        while changed:
            changed = False
            for p in rest[:]:
                b = p.bbox
                if not (b[2] < cur[0] - pad or b[0] > cur[2] + pad or b[3] < cur[1] - pad or b[1] > cur[3] + pad):
                    cur = [min(cur[0], b[0]), min(cur[1], b[1]), max(cur[2], b[2]), max(cur[3], b[3])]
                    rest.remove(p)
                    changed = True
        return tuple(cur)

    def focus_bbox(self, names):
        bbs = []
        for n in names:
            ft = self.find(n)
            if ft: bbs.append(self.main_bbox(ft))
        if not bbs: return None
        return (min(b[0] for b in bbs), min(b[1] for b in bbs), max(b[2] for b in bbs), max(b[3] for b in bbs))

    @staticmethod
    def fit(bbox, w, h, margin=1.35):
        """Camera (lat, lon, span) so bbox fits the w*h frame. span = degrees across the shorter side."""
        x0, y0, x1, y1 = bbox
        dlon = max(x1 - x0, 0.3)
        m0, m1 = float(merc_deg(y0)), float(merc_deg(y1))
        dm = max(m1 - m0, 0.3)
        ppd = min(w / (dlon * margin), h / (dm * margin))
        span = float(np.clip(min(w, h) / ppd, 1.2, 330))
        return float(inv_merc_deg((m0 + m1) / 2)), (x0 + x1) / 2, span
