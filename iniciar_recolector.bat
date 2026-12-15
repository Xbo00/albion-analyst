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
python "scripts\collect.py" %*
set "estado=%errorlevel%"
if "%ALBION_SIN_PAUSA%"=="" pause
exit /b %estado%
