from __future__ import annotations
import subprocess, sys
import imageio_ffmpeg


def ffmpeg_exe() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def popen_kwargs() -> dict:
    if sys.platform == "win32":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        return dict(startupinfo=si, creationflags=0x08000000)   # no console flash in the windowed app
    return {}


def run_ffmpeg(args: list[str]) -> None:
    p = subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error"] + [str(a) for a in args], stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, **popen_kwargs())
    if p.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + p.stderr.decode("utf8", "ignore")[-600:])


def ease_out_cubic(x): x = min(max(x, 0.0), 1.0); return 1 - (1 - x) ** 3
def ease_in_out(x): x = min(max(x, 0.0), 1.0); return 4 * x ** 3 if x < .5 else 1 - (-2 * x + 2) ** 3 / 2
def ease_out_back(x):
    x = min(max(x, 0.0), 1.0); c1 = 1.70158; c3 = c1 + 1
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2
def clamp01(x): return min(max(x, 0.0), 1.0)
