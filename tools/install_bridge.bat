@echo off
REM Install the Mixamo Rigger Bridge dependencies on system Python.
REM Run once on each PC. Requires Python 3.10+ on PATH.
echo Installing bridge requirements...
python -m pip install --upgrade pip
python -m pip install -r "%~dp0..\bridge\requirements.txt"
echo Installing Chromium for Playwright (one-time download)...
python -m playwright install chromium
echo Done. In Blender: Edit > Preferences > Add-ons > Install > pick dist\mixamo_rigger_bridge.zip
pause
