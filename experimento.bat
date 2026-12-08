@echo off
rem Experimento de SARA: acierta mas el sistema que cada IA por separado?
rem Usa tus modelos reales. Las claves las carga SARA de .env como siempre; este script no las lee.
rem Base de datos propia en experimento\resultados\: no toca data\ ni tus conversaciones.
rem Tope de gasto: 1,50 USD (se para antes si se alcanza).
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY set "PY=python"
echo Experimento de SARA en marcha. Tardara un rato: no cierres esta ventana ni suspendas el equipo.
%PY% -m experimento.ejecutar --por-categoria 10 --concurrencia 3 --tope-usd 1.5 2> "%~dp0experimento\ultimo-error.txt"
if errorlevel 1 (
  echo.
  echo Ha habido un error: esta en experimento\ultimo-error.txt
  pause
  exit /b 1
)
echo.
echo Terminado. Los resultados estan en experimento\resultados\
timeout /t 15 >nul
exit /b 0
