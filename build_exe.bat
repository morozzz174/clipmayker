@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist venv python -m venv venv
call venv\Scripts\activate
pip install -r requirements.txt pyinstaller

rem ffmpeg рядом с исходниками кладём внутрь дистрибутива
set FFBIN=
if exist "%~dp0ffmpeg.exe" set FFBIN=%~dp0

pyinstaller --noconfirm --onefile --windowed --name ClipMaker ^
  --collect-all faster_whisper --collect-all ctranslate2 --collect-all av ^
  --collect-all onnxruntime --collect-all edge_tts --collect-all yt_dlp app.py

pyinstaller --noconfirm --onefile --windowed --name ClipMakerEditor ^
  --icon "%~dp0icon.ico" --add-data "%~dp0icon.ico;." ^
  --collect-all faster_whisper --collect-all ctranslate2 --collect-all av ^
  --collect-all onnxruntime --collect-all edge_tts --collect-all yt_dlp editor.py

for %%F in (ffmpeg ffprobe) do (
  if exist "%~dp0%%F.exe" (
    copy /y "%~dp0%%F.exe" dist\ >nul
  ) else (
    for /f "delims=" %%P in ('where %%F 2^>nul') do copy /y "%%P" dist\ >nul
  )
)

echo.
echo Готово:
dir /b dist
echo.
echo Запуск: dist\ClipMaker.exe (нарезка по тексту/ссылке)
echo         dist\ClipMakerEditor.exe (редактор с предпросмотром)
echo рядом должны лежать ffmpeg.exe и ffprobe.exe
pause
