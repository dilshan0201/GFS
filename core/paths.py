"""Paths and persistent settings."""
from __future__ import annotations
import json, os, sys
from pathlib import Path

APP = "GeoFactStudio"


def resource(rel: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    return base / rel


def user_dir() -> Path:
    root = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    p = Path(root) / APP
    p.mkdir(parents=True, exist_ok=True)
    return p


def cache_dir(sub: str = "") -> Path:
    p = user_dir() / "cache" / sub
    p.mkdir(parents=True, exist_ok=True)
    return p


def log_dir() -> Path:
    p = user_dir() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


DEFAULTS = {
    "gemini_key": "", "groq_key": "", "openrouter_key": "",
    "gemini_model": "gemini-2.0-flash",
    "groq_model": "llama-3.3-70b-versatile",
    "openrouter_model": "meta-llama/llama-3.3-70b-instruct:free",
    "use_pollinations": True,
    "imagery": "nasa",                 # nasa | esri | vector
    "output_dir": str(Path.home() / "Videos" / APP),
    "voice": "Andrew (US male)", "voice_speed": "Normal",
    "ratio": "9:16", "quality": "1080p", "fps": 30,
    "sub_on": True, "sub_font": "Poppins", "sub_size": 60, "sub_color": "White",
    "sub_style": "Shadow", "sub_pos": "Lower",
    "video_type": "general", "duration": 45,
}


def load_settings() -> dict:
    f = user_dir() / "settings.json"
    d = dict(DEFAULTS)
    try:
        d.update(json.loads(f.read_text(encoding="utf8")))
    except Exception:
        pass
    return d


def save_settings(d: dict) -> None:
    (user_dir() / "settings.json").write_text(json.dumps(d, indent=2), encoding="utf8")
