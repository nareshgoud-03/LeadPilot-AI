@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  where py >nul 2>&1
  if errorlevel 1 (
    python -m venv .venv
  ) else (
    py -3 -m venv .venv
  )
)
if not exist ".venv\Scripts\python.exe" goto fail
if not exist ".venv\leadpilot-ready" (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto fail
  echo installed>".venv\leadpilot-ready"
)
set LLM_PROVIDER=mock
set PROMPT_VERSION=v2
start "LeadPilot API" ".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
start "LeadPilot Dashboard" ".venv\Scripts\python.exe" -m streamlit run dashboard/app.py
".venv\Scripts\python.exe" wait_for_api.py
if errorlevel 1 goto fail
start "" "http://127.0.0.1:8000/walkthrough"
echo Dashboard: http://127.0.0.1:8501
echo Keep the two server windows open while using LeadPilot.
pause
exit /b
:fail
echo Setup failed. Check Python and the installation messages above.
pause
