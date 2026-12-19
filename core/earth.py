"""Realistic earth: Web-Mercator satellite tiles (NASA public domain / optional Esri) with a vector fallback,
projections for the flat map and the 3D globe."""
from __future__ import annotations
import math, threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import cv2
import numpy as np
import requests
from .geo import Geo, merc_deg
from .paths import cache_dir

SOURCES = {
    "nasa": dict(url="https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/BlueMarble_ShadedRelief_Bathymetry/default/"
                     "GoogleMapsCompatible_Level8/{z}/{y}/{x}.jpeg", maxz=8, attr=""),
    "esri": dict(url="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
                 maxz=12, attr="Tiles (c) Esri - Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community"),
    "vector": dict(url=None, maxz=10, attr=""),
}
HEADERS = {"User-Agent": "GeoFactStudio/1.0 (educational video maker)"}


class Camera:
    def __init__(self, lat=20.0, lon=0.0, span=200.0):
        self.lat, self.lon, self.span = float(lat), float(lon), float(span)

    def copy(self): return Camera(self.lat, self.lon, self.span)


class MercProj:
    kind = "map"

    def __init__(self, cam: Camera, w: int, h: int):
        self.w, self.h = w, h
        self.ppd = min(w, h) / cam.span
        self.lon0 = cam.lon
        self.my0 = float(merc_deg(cam.lat))

    def project(self, lon, lat):
        lon = np.asarray(lon, np.float64)
        x = self.w / 2 + (lon - self.lon0) * self.ppd
        y = self.h / 2 - (merc_deg(lat) - self.my0) * self.ppd
        return x, y

    def deg_to_px(self, d): return d * self.ppd


class OrthoProj:
    kind = "globe"

    def __init__(self, lat0, lon0, cx, cy, R):
        self.p0, self.l0 = math.radians(lat0), math.radians(lon0)
        self.cx, self.cy, self.R = cx, cy, R

    def project(self, lon, lat):
        lam = np.radians(np.asarray(lon, np.float64)) - self.l0
        phi = np.radians(np.asarray(lat, np.float64))
        x = np.cos(phi) * np.sin(lam)
        y = np.cos(self.p0) * np.sin(phi) - np.sin(self.p0) * np.cos(phi) * np.cos(lam)
        cosc = np.sin(self.p0) * np.sin(phi) + np.cos(self.p0) * np.cos(phi) * np.cos(lam)
        hid = cosc < 0                                    # far side -> slide to the limb
        rho = np.maximum(np.hypot(x, y), 1e-9)
        x = np.where(hid, x / rho, x)
        y = np.where(hid, y / rho, y)
        self.last_visible = ~hid
        return self.cx + self.R * x, self.cy - self.R * y


def _world(lon, lat, z):
    N = 256 * 2 ** z
    return (np.asarray(lon) + 180) / 360 * N, (1 - np.radians(merc_deg(lat)) / np.pi) / 2 * N


