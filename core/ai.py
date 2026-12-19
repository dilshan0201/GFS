"""Script writer: free AI providers tried in turn, so a daily limit on one just moves on to the next."""
from __future__ import annotations
import json, re
import requests
from .schema import sanitize_script, VERBS, WORDS_PER_SEC

SYSTEM = """You are the scriptwriter AND director of viral 'world fun fact' YouTube Shorts / Reels that use an animated satellite map of the Earth.
Return ONLY one JSON object, no markdown, no commentary.

QUALITY RULES
- Every fact must be real and verifiable. If something is disputed, say so briefly. Never invent numbers, dates or names.
- Conversational, curious, punchy narration that a voice actor can read aloud. Scene 1 is a strong hook (a question or a surprising claim). The last scene is a short closing line that makes people comment.
- Each scene is ONE sentence or two short ones, {minw}-{maxw} words, and the visuals must match what is being said at that moment.
- Use common English country names (e.g. "United States of America", "United Kingdom", "Japan").
- Coordinates are decimal degrees, latitude first. They must be accurate.

JSON SHAPE
{{"title": str,
  "scenes": [{{"text": str,                         // narration for this scene
              "mode": "map" | "globe",              // optional, "globe" = rotating 3D earth (great for the intro or the ending)
              "camera": {{"focus": ["Japan"]}}       // frames these countries automatically (preferred)
                        // OR {{"lat": num, "lon": num, "span": num}} where span = degrees of longitude visible across the screen width
                        // (200 = whole world, 80 = a continent, 25 = a large country, 8 = a small country, 2 = a city region)
              "elements": [ ... ]}}],
  "materials": [{{"key": "snake_case", "label": "what the user should upload", "optional": true}}]}}

ELEMENTS (each may also have "at": 0-0.9 = when in the scene it appears, "persist": true = stays in later scenes, "color": "#rrggbb")
- {{"type":"country","name":"Canada","style":"fill"|"flag"|"outline"}}
- {{"type":"route","points":[[lat,lon],[lat,lon],...],"dashed":false}}      glowing line that draws itself along great-circle curves, pins at both ends
- {{"type":"distance","a":[lat,lon],"b":[lat,lon],"label":"8,891 km","dashed":true}}
- {{"type":"pin","lat":0,"lon":0,"label":"Hans Island"}}
- {{"type":"label","lat":0,"lon":0,"text":"Pacific Ocean","style":"ocean"|"callout"|"big"}}
- {{"type":"parallel","lat":0,"label":"Equator"}}                              glowing line along a latitude
- {{"type":"icon","lat":0,"lon":0,"emoji":"🐧","size":1,"label":"optional"}}   emoji badge on the map
- {{"type":"invention","country":"Japan","verb":"invents","item":"Instant noodles","emoji":"🍜","year":"1958"}}
- {{"type":"image","material":"key"}}                                            only if you declared that material
Use 1-3 elements per scene. Vary them. Do not repeat the same layout in every scene.

MATERIALS: emoji and flags are added automatically, so most videos need NO uploads: use "materials": [].
Only list a material when a real photo or logo would clearly improve the video, always optional=true, and always give the element an emoji fallback.
"""

TYPE_NOTES = {
    "inventions": """VIDEO TYPE: INVENTIONS BY COUNTRY.
Scene 1: hook with camera {{"lat":20,"lon":10,"span":200}} or mode "globe". Then ONE scene per invention/discovery/creation, each with exactly one "invention" element and camera focus on that country.
Narration pattern: "<Country> <verb> <item> in <year>." plus at most one short extra fact. Choose the verb that really fits from: {verbs}.
Only well documented, widely accepted origins. Use different countries. Last scene: closing question.""",
    "general": """VIDEO TYPE: WORLD FACTS, ROUTES AND MAPS (borders, distances, geography oddities, comparisons, how-to-travel routes, rankings).
Build a visual story: highlight the countries mentioned, draw routes or distance lines, drop pins, name oceans/places, use a glowing parallel for equator-type lines, and finish with mode "globe" if it fits.""",
}


def build_prompt(topic: str, seconds: int, vtype: str):
    words = max(18, int((seconds - 2.5) * WORDS_PER_SEC))
    n = int(min(24, max(4, round(seconds / 5.0))))
    per = words / n
    sysmsg = SYSTEM.format(minw=max(6, int(per * 0.7)), maxw=int(per * 1.3) + 1) + "\n" + TYPE_NOTES[vtype].format(verbs=", ".join(VERBS))
    user = (f"Topic: {topic}\nTarget video length: {seconds} seconds. TOTAL narration must be about {words} words "
            f"(never more than {int(words * 1.08)}) spread over about {n} scenes. Write the JSON now.")
    return sysmsg, user


def parse_json(text: str) -> dict:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.I)
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b < 0: raise ValueError("no JSON found in the AI answer")
    t = t[a:b + 1]
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        t = re.sub(r"//[^\n]*", "", t)
        t = re.sub(r",\s*([}\]])", r"\1", t)
        return json.loads(t)


