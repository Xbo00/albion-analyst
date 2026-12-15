@echo off
setlocal
set "PYTHONUTF8=1"
cd /d "%~dp0"
if not exist ".venv\Scripts\activate.bat" (
    echo Falta el entorno .venv. Sigue la instalacion del README.
    pause
    exit /b 1
)
call ".venv\Scripts\activate.bat"
python -m streamlit run "src\albion_analyst\ui\app.py" --server.address 127.0.0.1 --server.showEmailPrompt false --browser.gatherUsageStats false
if errorlevel 1 (
    pause
    exit /b 1
)
