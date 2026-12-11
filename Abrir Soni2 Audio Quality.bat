@echo off
title Soni2 Audio Quality
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Preparando Soni2 Audio Quality por primera vez. Tarda un par de minutos...
  python -m venv .venv || goto :fallo
  ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt || goto :fallo
)
".venv\Scripts\python.exe" -m audio_quality.server --open
if errorlevel 1 goto :fallo
exit /b 0
:fallo
echo.
echo No se ha podido abrir. Hace falta Python 3.11 o posterior, y que el puerto 8040 este libre.
pause
exit /b 1
