@echo off
setlocal EnableExtensions
title civilTools
color 0A

:: ---------------------------------------------------------------------------
::  Startup is kept short on purpose. Everything that used to run on every
::  launch (pip install -e, pyside6-rcc, three conda run calls) now runs only
::  when it is actually needed; together they cost about 14 seconds per start.
:: ---------------------------------------------------------------------------

set "ROOT=%~dp0"
set "ENV_NAME=civiltools"

:: --- find the environment's python without paying for `conda run` ----------
set "PY="
for %%P in (
    "%USERPROFILE%\miniconda3\envs\%ENV_NAME%\python.exe"
    "%LOCALAPPDATA%\miniconda3\envs\%ENV_NAME%\python.exe"
    "%ProgramData%\miniconda3\envs\%ENV_NAME%\python.exe"
    "%USERPROFILE%\anaconda3\envs\%ENV_NAME%\python.exe"
    "%ProgramData%\anaconda3\envs\%ENV_NAME%\python.exe"
) do if not defined PY if exist "%%~P" set "PY=%%~P"

if not defined PY (
    where conda >nul 2>&1
    if errorlevel 1 (
        echo  conda not found. Running full setup ...
        call "%ROOT%install.bat"
        exit /b
    )
    echo  Locating the %ENV_NAME% environment ...
    for /f "delims=" %%P in ('conda run -n %ENV_NAME% python -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%P"
    if not defined PY (
        echo  Environment not found. Running full setup ...
        call "%ROOT%install.bat"
        exit /b
    )
)

for %%D in ("%PY%") do set "PYDIR=%%~dpD"
set "SITE=%PYDIR%Lib\site-packages"

:: --- make the environment self-sufficient ----------------------------------
:: conda puts the DLLs numpy/mkl/scipy load (Library\bin) on PATH only after
:: `conda activate`. Without this the app dies on `import numpy` with a
:: delay-load error (0xc06d007f) when run.bat is started from a plain shell.
set "PATH=%PYDIR%;%PYDIR%Library\bin;%PYDIR%Library\usr\bin;%PYDIR%Scripts;%PATH%"

:: --- developer mode: point at the local etabs_api checkout -----------------
set "LOCAL_ETABS=%ETABS_API_DEV_DIR%"
if not defined LOCAL_ETABS set "LOCAL_ETABS=G:\etabs_api"
if exist "%LOCAL_ETABS%\pyproject.toml" (
    if exist "%LOCAL_ETABS%\src\etabs_api" (
        set "ETABS_API_PATH=%LOCAL_ETABS%\src"
    ) else (
        set "ETABS_API_PATH=%LOCAL_ETABS%"
    )
    :: Reinstall only when the editable link is missing; pip takes ~9 seconds.
    if not exist "%SITE%\_editable_impl_etabs_api.pth" (
        echo  Linking the local etabs_api ...
        "%PY%" -m pip install --quiet --no-deps --editable "%LOCAL_ETABS%"
        if errorlevel 1 (
            echo.
            echo  Failed to install local etabs_api.
            pause
            exit /b 1
        )
    )
)

:: --- Qt resources are static; compile them only if the module is missing ---
if not exist "%ROOT%src\civiltools\gui\civiltools_rc.py" (
    echo  Compiling Qt resources ...
    "%PYDIR%Scripts\pyside6-rcc.exe" "%ROOT%src\civiltools\gui\civiltools.qrc" -o "%ROOT%src\civiltools\gui\civiltools_rc.py"
    if errorlevel 1 (
        echo.
        echo  Failed to compile Qt resources.
        pause
        exit /b 1
    )
)

echo  Starting civilTools ...
echo.
set "PYTHONPATH=%ROOT%src;%PYTHONPATH%"
"%PY%" -m civiltools
if errorlevel 1 (
    echo.
    echo  Application exited with an error.
    pause
)