def _openai_like(url, key, model, sysmsg, user, json_mode, extra_headers=None):
    h = {"Content-Type": "application/json"}
    if key: h["Authorization"] = f"Bearer {key}"
    h.update(extra_headers or {})
    body = {"model": model, "temperature": 0.8, "messages": [{"role": "system", "content": sysmsg}, {"role": "user", "content": user}]}
    if json_mode: body["response_format"] = {"type": "json_object"}
    r = requests.post(url, headers=h, json=body, timeout=120)
    if r.status_code != 200: raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    return r.json()["choices"][0]["message"]["content"]


_GEM_GOOD: dict = {}


def _gem_post(key, model, sysmsg, user):
    return requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                         headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                         json={"systemInstruction": {"parts": [{"text": sysmsg}]},
                               "contents": [{"role": "user", "parts": [{"text": user}]}],
                               "generationConfig": {"temperature": 0.8, "responseMimeType": "application/json"}}, timeout=120)


def _gem_models(key):
    """Ask Google which Flash models this key can use right now (names change often)."""
    r = requests.get("https://generativelanguage.googleapis.com/v1beta/models", headers={"x-goog-api-key": key},
                     params={"pageSize": 200}, timeout=30)
    out = []
    for m in r.json().get("models", []):
        n = m["name"].split("/")[-1]
        if "generateContent" in m.get("supportedGenerationMethods", []) and "flash" in n and \
                not any(x in n for x in ("image", "tts", "live", "audio", "embedding", "robotics", "computer", "gemma")):
            out.append(n)
    out.sort(reverse=True)
    out.sort(key=lambda n: (("preview" in n or "exp" in n), "lite" in n))
    return out


def _gemini(key, model, sysmsg, user):
    tried, last = [], ""
    queue = [_GEM_GOOD.get(key), "gemini-flash-latest", model]
    discovered = False
    while queue:
        m = queue.pop(0)
        if not m or m in tried: continue
        tried.append(m)
        r = _gem_post(key, m, sysmsg, user)
        if r.status_code == 200:
            _GEM_GOOD[key] = m
            return r.json()["candidates"][0]["content"]["parts"][0]["text"]
        last = f"HTTP {r.status_code}: {r.text[:160]}"
        if r.status_code in (401, 403) and "API key" in r.text: break
        if not queue and not discovered:
            discovered = True
            try: queue = _gem_models(key)[:5]
            except Exception as ex: last += f" | could not list models: {ex}"
    raise RuntimeError(last or "Gemini failed")


def _pollinations(sysmsg, user):
    url = "https://text.pollinations.ai/openai"
    try:
        return _openai_like(url, None, "openai", sysmsg, user, False)
    except Exception as first:
        try:
            names = [m["name"] if isinstance(m, dict) else m for m in requests.get("https://text.pollinations.ai/models", timeout=20).json()]
        except Exception:
            raise first
        last = first
        for n in names[:4]:
            try: return _openai_like(url, None, n, sysmsg, user, False)
            except Exception as ex: last = ex
        raise last


def providers(s: dict):
    out = []
    if s.get("gemini_key"):
        out.append(("Gemini", lambda a, b: _gemini(s["gemini_key"], s["gemini_model"], a, b)))
    if s.get("groq_key"):
        out.append(("Groq", lambda a, b: _openai_like("https://api.groq.com/openai/v1/chat/completions", s["groq_key"], s["groq_model"], a, b, True)))
    if s.get("openrouter_key"):
        out.append(("OpenRouter", lambda a, b: _openai_like("https://openrouter.ai/api/v1/chat/completions", s["openrouter_key"], s["openrouter_model"], a, b, False,
                                                            {"HTTP-Referer": "https://localhost", "X-Title": "Geo Fact Studio"})))
    if s.get("use_pollinations", True):
        out.append(("Pollinations (no key)", _pollinations))
    return out


def generate_script(topic: str, seconds: int, vtype: str, settings: dict, status=lambda m: None):
    sysmsg, user = build_prompt(topic, seconds, vtype)
    errors = []
    plist = providers(settings)
    if not plist:
        raise RuntimeError("No AI provider is set up. Open the Settings tab and paste a free API key (Gemini is the easiest).")
    for name, fn in plist:
        for attempt in (1, 2):
            try:
                status(f"Asking {name}…" + (" (retry)" if attempt == 2 else ""))
                raw = parse_json(fn(sysmsg, user))
                script = sanitize_script(raw, vtype)
                script["provider"] = name
                return script
            except Exception as ex:
                msg = str(ex)[:160]
                errors.append(f"{name}: {msg}")
                if "429" in msg or "quota" in msg.lower() or "HTTP 401" in msg or "HTTP 403" in msg: break   # limit reached / bad key -> next provider
    raise RuntimeError("All AI providers failed:\n" + "\n".join(errors[-6:]))


def estimate_seconds(texts) -> float:
    n = len(texts)
    return sum(len(t.split()) / WORDS_PER_SEC for t in texts) + 0.45 * n + 1.2
