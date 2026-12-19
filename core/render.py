"""Turns an approved script into the finished video."""
from __future__ import annotations
import bisect, json, math, os, shutil, subprocess, tempfile, time, traceback
from pathlib import Path
import cv2
import numpy as np
import requests
from .assets import Assets
from .earth import Camera, GlobeRenderer, MercProj, TileStore
from .geo import Geo, merc_deg, inv_merc_deg
from .overlays import Painter, Subtitler
from .paths import cache_dir
from .schema import RATIOS, QUALITY, SPEEDS, VOICES
from . import tts
from .util import ease_in_out, clamp01, ffmpeg_exe, popen_kwargs, run_ffmpeg

TYPE_RANK = {"country": 0, "parallel": 1, "route": 2, "distance": 3, "image": 4, "icon": 5, "pin": 6, "label": 7, "invention": 8}


class Cancelled(Exception):
    pass


def frame_size(ratio, quality, short=None):
    a, b = RATIOS[ratio]
    s = short or QUALITY[quality]
    if a == b: w = h = s
    elif a < b: w, h = s, int(round(s * b / a))
    else: h, w = s, int(round(s * a / b))
    return w - w % 2, h - h % 2


def geocode(place: str):
    cf = cache_dir("geo") / "places.json"
    db = {}
    try: db = json.loads(cf.read_text(encoding="utf8"))
    except Exception: pass
    if place in db: return db[place]
    try:
        r = requests.get("https://nominatim.openstreetmap.org/search", params={"q": place, "format": "json", "limit": 1},
                         headers={"User-Agent": "GeoFactStudio/1.0"}, timeout=15)
        j = r.json()
        if j:
            db[place] = [float(j[0]["lat"]), float(j[0]["lon"])]
            cf.write_text(json.dumps(db), encoding="utf8")
            time.sleep(1.0)
            return db[place]
    except Exception:
        pass
    return None


