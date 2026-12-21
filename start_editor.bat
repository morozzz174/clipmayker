@echo off
cd /d "%~dp0"
if exist venv\Scripts\pythonw.exe (
  venv\Scripts\python.exe -c "import PySide6, faster_whisper, edge_tts, yt_dlp, cv2, av" >nul 2>&1
  if not errorlevel 1 (
    start "" venv\Scripts\pythonw.exe editor.py
    exit /b
  )
)
if not exist venv python -m venv venv --system-site-packages
call venv\Scripts\activate
pip install -r requirements.txt
python editor.py
pause
