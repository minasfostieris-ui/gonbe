@echo off
:: Register .gonbe file association with GONBE Viewer (HKCU — no admin needed)
set "APP_DIR=%~dp0"
set "BAT_PATH=%APP_DIR%GONBE Viewer.bat"

reg add "HKCU\Software\Classes\.gonbe" /ve /d "GonbeFile" /f
reg add "HKCU\Software\Classes\GonbeFile" /ve /d "GONBE Image" /f
reg add "HKCU\Software\Classes\GonbeFile\shell\open\command" /ve /d "\"%BAT_PATH%\" \"%%1\"" /f
reg add "HKCU\Software\Classes\GonbeFile\DefaultIcon" /ve /d "%%SystemRoot%%\System32\imageres.dll,68" /f

echo.
echo .gonbe files now open in GONBE Viewer when double-clicked.
echo Run this again if you move the gonbe folder.
echo.
pause
