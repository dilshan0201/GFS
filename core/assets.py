"""Fonts (bundled), country flags and emoji icons (downloaded once, cached), user-uploaded images."""
from __future__ import annotations
import threading
from concurrent.futures import ThreadPoolExecutor
import cv2
import numpy as np
import requests
from PIL import Image, ImageFont
from .paths import cache_dir, resource
from .schema import FONTS

H = {"User-Agent": "GeoFactStudio/1.0"}


class Assets:
    def __init__(self, user_images: dict | None = None, offline: bool = False):
        self.user = dict(user_images or {})
        self.offline = offline
        self._fonts = {}
        self._flags = {}
        self._emoji = {}
        self._uimg = {}
        self.dir = cache_dir("assets")
        self.lock = threading.Lock()

    # -- fonts
    def font(self, name: str, size: int) -> ImageFont.FreeTypeFont:
        key = (name, int(size))
        if key in self._fonts: return self._fonts[key]
        fname, axes = FONTS.get(name, FONTS["Poppins"])
        f = ImageFont.truetype(str(resource("data/fonts") / fname), int(size))
        if axes:
            try:
                have = [a["name"].decode() if isinstance(a["name"], bytes) else a["name"] for a in f.get_variation_axes()]
                f.set_variation_by_axes([axes.get(n, a["default"]) for n, a in zip(have, f.get_variation_axes())])
            except Exception:
                pass
        self._fonts[key] = f
        return f

    # -- downloads
    def _get(self, url: str, path):
        if path.exists(): return True
        if self.offline: return False
        try:
            r = requests.get(url, headers=H, timeout=20)
            if r.status_code == 200 and len(r.content) > 100:
                path.write_bytes(r.content)
                return True
        except Exception:
            pass
        return False

    def flag(self, iso2: str):
        iso2 = (iso2 or "").lower()
        if not iso2: return None
        if iso2 in self._flags: return self._flags[iso2]
        p = self.dir / f"flag_{iso2}.png"
        img = None
        if self._get(f"https://flagcdn.com/w1280/{iso2}.png", p):
            img = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_COLOR)
        self._flags[iso2] = img
        return img

    def emoji(self, ch: str):
        """PIL RGBA image of an emoji (OpenMoji, CC BY-SA 4.0) or None."""
        ch = (ch or "").strip()
        if not ch: return None
        if ch in self._emoji: return self._emoji[ch]
        cps = [f"{ord(c):x}" for c in ch]
        nof = [c for c in cps if c != "fe0f"] or cps
        img = None
        for v in (nof, cps):                                    # OpenMoji, 618px (CC BY-SA 4.0)
            name = "-".join(v).upper()
            p = self.dir / f"om_{name}.png"
            if self._get(f"https://raw.githubusercontent.com/hfg-gmuend/openmoji/master/color/618x618/{name}.png", p):
                img = Image.open(p).convert("RGBA")
                break
        if img is None:                                         # Twemoji 72px fallback
            p = self.dir / ("tw_" + "-".join(nof) + ".png")
            if self._get("https://raw.githubusercontent.com/twitter/twemoji/master/assets/72x72/" + "-".join(nof) + ".png", p):
                img = Image.open(p).convert("RGBA")
        self._emoji[ch] = img
        return img

    def user_image(self, key):
        if not key or key not in self.user: return None
        if key in self._uimg: return self._uimg[key]
        try:
            img = Image.open(self.user[key]).convert("RGBA")
            img.thumbnail((1400, 1400))
        except Exception:
            img = None
        self._uimg[key] = img
        return img

    def prefetch(self, script: dict, geo, progress=None):
        flags, emojis = set(), set()
        for s in script["scenes"]:
            for e in s["elements"]:
                if e["type"] in ("invention", "country"):
                    ft = geo.find(e.get("country") or e.get("name") or "")
                    if ft and (e["type"] == "invention" or e.get("style") == "flag"): flags.add(ft.iso2)
                if e["type"] in ("invention", "icon") and e.get("emoji") and not e.get("material"): emojis.add(e["emoji"])
        jobs = [lambda f=f: self.flag(f) for f in flags] + [lambda m=m: self.emoji(m) for m in emojis]
        with ThreadPoolExecutor(8) as ex:
            list(ex.map(lambda j: j(), jobs))
