"""Animated graphics painted over the earth: country fills / flags, glowing routes, dashed distance lines, pins,
callouts, ocean names, emoji badges, invention cards and subtitles."""
from __future__ import annotations
import math, zlib
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from .geo import gc_points, haversine_km, Geo
from .schema import PALETTE, SUB_COLORS
from .util import ease_out_cubic, ease_out_back, clamp01

YELLOW = "#ffe135"
ANIM = {"country": 0.9, "route": 1.6, "distance": 1.2, "parallel": 1.4, "pin": 0.55, "label": 0.5, "icon": 0.6,
        "invention": 0.7, "image": 0.6}


def hex2bgr(h):
    h = h.lstrip("#")
    return (int(h[4:6], 16), int(h[2:4], 16), int(h[0:2], 16))


def rgb2bgr(c): return (c[2], c[1], c[0])


def to_bgra(img: Image.Image) -> np.ndarray:
    a = np.asarray(img.convert("RGBA"))
    return np.ascontiguousarray(a[..., [2, 1, 0, 3]])


def blit(frame, spr, x, y, opacity=1.0):
    """Straight-alpha BGRA sprite onto BGR frame, top-left at (x, y)."""
    h, w = spr.shape[:2]
    fx0, fy0 = max(int(x), 0), max(int(y), 0)
    fx1, fy1 = min(int(x) + w, frame.shape[1]), min(int(y) + h, frame.shape[0])
    if fx1 <= fx0 or fy1 <= fy0 or opacity <= 0: return
    s = spr[fy0 - int(y):fy1 - int(y), fx0 - int(x):fx1 - int(x)]
    a = (s[..., 3:4].astype(np.float32) / 255.0) * min(opacity, 1.0)
    roi = frame[fy0:fy1, fx0:fx1].astype(np.float32)
    frame[fy0:fy1, fx0:fx1] = np.clip(roi * (1 - a) + s[..., :3].astype(np.float32) * a, 0, 255).astype(np.uint8)


def over_premult(frame, layer):
    x, y, ww, hh = cv2.boundingRect(layer[..., 3])
    if ww == 0 or hh == 0: return
    l = layer[y:y + hh, x:x + ww]
    a = l[..., 3:4].astype(np.float32) / 255.0
    roi = frame[y:y + hh, x:x + ww].astype(np.float32)
    frame[y:y + hh, x:x + ww] = np.clip(roi * (1 - a) + l[..., :3].astype(np.float32), 0, 255).astype(np.uint8)


def col(c, a=1.0):
    return (int(c[0] * a), int(c[1] * a), int(c[2] * a), int(255 * a))


def wrap(font, text, maxw):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if font.getlength(t) <= maxw or not cur: cur = t
        else: lines.append(cur); cur = w
    if cur: lines.append(cur)
    return lines


