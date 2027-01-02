@echo off
setlocal
cd /d "%~dp0backend"
if not exist ".venv\Scripts\python.exe" (
  echo Creating Python virtual environment and installing dependencies...
  python -m venv .venv || goto :err
  .venv\Scripts\python.exe -m pip install --upgrade pip || goto :err
  .venv\Scripts\pip.exe install -r requirements.txt || goto :err
)
echo Starting ABB AutoBalloning on http://127.0.0.1:8000 ...
.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
goto :eof
:err
echo Setup or startup failed. Check Python 3.10-3.12 installation.
pause
