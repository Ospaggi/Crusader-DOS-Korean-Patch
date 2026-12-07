@echo off
setlocal
cd /d "%~dp0"

where pyw.exe >nul 2>nul
if not errorlevel 1 (
  start "" pyw.exe -3 "%~dp0Crusader_KO_Translation_Editor.pyw"
  exit /b 0
)

where pythonw.exe >nul 2>nul
if not errorlevel 1 (
  start "" pythonw.exe "%~dp0Crusader_KO_Translation_Editor.pyw"
  exit /b 0
)

where py.exe >nul 2>nul
if not errorlevel 1 (
  py.exe -3 "%~dp0Crusader_KO_Translation_Editor.pyw"
  exit /b %errorlevel%
)

where python.exe >nul 2>nul
if not errorlevel 1 (
  python.exe "%~dp0Crusader_KO_Translation_Editor.pyw"
  exit /b %errorlevel%
)

echo Python 3 with tkinter is required.
pause
exit /b 1
