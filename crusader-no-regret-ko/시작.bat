@echo off
cd /d "%~dp0"
where pyw >nul 2>nul
if not errorlevel 1 (
  start "" pyw -3 "%~dp0gui.pyw"
  exit /b 0
)
where pythonw >nul 2>nul
if not errorlevel 1 (
  start "" pythonw "%~dp0gui.pyw"
  exit /b 0
)
echo Python 3.9+ is required. Please install Python with tkinter.
pause
exit /b 1
