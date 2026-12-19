# Geo Fact Studio

Type a topic → the AI writes a script → you edit/approve → the app renders an animated world-map fact video
(realistic earth, highlighted countries, glowing routes, dashed distance lines, pins, labels, invention cards,
3D globe finale, voice-over and subtitles). Windows 11, runs fully on your PC; only the AI, voice and map imagery use the internet.

## Get the .exe (no programming needed)
1. Create a free account/repository on github.com (New repository → any name → Create).
2. Click **Add file → Upload files**, unzip this project and drag **everything inside the folder** in (keep the `.github` folder). Commit.
3. Open the **Actions** tab. A run called "Build Windows app" starts by itself (about 8–12 minutes).
   It first tests the code, then builds the app, then tests the real .exe.
4. When it shows a green tick, open the run → **Artifacts → GeoFactStudio-Windows** → download, unzip, double-click `GeoFactStudio.exe`.
   If it shows a red cross, open it, copy the red error text and send it to me.
Windows may show a blue "SmartScreen" box for unsigned apps: **More info → Run anyway**.

## First run
- **Settings tab**: paste a free key from aistudio.google.com/apikey (Gemini). Optionally add Groq and OpenRouter keys; the app moves to the next when one hits its daily limit.
- **1 · Script**: topic, video type (Inventions by country / World facts, routes & maps), length 15–100 s → Write script → edit → Approve.
- **2 · Materials**: only lists uploads if the script needs them. Flags and icons are automatic.
- **3 · Video**: shape (9:16, 16:9, 1:1, 4:5), 1080p or 2K, voice (4), subtitle font (5), size, colour, style. Render.
  Output: `.mp4` plus a `.srt` subtitle file in `Videos\GeoFactStudio`.
- The first video downloads earth imagery (cached afterwards).

## Credits to put in your video description
Earth imagery: NASA GIBS / Blue Marble. Country shapes: Natural Earth. Emoji: OpenMoji (CC BY-SA 4.0). Flags: flagcdn.com. Fonts: SIL OFL.