class Renderer:
    def __init__(self, script, opts, progress=lambda *a: None, cancel=None):
        self.script, self.o, self.progress, self.cancel = script, opts, progress, cancel
        self.geo = Geo()
        self.w, self.h = frame_size(opts["ratio"], opts["quality"], opts.get("short_side"))
        self.fps = int(opts.get("fps", 30))
        self.fake = bool(opts.get("fake"))
        self.store = TileStore(opts.get("imagery", "nasa"), self.geo, offline=self.fake or opts.get("offline", False))
        self.assets = Assets(opts.get("user_images"), offline=self.fake or opts.get("offline", False))
        self.painter = Painter(self.w, self.h, self.geo, self.assets)
        self.warnings = []

    def check(self):
        if self.cancel is not None and self.cancel.is_set(): raise Cancelled()

    # ------------------------------------------------------------------------------------------------------ prepare
    def prepare_elements(self):
        scenes = self.script["scenes"][: (1 if self.o.get("preview") else None)]
        total = sum(len(s["elements"]) for s in scenes) or 1
        n = 0
        for s in scenes:
            keep = []
            for e in s["elements"]:
                n += 1
                self.check()
                if not self.fake: self.progress("places", 0.03 * n / total, "Finding places on the map…")
                if e["type"] in ("pin", "label", "icon") and e.get("lat") is None and e.get("place"):
                    g = geocode(e["place"]) if not self.fake else None
                    if g: e["lat"], e["lon"] = g
                    else: continue
                if e["type"] == "route" and len(e.get("points") or []) < 2:
                    pts = [geocode(p) for p in e.get("places", [])] if not self.fake else []
                    if sum(1 for p in pts if p) < 2: continue
                    e["points"] = [p for p in pts if p]
                if e["type"] == "distance" and not (e.get("a") and e.get("b")):
                    a, b = geocode(e.get("place_a") or ""), geocode(e.get("place_b") or "")
                    if not (a and b): continue
                    e["a"], e["b"] = a, b
                keep.append(e)
            s["elements"] = keep
            for e in list(keep):                            # every invention scene also lights up its country
                if e["type"] == "invention" and not any(x["type"] == "country" and self.geo.find(x["name"]) is self.geo.find(e["country"]) for x in keep):
                    keep.insert(0, {"type": "country", "name": e["country"], "style": "flag", "at": 0.02, "persist": False, "color": None})
        return scenes

    # ------------------------------------------------------------------------------------------------------ voice
    def build_voice(self, scenes, tmp):
        voice = VOICES[self.o["voice"]]
        base = int(SPEEDS[self.o.get("speed", "Normal")].replace("%", ""))
        fn = tts.synth_fake if self.fake else tts.synth
        target = float(self.o.get("target") or 0)

        def run(extra):
            rate = f"{base + extra:+d}%"
            res = []
            for i, s in enumerate(scenes):
                self.check()
                self.progress("voice", 0.03 + 0.15 * i / len(scenes), f"Recording voice {i + 1}/{len(scenes)}…")
                wav = os.path.join(tmp, f"s{i}_{extra}.wav")
                d, w = fn(s["text"], voice, rate, wav, tmp)
                res.append((wav, d, w))
            return res

        def layout(res):
            cur, out = 0.0, []
            for i, (wav, d, w) in enumerate(res):
                delay = 0.45 if i == 0 else 0.15
                tail = 1.1 if i == len(res) - 1 else 0.30
                dur = max(2.2, delay + d + tail)
                out.append(dict(start=cur, dur=dur, vstart=cur + delay, vdur=d, wav=wav,
                                words=[(t, cur + delay + a, cur + delay + b) for t, a, b in w]))
                cur += dur
            return out, cur

        res = run(0)
        tl, total = layout(res)
        if target and total > target:
            pads = total - sum(r[1] for r in res)
            avail = max(target - pads, 3.0)
            extra = min(30, int(math.ceil((sum(r[1] for r in res) / avail - 1) * 100)) + 1)
            if extra > 0:
                res = run(extra)
                tl, total = layout(res)
            if total > target + 0.5:
                self.warnings.append(f"Video is {total:.0f}s, longer than the {target:.0f}s target. Shorten the script for an exact fit.")
        # narration track
        buf = np.zeros(int((total + 1) * tts.SR), np.int16)
        for s in tl:
            a = tts.read_wav(s["wav"])
            i0 = int(s["vstart"] * tts.SR)
            buf[i0:i0 + len(a)] = a[: len(buf) - i0]
        narr = os.path.join(tmp, "narration.wav")
        tts.write_wav(narr, buf)
        return tl, total, narr

    # ------------------------------------------------------------------------------------------------------ cameras
    def targets(self, scenes):
        out, prev = [], Camera(20, 0, 150)
        inv = self.script.get("type") == "inventions"
        for s in scenes:
            c = s["camera"]
            cam = None
            margin = 2.0 if inv else 1.5
            if s["mode"] == "globe":
                bb = self.geo.focus_bbox(c["focus"]) if c.get("focus") else None
                if bb: cam = Camera((bb[1] + bb[3]) / 2, (bb[0] + bb[2]) / 2, 100)
                elif c.get("lat") is not None and c.get("lon") is not None: cam = Camera(c["lat"], c["lon"], 100)
                else: cam = Camera(20, prev.lon, 100)
            elif c.get("focus"):
                bb = self.geo.focus_bbox(c["focus"])
                if bb: cam = Camera(*Geo.fit(bb, self.w, self.h, margin))
            if cam is None and c.get("lat") is not None and c.get("lon") is not None:
                cam = Camera(c["lat"], c["lon"], c.get("span") or 60)
            if cam is None:
                cam = self._auto(s, margin) or prev.copy()
            cam.lat = float(np.clip(cam.lat, -78, 78)); cam.span = float(np.clip(cam.span, 0.4, 330))
            out.append(cam)
            prev = cam
        return out

    def _auto(self, s, margin):
        xs, ys = [], []
        for e in s["elements"]:
            if e["type"] == "route":
                for p in e.get("points") or []: ys.append(p[0]); xs.append(p[1])
            elif e["type"] == "distance" and e.get("a"):
                for p in (e["a"], e["b"]): ys.append(p[0]); xs.append(p[1])
            elif e["type"] in ("pin", "label", "icon") and e.get("lat") is not None:
                ys.append(e["lat"]); xs.append(e["lon"])
            elif e["type"] in ("country", "invention"):
                ft = self.geo.find(e.get("name") or e.get("country") or "")
                if ft:
                    b = Geo.main_bbox(ft); xs += [b[0], b[2]]; ys += [b[1], b[3]]
        if not xs: return None
        return Camera(*Geo.fit((min(xs), min(ys), max(xs), max(ys)), self.w, self.h, margin))

    def cam_at(self, i, t):
        B, dur = self.targets_[i], self.S[i]["dur"]
        mode = self.scenes_[i]["mode"]
        if mode == "globe":
            u = clamp01(t / dur)
            return Camera(B.lat * 0.8, B.lon - 14 + 26 * u, 100)
        push = lambda c, u: Camera(c.lat, c.lon, c.span * (1 - 0.07 * u))
        if i == 0 or self.scenes_[i - 1]["mode"] == "globe":
            return push(B, clamp01(t / dur))
        move = min(1.7, 0.5 * dur)
        if t >= move: return push(B, ease_in_out((t - move) / max(dur - move, 0.1)))
        A = push(self.targets_[i - 1], 1.0)
        u = ease_in_out(t / move)
        dl = ((B.lon - A.lon + 180) % 360) - 180
        lon = A.lon + dl * u
        my = float(merc_deg(A.lat)) * (1 - u) + float(merc_deg(B.lat)) * u
        ls = math.log(A.span) * (1 - u) + math.log(B.span) * u
        dist = math.hypot(dl, B.lat - A.lat) / max(A.span, B.span, 1e-6)
        bump = min(1.25, 0.45 * math.log2(1 + dist * 1.5))
        return Camera(float(inv_merc_deg(my)), lon, math.exp(ls) * 2 ** (bump * math.sin(math.pi * u)))

    # ------------------------------------------------------------------------------------------------------ frames
    def items_for(self, i):
        items = []
        for j in range(i):                                    # persistent elements from earlier scenes
            for e in self.scenes_[j]["elements"]:
                if e.get("persist"): items.append({"e": e, "t0": 0, "persisted": True})
        dur = self.S[i]["dur"]
        k = 0
        for e in self.scenes_[i]["elements"]:
            t0 = e["at"] * dur if e.get("at") is not None else min(0.45 + 0.6 * k, 0.7 * dur)
            if e.get("at") is None: k += 1
            items.append({"e": e, "t0": t0, "persisted": False})
        items.sort(key=lambda it: (TYPE_RANK.get(it["e"]["type"], 5), it["t0"]))
        return items

    def compose(self, i, t):
        sc = self.scenes_[i]
        cam = self.cam_at(i, t)
        if sc["mode"] == "globe":
            bg = self.globe.render(cam.lat, cam.lon)
            proj = self.globe.proj(cam.lat, cam.lon)
        else:
            bg = self.store.render(cam, self.w, self.h)
            proj = MercProj(cam, self.w, self.h)
        bg = self.painter.grade(bg)
        return self.painter.draw(bg, proj, self.items_[i], t)

    def frame(self, f):
        t = f / self.fps
        i = max(0, bisect.bisect_right(self.starts, t) - 1)
        lt = t - self.S[i]["start"]
        fr = self.compose(i, lt)
        if i > 0 and lt < 0.5 and self.scenes_[i]["mode"] != self.scenes_[i - 1]["mode"]:
            prev = self.compose(i - 1, self.S[i - 1]["dur"])
            a = clamp01(lt / 0.5)
            fr = cv2.addWeighted(fr, a, prev, 1 - a, 0)
        if self.o.get("sub_on", True):
            k = bisect.bisect_right(self.chunk_starts, t) - 1
            if k >= 0:
                txt, s, e = self.chunks[k]
                nxt = self.chunks[k + 1][1] if k + 1 < len(self.chunks) else 1e9
                if t <= max(e + 0.25, 0) or t < nxt - 0.001 and t - e < 0.45:
                    self.subs.draw(fr, txt, clamp01((t - s) / 0.10 + 0.25))
        if self.store.attribution:
            sp = self.painter.text_sprite(self.store.attribution, "Roboto", 20 * self.painter.u, (255, 255, 255), shadow=True)
            from .overlays import blit
            blit(fr, sp, 6, self.h - sp.shape[0] - 4, 0.7)
        return fr

    # ------------------------------------------------------------------------------------------------------ run
    def run(self):
        tmp = tempfile.mkdtemp(prefix="gfs_")
        try:
            return self._run(tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _run(self, tmp):
        o = self.o
        scenes = self.prepare_elements()
        self.scenes_ = scenes
        self.S, total, narr = self.build_voice(scenes, tmp)
        self.starts = [s["start"] for s in self.S]
        self.targets_ = self.targets(scenes)
        self.items_ = [self.items_for(i) for i in range(len(scenes))]
        self.chunks = []
        for s in self.S: self.chunks += tts.make_chunks(s["words"])
        self.chunk_starts = [c[1] for c in self.chunks]
        self.subs = Subtitler(self.painter, o.get("sub_font", "Poppins"), o.get("sub_size", 56), o.get("sub_color", "White"),
                              o.get("sub_style", "Shadow"), o.get("sub_pos", "Lower"))
        self.globe = None
        if any(s["mode"] == "globe" for s in scenes): self.globe = GlobeRenderer(self.store, self.w, self.h)

        # imagery + assets
        need = set()
        for i, s in enumerate(scenes):
            dur = self.S[i]["dur"]
            if s["mode"] == "globe": need |= self.store.mosaic_tiles(4); continue
            for t in list(np.arange(0, dur, 0.25)) + [dur]:
                need |= self.store.tiles_for(self.cam_at(i, float(t)), self.w, self.h)
        self.progress("tiles", 0.18, f"Downloading earth imagery ({len(need)} tiles, cached for next time)…")
        ok, bad = self.store.prefetch(need, lambda d, n: self.progress("tiles", 0.18 + 0.12 * d / n, f"Earth imagery {d}/{n}"), self.cancel)
        if bad and ok == 0 and not self.fake and self.store.source != "vector":
            self.warnings.append("Could not download satellite imagery (no internet?). Used the built-in simple map instead.")
        elif bad:
            self.warnings.append(f"{bad} imagery tiles were missing and replaced with the simple map.")
        self.progress("assets", 0.30, "Loading flags and icons…")
        self.assets.prefetch({"scenes": scenes}, self.geo)

        # frames -> ffmpeg
        nframes = int(math.ceil(total * self.fps))
        vtmp = os.path.join(tmp, "video.mp4")
        errf = open(os.path.join(tmp, "ff.log"), "wb")
        cmd = [ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{self.w}x{self.h}",
               "-r", str(self.fps), "-i", "-", "-an", "-c:v", "libx264", "-preset", "faster", "-crf", "18",
               "-pix_fmt", "yuv420p", "-movflags", "+faststart", vtmp]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=errf, **popen_kwargs())
        t0 = time.time()
        try:
            for f in range(nframes):
                if f % 6 == 0: self.check()
                proc.stdin.write(np.ascontiguousarray(self.frame(f)).tobytes())
                if f % 10 == 0:
                    el = time.time() - t0
                    eta = el / (f + 1) * (nframes - f - 1)
                    self.progress("frames", 0.30 + 0.65 * f / nframes, f"Rendering frame {f}/{nframes}  (about {int(eta // 60)}m {int(eta % 60)}s left)")
            proc.stdin.close()
            proc.wait()
        except BrokenPipeError:
            errf.flush()
            raise RuntimeError("Video encoder stopped: " + open(os.path.join(tmp, "ff.log"), errors="ignore").read()[-400:])
        except BaseException:
            try: proc.kill()
            except Exception: pass
            raise
        if proc.returncode != 0: raise RuntimeError("Video encoder failed: " + open(os.path.join(tmp, "ff.log"), errors="ignore").read()[-400:])

        # mux audio (+ optional music)
        self.progress("mux", 0.96, "Adding voice and music…")
        out = Path(o["out_path"])
        out.parent.mkdir(parents=True, exist_ok=True)
        args = ["-i", vtmp, "-i", narr]
        music = o.get("music")
        if music and os.path.exists(music):
            args += ["-stream_loop", "-1", "-i", music, "-filter_complex",
                     f"[2:a]volume=0.13,afade=t=out:st={max(total - 1.5, 0):.2f}:d=1.5[m];[1:a][m]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]",
                     "-map", "0:v", "-map", "[a]"]
        else:
            args += ["-map", "0:v", "-map", "1:a"]
        args += ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", str(out)]
        run_ffmpeg(args)
        self.write_srt(out.with_suffix(".srt"))
        self.progress("done", 1.0, "Finished")
        return str(out), total

    def write_srt(self, path):
        def ts(x):
            h, r = divmod(x, 3600); m, s = divmod(r, 60)
            return f"{int(h):02d}:{int(m):02d}:{int(s):02d},{int((s % 1) * 1000):03d}"
        lines = []
        for k, (t, s, e) in enumerate(self.chunks, 1):
            lines.append(f"{k}\n{ts(s)} --> {ts(e)}\n{t}\n")
        Path(path).write_text("\n".join(lines), encoding="utf8")