class TileStore:
    def __init__(self, source: str, geo: Geo, offline: bool = False):
        self.source = source if source in SOURCES else "nasa"
        self.cfg = SOURCES[self.source]
        self.maxz = self.cfg["maxz"]
        self.geo = geo
        self.offline = offline or self.cfg["url"] is None
        self.dir = cache_dir(f"tiles_{self.source}")
        self.lru: OrderedDict = OrderedDict()
        self.lock = threading.Lock()
        self.fail = 0
        self.ok = 0
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self._polybb = None

    @property
    def attribution(self): return self.cfg["attr"]

    def _path(self, z, x, y): return self.dir / str(z) / f"{x}_{y}.jpg"

    def _download(self, z, x, y) -> bool:
        p = self._path(z, x, y)
        if p.exists(): return True
        if self.offline: return False
        url = self.cfg["url"].format(z=z, x=x, y=y)
        for attempt in range(3):
            try:
                r = self.session.get(url, timeout=20)
                if r.status_code == 200 and len(r.content) > 300 and r.headers.get("content-type", "").startswith("image"):
                    p.parent.mkdir(parents=True, exist_ok=True)
                    tmp = p.with_suffix(".part")
                    tmp.write_bytes(r.content)
                    tmp.replace(p)
                    return True
                if r.status_code in (400, 404): break
            except Exception:
                pass
        return False

    def prefetch(self, needed, progress=None, cancel=None):
        todo = [(z, x, y) for (z, x, y) in needed if not self._path(z, x, y).exists()]
        if self.offline or not todo:
            return 0, 0
        done = [0]
        ok = [0]
        total = len(todo)

        def job(t):
            if cancel and cancel.is_set(): return
            good = self._download(*t)
            with self.lock:
                done[0] += 1
                ok[0] += 1 if good else 0
                if progress and done[0] % 20 == 0: progress(done[0], total)
        with ThreadPoolExecutor(12) as ex:
            list(ex.map(job, todo))
        if progress: progress(total, total)
        if ok[0] == 0 and total > 5:        # network is down -> don't keep retrying every tile
            self.offline = True
        return ok[0], total - ok[0]

    def get(self, z, x, y) -> np.ndarray:
        key = (z, x, y)
        with self.lock:
            if key in self.lru:
                self.lru.move_to_end(key)
                return self.lru[key]
        img = None
        p = self._path(z, x, y)
        if p.exists():
            img = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_COLOR)
        if img is None or img.shape[:2] != (256, 256):
            img = self._synthetic(z, x, y)
        with self.lock:
            self.lru[key] = img
            if len(self.lru) > 1400: self.lru.popitem(last=False)
        return img

    # ---- vector fallback tile (also the 'vector' imagery mode) ---------------------------------------------------
    def _synthetic(self, z, x, y) -> np.ndarray:
        N = 256 * 2 ** z
        wx = (np.arange(256) + x * 256 + 0.5)
        wy = (np.arange(256) + y * 256 + 0.5)
        lon = wx / N * 360 - 180
        lat = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * wy / N))))
        LON, LAT = np.meshgrid(lon, lat)
        px_deg = 360 / N
        def fbm(seed, base=60.0, octs=7):
            rr = np.random.default_rng(seed)
            tot = np.zeros_like(LON)
            amp, per, norm_ = 1.0, base, 0.0
            for _ in range(octs):
                if per > 7 * px_deg:                      # skip octaves that would alias at this zoom
                    th, ph = rr.uniform(0, 6.283, 2)
                    f = 2 * np.pi / per
                    tot += amp * np.sin(f * (LON * math.cos(th) + LAT * math.sin(th)) + ph)
                    norm_ += amp
                amp *= 0.55
                per /= 2.1
            return 0.5 + 0.5 * tot / max(norm_, 1e-6)
        n = fbm(3)
        n2 = fbm(11, 30.0)
        deep = np.array([78, 44, 12], np.float32)          # BGR
        shallow = np.array([128, 96, 24], np.float32)
        ocean = deep + (shallow - deep) * n[..., None]
        mask = np.zeros((256, 256), np.uint8)
        lo0, lo1 = lon[0], lon[-1]
        la0, la1 = lat[-1], lat[0]
        for ft in self.geo.feats:
            if ft.unit: continue
            for p in ft.polys:
                b = p.bbox
                if b[2] < lo0 or b[0] > lo1 or b[3] < la0 or b[1] > la1: continue
                cs = []
                for r in p.rings:
                    px, py = _world(r[:, 0], r[:, 1], z)
                    cs.append(np.stack([px - x * 256, py - y * 256], 1).astype(np.int32))
                cv2.fillPoly(mask, cs, 255, lineType=cv2.LINE_AA)
        m = mask.astype(np.float32) / 255
        al = np.abs(LAT)
        green = np.array([48, 105, 62], np.float32)
        dry = np.array([112, 160, 190], np.float32)
        snow = np.array([240, 240, 235], np.float32)
        wd = np.clip(np.exp(-((al - 24) / 11) ** 2) * (0.35 + 1.1 * n2), 0, 1)[..., None]
        land = green + (dry - green) * wd
        ws = np.clip((al - 62) / 10, 0, 1)[..., None]
        land = land + (snow - land) * ws
        land *= (0.62 + 0.75 * n2[..., None])
        coast = cv2.GaussianBlur(m, (0, 0), 3 + z * 0.6)
        ocean = ocean + (np.array([170, 150, 60], np.float32) - ocean) * (coast * (1 - m))[..., None] * 0.9
        out = ocean * (1 - m[..., None]) + land * m[..., None]
        return np.clip(out, 0, 255).astype(np.uint8)

    # ---- frame rendering -----------------------------------------------------------------------------------------
    def _view(self, cam: Camera, w, h):
        ppd = min(w, h) / cam.span
        z = int(np.clip(round(math.log2(ppd * 360 / 256)), 0, self.maxz))
        N = 256 * 2 ** z
        k = ppd * 360 / N
        cx = (cam.lon + 180) / 360 * N
        cy = (1 - float(np.radians(merc_deg(cam.lat))) / np.pi) / 2 * N
        x0, y0 = cx - w / 2 / k, cy - h / 2 / k
        x1, y1 = cx + w / 2 / k, cy + h / 2 / k
        return z, N, k, x0, y0, x1, y1

    def tiles_for(self, cam: Camera, w, h):
        z, N, k, x0, y0, x1, y1 = self._view(cam, w, h)
        T = 2 ** z
        out = set()
        for ty in range(int(max(y0, 0) // 256), int(min(y1, N - 1) // 256) + 1):
            for tx in range(int(x0 // 256), int(x1 // 256) + 1):
                out.add((z, tx % T, ty))
        return out

    def render(self, cam: Camera, w, h) -> np.ndarray:
        z, N, k, x0, y0, x1, y1 = self._view(cam, w, h)
        T = 2 ** z
        tx0, tx1 = int(x0 // 256), int(x1 // 256)
        ty0, ty1 = int(max(y0, 0) // 256), int(min(y1, N - 1) // 256)
        mos = np.zeros(((ty1 - ty0 + 1) * 256, (tx1 - tx0 + 1) * 256, 3), np.uint8)
        for ty in range(ty0, ty1 + 1):
            for tx in range(tx0, tx1 + 1):
                mos[(ty - ty0) * 256:(ty - ty0 + 1) * 256, (tx - tx0) * 256:(tx - tx0 + 1) * 256] = self.get(z, tx % T, ty)
        M = np.array([[k, 0, (tx0 * 256 - x0) * k], [0, k, (ty0 * 256 - y0) * k]], np.float64)
        interp = cv2.INTER_CUBIC if k > 1.25 else cv2.INTER_LINEAR
        return cv2.warpAffine(mos, M, (w, h), flags=interp, borderMode=cv2.BORDER_REPLICATE)

    # ---- globe ---------------------------------------------------------------------------------------------------
    def world_mosaic(self, z=4):
        if getattr(self, "_mosaic", None) is not None: return self._mosaic
        T = 2 ** z
        mos = np.zeros((T * 256, T * 256, 3), np.uint8)
        for ty in range(T):
            for tx in range(T):
                mos[ty * 256:(ty + 1) * 256, tx * 256:(tx + 1) * 256] = self.get(z, tx, ty)
        self._mosaic = mos
        self._mos_z = z
        return mos

    def mosaic_tiles(self, z=4): return {(z, x, y) for x in range(2 ** z) for y in range(2 ** z)}


class GlobeRenderer:
    def __init__(self, store: TileStore, w: int, h: int):
        self.store, self.w, self.h = store, w, h
        self.R = int(min(w, h) * 0.40)
        self.cx, self.cy = w // 2, int(h * 0.46)
        rng = np.random.default_rng(7)
        bg = np.zeros((h, w, 3), np.float32)
        yy = np.linspace(0, 1, h)[:, None, None]
        bg += np.array([40, 18, 8], np.float32) * (1 - yy) + np.array([22, 8, 3], np.float32) * yy
        sp = rng.random((h, w)) > 0.9993
        stars = cv2.GaussianBlur(sp.astype(np.float32), (0, 0), 0.8) * 7
        bg += stars[..., None] * 255
        Y, X = np.mgrid[0:h, 0:w]
        rho = np.hypot(X - self.cx, Y - self.cy) / self.R
        glow = np.exp(-np.clip(rho - 1, 0, None) * 11) * (rho > 1)
        bg += glow[..., None] * np.array([255, 170, 60], np.float32) * 0.85
        self.bg = np.clip(bg, 0, 255).astype(np.uint8)
        S = 2 * self.R
        yy, xx = np.mgrid[0:S, 0:S].astype(np.float32)
        gx, gy = (xx - self.R + 0.5) / self.R, (self.R - yy - 0.5) / self.R
        self.rho = np.hypot(gx, gy)
        self.inside = self.rho <= 1.0
        self.gx, self.gy = gx, gy
        self.shade = (0.38 + 0.62 * np.sqrt(np.clip(1 - self.rho ** 2, 0, 1))) ** 0.8
        self.edge = np.clip((1 - self.rho) * self.R / 1.5, 0, 1)
        self._lat0 = None

    def _prep(self, lat0):
        if self._lat0 == lat0: return
        p0 = math.radians(lat0)
        rho = np.maximum(self.rho, 1e-9)
        c = np.arcsin(np.clip(self.rho, 0, 1))
        lat = np.arcsin(np.clip(np.cos(c) * math.sin(p0) + self.gy * np.sin(c) * math.cos(p0) / rho, -1, 1))
        self.dlon = np.arctan2(self.gx * np.sin(c), rho * math.cos(p0) * np.cos(c) - self.gy * math.sin(p0) * np.sin(c))
        N = self.store._mos_z
        N = 256 * 2 ** N
        my = np.log(np.tan(np.pi / 4 + np.clip(lat, -1.4835, 1.4835) / 2))
        self.map_y = ((1 - my / np.pi) / 2 * N).astype(np.float32)
        self.N = N
        self._lat0 = lat0

    def render(self, lat0, lon0):
        mos = self.store.world_mosaic()
        self._prep(lat0)
        lon = (np.degrees(self.dlon) + lon0 + 180) % 360
        map_x = (lon / 360 * self.N).astype(np.float32)
        disc = cv2.remap(mos, map_x, self.map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
        disc = (disc.astype(np.float32) * self.shade[..., None]).clip(0, 255)
        out = self.bg.copy()
        x0, y0 = self.cx - self.R, self.cy - self.R
        a = (self.edge * self.inside)[..., None]
        roi = out[y0:y0 + 2 * self.R, x0:x0 + 2 * self.R].astype(np.float32)
        out[y0:y0 + 2 * self.R, x0:x0 + 2 * self.R] = (roi * (1 - a) + disc * a).astype(np.uint8)
        return out

    def proj(self, lat0, lon0): return OrthoProj(lat0, lon0, self.cx, self.cy, self.R)
