@echo off
setlocal
cd /d "%~dp0"
title Telemetry 2.0 - Data Center

rem Python aus dem PATH nehmen, sonst den py-Launcher
set "PY=python"
where python >nul 2>&1 || set "PY=py -3"

rem Fehlende Pakete einmalig nachinstallieren
%PY% -c "import irsdk, rich, matplotlib, numpy, PySide6" >nul 2>&1
if errorlevel 1 (
    echo Fehlende Python-Pakete - installiere requirements.txt ...
    %PY% -m pip install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo Installation fehlgeschlagen.
        pause
        exit /b 1
    )
)

rem GUI starten (app.py). main.py ist nur die alte Terminal-Ansicht.
%PY% app.py --offline
if errorlevel 1 (
    echo.
    echo Das Programm wurde mit einem Fehler beendet - siehe Meldung oben.
    pause
)
