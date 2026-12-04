@echo off
rem Arranca SARA en Windows: doble clic en este archivo.
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY goto sinpython
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if errorlevel 1 goto sinpython

if not exist ".env" copy ".env.example" ".env" >nul

%PY% -m sara servidor %*
echo.
pause
exit /b 0

:sinpython
echo.
echo SARA necesita Python 3.10 o superior.
echo Descargalo de https://www.python.org/downloads/ y marca "Add python.exe to PATH",
echo o arranca SARA desde WSL con:  bash iniciar.sh
echo.
pause
exit /b 1