class Painter:
    def __init__(self, w, h, geo: Geo, assets):
        self.w, self.h, self.geo, self.assets = w, h, geo, assets
        self.u = min(w, h) / 1080.0
        self.cache = {}
        Y, X = np.mgrid[0:h, 0:w]
        r = np.hypot((X - w / 2) / (w / 2), (Y - h / 2) / (h / 2))
        v = 1 - 0.30 * np.clip(r - 0.5, 0, 1) ** 1.5
        self.vig = np.repeat((v * 255).astype(np.uint8)[..., None], 3, 2)

    # ---------------------------------------------------------------------------------------------------- basics
    def grade(self, bg):
        bg = cv2.convertScaleAbs(bg, alpha=1.06, beta=-5)
        return cv2.multiply(bg, self.vig, scale=1 / 255)

    def text_sprite(self, text, font="Poppins", size=40, fill=(255, 255, 255), stroke=0, stroke_fill=(0, 0, 0),
                    shadow=True, spacing=0, angle=0):
        key = (text, font, int(size), fill, stroke, stroke_fill, shadow, spacing, angle)
        if key in self.cache: return self.cache[key]
        f = self.assets.font(font, int(size))
        asc, desc = f.getmetrics()
        width = sum(f.getlength(c) + spacing for c in text) if spacing else f.getlength(text)
        pad = int(stroke + size * 0.2 + 6)
        W, H = int(width) + 2 * pad, asc + desc + 2 * pad

        def paint(d, ox, oy, fl, sw, sf):
            if spacing:
                x = pad + ox
                for ch in text:
                    d.text((x, pad + oy), ch, font=f, fill=fl, stroke_width=sw, stroke_fill=sf)
                    x += f.getlength(ch) + spacing
            else:
                d.text((pad + ox, pad + oy), text, font=f, fill=fl, stroke_width=sw, stroke_fill=sf)
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        if shadow:
            sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            paint(ImageDraw.Draw(sh), int(size * 0.04) + 1, int(size * 0.07) + 1, (0, 0, 0, 190), stroke, (0, 0, 0, 190))
            img = Image.alpha_composite(img, sh.filter(ImageFilter.GaussianBlur(max(1.0, size * 0.045))))
        paint(ImageDraw.Draw(img), 0, 0, fill + (255,), stroke, stroke_fill + (255,))
        if angle:
            img = img.rotate(angle, resample=Image.BICUBIC, expand=True)
        spr = to_bgra(img)
        if len(self.cache) > 600: self.cache.clear()
        self.cache[key] = spr
        return spr

    def stack(self, sprites, gap=0, align="c"):
        W = max(s.shape[1] for s in sprites)
        H = sum(s.shape[0] for s in sprites) + gap * (len(sprites) - 1)
        out = np.zeros((H, W, 4), np.uint8)
        y = 0
        for s in sprites:
            x = (W - s.shape[1]) // 2
            region = out[y:y + s.shape[0], x:x + s.shape[1]]
            a = s[..., 3:4] / 255.0
            ra = region[..., 3:4] / 255.0
            oa = a + ra * (1 - a)
            rgb = (s[..., :3] * a + region[..., :3] * ra * (1 - a)) / np.maximum(oa, 1e-6)
            region[...] = np.concatenate([rgb, oa * 255], -1).astype(np.uint8)
            y += s.shape[0] + gap
        return out

    def pin_sprite(self):
        if "pin" in self.cache: return self.cache["pin"]
        S = max(30, int(64 * self.u)); K = 4
        im = Image.new("RGBA", (S * K, S * K), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        cx, cy, r = S * K / 2, S * K * 0.36, S * K * 0.30
        d.polygon([(cx - r * 0.86, cy + r * 0.5), (cx + r * 0.86, cy + r * 0.5), (cx, S * K - 2)], fill=(232, 40, 52, 255))
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(232, 40, 52, 255), outline=(255, 255, 255, 255), width=max(2, int(S * K * 0.03)))
        d.ellipse([cx - r * 0.42, cy - r * 0.42, cx + r * 0.42, cy + r * 0.42], fill=(255, 255, 255, 255))
        im = im.resize((S, S), Image.LANCZOS)
        spr = to_bgra(im)
        self.cache["pin"] = spr
        return spr

    def badge(self, key, img, fallback, size, accent=(255, 225, 53)):
        k = ("badge", key, int(size))
        if k in self.cache: return self.cache[k]
        S = int(size)
        K = 2
        im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        m = int(S * 0.04)
        d.ellipse([m, m + int(S * 0.03), S - m, S - m + int(S * 0.03) - int(S * 0.03)], fill=(0, 0, 0, 90))
        sh = im.filter(ImageFilter.GaussianBlur(S * 0.03))
        im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        im = Image.alpha_composite(im, sh)
        d = ImageDraw.Draw(im)
        d.ellipse([m, m, S - m, S - m], fill=(255, 255, 255, 238), outline=(*accent, 255), width=max(3, int(S * 0.04)))
        if img is not None:
            ic = img.copy()
            ic.thumbnail((int(S * 0.70), int(S * 0.70)), Image.LANCZOS)
            im.alpha_composite(ic, ((S - ic.width) // 2, (S - ic.height) // 2))
        else:
            f = self.assets.font("Anton", int(S * 0.5))
            d.text((S / 2, S / 2), (fallback or "?")[:1].upper(), font=f, fill=(30, 30, 30, 255), anchor="mm")
        spr = to_bgra(im)
        self.cache[k] = spr
        return spr

    # ---------------------------------------------------------------------------------------------------- main
    def draw(self, frame, proj, items, t):
        self.proj, self.t = proj, t
        L = np.zeros((self.h, self.w, 4), np.uint8)
        self.G = None
        self.sprites = []
        for it in items:
            e = it["e"]
            if t < it["t0"] and not it["persisted"]: continue
            p = 1.0 if it["persisted"] else clamp01((t - it["t0"]) / ANIM.get(e["type"], 0.6))
            fn = getattr(self, "_" + e["type"], None)
            if fn: fn(L, e, p, it)
        if self.G is not None:
            sm = cv2.resize(self.G, (self.w // 4, self.h // 4), interpolation=cv2.INTER_AREA)
            sm = cv2.GaussianBlur(sm, (0, 0), max(2.0, 5 * self.u))
            big = cv2.resize(sm, (self.w, self.h), interpolation=cv2.INTER_LINEAR)
            big = np.clip(big.astype(np.float32) * 1.6, 0, 255).astype(np.uint8)
            over_premult(frame, big)
        over_premult(frame, L)
        for spr, x, y, op in self.sprites:
            blit(frame, spr, x, y, op)
        return frame

    def _glow(self):
        if self.G is None: self.G = np.zeros((self.h, self.w, 4), np.uint8)
        return self.G

    def _place(self, e):
        la, lo = e.get("lat"), e.get("lon")
        if la is None or lo is None: return None
        x, y = self.proj.project([lo], [la])
        return float(x[0]), float(y[0])

    def _add_sprite(self, spr, cx, cy, op=1.0, anchor="c", scale=1.0):
        if scale != 1.0:
            nw, nh = max(2, int(spr.shape[1] * scale)), max(2, int(spr.shape[0] * scale))
            spr = cv2.resize(spr, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
        h, w = spr.shape[:2]
        x = cx - w / 2
        y = cy - h / 2 if anchor == "c" else (cy - h if anchor == "b" else cy)
        self.sprites.append((spr, x, y, op))

    # ---------------------------------------------------------------------------------------------------- geometry
    def _ring_pts(self, ring, off):
        x, y = self.proj.project(ring[:, 0] + off, ring[:, 1])
        if self.proj.kind == "globe":
            vis = self.proj.last_visible
            if not vis.any(): return None
        n = len(x)
        if n > 400:
            ext = max(np.ptp(x), np.ptp(y)) + 1
            step = max(1, int(n / (ext * 1.6 + 12)))
            x, y = x[::step], y[::step]
        return np.stack([x, y], 1)

    def _contours(self, ft):
        cs, allp = [], []
        offs = (-360, 0, 360) if self.proj.kind == "map" else (0,)
        for poly in ft.polys:
            b = poly.bbox
            for off in offs:
                if self.proj.kind == "map":
                    xs, ys = self.proj.project([b[0] + off, b[2] + off], [b[1], b[3]])
                    if xs.max() < -60 or xs.min() > self.w + 60 or ys.max() < -60 or ys.min() > self.h + 60: continue
                for ring in poly.rings:
                    pts = self._ring_pts(ring, off)
                    if pts is None: continue
                    cs.append(np.round(np.clip(pts, -3e5, 3e5)).astype(np.int32).reshape(-1, 1, 2))
                    allp.append(pts)
        return cs, allp

    def _runs(self, x, y, vis=None):
        if vis is None: return [(x, y)]
        out, i, n = [], 0, len(x)
        while i < n:
            if vis[i]:
                j = i
                while j < n and vis[j]: j += 1
                out.append((x[i:j], y[i:j]))
                i = j
            else:
                i += 1
        return out

    def _path(self, pts):
        """list of [lat, lon] -> great-circle sampled (lat, lon) arrays, continuous."""
        lats, lons = [], []
        for a, b in zip(pts[:-1], pts[1:]):
            km = haversine_km(a, b)
            la, lo = gc_points(a, b, int(np.clip(km / 60, 24, 220)))
            if lons: lo = lo + 360 * round((lons[-1][-1] - lo[0]) / 360)
            lats.append(la); lons.append(lo)
        la, lo = np.concatenate(lats), np.concatenate(lons)
        if self.proj.kind == "map":
            lo = lo + 360 * round((self.proj.lon0 - float(np.mean(lo))) / 360)
        return la, lo

    def _progress(self, x, y, p):
        seg = np.hypot(np.diff(x), np.diff(y))
        cum = np.concatenate([[0], np.cumsum(seg)])
        tot = cum[-1]
        if tot <= 0: return x, y, 0
        tgt = tot * p
        k = int(np.searchsorted(cum, tgt))
        k = min(max(k, 1), len(x) - 1)
        f = (tgt - cum[k - 1]) / max(cum[k] - cum[k - 1], 1e-9)
        xs = np.concatenate([x[:k], [x[k - 1] + (x[k] - x[k - 1]) * f]])
        ys = np.concatenate([y[:k], [y[k - 1] + (y[k] - y[k - 1]) * f]])
        return xs, ys, tot

    def _stroke(self, L, x, y, color, thick, dashed=False, a=1.0, glow=True, vis=None):
        for rx, ry in self._runs(x, y, vis):
            if len(rx) < 2: continue
            if dashed:
                pts = np.stack([rx, ry], 1)
                ln = np.hypot(*np.diff(pts, axis=0).T)
                cum = np.concatenate([[0], np.cumsum(ln)])
                tot = cum[-1]
                on, off = 24 * self.u, 17 * self.u
                for s in np.arange(0, tot, on + off)[:3000]:
                    e = min(s + on, tot)
                    ss = np.array([s, (s + e) / 2, e])
                    seg = np.stack([np.interp(ss, cum, rx), np.interp(ss, cum, ry)], 1)
                    self._poly(L, seg, color, thick, a, glow)
            else:
                self._poly(L, np.stack([rx, ry], 1), color, thick, a, glow)

    def _poly(self, L, pts, color, thick, a, glow):
        p = np.round(np.clip(pts, -2e5, 2e5)).astype(np.int32).reshape(-1, 1, 2)
        cv2.polylines(L, [p], False, col(color, a), max(1, int(thick)), cv2.LINE_AA)
        if glow:
            cv2.polylines(self._glow(), [p], False, col(color, a * 0.9), max(2, int(thick * 3.2)), cv2.LINE_AA)

    # ---------------------------------------------------------------------------------------------------- elements
    def _color(self, e, key):
        return hex2bgr(e.get("color") or PALETTE[zlib.crc32(key.encode()) % len(PALETTE)])

    def _country(self, L, e, p, it):
        ft = self.geo.find(e["name"])
        if not ft: return
        cs, allp = self._contours(ft)
        if not cs: return
        allx = np.concatenate([q[:, 0] for q in allp]); ally = np.concatenate([q[:, 1] for q in allp])
        x0, y0 = int(max(allx.min() - 4, 0)), int(max(ally.min() - 4, 0))
        x1, y1 = int(min(allx.max() + 4, self.w)), int(min(ally.max() + 4, self.h))
        if x1 - x0 < 2 or y1 - y0 < 2: return
        c = self._color(e, ft.name)
        e_p = ease_out_cubic(p)
        style = e.get("style", "fill")
        if style != "outline":
            m = np.zeros((y1 - y0, x1 - x0), np.uint8)
            cv2.fillPoly(m, cs, 255, cv2.LINE_AA, 0, (-x0, -y0))
            mm = m.astype(np.float32) / 255.0
            roi = L[y0:y1, x0:x1]
            flag = self.assets.flag(ft.iso2) if style == "flag" else None
            if flag is not None:
                bx0, by0, bx1, by1 = allx.min(), ally.min(), allx.max(), ally.max()
                fh, fw = flag.shape[:2]
                sc = max((bx1 - bx0) / fw, (by1 - by0) / fh)
                tx = bx0 - x0 + ((bx1 - bx0) - fw * sc) / 2
                ty = by0 - y0 + ((by1 - by0) - fh * sc) / 2
                warped = cv2.warpAffine(flag, np.array([[sc, 0, tx], [0, sc, ty]], np.float64), (x1 - x0, y1 - y0),
                                        flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
                X, Y = np.meshgrid(np.arange(x1 - x0), np.arange(y1 - y0))
                wave = 0.90 + 0.10 * np.sin(X / (70 * self.u) + self.t * 2.6 + Y / (110 * self.u))
                warped *= wave[..., None]
                a = mm * (0.96 * e_p)
                for k in range(3): roi[..., k] = np.maximum(roi[..., k], np.clip(warped[..., k] * a, 0, 255).astype(np.uint8))
                roi[..., 3] = np.maximum(roi[..., 3], (a * 255).astype(np.uint8))
            else:
                a = mm * (0.80 * e_p)
                for k in range(3): roi[..., k] = np.maximum(roi[..., k], (c[k] * a).astype(np.uint8))
                roi[..., 3] = np.maximum(roi[..., 3], (a * 255).astype(np.uint8))
        lw = max(2, int(3.2 * self.u))
        cv2.polylines(L, cs, True, col((255, 255, 255), e_p), lw, cv2.LINE_AA)
        cv2.polylines(self._glow(), cs, True, col(c if style == "outline" else (255, 255, 255), e_p * 0.8), lw * 3, cv2.LINE_AA)

    def _parallel(self, L, e, p, it):
        c = hex2bgr(e.get("color") or "#ff3b5c")
        lons = np.linspace(-180, 180, 361)
        if self.proj.kind == "map":
            lons = lons + self.proj.lon0
        lats = np.full_like(lons, e["lat"])
        x, y = self.proj.project(lons, lats)
        vis = self.proj.last_visible if self.proj.kind == "globe" else None
        if vis is None:
            xs, ys, _ = self._progress(x, y, ease_out_cubic(p))
            self._stroke(L, xs, ys, c, 4.5 * self.u, False, 1.0)
        else:
            self._stroke(L, x, y, c, 4.5 * self.u, False, ease_out_cubic(p), True, vis)
        if e.get("label") and p > 0.5:
            xx, yy = self.proj.project([self.proj.lon0 if self.proj.kind == "map" else 0], [e["lat"]])
            if self.proj.kind == "map":
                self._add_sprite(self.text_sprite(e["label"], "Poppins", 36 * self.u, (255, 255, 255)), self.w * 0.5, yy[0] - 34 * self.u, clamp01((p - 0.5) * 2))

    def _route(self, L, e, p, it):
        pts = e.get("points") or []
        if len(pts) < 2: return
        c = hex2bgr(e.get("color") or YELLOW)
        la, lo = self._path(pts)
        x, y = self.proj.project(lo, la)
        vis = self.proj.last_visible if self.proj.kind == "globe" else None
        if vis is None:
            xs, ys, tot = self._progress(x, y, ease_out_cubic(p) if p < 1 else 1.0)
            self._stroke(L, xs, ys, c, 6 * self.u, e.get("dashed", False))
            tipx, tipy = xs[-1], ys[-1]
        else:
            n = max(2, int(len(x) * ease_out_cubic(p)))
            self._stroke(L, x[:n], y[:n], c, 6 * self.u, e.get("dashed", False), 1.0, True, vis[:n])
            tipx, tipy = x[n - 1], y[n - 1]
        sx, sy = self.proj.project([lo[0]], [la[0]])
        pin = self.pin_sprite()
        self._add_sprite(pin, sx[0], sy[0], 1.0, "b")
        if p >= 0.99:
            ex, ey = self.proj.project([lo[-1]], [la[-1]])
            self._add_sprite(pin, ex[0], ey[0], 1.0, "b")

    def _distance(self, L, e, p, it):
        a, b = e.get("a"), e.get("b")
        if not (a and b): return
        c = hex2bgr(e.get("color") or "#ffffff")
        la, lo = self._path([a, b])
        x, y = self.proj.project(lo, la)
        vis = self.proj.last_visible if self.proj.kind == "globe" else None
        pe = ease_out_cubic(p)
        if vis is None:
            xs, ys, _ = self._progress(x, y, pe)
            self._stroke(L, xs, ys, c, 4.5 * self.u, e.get("dashed", True))
        else:
            n = max(2, int(len(x) * pe))
            self._stroke(L, x[:n], y[:n], c, 4.5 * self.u, e.get("dashed", True), 1.0, True, vis[:n])
        for pt in (a, b):
            px, py = self.proj.project([lo[0] if pt is a else lo[-1]], [pt[0]])
            cv2.circle(L, (int(px[0]), int(py[0])), int(9 * self.u), col((255, 255, 255), pe), -1, cv2.LINE_AA)
            cv2.circle(L, (int(px[0]), int(py[0])), int(9 * self.u), col((60, 40, 220), pe), max(2, int(3 * self.u)), cv2.LINE_AA)
        if p > 0.55:
            label = e.get("label") or f"{haversine_km(a, b):,.0f} km"
            mid = len(x) // 2
            q = clamp01((p - 0.55) / 0.45)
            sp = self.text_sprite(label, "Poppins", 44 * self.u, (255, 255, 255), shadow=False)
            bw, bh = sp.shape[1] + 20 * self.u, sp.shape[0] + 6 * self.u
            cx, cy = float(x[mid]), float(y[mid])
            r0 = (int(cx - bw / 2), int(cy - bh / 2)); r1 = (int(cx + bw / 2), int(cy + bh / 2))
            sub = L[max(r0[1], 0):max(r1[1], 0), max(r0[0], 0):max(r1[0], 0)]
            if sub.size:
                sub[...] = np.array(col((20, 14, 10), 0.55 * q), np.uint8)
            cv2.rectangle(L, r0, r1, col((255, 255, 255), q), max(2, int(3 * self.u)), cv2.LINE_AA)
            self._add_sprite(sp, cx, cy, q)

    def _pin(self, L, e, p, it):
        pos = self._place(e)
        if not pos: return
        drop = (1 - ease_out_cubic(p)) ** 2 * 140 * self.u
        self._add_sprite(self.pin_sprite(), pos[0], pos[1] - drop, clamp01(p * 2), "b")
        if e.get("label") and p > 0.6:
            sp = self.text_sprite(e["label"], "Roboto", 34 * self.u, (255, 255, 255))
            self._add_sprite(sp, pos[0] + sp.shape[1] / 2 + 16 * self.u, pos[1] - 40 * self.u, clamp01((p - 0.6) * 2.5))

    def _label(self, L, e, p, it):
        pos = self._place(e)
        if not pos: return
        q = ease_out_cubic(p)
        st = e.get("style", "callout")
        if st == "ocean":
            sp = self.text_sprite(e["text"], "Poppins", 78 * self.u, (205, 235, 120), shadow=True, spacing=int(9 * self.u), angle=e.get("angle", -10))
            self._add_sprite(sp, pos[0], pos[1], q * 0.92)
        elif st == "big":
            sp = self.text_sprite(e["text"].upper(), "Anton", 120 * self.u, (255, 255, 255), stroke=int(6 * self.u))
            self._add_sprite(sp, pos[0], pos[1], q, "c", 0.85 + 0.15 * ease_out_back(p))
        else:
            sp = self.text_sprite(e["text"], "Roboto", 36 * self.u, (255, 255, 255))
            right = pos[0] < self.w * 0.58
            dx = (46 if right else -46) * self.u
            tx, ty = pos[0] + dx, pos[1] - 58 * self.u
            lw = int(sp.shape[1])
            cx = tx + (lw / 2 if right else -lw / 2)
            cv2.line(L, (int(pos[0]), int(pos[1])), (int(tx), int(ty + sp.shape[0] * 0.3)), col((255, 255, 255), q), max(2, int(2.5 * self.u)), cv2.LINE_AA)
            cv2.line(L, (int(tx), int(ty + sp.shape[0] * 0.3)), (int(tx + (lw if right else -lw)), int(ty + sp.shape[0] * 0.3)), col((255, 255, 255), q), max(2, int(2.5 * self.u)), cv2.LINE_AA)
            cv2.circle(L, (int(pos[0]), int(pos[1])), int(6 * self.u), col((255, 255, 255), q), -1, cv2.LINE_AA)
            self._add_sprite(sp, cx, ty - sp.shape[0] * 0.2, q)

    def _icon_img(self, e):
        img = self.assets.user_image(e.get("material")) if e.get("material") else None
        if img is None: img = self.assets.emoji(e.get("emoji", ""))
        return img

    def _icon(self, L, e, p, it):
        pos = self._place(e)
        if not pos: return
        size = 170 * self.u * e.get("size", 1.0)
        key = e.get("material") or e.get("emoji") or "?"
        spr = self.badge(key, self._icon_img(e), e.get("label") or e.get("emoji"), size)
        self._add_sprite(spr, pos[0], pos[1], clamp01(p * 2.5), "c", max(0.05, ease_out_back(p)))
        if e.get("label") and p > 0.5:
            sp = self.text_sprite(e["label"], "Roboto", 34 * self.u, (255, 255, 255))
            self._add_sprite(sp, pos[0], pos[1] + size * 0.62, clamp01((p - 0.5) * 2))

    def _image(self, L, e, p, it):
        img = self.assets.user_image(e.get("material"))
        if img is None: return
        pos = self._place(e) or (self.w / 2, self.h * 0.52)
        S = int(min(self.w, self.h) * 0.52 * e.get("size", 1.0))
        k = ("img", e["material"], S)
        if k not in self.cache:
            im = img.copy(); im.thumbnail((S, S), Image.LANCZOS)
            pad = int(10 * self.u)
            card = Image.new("RGBA", (im.width + 2 * pad, im.height + 2 * pad), (255, 255, 255, 255))
            card.alpha_composite(im, (pad, pad))
            mask = Image.new("L", card.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, card.width - 1, card.height - 1], int(22 * self.u), fill=255)
            card.putalpha(mask)
            self.cache[k] = to_bgra(card)
        self._add_sprite(self.cache[k], pos[0], pos[1], clamp01(p * 2.2), "c", max(0.05, ease_out_back(p)))

    def _invention(self, L, e, p, it):
        ft = self.geo.find(e["country"])
        u = self.u
        accent = e.get("color") or "#ffe135"
        k = ("card", e["country"], e["verb"], e["item"], e["year"], accent, self.w)
        if k not in self.cache:
            W = int(min(self.w * 0.92, 1000 * u))
            parts = []
            name = (ft.name if ft else e["country"]).upper()
            ns = self.text_sprite(name, "Anton", 66 * u, (255, 255, 255), stroke=int(5 * u))
            flag = self.assets.flag(ft.iso2) if ft else None
            if flag is not None:
                d = int(70 * u)
                fh, fw = flag.shape[:2]
                s = d / min(fh, fw)
                r = cv2.resize(flag, (max(d, int(fw * s)), max(d, int(fh * s))), interpolation=cv2.INTER_AREA)
                cx0 = (r.shape[1] - d) // 2
                r = r[:d, cx0:cx0 + d]
                big = 4
                mk = Image.new("L", (d * big, d * big), 0)
                ImageDraw.Draw(mk).ellipse([0, 0, d * big - 1, d * big - 1], fill=255)
                mk = mk.resize((d, d), Image.LANCZOS)
                fl = Image.fromarray(cv2.cvtColor(r, cv2.COLOR_BGR2RGB)).convert("RGBA")
                fl.putalpha(mk)
                ring = Image.new("RGBA", (d + 8, d + 8), (0, 0, 0, 0))
                ImageDraw.Draw(ring).ellipse([0, 0, d + 7, d + 7], fill=(255, 255, 255, 255))
                ring.alpha_composite(fl, (4, 4))
                fs = to_bgra(ring)
                row = np.zeros((max(fs.shape[0], ns.shape[0]), fs.shape[1] + int(14 * u) + ns.shape[1], 4), np.uint8)
                row[(row.shape[0] - fs.shape[0]) // 2:(row.shape[0] - fs.shape[0]) // 2 + fs.shape[0], :fs.shape[1]] = fs
                x2 = fs.shape[1] + int(14 * u)
                row[(row.shape[0] - ns.shape[0]) // 2:(row.shape[0] - ns.shape[0]) // 2 + ns.shape[0], x2:x2 + ns.shape[1]] = ns
                parts.append(row)
            else:
                parts.append(ns)
            vf = self.assets.font("Poppins", int(44 * u))
            vt = e["verb"].upper()
            vw, vh = int(vf.getlength(vt) + 58 * u), int(vf.getmetrics()[0] + vf.getmetrics()[1] + 16 * u)
            pill = Image.new("RGBA", (vw + 8, vh + 8), (0, 0, 0, 0))
            dd = ImageDraw.Draw(pill)
            dd.rounded_rectangle([4, 8, vw + 3, vh + 7], vh // 2, fill=(0, 0, 0, 120))
            dd.rounded_rectangle([4, 4, vw + 3, vh + 3], vh // 2, fill=hex2bgr(accent)[::-1] + (255,))
            dd.text(((vw + 8) / 2, (vh + 8) / 2 - 2), vt, font=vf, fill=(25, 25, 30, 255), anchor="mm")
            parts.append(to_bgra(pill))
            fi = self.assets.font("Anton", int(100 * u))
            for ln in wrap(fi, e["item"].upper(), W)[:3]:
                parts.append(self.text_sprite(ln, "Anton", 100 * u, (255, 255, 255), stroke=int(7 * u)))
            if e.get("year"):
                parts.append(self.text_sprite(e["year"], "Poppins", 42 * u, (255, 240, 170), shadow=True))
            self.cache[k] = self.stack(parts, -int(16 * u))
        card = self.cache[k]
        q = ease_out_cubic(p)
        top = self.h * (0.06 if self.h >= self.w else 0.05) - (1 - q) * 60 * u
        self._add_sprite(card, self.w / 2, top, q, "t")
        # big icon on the country
        img = self._icon_img(e)
        if ft is not None:
            bb = max(ft.polys, key=lambda q: q.area).bbox
            pos = self._place({"lat": (bb[1] + bb[3]) / 2, "lon": (bb[0] + bb[2]) / 2})
        else:
            pos = None
        pos = pos or (self.w / 2, self.h * 0.55)
        if p > 0.25 or True:
            q2 = clamp01((p - 0.2) / 0.8)
            size = min(self.w, self.h) * 0.36
            spr = self.badge(e.get("material") or e.get("emoji") or e["item"], img, e["item"], size, hex2bgr(accent)[::-1])
            self._add_sprite(spr, pos[0], pos[1], clamp01(q2 * 3), "c", max(0.05, ease_out_back(q2)))


class Subtitler:
    def __init__(self, painter: Painter, font, size, color, style, pos):
        self.p, self.font, self.size, self.pos, self.style = painter, font, size, pos, style
        self.color = SUB_COLORS.get(color, (255, 255, 255))

    def sprite(self, text):
        p = self.p
        k = ("sub", text, self.font, self.size, self.color, self.style, p.w)
        if k in p.cache: return p.cache[k]
        px = int(self.size * p.u)
        f = p.assets.font(self.font, px)
        lines = wrap(f, text, p.w * 0.86)[:2]
        if self.style == "Outline":
            sp = [p.text_sprite(l, self.font, px, self.color, stroke=max(2, int(px * 0.11)), shadow=False) for l in lines]
        else:
            sp = [p.text_sprite(l, self.font, px, self.color, shadow=True) for l in lines]
        s = p.stack(sp, int(-px * 0.12))
        if self.style == "Box":
            pad = int(px * 0.35)
            box = Image.new("RGBA", (s.shape[1] + pad * 2, s.shape[0] + pad), (0, 0, 0, 0))
            ImageDraw.Draw(box).rounded_rectangle([0, 0, box.width - 1, box.height - 1], int(px * 0.35), fill=(0, 0, 0, 150))
            b = to_bgra(box)
            blit_h = (b.shape[0] - s.shape[0]) // 2
            tmp = b.copy()
            a = s[..., 3:4] / 255.0
            reg = tmp[blit_h:blit_h + s.shape[0], pad:pad + s.shape[1]]
            reg[..., :3] = (s[..., :3] * a + reg[..., :3] * (1 - a)).astype(np.uint8)
            reg[..., 3] = np.maximum(reg[..., 3], s[..., 3])
            s = tmp
        p.cache[k] = s
        return s

    def draw(self, frame, text, opacity=1.0):
        p = self.p
        s = self.sprite(text)
        ypos = {"Lower": 0.80 if p.h > p.w else 0.86, "Middle": 0.5, "Upper": 0.18}.get(self.pos, 0.8)
        blit(frame, s, (p.w - s.shape[1]) / 2, p.h * ypos - s.shape[0] / 2, opacity)
