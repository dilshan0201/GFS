@echo off
REM Optional: build on your own PC instead of GitHub. Needs Python 3.12 from python.org (tick "Add to PATH").
python -m venv venv
call venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt pyinstaller
python -m core.selftest || goto :fail
pyinstaller --noconfirm --clean --windowed --name GeoFactStudio --add-data "data;data" --collect-all customtkinter --collect-all edge_tts --collect-all imageio_ffmpeg --collect-all certifi app.py
echo.
echo Done. Your app is in dist\GeoFactStudio\GeoFactStudio.exe
pause
exit /b 0
:fail
echo Self-test failed. Send me the message above.
pause
