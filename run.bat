@echo off
title civilTools
color 0A

echo ============================================================
echo              civilTools - Launcher
echo ============================================================
echo.

:: Check conda is available
where conda >nul 2>&1
if %errorlevel% neq 0 (
    echo  conda not found. Running full setup ...
    echo.
    call "%~dp0install.bat"
    exit /b
)

:: Check that the civiltools conda environment exists
call conda env list | findstr /C:"civiltools" >nul 2>&1
if %errorlevel% neq 0 (
    echo  Environment not found. Running full setup ...
    echo.
    call "%~dp0install.bat"
    exit /b
)

:: If local etabs_api exists, use it (developer mode)
set "LOCAL_ETABS=%ETABS_API_DEV_DIR%"
if not defined LOCAL_ETABS set "LOCAL_ETABS=G:\etabs_api"
if exist "%LOCAL_ETABS%\pyproject.toml" (
    echo  [DEV] Using local etabs_api from %LOCAL_ETABS%
    call conda run -n civiltools pip install --quiet --no-deps --editable "%LOCAL_ETABS%"
    if %errorlevel% neq 0 (
        echo.
        echo  Failed to install local etabs_api.
        pause
        exit /b 1
    )
    if exist "%LOCAL_ETABS%\src\etabs_api" (
        set "ETABS_API_PATH=%LOCAL_ETABS%\src"
    ) else (
        set "ETABS_API_PATH=%LOCAL_ETABS%"
    )
    echo  ETABS_API_PATH=%ETABS_API_PATH%
    echo.
)

echo  Compiling Qt resources ...
call conda run -n civiltools pyside6-rcc "%~dp0src\civiltools\gui\civiltools.qrc" -o "%~dp0src\civiltools\gui\civiltools_rc.py"
if %errorlevel% neq 0 (
    echo.
    echo  Failed to compile Qt resources.
    pause
    exit /b 1
)

echo  Starting civilTools ...
echo.
set "PYTHONPATH=%~dp0src;%PYTHONPATH%"
echo  Workspace source: %~dp0src
call conda run -n civiltools python -c "import civiltools, etabs_api; print('Loaded package:', civiltools.__file__); print('etabs_api:', etabs_api.__file__)"
if %errorlevel% neq 0 (
    echo.
    echo  Failed to load civilTools from the workspace source.
    pause
    exit /b 1
)
call conda run -n civiltools python -m civiltools
if %errorlevel% neq 0 (
    echo.
    echo  Application exited with an error.
    pause
)
