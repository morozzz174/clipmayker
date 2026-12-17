@echo off
cd /d "%~dp0"
chcp 65001 >nul
echo === ClipMaker: подготовка к запуску ===

rem 1) ffmpeg нужен для рендера; в репозитории его нет (весит больше лимита GitHub)
where ffmpeg >nul 2>nul
if errorlevel 1 (
  if exist "%~dp0ffmpeg.exe" (
    echo ffmpeg найден рядом с программой.
  ) else (
    echo Ставлю ffmpeg через winget...
    winget install --id Gyan.FFmpeg -e --accept-package-agreements --accept-source-agreements
    if errorlevel 1 (
      echo Не удалось поставить ffmpeg автоматически. Скачайте его вручную
      echo с https://www.gyan.dev/ffmpeg/builds/ и положите ffmpeg.exe и ffprobe.exe
      echo в эту папку.
    )
  )
) else (
  echo ffmpeg уже установлен.
)

rem 2) виртуальное окружение и зависимости
if not exist venv python -m venv venv
call venv\Scripts\activate
python -m pip install --upgrade pip -q
pip install -r requirements.txt -q

echo.
echo Готово. Запуск:  start_editor.bat  (редактор)  или  start.bat  (пакетная нарезка)
pause
