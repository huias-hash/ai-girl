@echo off
setlocal EnableDelayedExpansion
title AI Girl Launcher

rem IMPORTANT: keep this file PURE ASCII. Non-ASCII (e.g. Chinese) text in
rem .bat files can crash the cmd.exe parser on localized Windows and the
rem window closes instantly with no error shown.

set "ROOT=%~dp0"
set "BACKEND=%ROOT%backend"
set "ELECTRON=%ROOT%electron"
rem 2026-10-18: repo-root .venv is the standard install (contains sqlcipher3);
rem backend\.venv is kept as a legacy fallback.
set "VENV=%ROOT%.venv"
rem DATA_DIR must match what Electron uses when it spawns the backend
rem (main.js: userData/data), otherwise bat-start and Electron-start
rem would use two different databases.
set "DATA_DIR=%APPDATA%\ai-desktop-companion\data"
if not exist "%DATA_DIR%" mkdir "%DATA_DIR%"
set "PYTHON="

echo ============================================
echo    AI Desktop Girl - Launcher
echo ============================================
echo.

rem ---------- 1. Locate Python ----------
rem Explicit override: use system Python when antivirus blocks .venv\Scripts\python.exe.
if defined AIGIRL_PYTHON if exist "%AIGIRL_PYTHON%" (
    set "PYTHON=%AIGIRL_PYTHON%"
    goto :venv_done
)
if exist "%VENV%\Scripts\python.exe" goto :venv_found
set "VENV=%BACKEND%\.venv"
if exist "%VENV%\Scripts\python.exe" goto :venv_found
where python >nul 2>nul
if not errorlevel 1 set "PYTHON=python"
goto :venv_done
:venv_found
set "PYTHON=%VENV%\Scripts\python.exe"
:venv_done
if "%PYTHON%"=="" (
    echo [ERROR] Python not found. Create a venv first:
    echo     python -m venv "%ROOT%.venv"
    echo     "%ROOT%.venv\Scripts\python.exe" -m pip install -r "%BACKEND%\requirements.txt"
    pause
    exit /b 1
)
"%PYTHON%" --version >nul 2>nul
if errorlevel 1 (
    echo [ERROR] "%PYTHON%" does not run. If this is the Microsoft Store
    echo         alias, install real Python from python.org or create the venv above.
    pause
    exit /b 1
)
rem ---------- 1.5 Data-dir write probe + antivirus fallback ----------
rem Kaspersky Application Control can block .venv\Scripts\python.exe from writing
rem the data directory. Probe with the selected Python; if denied, switch to the
rem system Python and export AIGIRL_PYTHON so electron/main.js uses the same one.
"%PYTHON%" -c "import os,sys; p=os.path.join(sys.argv[1],'.write_probe_launcher'); open(p,'w',encoding='ascii').write('x'); os.remove(p)" "%DATA_DIR%" >nul 2>nul
if not errorlevel 1 goto :python_ready
echo [warn] selected Python cannot write "%DATA_DIR%" - trying system Python...
set "PYTHON_SYS="
for /f "delims=" %%P in ('where python 2^>nul') do (
    if not defined PYTHON_SYS set "PYTHON_SYS=%%P"
)
if not defined PYTHON_SYS (
    echo [ERROR] system python.exe not found on PATH.
    pause
    exit /b 1
)
"!PYTHON_SYS!" -c "import os,sys; p=os.path.join(sys.argv[1],'.write_probe_launcher'); open(p,'w',encoding='ascii').write('x'); os.remove(p)" "%DATA_DIR%" >nul 2>nul
if errorlevel 1 (
    echo [ERROR] neither the venv nor system Python can write "%DATA_DIR%".
    echo         Add it to antivirus / Controlled Folder Access exclusions.
    pause
    exit /b 1
)
set "PYTHON=!PYTHON_SYS!"
set "AIGIRL_PYTHON=!PYTHON_SYS!"
echo [warn] switched to system Python: !PYTHON_SYS!
:python_ready

echo [1/4] Python: %PYTHON%

rem ---------- 2. Backend deps ----------
"%PYTHON%" -c "import fastapi,uvicorn,httpx,sqlcipher3" >nul 2>nul
if errorlevel 1 (
    echo [2/4] Installing backend deps, first run may take a while ...
    "%PYTHON%" -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r "%BACKEND%\requirements.txt"
    if errorlevel 1 (
        echo [ERROR] pip install failed. Check your network.
        pause
        exit /b 1
    )
) else (
    echo [2/4] Backend deps OK
)

rem ---------- 3. Start backend ----------
rem The launcher OWNS the backend lifecycle: always run the code on disk.
rem A leftover LISTENING socket on 8765 is usually this app's own stale
rem backend (it survives window close: the app hides to tray and the backend
rem is its own process) and a stale backend would serve old payloads - kill
rem it. But netstat cannot tell WHO owns the port, so before taskkill /F
rem check the PID's image name (N26): only kill when it is really a python
rem process. Anything else holding 8765 is reported and left untouched; the
rem re-check below aborts with "close that process manually".
for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":8765" ^| findstr "LISTENING"') do (
    set "IMGNAME="
    for /f "tokens=1 delims=," %%N in ('tasklist /FI "PID eq %%P" /FO CSV /NH 2^>nul') do (
        if not defined IMGNAME set "IMGNAME=%%~N"
    )
    echo !IMGNAME! | findstr /i "python" >nul 2>nul
    if errorlevel 1 (
        echo [3/4] Port 8765 held by PID %%P ^(!IMGNAME!^) - NOT python, left alone.
    ) else (
        echo [3/4] Stopping leftover backend on port 8765 ^(PID %%P, !IMGNAME!^)
        taskkill /PID %%P /F >nul 2>nul
    )
)
ping 127.0.0.1 -n 2 >nul
for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":8765" ^| findstr "LISTENING"') do (
    echo [ERROR] Port 8765 still held by PID %%P. Close that process manually, then rerun.
    pause
    exit /b 1
)

rem Backend lifecycle is OWNED BY ELECTRON (2026-09-07): it spawns the backend,
rem keeps it alive (auto-restart), and stops it on app exit. No extra window.
echo [3/4] Backend will be started by the app itself ...
if not exist "%DATA_DIR%" mkdir "%DATA_DIR%"

:frontend
rem ---------- 4. Start frontend ----------
where npm >nul 2>nul
if errorlevel 1 (
    echo [ERROR] npm not found. Install Node.js LTS first: https://nodejs.org
    pause
    exit /b 1
)
if not exist "%ELECTRON%\node_modules" (
    echo [4/4] Installing frontend deps, first run downloads Electron ~100MB ...
    set "ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/"
    pushd "%ELECTRON%"
    call npm install
    if errorlevel 1 (
        popd
        echo [ERROR] npm install failed. Check your network.
        pause
        exit /b 1
    )
    popd
)
echo [4/4] Starting frontend ...
rem Backend lifecycle is owned by Electron (it spawns python main.py, auto-restarts,
rem stops on exit). Do NOT set NO_SPAWN_BACKEND here or nothing will ever start the
rem backend (2026-09-07 fix: stale flag caused infinite "connecting to backend").
rem cmd /k: keep the window open so npm/electron errors stay visible
start "AI Frontend" /D "%ELECTRON%" cmd /k "npm run dev"

echo.
echo Done.
echo   - Closing the app window stops EVERYTHING (frontend + backend), no leftovers.
echo   - This window can be closed now
pause
