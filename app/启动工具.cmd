@echo off
chcp 65001 >nul
setlocal
if exist "%~dp0RK图像编辑器.exe" (
    start "" "%~dp0RK图像编辑器.exe"
    exit /b
)
cd /d "%~dp0"
set "NAI_PYTHON=%USERPROFILE%\ComfyUI-aki-v3\python\python.exe"
if exist "%NAI_PYTHON%" (
    "%NAI_PYTHON%" -c "import PIL,numpy" >nul 2>&1
    if not errorlevel 1 (
        "%NAI_PYTHON%" "%~dp0nai_metadata_tool.py" --gui
        goto finished
    )
)
py -3 -c "import PIL,numpy" >nul 2>&1
if not errorlevel 1 (
    py -3 "%~dp0nai_metadata_tool.py" --gui
    goto finished
)
echo Python 3 with Pillow and numpy is required.
echo Install Python, then run: py -m pip install Pillow numpy
pause
exit /b 1
:finished
if errorlevel 1 pause
