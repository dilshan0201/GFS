"""Free neural voices via edge-tts, with word timings for subtitles."""
from __future__ import annotations
import asyncio, os, re, time, wave
import numpy as np
from .util import run_ffmpeg

SR = 44100


async def _synth_async(text, voice, rate, mp3):
    import edge_tts
    try:
        comm = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
    except TypeError:                       # older edge-tts versions always send word boundaries
        comm = edge_tts.Communicate(text, voice, rate=rate)
    words = []
    with open(mp3, "wb") as f:
        async for ch in comm.stream():
            if ch["type"] == "audio":
                f.write(ch["data"])
            elif ch["type"] == "WordBoundary":
                words.append((ch["text"], ch["offset"] / 1e7, (ch["offset"] + ch["duration"]) / 1e7))
    return words


def wav_duration(path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


def estimate_words(tokens, dur):
    wts = [len(t) + 2 for t in tokens]
    tot = sum(wts)
    out, c = [], 0.0
    for t, wt in zip(tokens, wts):
        d = dur * 0.96 * wt / tot
        out.append((t, c, c + d))
        c += d
    return out


def align_words(text, boundaries, dur):
    """Original words (with punctuation) mapped onto the engine's word timings."""
    tokens = text.split()
    if not boundaries: return estimate_words(tokens, dur)
    nb, nt = len(boundaries), len(tokens)
    out = []
    for i, tk in enumerate(tokens):
        j = i if nb == nt else min(nb - 1, int(round(i * (nb - 1) / max(nt - 1, 1))))
        s = boundaries[j][1]
        e = boundaries[min(nb - 1, j + 1)][1] if (nb != nt and j + 1 < nb) else boundaries[j][2]
        out.append((tk, s, max(e, s + 0.12)))
    return out


def synth(text: str, voice: str, rate: str, out_wav, tmp) -> tuple[float, list]:
    last = None
    mp3 = os.path.join(str(tmp), "v.mp3")
    for attempt in range(4):
        try:
            b = asyncio.run(_synth_async(text, voice, rate, mp3))
            if os.path.getsize(mp3) < 1000: raise RuntimeError("empty audio")
            run_ffmpeg(["-i", mp3, "-ar", SR, "-ac", 1, str(out_wav)])
            dur = wav_duration(out_wav)
            return dur, align_words(text, b, dur)
        except Exception as ex:
            last = ex
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"The voice service did not respond ({last}). Check your internet connection and try again.")


def synth_fake(text: str, voice: str, rate: str, out_wav, tmp) -> tuple[float, list]:
    """Offline stand-in (silence) used by the self-test only."""
    n = len(text.split())
    dur = max(1.2, n * 0.38)
    with wave.open(str(out_wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        t = np.arange(int(dur * SR)) / SR
        w.writeframes((np.sin(2 * np.pi * 220 * t) * 800).astype(np.int16).tobytes())
    return dur, estimate_words(text.split(), dur)


def read_wav(path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16)


def write_wav(path, samples: np.ndarray):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(samples.astype(np.int16).tobytes())


def make_chunks(words, max_words=4, max_chars=24):
    """Group timed words into short subtitle chunks -> [(text, start, end)]"""
    chunks, cur = [], []
    for w in words:
        cur.append(w)
        txt = " ".join(x[0] for x in cur)
        if len(cur) >= max_words or len(txt) >= max_chars or re.search(r"[.!?;:,]$", w[0]):
            chunks.append((txt, cur[0][1], cur[-1][2]))
            cur = []
    if cur: chunks.append((" ".join(x[0] for x in cur), cur[0][1], cur[-1][2]))
    return chunks
