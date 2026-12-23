@echo off
REM Start the renewal agent prototype v2 at http://localhost:8001 (API docs at /docs)
REM Port 8001 is used so it does not clash with the old prototype on port 8000.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment in .venv ...
    py -3 -m venv .venv || python -m venv .venv
)
".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
if not exist "frontend\dist\index.html" (
    echo Building the dashboard ...
    pushd frontend
    call npm install
    call npm run build
    popd
)
echo.
echo Open http://localhost:8001 in your browser. The first start takes about 10 seconds.
echo.
".venv\Scripts\python.exe" -m uvicorn app.main:app --port 8001
pause
