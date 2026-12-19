"""Desktop interface (customtkinter): Script -> Materials -> Video -> Settings."""
from __future__ import annotations
import copy, os, queue, re, subprocess, sys, threading, traceback, logging
import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk
from . import ai
from .paths import load_settings, save_settings, log_dir, cache_dir
from .schema import FONTS, VOICES, SPEEDS, SUB_COLORS, VIDEO_TYPES, scene_summary

RATIO_LABELS = {"9:16": "9:16  Shorts / Reels / TikTok", "16:9": "16:9  YouTube widescreen",
                "1:1": "1:1  Square", "4:5": "4:5  Instagram feed"}
TYPE_LABELS = {"inventions": "Inventions by country", "general": "World facts, routes & maps"}
log = logging.getLogger("gfs")


def open_path(p):
    try:
        if sys.platform == "win32": os.startfile(p)
        elif sys.platform == "darwin": subprocess.Popen(["open", p])
        else: subprocess.Popen(["xdg-open", p])
    except Exception:
        pass


def slug(s): return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")[:50] or "video"


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.title("Geo Fact Studio – animated world fact videos")
        self.geometry("1120x780")
        self.minsize(980, 700)
        self.s = load_settings()
        self.script = None
        self.q = queue.Queue()
        self.user_images, self.music = {}, None
        self.cancel = threading.Event()
        self.busy = False
        self.scene_rows = []
        self.last_video = None
        self.tabs = ctk.CTkTabview(self)
        self.tabs.pack(fill="both", expand=True, padx=12, pady=12)
        self.T = {n: self.tabs.add(n) for n in ("1 · Script", "2 · Materials", "3 · Video", "Settings")}
        self._tab_script(); self._tab_materials(); self._tab_video(); self._tab_settings()
        self.after(120, self._poll)
        self.protocol("WM_DELETE_WINDOW", self._close)

    # ------------------------------------------------------------------------------------------- plumbing
    def _close(self):
        self.cancel.set(); self.destroy()

    def post(self, *m): self.q.put(m)

    def _poll(self):
        try:
            while True:
                m = self.q.get_nowait()
                getattr(self, "_on_" + m[0])(*m[1:])
        except queue.Empty:
            pass
        self.after(120, self._poll)

    def bg(self, fn):
        def run():
            try: fn()
            except Exception as ex:
                log.error(traceback.format_exc())
                self.post("error", str(ex))
        threading.Thread(target=run, daemon=True).start()

    def _on_error(self, msg):
        self.busy = False
        self.gen_btn.configure(state="normal"); self.render_btn.configure(state="normal"); self.preview_btn.configure(state="normal")
        self.status.configure(text="")
        self.vstatus.configure(text="Stopped.")
        if "Cancelled" not in msg and msg: messagebox.showerror("Something went wrong", msg[:1200] + f"\n\nDetails are saved in:\n{log_dir()}")

    def _on_status(self, msg): self.status.configure(text=msg)
    def _on_vstatus(self, f, msg):
        self.bar.set(f); self.vstatus.configure(text=msg)

    # ------------------------------------------------------------------------------------------- tab 1
    def _tab_script(self):
        t = self.T["1 · Script"]
        top = ctk.CTkFrame(t); top.pack(fill="x", padx=6, pady=(4, 6))
        ctk.CTkLabel(top, text="What is the video about?", font=ctk.CTkFont(size=15, weight="bold")).grid(row=0, column=0, sticky="w", padx=10, pady=(8, 0))
        self.topic = ctk.CTkTextbox(top, height=64, wrap="word")
        self.topic.grid(row=1, column=0, columnspan=4, sticky="ew", padx=10, pady=4)
        self.topic.insert("1.0", "How could you walk to every country in the world?")
        top.columnconfigure(0, weight=1)
        r = ctk.CTkFrame(top, fg_color="transparent"); r.grid(row=2, column=0, columnspan=4, sticky="ew", padx=6, pady=(2, 8))
        ctk.CTkLabel(r, text="Video type").pack(side="left", padx=(6, 4))
        self.vtype = ctk.CTkOptionMenu(r, values=list(TYPE_LABELS.values()), width=230)
        self.vtype.set(TYPE_LABELS.get(self.s["video_type"], TYPE_LABELS["general"])); self.vtype.pack(side="left")
        self.dur_lbl = ctk.CTkLabel(r, text="")
        self.dur_lbl.pack(side="left", padx=(22, 6))
        self.dur = ctk.CTkSlider(r, from_=15, to=100, number_of_steps=17, width=260, command=self._dur_changed)
        self.dur.set(self.s["duration"]); self.dur.pack(side="left")
        self._dur_changed(self.s["duration"])
        self.gen_btn = ctk.CTkButton(r, text="✨  Write script", width=170, command=self.generate)
        self.gen_btn.pack(side="right", padx=6)
        self.status = ctk.CTkLabel(t, text="", anchor="w"); self.status.pack(fill="x", padx=14)
        self.scene_frame = ctk.CTkScrollableFrame(t, label_text="Script – edit any line, delete scenes you don't want, then approve")
        self.scene_frame.pack(fill="both", expand=True, padx=6, pady=4)
        bot = ctk.CTkFrame(t, fg_color="transparent"); bot.pack(fill="x", padx=6, pady=(2, 4))
        self.est = ctk.CTkLabel(bot, text="No script yet."); self.est.pack(side="left", padx=8)
        ctk.CTkButton(bot, text="Approve script  ▶", width=190, fg_color="#1f8f4e", hover_color="#176f3c", command=self.approve).pack(side="right", padx=6)
        ctk.CTkButton(bot, text="+ Add scene", width=120, fg_color="gray30", command=lambda: self._add_scene_row(None)).pack(side="right", padx=6)

    def _dur_changed(self, v):
        v = int(round(float(v) / 5) * 5)
        self.dur_lbl.configure(text=f"Length: {v} s"); self._dur_val = v

    def _vtype_key(self):
        return next(k for k, v in TYPE_LABELS.items() if v == self.vtype.get())

    def generate(self):
        topic = self.topic.get("1.0", "end").strip()
        if not topic: return messagebox.showinfo("Topic needed", "Type what the video is about first.")
        if self.busy: return
        self.busy = True
        self.gen_btn.configure(state="disabled")
        vt, secs = self._vtype_key(), self._dur_val
        self.s.update(video_type=vt, duration=secs); save_settings(self.s)

        def work():
            sc = ai.generate_script(topic, secs, vt, self.s, lambda m: self.post("status", m))
            self.post("script", sc)
        self.bg(work)

    def _on_script(self, sc):
        self.busy = False
        self.gen_btn.configure(state="normal")
        self.script = sc
        self.status.configure(text=f"Script written by {sc.get('provider', 'AI')}. Edit it if you like, then press Approve.")
        for _, f, _ in self.scene_rows: f.destroy()
        self.scene_rows = []
        for s in sc["scenes"]: self._add_scene_row(s)
        self._update_est()

    def _add_scene_row(self, scene):
        if scene is None:
            scene = {"text": "", "mode": "map", "camera": {"focus": None, "lat": None, "lon": None, "span": None}, "elements": []}
        f = ctk.CTkFrame(self.scene_frame); f.pack(fill="x", padx=4, pady=4)
        n = len(self.scene_rows) + 1
        head = ctk.CTkLabel(f, text=f"Scene {n}   •   {scene_summary(scene)}", anchor="w", text_color="#8fb8ff")
        head.pack(fill="x", padx=10, pady=(6, 0))
        tb = ctk.CTkTextbox(f, height=58, wrap="word"); tb.pack(side="left", fill="x", expand=True, padx=(10, 4), pady=6)
        tb.insert("1.0", scene["text"]); tb.bind("<KeyRelease>", lambda e: self._update_est())
        row = (scene, f, tb)
        ctk.CTkButton(f, text="🗑", width=36, fg_color="gray30", hover_color="#8a2a2a", command=lambda: self._del_scene(row)).pack(side="right", padx=8)
        self.scene_rows.append(row)

    def _del_scene(self, row):
        row[1].destroy(); self.scene_rows.remove(row); self._update_est()

    def _update_est(self):
        texts = [tb.get("1.0", "end").strip() for _, _, tb in self.scene_rows if tb.get("1.0", "end").strip()]
        est = ai.estimate_seconds(texts)
        tgt = self._dur_val
        col = "#e5534b" if est > tgt + 2 else "#9aa0a6"
        self.est.configure(text=f"{len(texts)} scenes · about {est:.0f} s of speech (target {tgt} s)" + ("  – a bit long, the voice will be sped up slightly" if est > tgt + 2 else ""), text_color=col)

    def approve(self):
        if not self.script or not self.scene_rows: return messagebox.showinfo("No script", "Write a script first.")
        scenes = []
        for sc, _, tb in self.scene_rows:
            t = " ".join(tb.get("1.0", "end").split())
            if t:
                sc = copy.deepcopy(sc); sc["text"] = t; scenes.append(sc)
        if not scenes: return
        self.script = {**self.script, "scenes": scenes}
        self._fill_materials()
        self.tabs.set("2 · Materials")

    # ------------------------------------------------------------------------------------------- tab 2
    def _tab_materials(self):
        t = self.T["2 · Materials"]
        ctk.CTkLabel(t, text="Materials for this video", font=ctk.CTkFont(size=16, weight="bold")).pack(anchor="w", padx=14, pady=(10, 0))
        ctk.CTkLabel(t, text="Flags, maps, emoji icons and the voice are made automatically. Upload only what you want to add.", text_color="#9aa0a6").pack(anchor="w", padx=14)
        self.mat_frame = ctk.CTkScrollableFrame(t); self.mat_frame.pack(fill="both", expand=True, padx=8, pady=8)
        ctk.CTkButton(t, text="Continue to video  ▶", width=210, fg_color="#1f8f4e", hover_color="#176f3c",
                      command=lambda: self.tabs.set("3 · Video")).pack(anchor="e", padx=14, pady=(0, 10))
        self._fill_materials()

    def _fill_materials(self):
        for w in self.mat_frame.winfo_children(): w.destroy()
        mats = (self.script or {}).get("materials", [])
        if not self.script:
            ctk.CTkLabel(self.mat_frame, text="Approve a script first.").pack(pady=20)
        elif not mats:
            ctk.CTkLabel(self.mat_frame, text="✅  This video needs no uploads.", font=ctk.CTkFont(size=15)).pack(anchor="w", padx=10, pady=10)
        for m in mats:
            row = ctk.CTkFrame(self.mat_frame); row.pack(fill="x", padx=4, pady=4)
            ctk.CTkLabel(row, text=m["label"] + ("   (optional)" if m["optional"] else "   (needed)"), anchor="w").pack(side="left", padx=10, pady=10)
            st = ctk.CTkLabel(row, text="✓ " + os.path.basename(self.user_images[m["key"]]) if m["key"] in self.user_images else "not uploaded", text_color="#9aa0a6")
            ctk.CTkButton(row, text="Upload image…", width=130, command=lambda k=m["key"], s=st: self._pick_image(k, s)).pack(side="right", padx=10)
            st.pack(side="right", padx=8)
        box = ctk.CTkFrame(self.mat_frame); box.pack(fill="x", padx=4, pady=(14, 4))
        ctk.CTkLabel(box, text="Background music (optional)", anchor="w").pack(side="left", padx=10, pady=10)
        self.music_lbl = ctk.CTkLabel(box, text=os.path.basename(self.music) if self.music else "none", text_color="#9aa0a6")
        ctk.CTkButton(box, text="Choose…", width=100, command=self._pick_music).pack(side="right", padx=10)
        ctk.CTkButton(box, text="Remove", width=80, fg_color="gray30", command=self._clear_music).pack(side="right")
        self.music_lbl.pack(side="right", padx=8)

    def _pick_image(self, key, lbl):
        p = filedialog.askopenfilename(filetypes=[("Images", "*.png *.jpg *.jpeg *.webp")])
        if p: self.user_images[key] = p; lbl.configure(text="✓ " + os.path.basename(p))

    def _pick_music(self):
        p = filedialog.askopenfilename(filetypes=[("Audio", "*.mp3 *.wav *.m4a *.ogg")])
        if p: self.music = p; self.music_lbl.configure(text=os.path.basename(p))

    def _clear_music(self): self.music = None; self.music_lbl.configure(text="none")

    # ------------------------------------------------------------------------------------------- tab 3
    def _tab_video(self):
        t = self.T["3 · Video"]
        g = ctk.CTkFrame(t); g.pack(fill="x", padx=6, pady=6)
        def menu(r, c, label, values, init, w=210):
            ctk.CTkLabel(g, text=label).grid(row=r, column=c * 2, sticky="e", padx=(12, 6), pady=6)
            m = ctk.CTkOptionMenu(g, values=values, width=w); m.set(init); m.grid(row=r, column=c * 2 + 1, sticky="w", pady=6); return m
        self.m_ratio = menu(0, 0, "Shape", list(RATIO_LABELS.values()), RATIO_LABELS[self.s["ratio"]], 240)
        self.m_quality = menu(0, 1, "Quality", ["1080p", "2K"], self.s["quality"], 120)
        self.m_fps = menu(0, 2, "Frames/s", ["30", "24"], str(self.s["fps"]), 90)
        self.m_voice = menu(1, 0, "Voice", list(VOICES.keys()), self.s["voice"], 240)
        self.m_speed = menu(1, 1, "Speed", list(SPEEDS.keys()), self.s["voice_speed"], 120)
        ctk.CTkButton(g, text="▶ Hear voice", width=90, fg_color="gray30", command=self.voice_sample).grid(row=1, column=5, padx=6)
        self.sub_on = ctk.CTkSwitch(g, text="Subtitles"); self.sub_on.grid(row=2, column=0, padx=12, pady=6, sticky="w")
        if self.s["sub_on"]: self.sub_on.select()
        self.m_font = menu(2, 1, "Font", list(FONTS.keys()), self.s["sub_font"], 130)
        self.m_color = menu(2, 2, "Colour", list(SUB_COLORS.keys()), self.s["sub_color"], 90)
        self.m_substyle = menu(3, 0, "Style", ["Shadow", "Outline", "Box"], self.s["sub_style"], 240)
        self.m_subpos = menu(3, 1, "Position", ["Lower", "Middle", "Upper"], self.s["sub_pos"], 120)
        ctk.CTkLabel(g, text="Size").grid(row=3, column=4, sticky="e", padx=(12, 6))
        self.sub_size = ctk.CTkSlider(g, from_=30, to=110, width=150); self.sub_size.set(self.s["sub_size"]); self.sub_size.grid(row=3, column=5, sticky="w")
        o = ctk.CTkFrame(t); o.pack(fill="x", padx=6, pady=4)
        ctk.CTkLabel(o, text="Save to").pack(side="left", padx=(12, 6), pady=8)
        self.out_dir = ctk.CTkEntry(o, width=520); self.out_dir.insert(0, self.s["output_dir"]); self.out_dir.pack(side="left")
        ctk.CTkButton(o, text="Browse…", width=90, command=self._pick_out).pack(side="left", padx=6)
        b = ctk.CTkFrame(t, fg_color="transparent"); b.pack(fill="x", padx=6, pady=4)
        self.render_btn = ctk.CTkButton(b, text="🎬  Render video", width=200, height=40, fg_color="#1f8f4e", hover_color="#176f3c", command=lambda: self.render(False))
        self.render_btn.pack(side="left", padx=8)
        self.preview_btn = ctk.CTkButton(b, text="Quick preview (first scene)", width=210, height=40, fg_color="gray30", command=lambda: self.render(True))
        self.preview_btn.pack(side="left", padx=4)
        ctk.CTkButton(b, text="Stop", width=80, height=40, fg_color="#8a2a2a", hover_color="#6d2020", command=self.cancel.set).pack(side="left", padx=4)
        self.open_btn = ctk.CTkButton(b, text="Open video folder", width=150, height=40, fg_color="gray30", command=lambda: open_path(self.out_dir.get()))
        self.open_btn.pack(side="right", padx=8)
        self.bar = ctk.CTkProgressBar(t); self.bar.set(0); self.bar.pack(fill="x", padx=14, pady=(10, 2))
        self.vstatus = ctk.CTkLabel(t, text="Ready.", anchor="w"); self.vstatus.pack(fill="x", padx=14)
        self.logbox = ctk.CTkTextbox(t, height=170); self.logbox.pack(fill="both", expand=True, padx=8, pady=8)
        self.logbox.configure(state="disabled")

    def _pick_out(self):
        p = filedialog.askdirectory()
        if p: self.out_dir.delete(0, "end"); self.out_dir.insert(0, p)

    def _log(self, msg):
        self.logbox.configure(state="normal"); self.logbox.insert("end", msg + "\n"); self.logbox.see("end"); self.logbox.configure(state="disabled")

    def _collect(self):
        ratio = next(k for k, v in RATIO_LABELS.items() if v == self.m_ratio.get())
        o = dict(ratio=ratio, quality=self.m_quality.get(), fps=int(self.m_fps.get()), voice=self.m_voice.get(), speed=self.m_speed.get(),
                 sub_on=bool(self.sub_on.get()), sub_font=self.m_font.get(), sub_color=self.m_color.get(), sub_style=self.m_substyle.get(),
                 sub_pos=self.m_subpos.get(), sub_size=int(self.sub_size.get()))
        self.s.update(ratio=ratio, quality=o["quality"], fps=o["fps"], voice=o["voice"], voice_speed=o["speed"], sub_on=o["sub_on"], sub_font=o["sub_font"],
                      sub_color=o["sub_color"], sub_style=o["sub_style"], sub_pos=o["sub_pos"], sub_size=o["sub_size"], output_dir=self.out_dir.get())
        save_settings(self.s)
        return o

    def voice_sample(self):
        o = self._collect()
        def work():
            import tempfile
            from . import tts
            tmp = tempfile.mkdtemp(); wav = os.path.join(tmp, "sample.wav")
            tts.synth("Did you know that Canada has the longest coastline in the world?", VOICES[o["voice"]], SPEEDS[o["speed"]], wav, tmp)
            open_path(wav)
        self.bg(work)

    def render(self, preview):
        if self.busy: return
        if not self.script: return messagebox.showinfo("No script", "Write and approve a script first (tab 1).")
        o = self._collect()
        self.busy = True; self.cancel.clear()
        self.render_btn.configure(state="disabled"); self.preview_btn.configure(state="disabled")
        out_dir = self.out_dir.get()
        name = f"{slug(self.script['title'])}_{o['ratio'].replace(':', 'x')}_{o['quality']}"
        o.update(out_path=os.path.join(str(cache_dir('preview')) if preview else out_dir, name + (".preview" if preview else "") + ".mp4"),
                 imagery=self.s["imagery"], user_images=dict(self.user_images), music=self.music, target=self._dur_val, preview=preview)
        if preview: o.update(short_side=540, fps=24)
        script = copy.deepcopy(self.script)
        self._log("—" * 40); self._log(f"Rendering '{script['title']}' {o['ratio']} {o['quality'] if not preview else 'preview'}")

        def work():
            from .render import Renderer
            r = Renderer(script, o, lambda st, f, m: self.post("vstatus", f, m), self.cancel)
            path, total = r.run()
            self.post("rendered", path, total, r.warnings, preview)
        self.bg(work)

    def _on_rendered(self, path, total, warnings, preview):
        self.busy = False
        self.render_btn.configure(state="normal"); self.preview_btn.configure(state="normal")
        self._log(f"Done: {path}  ({total:.0f} s)")
        for w in warnings: self._log("⚠ " + w)
        self.vstatus.configure(text="Finished ✔  " + os.path.basename(path))
        self.last_video = path
        open_path(path)

    # ------------------------------------------------------------------------------------------- tab 4
    def _tab_settings(self):
        t = self.T["Settings"]
        f = ctk.CTkScrollableFrame(t); f.pack(fill="both", expand=True, padx=6, pady=6)
        ctk.CTkLabel(f, text="Free AI script writers (add one or more – the app moves on to the next when a daily limit is hit)",
                     font=ctk.CTkFont(size=14, weight="bold"), wraplength=900, justify="left").pack(anchor="w", padx=8, pady=(6, 4))
        self.keys = {}
        for k, label, hint in (("gemini_key", "Google Gemini key", "aistudio.google.com/apikey  (free, easiest)"),
                               ("groq_key", "Groq key", "console.groq.com/keys  (free, very fast)"),
                               ("openrouter_key", "OpenRouter key", "openrouter.ai/keys  (free models)")):
            r = ctk.CTkFrame(f); r.pack(fill="x", padx=6, pady=3)
            ctk.CTkLabel(r, text=label, width=150, anchor="w").pack(side="left", padx=8, pady=8)
            e = ctk.CTkEntry(r, width=420, show="•"); e.insert(0, self.s[k]); e.pack(side="left")
            ctk.CTkLabel(r, text=hint, text_color="#9aa0a6").pack(side="left", padx=10)
            self.keys[k] = e
        self.poll_sw = ctk.CTkSwitch(f, text="Also use Pollinations (no key needed, lower quality, last resort)")
        if self.s["use_pollinations"]: self.poll_sw.select()
        self.poll_sw.pack(anchor="w", padx=14, pady=8)
        r = ctk.CTkFrame(f); r.pack(fill="x", padx=6, pady=8)
        ctk.CTkLabel(r, text="Earth imagery", width=150, anchor="w").pack(side="left", padx=8, pady=8)
        self.img_menu = ctk.CTkOptionMenu(r, width=420, values=["NASA Blue Marble (free, safe for monetised videos)", "Esri World Imagery (sharper – check Esri terms for commercial use)", "Simple built-in map (offline)"])
        labels = {"nasa": "NASA Blue Marble (free, safe for monetised videos)",
                  "esri": "Esri World Imagery (sharper – check Esri terms for commercial use)",
                  "vector": "Simple built-in map (offline)"}
        self.img_menu.set(labels.get(self.s["imagery"], labels["nasa"]))
        self.img_menu.pack(side="left")
        b = ctk.CTkFrame(f, fg_color="transparent"); b.pack(fill="x", padx=6, pady=12)
        ctk.CTkButton(b, text="Save settings", width=150, command=self.save).pack(side="left", padx=8)
        ctk.CTkButton(b, text="Test AI connection", width=170, fg_color="gray30", command=self.test_ai).pack(side="left", padx=4)
        ctk.CTkButton(b, text="Open log folder", width=150, fg_color="gray30", command=lambda: open_path(str(log_dir()))).pack(side="left", padx=4)
        self.set_status = ctk.CTkLabel(f, text="", anchor="w", wraplength=900, justify="left"); self.set_status.pack(fill="x", padx=14)

    def save(self):
        for k, e in self.keys.items(): self.s[k] = e.get().strip()
        self.s["use_pollinations"] = bool(self.poll_sw.get())
        v = self.img_menu.get()
        self.s["imagery"] = "esri" if v.startswith("Esri") else "vector" if v.startswith("Simple") else "nasa"
        save_settings(self.s)
        self.set_status.configure(text="Saved ✔")

    def test_ai(self):
        self.save()
        self.set_status.configure(text="Testing…")
        def work():
            names = [n for n, _ in ai.providers(self.s)]
            if not names: self.post("sset", "No provider configured. Paste a key above."); return
            res = []
            for n, fn in ai.providers(self.s):
                try: fn("Reply with the JSON {\"ok\": true}", "Go"); res.append(f"{n}: working ✔")
                except Exception as ex: res.append(f"{n}: {str(ex)[:140]}")
            self.post("sset", "\n".join(res))
        self.bg(work)

    def _on_sset(self, m): self.set_status.configure(text=m)


def main():
    logging.basicConfig(filename=str(log_dir() / "app.log"), level=logging.INFO, format="%(asctime)s %(message)s")
    App().mainloop()
